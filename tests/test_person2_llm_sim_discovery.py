"""Unit & API contract tests for Person 2 deliverables (LLM schemas, safety bounds, sim/step, sensor discovery)."""
import os
import sys
import types
import unittest
from unittest.mock import patch

# Allow running unit tests locally even if google-genai is only installed inside Docker.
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

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Ensure app-level imports don't fail if DATABASE_URL isn't set
os.environ.setdefault('DATABASE_URL', 'sqlite:///:memory:')

from assistant_api import AssistantOutput
from database import Base, Greenhouse, User, db_session
from gateway import MonitoringProfile
from growth_tracker import GrowthCheckin
from llm_services import ThresholdUpdate, apply_llm_thresholds
from operations import Alert
from sim_api import _registry_cache, make_sim_router
from sim_models import DynamicSensorReading, SensorRegistry, SimulationRun, SimulationState


class Person2DeliverablesTest(unittest.TestCase):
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
            user = User(email='p2@test.local', password_hash='x', name='Person 2')
            db.add(user)
            db.flush()
            gh = Greenhouse(
                owner_id=user.id,
                name='Demo Lettuce House',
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
        app.include_router(make_sim_router(override_user))
        self.client = TestClient(app)

    def tearDown(self):
        self.engine.dispose()

    def test_assistant_output_schema_extensions(self):
        out = AssistantOutput(
            answer='Nhiệt độ đang cao, đã cập nhật ngưỡng an toàn.',
            suggested_actions=[],
            threshold_updates=[
                ThresholdUpdate(metric='air_temperature', min=20.0, max=26.0, reason='Tối ưu xà lách')
            ],
            auto_stabilize=True,
        )
        self.assertTrue(out.auto_stabilize)
        self.assertEqual(len(out.threshold_updates), 1)
        self.assertEqual(out.threshold_updates[0].metric, 'air_temperature')

    def test_apply_llm_thresholds_enforces_hard_safety_bounds(self):
        with self.SessionLocal() as db:
            gh = db.scalar(select(Greenhouse).where(Greenhouse.id == self.gh_id))
            applied = apply_llm_thresholds(
                db,
                gh,
                [
                    ThresholdUpdate(metric='air_temperature', min=-5.0, max=60.0, reason='Test clamp'),
                    ThresholdUpdate(metric='soil_moisture', min=80.0, max=30.0, reason='Invalid inverted'),
                ],
                source='test',
            )
            self.assertEqual(len(applied), 1)
            self.assertEqual(applied[0]['min'], 10.0)
            self.assertEqual(applied[0]['max'], 40.0)

            prof = db.scalar(
                select(MonitoringProfile).where(
                    MonitoringProfile.greenhouse_id == self.gh_id,
                    MonitoringProfile.metric == 'air_temperature',
                )
            )
            self.assertIsNotNone(prof)
            self.assertEqual(prof.warning_min, 10.0)
            self.assertEqual(prof.warning_max, 40.0)

            alert = db.scalar(select(Alert).where(Alert.greenhouse_id == self.gh_id))
            self.assertIsNotNone(alert)
            self.assertIn('air_temperature', alert.message)

    def test_sim_step_fallback_and_state_sync(self):
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}):
            res = self.client.post(
                '/api/sim/step',
                json={
                    'greenhouse_id': self.gh_id,
                    'in_range_pct': 92.0,
                    'heat_shock': False,
                    'dry_soil': False,
                },
            )
        self.assertEqual(res.status_code, 200)
        data = res.json()
        self.assertEqual(data['day'], 1)
        self.assertEqual(data['stage'], 'seedling')
        self.assertTrue(data['used_fallback'])
        self.assertGreater(data['height_cm'], 4.0)
        self.assertTrue(len(data['applied_thresholds']) >= 1)

        state_res = self.client.get(f'/api/sim/state/{self.gh_id}')
        self.assertEqual(state_res.status_code, 200)
        self.assertEqual(state_res.json()['state']['current_day'], 1)
        self.assertEqual(len(state_res.json()['runs']), 1)

        with self.SessionLocal() as db:
            checkin = db.scalar(select(GrowthCheckin))
            self.assertIsNotNone(checkin)
            sim_run = db.scalar(select(SimulationRun))
            self.assertIsNotNone(sim_run)

    def test_sensor_auto_discovery_once_and_live_endpoint(self):
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}):
            r1 = self.client.post(
                '/api/sensors/discover',
                json={
                    'greenhouse_id': self.gh_id,
                    'readings': {'bh1750_lx': 18000, 'xyz_123': 42.5},
                },
            )
            self.assertEqual(r1.status_code, 200)
            s1 = {item['metric_key']: item for item in r1.json()['sensors']}
            self.assertTrue(s1['bh1750_lx']['newly_discovered'])
            self.assertEqual(s1['bh1750_lx']['unit'], 'lux')
            self.assertEqual(s1['xyz_123']['display_name'], 'Sensor xyz_123')

            # Second payload should NOT re-discover
            r2 = self.client.post(
                '/api/sensors/discover',
                json={
                    'greenhouse_id': self.gh_id,
                    'readings': {'bh1750_lx': 19500},
                },
            )
            self.assertEqual(r2.status_code, 200)
            self.assertFalse(r2.json()['sensors'][0]['newly_discovered'])

        live = self.client.get(f'/api/greenhouses/{self.gh_id}/sensors/live')
        self.assertEqual(live.status_code, 200)
        live_map = {item['metric_key']: item for item in live.json()['sensors']}
        self.assertEqual(live_map['bh1750_lx']['value'], 19500.0)
        self.assertEqual(live_map['xyz_123']['value'], 42.5)


if __name__ == '__main__':
    unittest.main()
