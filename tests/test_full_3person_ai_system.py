"""End-to-end verification tests covering Người 1 (Hysteresis & Physics), Người 2 (LLM & DB), and Người 3 (UI & assets)."""
import os
import sys
import types
import unittest
from pathlib import Path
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

from html.parser import HTMLParser
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from database import Base, Greenhouse, User, db_session
from llm_services import ThresholdUpdate, apply_llm_thresholds
from page_routes import router as page_router
from sim_api import _registry_cache, make_sim_router
from sim_env_service import reset_env_runtime


class FullThreePersonSystemTest(unittest.TestCase):
    def setUp(self):
        _registry_cache.clear()
        self.engine = create_engine(
            'sqlite:///:memory:',
            connect_args={'check_same_thread': False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(bind=self.engine)
        self.SessionLocal = sessionmaker(bind=self.engine, expire_on_commit=False)

        with self.SessionLocal() as db:
            user = User(email='team@agri.local', password_hash='x', name='Team Demo')
            db.add(user)
            db.flush()
            gh = Greenhouse(
                owner_id=user.id,
                name='Smart Lettuce House',
                crop='lettuce',
                location='Dalat',
                is_simulator=True,
            )
            db.add(gh)
            db.flush()
            # Set temperature threshold to 20-26°C as in PDF 1 example
            apply_llm_thresholds(
                db,
                gh,
                [ThresholdUpdate(metric='air_temperature', min=20.0, max=26.0, reason='Chuẩn xà lách')],
                source='sim_llm',
            )
            self.user_id = user.id
            self.gh_id = gh.id
        reset_env_runtime(self.gh_id)

        app = FastAPI()

        def override_user():
            with self.SessionLocal() as db:
                return db.scalar(select(User).where(User.id == self.user_id))

        def override_db():
            with self.SessionLocal() as db:
                yield db

        app.dependency_overrides[db_session] = override_db
        app.include_router(make_sim_router(override_user))
        app.include_router(page_router)
        self.client = TestClient(app)

    def tearDown(self):
        reset_env_runtime(self.gh_id)
        self.engine.dispose()

    def test_closed_loop_hysteresis_heatwave_recovery(self):
        # 1. Enable Auto-Pilot
        r_auto = self.client.post(
            '/api/sim/autopilot',
            json={'greenhouse_id': self.gh_id, 'enabled': True},
        )
        self.assertEqual(r_auto.status_code, 200)
        self.assertTrue(r_auto.json()['auto_pilot_enabled'])

        # 2. Inject 35.5°C heatwave -> Fan must immediately switch ON
        r_fault = self.client.post(
            '/api/sim/inject-fault',
            json={'greenhouse_id': self.gh_id, 'fault': 'heatwave'},
        )
        self.assertEqual(r_fault.status_code, 200)
        live1 = self.client.get(f'/api/greenhouses/{self.gh_id}/sensors/live').json()
        fan_state = next(a['state'] for a in live1['actuators'] if a['kind'] == 'fan')
        self.assertEqual(fan_state, 'ON')

        # 3. Step physics ticks: at ~25.5°C (below max=26.0°C, above hysteresis target 24.5°C), fan MUST STAY ON!
        saw_hysteresis_hold = False
        saw_auto_shutoff = False
        for _ in range(20):
            tick = self.client.post('/api/sim/tick', json={'greenhouse_id': self.gh_id}).json()
            temp = tick['values']['air_temperature']
            live_now = self.client.get(f'/api/greenhouses/{self.gh_id}/sensors/live').json()
            f_now = next(a['state'] for a in live_now['actuators'] if a['kind'] == 'fan')
            if 24.6 < temp < 26.0 and f_now == 'ON':
                saw_hysteresis_hold = True
            if temp <= 24.5 and f_now == 'OFF':
                saw_auto_shutoff = True
                break

        self.assertTrue(saw_hysteresis_hold, 'Fan should stay ON inside Hysteresis deadband (24.5..26.0°C)')
        self.assertTrue(saw_auto_shutoff, 'Fan should auto-turn OFF once cooled <= 24.5°C')

    def test_dynamic_telemetry_endpoint_and_live_feed(self):
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}):
            res = self.client.post(
                f'/api/greenhouses/{self.gh_id}/telemetry/dynamic',
                json={'co2_ppm': 980.0, 'bh1750_lx': 17500.0},
            )
        self.assertEqual(res.status_code, 200)
        live = self.client.get(f'/api/greenhouses/{self.gh_id}/sensors/live').json()
        by_key = {s['metric_key']: s for s in live['sensors']}
        self.assertIn('air_temperature', by_key)
        self.assertIn('co2_ppm', by_key)
        self.assertIn('bh1750_lx', by_key)
        self.assertTrue(by_key['co2_ppm']['auto_discovered'])
        self.assertTrue(by_key['air_temperature']['ai_updated_threshold'])

    def test_frontend_ui_assets_and_unique_ids(self):
        res_js = self.client.get('/js/ai_sim_ui.js')
        self.assertEqual(res_js.status_code, 200)
        self.assertIn('renderSensorCard', res_js.text)

        root = Path(__file__).resolve().parent.parent
        html_text = (root / 'static' / 'growth-simulation.html').read_text(encoding='utf-8')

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
        self.assertEqual(len(parser.ids), len(set(parser.ids)), 'No duplicate HTML IDs allowed')
        for required_id in (
            'ai-sim-hub',
            'autopilot-toggle',
            'btn-sim-next-day',
            'btn-fault-heat',
            'btn-discover-demo',
            'dyn-sensor-grid',
            'ai-growth-chart',
            'ai-log-feed',
        ):
            self.assertIn(required_id, parser.ids, required_id)


if __name__ == '__main__':
    unittest.main()
