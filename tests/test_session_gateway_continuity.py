"""Isolated SQLite integration regression for login and gateway generator."""
import os
import sys
import tempfile
from pathlib import Path
from datetime import datetime, timezone, timedelta
from time import monotonic, sleep

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
fd, dbfile = tempfile.mkstemp(suffix='.db')
os.close(fd)
os.unlink(dbfile)
os.environ['DATABASE_URL'] = 'sqlite:///' + dbfile
os.environ['SECRET_KEY'] = 'test-only-session-secret-12345'

from fastapi.testclient import TestClient
from sqlalchemy import select, func
from app import app
from database import SessionLocal, AuthSession
from gateway import GatewayConfig, GatewayReading, METRICS, GatewayWorkerStatus
from gateway_worker import once

H = {'X-Agri-Client': 'web'}
with TestClient(app) as c:
    a = c.post('/api/auth/register', headers=H, json={'name':'Account A','email':'a@example.com','password':'password123'})
    assert a.status_code == 201, a.text
    raw = a.headers['set-cookie'].lower()
    assert 'httponly' in raw and 'samesite=lax' in raw, raw
    assert 'max-age=' not in raw and 'expires=' not in raw, raw
    original = c.cookies.get('agri_session')
    assert original
    assert c.get('/api/auth/me').status_code == 200
    assert c.post('/api/auth/logout', headers=H).status_code == 200
    # Reusing stolen/remembered cookie must not restore login after logout.
    c.cookies.set('agri_session', original)
    assert c.get('/api/auth/me').status_code == 401
    c.cookies.clear()
    assert c.get('/api/auth/me').status_code == 401
    login = c.post('/api/auth/login', headers=H, json={'email':'a@example.com','password':'password123'})
    assert login.status_code == 200
    gid = c.get('/api/greenhouses').json()['greenhouses'][0]['id']
    cfg = c.get(f'/api/greenhouses/{gid}/gateway').json()
    assert not cfg['worker_healthy']
    update = {'enabled':True,'interval_seconds':5,'ranges':{name:{'minimum':limits[3][0], 'maximum':limits[3][1]} for name,limits in METRICS.items()}}
    r = c.put(f'/api/greenhouses/{gid}/gateway',headers=H,json=update)
    assert r.status_code == 200, r.text
    once()
    cfg = c.get(f'/api/greenhouses/{gid}/gateway').json()
    assert cfg['worker_healthy'] and cfg['last_generated_at']
    with SessionLocal() as db:
        first = db.get(GatewayConfig, gid).last_generated_at
        assert db.scalar(select(func.count(GatewayReading.id)).where(GatewayReading.greenhouse_id==gid)) > 0
    # Duplicate worker invocation inside same interval must not create a new batch.
    once()
    with SessionLocal() as db:
        assert db.get(GatewayConfig, gid).last_generated_at == first
    # Change settings without restart; worker follows persisted settings.
    update['interval_seconds'] = 10
    r = c.put(f'/api/greenhouses/{gid}/gateway',headers=H,json=update)
    assert r.status_code == 200
    with SessionLocal() as db:
        row = db.get(GatewayConfig, gid)
        row.last_generated_at = datetime.now(timezone.utc) - timedelta(seconds=11)
        db.commit()
    once()
    with SessionLocal() as db:
        assert db.get(GatewayConfig, gid).last_generated_at > first
    # Disable and verify no additional records.
    update['enabled'] = False
    assert c.put(f'/api/greenhouses/{gid}/gateway',headers=H,json=update).status_code == 200
    with SessionLocal() as db:
        count_before = db.scalar(select(func.count(GatewayReading.id)))
    once()
    with SessionLocal() as db:
        assert db.scalar(select(func.count(GatewayReading.id))) == count_before
    # Other users cannot read/write first user's simulator config.
    c.post('/api/auth/register', headers=H, json={'name':'Account B','email':'b@example.com','password':'password123'})
    assert c.get(f'/api/greenhouses/{gid}/gateway').status_code == 404
    assert c.put(f'/api/greenhouses/{gid}/gateway',headers=H,json=update).status_code == 404
print('PASS session cookie: browser lifetime, server-side logout, fresh login')
print('PASS simulator: persisted enable/interval, heartbeat, worker idempotency, disable, user isolation')
