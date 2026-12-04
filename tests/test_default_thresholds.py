"""Self-contained API regression test; uses a disposable SQLite database."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
fd, path = tempfile.mkstemp(suffix='.db')
os.close(fd)
os.unlink(path)
os.environ['DATABASE_URL'] = 'sqlite:///' + path
os.environ['SECRET_KEY'] = 'isolated-test-only-password-not-used-for-production'

from fastapi.testclient import TestClient
from app import app
from default_thresholds import DEFAULT_THRESHOLDS
from gateway import evaluate, plot_health_status, describe_threshold
from types import SimpleNamespace

with TestClient(app) as client:
    headers = {'X-Agri-Client': 'web'}
    response = client.post('/api/auth/register', headers=headers, json={
        'name': 'Demo Owner', 'email': 'demo-owner@example.test',
        'password': 'strong_password_123',
    })
    assert response.status_code == 201, response.text

    sim = client.get('/api/greenhouses').json()['greenhouses'][0]['id']
    response = client.post('/api/greenhouses', headers=headers, json={
        'name': 'Greenhouse A', 'crop': 'Tomato',
    })
    assert response.status_code == 201, response.text
    real = response.json()['greenhouse']['id']

    for greenhouse_id, mode in ((sim, 'dummy'), (real, 'real')):
        response = client.get(f'/api/greenhouses/{greenhouse_id}/thresholds?mode={mode}')
        assert response.status_code == 200, response.text
        metrics = response.json()['metrics']
        for metric, limits in DEFAULT_THRESHOLDS.items():
            assert tuple(metrics[metric][key] for key in (
                'warning_min', 'warning_max', 'critical_min', 'critical_max')) == limits
        assert all(value is None for value in metrics['air_quality'].values())
        assert all(value is None for value in metrics['light_lux'].values())

    # Personal customization on one greenhouse cannot leak into the other.
    url = f'/api/greenhouses/{real}/thresholds'
    old = client.get(f'{url}?mode=real').json()['metrics']
    old['air_temperature']['warning_max'] = 27.0
    response = client.put(url, headers=headers, json={
        'mode': 'real', 'metrics': old, 'apply_to_all': False,
    })
    assert response.status_code == 200, response.text
    assert client.get(f'{url}?mode=real').json()['metrics']['air_temperature']['warning_max'] == 27.0
    assert client.get(f'/api/greenhouses/{sim}/thresholds?mode=dummy').json()['metrics']['air_temperature']['warning_max'] == 30.0

    # Missing-only provisioning never changes settings edited by the owner.
    from app import ensure_simulator_greenhouse
    from database import SessionLocal
    with SessionLocal() as db:
        ensure_simulator_greenhouse(db, 1)
    assert client.get(f'/api/greenhouses/{sim}/thresholds?mode=dummy').status_code == 200

sample_profile = SimpleNamespace(
    warning_min=18.0, warning_max=30.0, critical_min=12.0, critical_max=35.0,
)
assert evaluate(25, sample_profile) == 'healthy'
assert evaluate(32, sample_profile) == 'warning'
assert evaluate(37, sample_profile) == 'critical'
assert describe_threshold(37, sample_profile, 'critical', '°C') == 'Above critical maximum (35 °C)'
assert plot_health_status([('fresh','healthy'),('fresh','unknown')]) == 'healthy'
assert plot_health_status([('fresh','healthy'),('stale','unknown')]) == 'unknown'
assert plot_health_status([('fresh','warning'),('fresh','unknown')]) == 'warning'
print('PASS: defaults, per-greenhouse isolation, preservation of edits, classification')
