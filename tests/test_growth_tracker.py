"""Run from project root: python tests/test_growth_tracker.py"""
import os, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
fd, dbpath = tempfile.mkstemp(suffix='.sqlite3')
os.close(fd)
os.unlink(dbpath)
os.environ['DATABASE_URL'] = 'sqlite:///' + dbpath
os.environ['SECRET_KEY'] = 'growth-tests-disposable-local-db-key'
from fastapi.testclient import TestClient
from app import app
from database import SessionLocal
from dummy_database import GatewayReading
from datetime import datetime, timedelta, timezone
from gateway import LOCAL

headers={'X-Agri-Client':'web'}
with TestClient(app) as client:
    owner1 = client.post('/api/auth/register',json={
        'name':'Owner One','email':'growth1@example.test','password':'correct-password-123'
    },headers=headers)
    assert owner1.status_code==201,owner1.text
    sim1 = client.get('/api/greenhouses').json()['greenhouses'][0]['id']
    batch = client.post(f'/api/greenhouses/{sim1}/growth/batches',headers=headers,json={
        'crop':'Tomato','planted_on':(datetime.now(LOCAL).date()-timedelta(days=4)).isoformat(),
        'base_temperature_c':10,'target_gdd':1000,'vpd_min_kpa':0.8,'vpd_max_kpa':1.2
    })
    assert batch.status_code==201,batch.text
    batch_id=batch.json()['id']
    assert client.patch(f'/api/greenhouses/{sim1}/growth/batches/{batch_id}',headers=headers,json={'stage':'transplanted'}).status_code==200
    assert client.post(f'/api/greenhouses/{sim1}/growth/batches/{batch_id}/checkins',headers=headers,json={
        'checked_on':datetime.now(LOCAL).date().isoformat(),'sample_count':3,'height_cm':22,'leaf_count':7,'health_score':4
    }).status_code==201
    assert client.post(f'/api/greenhouses/{sim1}/growth/batches/{batch_id}/notes',headers=headers,json={
        'occurred_on':datetime.now(LOCAL).date().isoformat(),'category':'watering','text':'Watered this morning'
    }).status_code==201
    records=client.get(f'/api/greenhouses/{sim1}/growth/batches/{batch_id}/records')
    assert records.status_code==200
    assert len(records.json()['checkins'])==1 and len(records.json()['notes'])==1
    assert len(client.get(f'/api/greenhouses/{sim1}/growth/batches').json()['batches'])==1
    # One complete past-day measurement set: daily Tmin=20 Tmax=30 -> 15 GDD at base 10.
    past = datetime.now(LOCAL).replace(hour=12,minute=0,second=0,microsecond=0)-timedelta(days=1)
    with SessionLocal() as db:
        for m,val in [('air_temperature',20),('air_temperature',30),('air_humidity',60),('soil_moisture',50)]:
            db.add(GatewayReading(greenhouse_id=sim1,zone_id='z1',plot_id='p1',metric=m,
                                  value=val,recorded_at=past.astimezone(timezone.utc)))
        db.commit()
    env = client.get(f'/api/greenhouses/{sim1}/growth/batches/{batch_id}/environment')
    assert env.status_code==200,env.text
    data=env.json()
    assert len(data['daily'])==30
    assert data['gdd_accumulated']==15, data
    assert data['days_with_temperature']==1
    assert any(row and row['vpd_kpa'] is not None for row in data['daily'])
    assert data['temperature_samples_total']==2
    # Another user may not access the first owner's batches, notes or readings.
    client.post('/api/auth/logout',headers=headers)
    owner2=client.post('/api/auth/register',json={
        'name':'Owner Two','email':'growth2@example.test','password':'correct-password-123'
    },headers=headers)
    assert owner2.status_code==201,owner2.text
    for route in (f'/api/greenhouses/{sim1}/growth/batches',
                  f'/api/greenhouses/{sim1}/growth/batches/{batch_id}/records',
                  f'/api/greenhouses/{sim1}/growth/batches/{batch_id}/environment'):
        assert client.get(route).status_code==404,route
print('PASS: batch/stage/checkin/note CRUD, 30-day environment, GDD formula, cross-user isolation')
