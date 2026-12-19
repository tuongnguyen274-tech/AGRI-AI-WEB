"""Unit & integration tests for Edge AI WebSocket Outbound Push (`edge_vision_api.py`)."""
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import struct
import sys
import types
import unittest
from unittest.mock import patch

try:
    from google import genai  # noqa: F401
except ModuleNotFoundError:
    google_pkg = types.ModuleType('google')
    genai_mod = types.ModuleType('google.genai')
    genai_types_mod = types.ModuleType('google.genai.types')
    genai_mod.Client = object
    genai_mod.types = genai_types_mod
    google_pkg.genai = genai_mod
    sys.modules['google'] = google_pkg
    sys.modules['google.genai'] = genai_mod
    sys.modules['google.genai.types'] = genai_types_mod

os.environ.setdefault('DATABASE_URL', 'sqlite:///:memory:')
os.environ['DISABLE_AUTOPILOT_THREAD'] = '1'

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.websockets import WebSocketDisconnect

from database import Base, Greenhouse, User, db_session
from edge_vision_api import edge_hub, make_edge_vision_router
from operations import Alert
from page_routes import router as page_router
from vision_api import VisionScan


FAKE_JPEG = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9'


def make_binary_packet(meta: dict, jpeg_bytes: bytes = FAKE_JPEG) -> bytes:
    jb = json.dumps(meta).encode('utf-8')
    return struct.pack('>I', len(jb)) + jb + jpeg_bytes


class EdgeVisionWebSocketTests(unittest.TestCase):
    def setUp(self):
        edge_hub.clear()
        self.engine = create_engine(
            'sqlite:///:memory:',
            connect_args={'check_same_thread': False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=self.engine)
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False)

        with self.SessionLocal() as db:
            user = User(email='edge@agri.local', password_hash='x', name='Edge Tester')
            db.add(user)
            db.flush()
            gh = Greenhouse(
                owner_id=user.id,
                name='Edge Vision Greenhouse',
                crop='lettuce',
                location='Dalat',
                is_simulator=True,
            )
            db.add(gh)
            db.commit()
            self.user_id = user.id
            self.gh_id = gh.id

        app = FastAPI()

        def override_user():
            with self.SessionLocal() as db:
                return db.scalar(select(User).where(User.id == self.user_id))

        def override_db():
            with self.SessionLocal() as db:
                yield db

        app.dependency_overrides[db_session] = override_db
        app.include_router(make_edge_vision_router(override_user, session_factory=self.SessionLocal))
        app.include_router(page_router)
        self.client = TestClient(app)

    def tearDown(self):
        edge_hub.clear()
        self.engine.dispose()

    def test_ws_rejects_bad_token(self):
        with patch.dict(os.environ, {'EDGE_VISION_TOKEN': 'secret-token-123'}):
            with self.assertRaises(WebSocketDisconnect) as ctx:
                with self.client.websocket_connect('/api/edge-vision/ws?token=wrong-token'):
                    pass
            self.assertEqual(ctx.exception.code, 1008)

    def test_ws_binary_push_updates_live_status_frame_and_alerts_on_abnormal(self):
        with patch.dict(os.environ, {'EDGE_VISION_TOKEN': 'secret-token-123'}):
            with self.client.websocket_connect(
                '/api/edge-vision/ws',
                headers={'Authorization': 'Bearer secret-token-123'},
            ) as ws:
                pkt = make_binary_packet(
                    {
                        'greenhouse_id': self.gh_id,
                        'device_id': 'RPI5-EDGE-01',
                        'fps': 12.6,
                        'inference_ms': 24.3,
                        'total_detections': 3,
                        'summary_counts': {'healthy_leaf': 2, 'abnormal_leaf': 1},
                        'findings': [
                            {'label': 'abnormal_leaf', 'confidence': 0.91, 'bbox': [10, 20, 100, 120]}
                        ],
                    }
                )
                ws.send_bytes(pkt)
                # Ping/pong synchronization so we know the binary frame finished processing
                ws.send_text(json.dumps({'type': 'ping'}))
                pong = json.loads(ws.receive_text())
                self.assertEqual(pong['type'], 'pong')

        st = self.client.get(f'/api/greenhouses/{self.gh_id}/edge-vision/status').json()
        self.assertTrue(st['online'])
        self.assertEqual(st['device_id'], 'RPI5-EDGE-01')
        self.assertEqual(st['fps'], 12.6)
        self.assertEqual(st['summary_counts']['abnormal_leaf'], 1)
        self.assertIsNotNone(st['last_saved_scan_id'])

        frame_resp = self.client.get(f'/api/greenhouses/{self.gh_id}/edge-vision/frame')
        self.assertEqual(frame_resp.status_code, 200)
        self.assertEqual(frame_resp.content, FAKE_JPEG)

        # Manual snapshot endpoint
        snap_resp = self.client.post(f'/api/greenhouses/{self.gh_id}/edge-vision/snapshot')
        self.assertEqual(snap_resp.status_code, 200)
        self.assertEqual(snap_resp.json()['total_detections'], 3)

        # Verify DB VisionScan & Alert created
        with self.SessionLocal() as db:
            scans = db.scalars(select(VisionScan).where(VisionScan.greenhouse_id == self.gh_id)).all()
            self.assertEqual(len(scans), 2)  # 1 auto-saved on abnormal_leaf + 1 manual snapshot
            alert = db.scalar(
                select(Alert).where(
                    Alert.greenhouse_id == self.gh_id,
                    Alert.metric == 'plant_vision',
                )
            )
            self.assertIsNotNone(alert)
            self.assertEqual(alert.source, 'edge_ai')

    def test_monitoring_page_unique_ids_and_edge_js_served(self):
        js_res = self.client.get('/js/edge_vision_ui.js')
        self.assertEqual(js_res.status_code, 200)
        self.assertIn('edge-vision/stream', js_res.text)

        root = Path(__file__).resolve().parent.parent
        html_text = (root / 'static' / 'monitoring.html').read_text(encoding='utf-8')

        class _IdCollector(HTMLParser):
            def __init__(self):
                super().__init__()
                self.ids: list[str] = []

            def handle_starttag(self, tag, attrs):
                for k, v in attrs:
                    if k == 'id' and v:
                        self.ids.append(v)

        parser = _IdCollector()
        parser.feed(html_text)
        self.assertEqual(len(parser.ids), len(set(parser.ids)), 'Duplicate HTML IDs found in monitoring.html')
        for req_id in ('edge-ai-stream-card', 'edge-ai-live-img', 'edge-ai-btn-toggle', 'edge-ai-btn-snapshot'):
            self.assertIn(req_id, parser.ids)


if __name__ == '__main__':
    unittest.main()
