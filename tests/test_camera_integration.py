"""Mocked tests: no physical ESP32-CAM or external YOLO service required."""
import asyncio
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from database import Base, Greenhouse, User, db_session
from vision_api import CameraConfig, make_vision_router
from esp32cam import checked_ip, first_jpeg, url
import vision_api


def test_ip_validation_and_first_frame():
    assert checked_ip('192.168.1.50') == '192.168.1.50'
    for addr in ('', 'http://192.168.1.1', 'example.com', '127.0.0.1', '169.254.1.2', '8.8.8.8'):
        with pytest.raises(ValueError):
            checked_ip(addr)
    assert first_jpeg(b'--boundary\r\n' + b'\xff\xd8hello\xff\xd9\r\n') == b'\xff\xd8hello\xff\xd9'
    with pytest.raises(ValueError):
        url('192.168.1.5', 5432, '/capture')


def test_per_greenhouse_camera_config_and_auth(monkeypatch):
    engine = create_engine('sqlite://', connect_args={'check_same_thread':False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = Session(engine)
    a = User(name='A', email='a@a.test', password_hash='x')
    b = User(name='B', email='b@b.test', password_hash='x')
    session.add_all((a,b));session.flush()
    gh = Greenhouse(owner_id=a.id, name='Real', is_simulator=False)
    session.add(gh);session.commit()
    aid, bid, gid = a.id, b.id, gh.id
    current = {'user': a}
    def get_user(): return current['user']
    app = FastAPI()
    app.include_router(make_vision_router(get_user))
    app.dependency_overrides[db_session] = lambda: session
    client = TestClient(app)
    endpoint = f'/api/greenhouses/{gid}/vision/camera'
    assert client.get(endpoint+'/config').json()['ip'] == ''
    assert client.post(endpoint+'/capture').status_code == 409
    assert client.put(endpoint+'/config', json={'ip': '8.8.8.8'}).status_code == 422
    assert client.put(endpoint+'/config', json={'ip': '', 'auto_enabled': True}).status_code == 422
    resp = client.put(endpoint+'/config', json={'ip':'192.168.1.50', 'interval_seconds':300})
    assert resp.status_code == 200, resp.text
    assert session.get(CameraConfig, gid).ip == '192.168.1.50'
    monkeypatch.setattr(vision_api, 'fetch_camera_frame', AsyncMock(return_value=b'\xff\xd8hello\xff\xd9'))
    resp = client.get(endpoint+'/preview')
    assert resp.status_code == 200 and resp.content.startswith(b'\xff\xd8')
    current['user'] = b
    assert client.get(endpoint+'/config').status_code == 404
    assert client.get(endpoint+'/preview').status_code == 404
    assert client.post(endpoint+'/capture').status_code == 404
    assert client.put(endpoint+'/config',json={'ip':'192.168.1.50'}).status_code == 404
    session.close();engine.dispose()
