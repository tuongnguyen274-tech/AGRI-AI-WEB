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

from datetime import datetime, timezone
from analytics_api import make_router as make_analytics_router
from database import Base, Greenhouse, IoTDevice, Plot, PlotMeasurement, User, Zone, db_session
from gateway_api import make_gateway_router
from health_api import make_health_router
from llm_services import ThresholdUpdate, apply_llm_thresholds
from operations_api import make_operations_router
from page_routes import router as page_router
from sim_api import _registry_cache, make_sim_router, register_or_discover_sensor
from sim_env_service import reset_env_runtime
from virtual_devices import make_virtual_router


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
        app.include_router(make_analytics_router(override_user))
        app.include_router(make_health_router(override_user))
        app.include_router(make_gateway_router(override_user))
        app.include_router(make_operations_router(override_user))
        app.include_router(make_virtual_router(override_user))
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

        # Verify full-site propagation across Analytics (Charts/AI Context), Health, and Settings Thresholds!
        scopes = self.client.get(f'/api/greenhouses/{self.gh_id}/analytics/scopes?mode=dummy').json()
        scope_ids = {m['id'] for m in scopes['metrics']}
        self.assertIn('co2_ppm', scope_ids)
        self.assertIn('bh1750_lx', scope_ids)

        hist = self.client.get(f'/api/greenhouses/{self.gh_id}/analytics/history?mode=dummy&days=30').json()
        self.assertEqual(hist['current']['co2_ppm']['value'], 980.0)
        self.assertEqual(hist['current']['bh1750_lx']['value'], 17500.0)

        hlth = self.client.get(f'/api/greenhouses/{self.gh_id}/health-v11').json()
        hlth_metrics = {r['metric'] for r in hlth['readings']}
        self.assertIn('co2_ppm', hlth_metrics)

        thrs = self.client.get(f'/api/greenhouses/{self.gh_id}/thresholds?mode=dummy').json()
        self.assertIn('co2_ppm', thrs['metrics'])
        dyn_keys = {d['key'] for d in thrs['dynamic_sensors']}
        self.assertIn('co2_ppm', dyn_keys)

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
        self.assertNotIn('autopilot-toggle', parser.ids, 'Auto-Pilot toggle must ONLY exist on Overview page')
        for required_id in (
            'ai-sim-hub',
            'ai-sim-zone',
            'ai-sim-plot',
            'autopilot-mode-text',
            'btn-sim-next-day',
            'btn-fault-heat',
            'btn-discover-demo',
            'dyn-sensor-grid',
            'ai-growth-chart',
            'ai-log-feed',
        ):
            self.assertIn(required_id, parser.ids, required_id)

        # Verify Overview page holds the single Master Auto-Pilot switch & AI Adapt button
        overview_html = (root / 'static' / 'greenhouse.html').read_text(encoding='utf-8')
        ov_parser = _IdCollector()
        ov_parser.feed(overview_html)
        self.assertEqual(len(ov_parser.ids), len(set(ov_parser.ids)), 'No duplicate HTML IDs on Overview')
        for ov_id in ('overview-autopilot-toggle', 'overview-ai-adapt-btn', 'overview-actuator-strip'):
            self.assertIn(ov_id, ov_parser.ids, ov_id)

        # Verify Operations JS no longer renders a duplicate Auto-Pilot toggle switch
        ops_js = (root / 'static' / 'js' / 'operations_ui.js').read_text(encoding='utf-8')
        self.assertNotIn('ops-autopilot-toggle', ops_js)
        self.assertIn('ops-autopilot-badge', ops_js)

        # Verify Settings page includes AI Adapt button for Greenhouse monitoring thresholds
        settings_html = (root / 'static' / 'settings.html').read_text(encoding='utf-8')
        self.assertIn('threshold-ai-adapt', settings_html)

        # Verify all UI HTML templates & UI scripts are 100% English (no Vietnamese UI text)
        import re
        vi_re = re.compile(r'[àáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵđĐ]')
        for rel in (
            'static/greenhouse.html',
            'static/growth-simulation.html',
            'static/monitoring.html',
            'static/settings.html',
            'static/operations.html',
            'static/ai-assistant.html',
            'static/js/ai_sim_ui.js',
            'static/js/edge_vision_ui.js',
            'static/js/greenhouse.js',
            'static/js/operations_ui.js',
            'static/js/gateway_ui.js',
            'static/js/health_ui.js',
        ):
            txt = (root / rel).read_text(encoding='utf-8')
            self.assertIsNone(vi_re.search(txt), f'Found non-English UI text in {rel}')

    def test_simulator_zone_plot_isolation_for_growth_and_sensors(self):
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}):
            # Step growth ONLY on zone-1 / plot-2 (Lettuce)
            r_step = self.client.post(
                '/api/sim/step',
                json={'greenhouse_id': self.gh_id, 'zone_id': 'zone-1', 'plot_id': 'plot-2'},
            )
            self.assertEqual(r_step.status_code, 200)
            self.assertEqual(r_step.json()['day'], 1)
            self.assertEqual(r_step.json()['zone_id'], 'zone-1')
            self.assertEqual(r_step.json()['plot_id'], 'plot-2')

            # zone-1 / plot-1 must remain untouched at Day 0!
            st_p1 = self.client.get(
                f'/api/sim/state/{self.gh_id}?zone_id=zone-1&plot_id=plot-1'
            ).json()
            self.assertEqual(st_p1['state']['current_day'], 0)

            # Attach a new sensor uv_index ONLY to zone-1 / plot-2
            r_disc = self.client.post(
                '/api/sensors/discover',
                json={
                    'greenhouse_id': self.gh_id,
                    'zone_id': 'zone-1',
                    'plot_id': 'plot-2',
                    'readings': {'uv_index': 7.4},
                },
            )
            self.assertEqual(r_disc.status_code, 200)

        live_p2 = self.client.get(
            f'/api/greenhouses/{self.gh_id}/sensors/live?zone_id=zone-1&plot_id=plot-2'
        ).json()
        live_p1 = self.client.get(
            f'/api/greenhouses/{self.gh_id}/sensors/live?zone_id=zone-1&plot_id=plot-1'
        ).json()
        self.assertIn('uv_index', {s['metric_key'] for s in live_p2['sensors']})
        self.assertNotIn('uv_index', {s['metric_key'] for s in live_p1['sensors']})

        # Floor-plan gateway/latest & Analytics plot filter must also isolate uv_index to plot-2!
        gw_latest = self.client.get(f'/api/greenhouses/{self.gh_id}/gateway/latest').json()
        p2_metrics = {
            m['metric']
            for m in gw_latest['measurements']
            if m['zone_id'] == 'zone-1' and m['plot_id'] == 'plot-2'
        }
        p1_metrics = {
            m['metric']
            for m in gw_latest['measurements']
            if m['zone_id'] == 'zone-1' and m['plot_id'] == 'plot-1'
        }
        self.assertIn('uv_index', p2_metrics)
        self.assertNotIn('uv_index', p1_metrics)

        hist_p2 = self.client.get(
            f'/api/greenhouses/{self.gh_id}/analytics/history?mode=dummy&scope=plot&zone_id=zone-1&plot_id=plot-2&days=30'
        ).json()
        hist_p1 = self.client.get(
            f'/api/greenhouses/{self.gh_id}/analytics/history?mode=dummy&scope=plot&zone_id=zone-1&plot_id=plot-1&days=30'
        ).json()
        self.assertEqual(hist_p2['current']['uv_index']['value'], 7.4)
        self.assertNotIn('uv_index', hist_p1['current'])

    def test_real_greenhouse_runs_all_three_features_and_per_plot_thresholds(self):
        from assistant_api import _detect_autopilot_command, _extract_zone_plot_from_text, _match_greenhouse_zone_plot

        with self.SessionLocal() as db:
            real_gh = Greenhouse(
                owner_id=self.user_id,
                name='Real Hardware House',
                crop='lettuce',
                location='Dalat',
                is_simulator=False,
            )
            db.add(real_gh)
            db.commit()
            real_id = real_gh.id

        # 1. Even on a brand-new Real Greenhouse with 0 hardware packets yet, all 3 features work immediately!
        st_init = self.client.get(f'/api/sim/state/{real_id}').json()
        self.assertFalse(st_init['state']['waiting_for_node'])
        self.assertEqual(st_init['state']['zone_id'], 'zone-1')
        self.assertEqual(st_init['state']['plot_id'], '01')

        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}):
            r_disc_init = self.client.post(
                '/api/sensors/discover',
                json={
                    'greenhouse_id': real_id,
                    'zone_id': 'zone-1',
                    'plot_id': '01',
                    'readings': {'co2_ppm': 940.0},
                },
            )
            self.assertEqual(r_disc_init.status_code, 200)
            r_step_init = self.client.post(
                '/api/sim/step',
                json={'greenhouse_id': real_id, 'zone_id': 'zone-1', 'plot_id': '01'},
            )
            self.assertEqual(r_step_init.status_code, 200)
            self.assertEqual(r_step_init.json()['day'], 1)

        # 2. Hardware node reports real measurements on zone-A / plot-01 with hot temperature (31.5°C)
        now = datetime.now(timezone.utc)
        with self.SessionLocal() as db:
            rgh = db.get(Greenhouse, real_id)
            dev = IoTDevice(
                greenhouse_id=real_id,
                hardware_id='ESP32-REAL-001',
                token_hash='h' * 64,
                last_seen_at=now,
            )
            db.add(dev)
            z = Zone(greenhouse_id=real_id, external_id='zone-A', name='Zone A')
            db.add(z)
            db.flush()
            p = Plot(zone_id=z.id, external_id='plot-01', name='Plot 01')
            db.add(p)
            db.flush()
            for m_key, val, u in (
                ('air_temperature', 31.5, 'C'),
                ('air_humidity', 67.0, '%'),
                ('soil_moisture', 60.5, '%'),
            ):
                db.add(
                    PlotMeasurement(
                        device_id=dev.id,
                        plot_id=p.id,
                        metric=m_key,
                        value=val,
                        unit=u,
                        recorded_at=now,
                        provenance='REAL',
                        quality='OK',
                        message_id=f'm-{m_key}',
                        received_at=now,
                    )
                )
            # Unified AI threshold update writes directly to MonitoringProfile (Settings page single source of truth)
            apply_llm_thresholds(
                db,
                rgh,
                [ThresholdUpdate(metric='air_temperature', min=19.0, max=24.0, reason='Xà lách ưa mát')],
                source='assistant',
                zone_id='zone-A',
                plot_id='plot-01',
            )
            with patch.dict(os.environ, {'GEMINI_API_KEY': ''}):
                register_or_discover_sensor(
                    db, rgh, 'zone-A', 'plot-01', 'soil_npk', 142.0, device=dev
                )
            # Verify chat target matching maps 'zone1plot1' to existing ('zone-1', '01') on Real Greenhouse!
            qz, qp = _extract_zone_plot_from_text('bật auto-pilot cho zone1-plot1')
            mz, mp = _match_greenhouse_zone_plot(db, rgh, qz, qp)
            self.assertEqual((mz, mp), ('zone-1', '01'))
            self.assertTrue(_detect_autopilot_command('bật auto-pilot cho zone2-plot1'))
            db.commit()

            # Verify collect_greenhouse_context works cleanly on Real Greenhouse with IoTDevice + PlotMeasurement!
            from assistant_api import collect_greenhouse_context
            ctx_txt, _targets = collect_greenhouse_context(db, rgh, 'zone-A', 'plot-01')
            self.assertIn('31.5', ctx_txt)
            self.assertIn('soil_npk', ctx_txt)

        # Enable Greenhouse-wide Auto-Pilot -> applies to the entire greenhouse & turns Fan ON because 31.5°C > 24.0°C!
        r_pilot = self.client.post(
            '/api/sim/autopilot',
            json={'greenhouse_id': real_id, 'enabled': True},
        )
        self.assertEqual(r_pilot.status_code, 200)

        live_a = self.client.get(
            f'/api/greenhouses/{real_id}/sensors/live?zone_id=zone-A&plot_id=plot-01'
        ).json()
        live_1 = self.client.get(
            f'/api/greenhouses/{real_id}/sensors/live?zone_id=zone-1&plot_id=01'
        ).json()
        settings_metrics = self.client.get(
            f'/api/greenhouses/{real_id}/thresholds?mode=real'
        ).json()['metrics']

        self.assertTrue(live_a['auto_pilot_enabled'])
        self.assertTrue(live_1['auto_pilot_enabled'])

        # Settings page (/thresholds) and all live views share 100% identical unified thresholds (19.0 - 24.0°C)!
        self.assertEqual(settings_metrics['air_temperature']['warning_min'], 19.0)
        self.assertEqual(settings_metrics['air_temperature']['warning_max'], 24.0)

        by_a = {s['metric_key']: s for s in live_a['sensors']}
        by_1 = {s['metric_key']: s for s in live_1['sensors']}
        self.assertEqual(by_a['air_temperature']['min_threshold'], 19.0)
        self.assertEqual(by_a['air_temperature']['max_threshold'], 24.0)
        self.assertEqual(by_1['air_temperature']['max_threshold'], 24.0)
        self.assertEqual(by_a['air_temperature']['value'], 31.5)
        self.assertEqual(by_a['soil_npk']['value'], 142.0)

        fan_a = next(a['state'] for a in live_a['actuators'] if a['kind'] == 'fan')
        self.assertEqual(fan_a, 'ON')

        # Fault injection remains blocked on real greenhouses to protect real sensor integrity
        fault_res = self.client.post(
            '/api/sim/inject-fault',
            json={'greenhouse_id': real_id, 'zone_id': 'zone-A', 'plot_id': 'plot-01', 'fault': 'heatwave'},
        )
        self.assertEqual(fault_res.status_code, 403)

    def test_system_wide_autopilot_drives_operations_actuators_and_settings_thresholds(self):
        # A. On Simulator Greenhouse: Auto-Pilot + Heatwave must flip VirtualActuator in Operations -> Device Control!
        self.client.post('/api/sim/autopilot', json={'greenhouse_id': self.gh_id, 'enabled': True})
        self.client.post('/api/sim/inject-fault', json={'greenhouse_id': self.gh_id, 'fault': 'heatwave'})
        v_devs = self.client.get(f'/api/greenhouses/{self.gh_id}/virtual-devices').json()['devices']
        v_fan = next(d['state'] for d in v_devs if d['kind'] == 'fan')
        self.assertEqual(v_fan, 'ON', 'System VirtualActuator on Operations page must turn ON under Auto-Pilot')

        # B. On Real Greenhouse: AI Adapt Thresholds updates Settings (/thresholds) + Operations AutomationRule,
        #    and Auto-Pilot switches authorized Actuator to AUTO mode & queues real MQTT DeviceCommand!
        now = datetime.now(timezone.utc)
        with self.SessionLocal() as db:
            real_gh = Greenhouse(
                owner_id=self.user_id,
                name='System Control House',
                crop='lettuce',
                location='Dalat',
                is_simulator=False,
            )
            db.add(real_gh)
            db.flush()
            dev = IoTDevice(
                greenhouse_id=real_gh.id,
                hardware_id='ESP32-REAL-999',
                token_hash='k' * 64,
                last_seen_at=now,
            )
            db.add(dev)
            z = Zone(greenhouse_id=real_gh.id, external_id='zone-1', name='Zone 1')
            db.add(z)
            db.flush()
            p = Plot(zone_id=z.id, external_id='01', name='Plot 01')
            db.add(p)
            db.flush()
            db.add(
                PlotMeasurement(
                    device_id=dev.id,
                    plot_id=p.id,
                    metric='air_temperature',
                    value=32.0,
                    unit='C',
                    recorded_at=now,
                    provenance='REAL',
                    quality='OK',
                    message_id='hot-1',
                    received_at=now,
                )
            )
            db.commit()
            real_id = real_gh.id
            dev_id = dev.id

        # Register & authorize physical fan01 in Operations -> Device Control (starts in manual mode)
        act_res = self.client.post(
            f'/api/greenhouses/{real_id}/actuators',
            json={'device_id': dev_id, 'actuator_key': 'fan01', 'label': 'Main Fan', 'kind': 'fan'},
        )
        self.assertEqual(act_res.status_code, 201)
        act_id = act_res.json()['id']
        self.client.patch(
            f'/api/greenhouses/{real_id}/actuators/{act_id}',
            json={'authorized': True},
        )

        # 1. Run system-wide AI Adapt Thresholds -> Settings (/thresholds) & AutomationRule update immediately!
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}):
            adapt_res = self.client.post(
                f'/api/greenhouses/{real_id}/thresholds/ai-adapt',
                json={},
            )
        self.assertEqual(adapt_res.status_code, 200)
        settings_thrs = self.client.get(f'/api/greenhouses/{real_id}/thresholds?mode=real').json()['metrics']
        self.assertLessEqual(settings_thrs['air_temperature']['warning_max'], 26.0)

        # 2. Turn ON system Auto-Pilot -> fan01 switches to mode='auto', rule enabled, and MQTT ON command queued!
        pilot_on = self.client.post(
            '/api/sim/autopilot',
            json={'greenhouse_id': real_id, 'zone_id': 'zone-1', 'plot_id': '01', 'enabled': True},
        )
        self.assertEqual(pilot_on.status_code, 200)

        ops_data = self.client.get(f'/api/greenhouses/{real_id}/actuators').json()
        self.assertEqual(ops_data['actuators'][0]['mode'], 'auto')
        self.assertTrue(ops_data['rules'][0]['enabled'])
        self.assertTrue(any(c['action'] == 'ON' and c['source'] == 'AUTO' for c in ops_data['commands']))

        # 3. Turn OFF Auto-Pilot -> fan01 returns to manual mode & rule disabled
        self.client.post(
            '/api/sim/autopilot',
            json={'greenhouse_id': real_id, 'zone_id': 'zone-1', 'plot_id': '01', 'enabled': False},
        )
        ops_after = self.client.get(f'/api/greenhouses/{real_id}/actuators').json()
        self.assertEqual(ops_after['actuators'][0]['mode'], 'manual')
        self.assertFalse(ops_after['rules'][0]['enabled'])

        # 4. Saving manual thresholds on Settings page (PUT /thresholds) also keeps /sensors/live & AutomationRule 100% in sync!
        settings_thrs['air_temperature'] = {
            'warning_min': 20.0,
            'warning_max': 27.0,
            'critical_min': 16.0,
            'critical_max': 32.0,
        }
        put_res = self.client.put(
            f'/api/greenhouses/{real_id}/thresholds',
            json={'mode': 'real', 'apply_to_all': False, 'metrics': settings_thrs},
        )
        self.assertEqual(put_res.status_code, 200)
        live_synced = self.client.get(
            f'/api/greenhouses/{real_id}/sensors/live?zone_id=zone-1&plot_id=01'
        ).json()
        air_card = next(s for s in live_synced['sensors'] if s['metric_key'] == 'air_temperature')
        self.assertEqual(air_card['min_threshold'], 20.0)
        self.assertEqual(air_card['max_threshold'], 27.0)
        ops_synced = self.client.get(f'/api/greenhouses/{real_id}/actuators').json()
        self.assertEqual(ops_synced['rules'][0]['trigger_value'], 27.0)


if __name__ == '__main__':
    unittest.main()
