"""Edge AI WebSocket Outbound Push Receiver & Live MJPEG Relay (`edge_vision_api.py`).

Architecture:
  [Edge Node: Laptop 1 / Raspberry Pi / MiniPC]
     Webcam (OpenCV) -> YOLOv8 (best.pt) -> Annotated JPEG + JSON Metadata
        │
        ▼  Outbound WebSocket Push: ws://<WEB_SERVER_IP>:8000/api/edge-vision/ws
           Binary packet format: [4-byte uint32 JSON length][UTF-8 JSON][JPEG bytes]
        │
  [Web Server: Laptop 2 / Cloud]
     1. Keeps latest frame & telemetry in RAM (zero disk bloat)
     2. Streams continuous MJPEG (`multipart/x-mixed-replace`) to Web UI (`'self'` CSP safe)
     3. Event-driven DB save: auto-records `VisionScan` + `Alert` when `abnormal_leaf > 0` (with cooldown)
"""
import asyncio
import base64
import hmac
import json
import os
import struct
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import Greenhouse, SessionLocal, db_session
from operations import Alert
from vision_api import VisionScan, scan_to_json

DEFAULT_DEV_EDGE_TOKEN = 'agri-edge-dev-token'
AUTO_ALERT_COOLDOWN_SECONDS = 25.0
EDGE_ONLINE_TTL_SECONDS = 6.0


def get_expected_edge_token() -> str:
    token = os.getenv('EDGE_VISION_TOKEN', '').strip()
    return token or DEFAULT_DEV_EDGE_TOKEN


def verify_edge_token(provided: str | None) -> bool:
    if not provided:
        return False
    clean = provided.strip()
    if clean.lower().startswith('bearer '):
        clean = clean[7:].strip()
    expected = get_expected_edge_token()
    return hmac.compare_digest(clean.encode('utf-8'), expected.encode('utf-8'))


def unpack_edge_binary_packet(packet: bytes) -> tuple[dict, bytes]:
    """Unpack `[4-byte big-endian uint32 json_len][json_bytes][jpeg_bytes]`."""
    if len(packet) < 8:
        raise ValueError('Packet too short')
    (json_len,) = struct.unpack('>I', packet[:4])
    if json_len <= 0 or json_len > 256_000 or 4 + json_len >= len(packet):
        raise ValueError('Invalid JSON header length in binary edge packet')
    meta = json.loads(packet[4 : 4 + json_len].decode('utf-8'))
    jpeg_bytes = packet[4 + json_len :]
    if not jpeg_bytes.startswith(b'\xff\xd8'):
        raise ValueError('Payload is not a valid JPEG frame')
    return meta, jpeg_bytes


@dataclass
class EdgeGreenhouseStreamState:
    greenhouse_id: int
    device_id: str = ''
    zone_id: str = ''
    plot_id: str = ''
    fps: float = 0.0
    inference_ms: float = 0.0
    total_detections: int = 0
    summary_counts: dict = field(default_factory=dict)
    findings: list = field(default_factory=list)
    jpeg_bytes: bytes = b''
    frame_seq: int = 0
    last_received_monotonic: float = 0.0
    last_received_iso: str | None = None
    last_auto_save_monotonic: float = 0.0
    last_saved_scan_id: int | None = None


class EdgeStreamHub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._states: dict[int, EdgeGreenhouseStreamState] = {}

    def update_frame(self, gh_id: int, meta: dict, jpeg_bytes: bytes) -> tuple[EdgeGreenhouseStreamState, bool]:
        """Store latest frame in RAM; return `(state, should_auto_save_abnormal)`."""
        now_mono = time.monotonic()
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            st = self._states.get(gh_id)
            if st is None:
                st = EdgeGreenhouseStreamState(greenhouse_id=gh_id)
                self._states[gh_id] = st

            st.device_id = str(meta.get('device_id') or 'EDGE-NODE-01')[:80]
            st.zone_id = str(meta.get('zone_id') or '')[:80]
            st.plot_id = str(meta.get('plot_id') or '')[:80]
            st.fps = round(float(meta.get('fps') or 0.0), 1)
            st.inference_ms = round(float(meta.get('inference_ms') or 0.0), 1)
            findings = meta.get('findings') if isinstance(meta.get('findings'), list) else []
            summary = meta.get('summary_counts') if isinstance(meta.get('summary_counts'), dict) else {}
            st.findings = findings[:50]
            st.summary_counts = {str(k): int(v) for k, v in summary.items()}
            st.total_detections = int(meta.get('total_detections', len(st.findings)))
            st.jpeg_bytes = jpeg_bytes
            st.frame_seq += 1
            st.last_received_monotonic = now_mono
            st.last_received_iso = now_iso

            abnormal = int(st.summary_counts.get('abnormal_leaf', 0))
            should_save = (
                abnormal > 0
                and (now_mono - st.last_auto_save_monotonic) >= AUTO_ALERT_COOLDOWN_SECONDS
            )
            if should_save:
                st.last_auto_save_monotonic = now_mono
            return st, should_save

    def get_snapshot(self, gh_id: int) -> dict | None:
        with self._lock:
            st = self._states.get(gh_id)
            if st is None or not st.jpeg_bytes:
                return None
            online = (time.monotonic() - st.last_received_monotonic) <= EDGE_ONLINE_TTL_SECONDS
            return {
                'greenhouse_id': st.greenhouse_id,
                'online': online,
                'device_id': st.device_id,
                'zone_id': st.zone_id,
                'plot_id': st.plot_id,
                'fps': st.fps,
                'inference_ms': st.inference_ms,
                'total_detections': st.total_detections,
                'summary_counts': dict(st.summary_counts),
                'findings': list(st.findings),
                'jpeg_bytes': st.jpeg_bytes,
                'frame_seq': st.frame_seq,
                'last_received_at': st.last_received_iso,
                'last_saved_scan_id': st.last_saved_scan_id,
            }

    def set_last_saved_scan_id(self, gh_id: int, scan_id: int) -> None:
        with self._lock:
            st = self._states.get(gh_id)
            if st is not None:
                st.last_saved_scan_id = scan_id

    def clear(self) -> None:
        with self._lock:
            self._states.clear()


edge_hub = EdgeStreamHub()


def persist_edge_scan_and_alert(
    db: Session,
    greenhouse_id: int,
    zone_id: str,
    plot_id: str,
    total_detections: int,
    summary_counts: dict,
    findings: list,
    jpeg_bytes: bytes,
    device_id: str = 'EDGE-NODE-01',
) -> VisionScan | None:
    """Save an annotated Edge AI frame into `vision_scans` and trigger `alerts_v11` if abnormal."""
    gh = db.get(Greenhouse, greenhouse_id)
    if gh is None:
        return None

    b64 = base64.b64encode(jpeg_bytes).decode('ascii')
    scan = VisionScan(
        greenhouse_id=greenhouse_id,
        zone_id=zone_id.strip()[:80],
        plot_id=plot_id.strip()[:80],
        total_detections=total_detections,
        summary_counts=summary_counts,
        findings=findings,
        annotated_image_data_url=f'data:image/jpeg;base64,{b64}',
    )
    db.add(scan)
    db.commit()
    db.refresh(scan)

    abnormal_count = int(summary_counts.get('abnormal_leaf', 0))
    if abnormal_count > 0:
        severity = 'critical' if abnormal_count >= 3 else 'warning'
        msg = (
            f'[Edge AI {device_id}] YOLOv8 phát hiện {abnormal_count} lá bất thường '
            f'(abnormal_leaf) trên tổng số {total_detections} lá.'
        )[:500]
        existing = db.scalar(
            select(Alert).where(
                Alert.greenhouse_id == greenhouse_id,
                Alert.metric == 'plant_vision',
                Alert.lifecycle.in_(('active', 'acknowledged')),
            )
        )
        now_utc = datetime.now(timezone.utc)
        if existing:
            existing.severity = severity
            existing.message = msg
            existing.last_seen_at = now_utc
            existing.occurrences = (existing.occurrences or 1) + 1
            existing.zone_id = scan.zone_id or existing.zone_id
            existing.plot_id = scan.plot_id or existing.plot_id
            alert_obj = existing
        else:
            alert_obj = Alert(
                greenhouse_id=greenhouse_id,
                fingerprint=f'vision:{scan.zone_id}:{scan.plot_id}:abnormal_leaf',
                zone_id=scan.zone_id or None,
                plot_id=scan.plot_id or None,
                metric='plant_vision',
                severity=severity,
                lifecycle='active',
                source='edge_ai',
                message=msg,
                first_seen_at=now_utc,
                last_seen_at=now_utc,
            )
            db.add(alert_obj)
        db.commit()
        db.refresh(alert_obj)
        try:
            from proactive_ai_service import trigger_proactive_alert_analysis

            trigger_proactive_alert_analysis(alert_obj.id, scan_id=scan.id, force=False)
        except Exception:
            pass

    edge_hub.set_last_saved_scan_id(greenhouse_id, scan.id)
    return scan


def make_edge_vision_router(get_user, session_factory=SessionLocal):
    router = APIRouter(tags=['edge-ai-vision-stream'])

    def _owned_greenhouse(gh_id: int, user, db: Session) -> Greenhouse:
        gh = db.scalar(
            select(Greenhouse).where(Greenhouse.id == gh_id, Greenhouse.owner_id == user.id)
        )
        if gh is None:
            raise HTTPException(404, 'Greenhouse not found')
        return gh

    @router.websocket('/api/edge-vision/ws')
    async def edge_vision_ws(
        websocket: WebSocket,
        token: str | None = Query(default=None),
    ):
        auth_header = websocket.headers.get('authorization') or websocket.headers.get('x-edge-token')
        if not (verify_edge_token(auth_header) or verify_edge_token(token)):
            await websocket.close(code=1008, reason='Invalid EDGE_VISION_TOKEN')
            return

        await websocket.accept()
        try:
            while True:
                msg = await websocket.receive()
                if msg.get('type') == 'websocket.disconnect':
                    break

                meta: dict | None = None
                jpeg_bytes: bytes | None = None

                if msg.get('bytes'):
                    try:
                        meta, jpeg_bytes = unpack_edge_binary_packet(msg['bytes'])
                    except Exception as exc:
                        await websocket.send_json({'ok': False, 'error': str(exc)})
                        continue
                elif msg.get('text'):
                    try:
                        payload = json.loads(msg['text'])
                        if payload.get('type') == 'ping':
                            await websocket.send_json({'type': 'pong'})
                            continue
                        b64_img = payload.get('jpeg_b64') or ''
                        if ',' in b64_img:
                            b64_img = b64_img.split(',', 1)[1]
                        jpeg_bytes = base64.b64decode(b64_img)
                        meta = payload
                    except Exception as exc:
                        await websocket.send_json({'ok': False, 'error': f'Invalid JSON frame: {exc}'})
                        continue

                if not meta or not jpeg_bytes:
                    continue

                gh_id = int(meta.get('greenhouse_id') or 1)
                state, should_auto_save = edge_hub.update_frame(gh_id, meta, jpeg_bytes)

                if should_auto_save:
                    with session_factory() as db:
                        persist_edge_scan_and_alert(
                            db=db,
                            greenhouse_id=gh_id,
                            zone_id=state.zone_id,
                            plot_id=state.plot_id,
                            total_detections=state.total_detections,
                            summary_counts=dict(state.summary_counts),
                            findings=list(state.findings),
                            jpeg_bytes=jpeg_bytes,
                            device_id=state.device_id,
                        )
        except WebSocketDisconnect:
            pass

    @router.get('/api/greenhouses/{greenhouse_id}/edge-vision/status')
    def get_edge_stream_status(
        greenhouse_id: int,
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        _owned_greenhouse(greenhouse_id, user, db)
        snap = edge_hub.get_snapshot(greenhouse_id)
        if snap is None:
            return {
                'greenhouse_id': greenhouse_id,
                'online': False,
                'device_id': None,
                'fps': 0.0,
                'inference_ms': 0.0,
                'total_detections': 0,
                'summary_counts': {},
                'findings': [],
                'frame_seq': 0,
                'last_received_at': None,
                'last_saved_scan_id': None,
            }
        snap.pop('jpeg_bytes', None)
        return snap

    @router.get('/api/greenhouses/{greenhouse_id}/edge-vision/frame')
    def get_latest_edge_frame(
        greenhouse_id: int,
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        """Return the single most recent annotated JPEG frame from RAM."""
        from fastapi.responses import Response

        _owned_greenhouse(greenhouse_id, user, db)
        snap = edge_hub.get_snapshot(greenhouse_id)
        if snap is None or not snap.get('jpeg_bytes'):
            raise HTTPException(404, 'No Edge AI frame received yet')
        return Response(
            content=snap['jpeg_bytes'],
            media_type='image/jpeg',
            headers={'Cache-Control': 'no-store'},
        )

    @router.get('/api/greenhouses/{greenhouse_id}/edge-vision/stream')
    async def stream_edge_mjpeg(
        greenhouse_id: int,
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        """Continuous MJPEG (`multipart/x-mixed-replace`) stream relayed from Edge AI node."""
        _owned_greenhouse(greenhouse_id, user, db)

        async def frame_generator():
            last_seq = -1
            idle_ticks = 0
            while True:
                snap = edge_hub.get_snapshot(greenhouse_id)
                if snap is not None and snap['frame_seq'] != last_seq:
                    last_seq = snap['frame_seq']
                    idle_ticks = 0
                    jpg = snap['jpeg_bytes']
                    header = (
                        b'--frame\r\n'
                        b'Content-Type: image/jpeg\r\n'
                        + f'Content-Length: {len(jpg)}\r\n\r\n'.encode('ascii')
                    )
                    yield header + jpg + b'\r\n'
                else:
                    idle_ticks += 1
                    if idle_ticks > 600:  # Close idle stream after ~30s of no frames
                        break
                await asyncio.sleep(0.05)

        return StreamingResponse(
            frame_generator(),
            media_type='multipart/x-mixed-replace; boundary=frame',
            headers={'Cache-Control': 'no-store, no-cache, must-revalidate'},
        )

    @router.post('/api/greenhouses/{greenhouse_id}/edge-vision/snapshot')
    def save_edge_snapshot_to_db(
        greenhouse_id: int,
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        """Manually save the current live Edge AI frame + YOLO detections into `vision_scans`."""
        _owned_greenhouse(greenhouse_id, user, db)
        snap = edge_hub.get_snapshot(greenhouse_id)
        if snap is None or not snap.get('jpeg_bytes'):
            raise HTTPException(409, 'Chưa nhận được khung hình nào từ Laptop Edge AI.')

        scan = persist_edge_scan_and_alert(
            db=db,
            greenhouse_id=greenhouse_id,
            zone_id=snap['zone_id'],
            plot_id=snap['plot_id'],
            total_detections=snap['total_detections'],
            summary_counts=snap['summary_counts'],
            findings=snap['findings'],
            jpeg_bytes=snap['jpeg_bytes'],
            device_id=snap['device_id'],
        )
        if scan is None:
            raise HTTPException(404, 'Greenhouse not found')
        return scan_to_json(scan)

    return router
