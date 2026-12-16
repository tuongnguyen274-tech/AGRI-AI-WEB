"""End-to-end route tests for explicit camera location, without live YOLO hardware."""
from unittest.mock import AsyncMock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
import httpx

from database import Base, Greenhouse, User, Zone, Plot, db_session
from dummy_database import DummyLayout, build_dummy_zones
from vision_api import CameraConfig, VisionScan, make_vision_router
import vision_api


def test_camera_scan_location_and_permissions(monkeypatch):
    engine = create_engine('sqlite://', connect_args={'check_same_thread':False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        owner = User(name='Owner', email='owner@local.test', password_hash='x')
        other = User(name='Other', email='other@local.test', password_hash='x')
        db.add_all([owner, other]); db.flush()
        sim = Greenhouse(owner_id=owner.id, name='Simulator', is_simulator=True)
        real = Greenhouse(owner_id=owner.id, name='Real', is_simulator=False)
        db.add_all([sim, real]); db.flush()
        db.add(DummyLayout(greenhouse_id=sim.id, zones=build_dummy_zones()))
        zone = Zone(greenhouse_id=real.id, external_id='zone-7', name='North')
        db.add(zone); db.flush()
        db.add(Plot(zone_id=zone.id, external_id='plot-2', name='Tomato'))
        db.commit()

        current = {'user': owner}
        app = FastAPI()
        app.include_router(make_vision_router(lambda: current['user']))
        app.dependency_overrides[db_session] = lambda: db
        client = TestClient(app)

        class MockResponse:
            status_code = 200
            def json(self):
                return {'total_detections': 1, 'summary_counts': {'healthy': 1}, 'findings': [],
                        'annotated_image_data_url': 'data:image/jpeg;base64,AA=='}
        monkeypatch.setattr(httpx.AsyncClient, 'post', AsyncMock(return_value=MockResponse()))
        url = f'/api/greenhouses/{sim.id}/vision/analyze'
        files={'file': ('plant.jpg', b'fakejpeg', 'image/jpeg')}
        result = client.post(url, files=files)
        assert result.status_code == 200, result.text
        assert result.json()['zone_id'] == '' and result.json()['plot_id'] == ''
        result = client.post(url, files=files, data={'zone_id':'zone-2','plot_id':'plot-3'})
        assert result.status_code == 200, result.text
        assert result.json()['zone_id'] == 'zone-2' and result.json()['plot_id'] == 'plot-3'
        for bad in [({'zone_id':'zone-2','plot_id':'plot-4'}),
                    ({'zone_id':'zone-88','plot_id':''}), ({'zone_id':'','plot_id':'plot-1'})]:
            result=client.post(url,files=files,data=bad)
            assert result.status_code == 422, result.text
        assert db.scalar(select(VisionScan).where(VisionScan.greenhouse_id == sim.id).order_by(VisionScan.id.desc())).zone_id == 'zone-2'

        cfg = f'/api/greenhouses/{sim.id}/vision/camera/config'
        result = client.put(cfg, json={'zone_id':'zone-1','plot_id':'plot-2', 'ip':''})
        assert result.status_code == 200, result.text
        assert result.json()['zone_id'] == 'zone-1' and result.json()['plot_id']=='plot-2'
        assert client.put(cfg,json={'zone_id':'zone-1','plot_id':'plot-100'}).status_code == 422
        assert db.get(CameraConfig,sim.id).plot_id == 'plot-2'

        real_url=f'/api/greenhouses/{real.id}/vision/analyze'
        result=client.post(real_url, files=files,data={'zone_id':'zone-7','plot_id':'plot-2'})
        assert result.status_code == 200, result.text
        result=client.post(real_url, files=files,data={'zone_id':'zone-1','plot_id':'plot-1'})
        assert result.status_code == 422, result.text
        current['user']=other
        assert client.post(url,files=files,data={'zone_id':'zone-1','plot_id':'plot-1'}).status_code == 404
    engine.dispose()
