"""Current notification view: only ongoing distinct greenhouse issues."""
from datetime import datetime, timezone
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from database import Base, User, Greenhouse
from operations import Alert
from operations_api import make_operations_router
from fastapi import FastAPI
from fastapi.testclient import TestClient
from database import db_session


def test_current_alerts_only():
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        user = User(name='Tester', email='tester@example.local', password_hash='x')
        db.add(user); db.flush()
        gh = Greenhouse(owner_id=user.id, name='Test', is_simulator=False)
        db.add(gh); db.flush()
        gid, uid = gh.id, user.id
        common = dict(greenhouse_id=gid, fingerprint='sensor:zone-1:plot-1:air_temperature', metric='air_temperature', severity='warning', message='High temperature', source='SIMULATED', zone_id='zone-1', plot_id='plot-1')
        db.add(Alert(**common, lifecycle='active'))
        db.add(Alert(**common, lifecycle='active'))
        db.add(Alert(**{**common, 'fingerprint': 'sensor:zone-1:plot-2:air_temperature'}, lifecycle='resolved'))
        db.commit()
    class FakeUser:
        id = uid
    def get_user(): return FakeUser()
    def test_db():
        with Session(engine) as db: yield db
    app = FastAPI()
    app.include_router(make_operations_router(get_user))
    app.dependency_overrides[db_session] = test_db
    client = TestClient(app)
    url = f'/api/greenhouses/{gid}/alerts-v11'
    result = client.get(url).json()
    assert len(result['alerts']) == 1
    assert result['unread'] == 1
    assert result['alerts'][0]['lifecycle'] == 'active'
    alert_id = result['alerts'][0]['id']
    ack = client.post(f'{url}/{alert_id}/acknowledge')
    assert ack.status_code == 200
    after_ack = client.get(url).json()
    assert len(after_ack['alerts']) == 1
    assert after_ack['alerts'][0]['lifecycle'] == 'acknowledged'
    client.post(f'{url}/{alert_id}/read')
    assert client.get(url).json()['unread'] == 0
    history = client.get(url, params={'lifecycle': 'resolved'}).json()
    assert len(history['alerts']) == 1
    assert client.get(url, params={'lifecycle': 'invalid'}).status_code == 422
    client.close()
    engine.dispose()
