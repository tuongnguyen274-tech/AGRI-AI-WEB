"""Live 60-second SQLite worker cadence check (no browser/Docker)."""
import os,sys,tempfile,time
from pathlib import Path
from sqlalchemy import select,func
fd,path=tempfile.mkstemp(suffix='.db');os.close(fd);os.unlink(path)
os.environ['DATABASE_URL']='sqlite:///'+path
os.environ['SECRET_KEY']='test-only-long-run'
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app import app
from database import SessionLocal
from gateway import GatewayReading,METRICS
from gateway_worker import once
with TestClient(app) as c:
 h={'X-Agri-Client':'web'}
 r=c.post('/api/auth/register',headers=h,json={'name':'Cadence','email':'cadence@example.com','password':'testing1234'})
 assert r.status_code==201,r.text
 gh=c.get('/api/greenhouses').json()['greenhouses'][0]['id']
 ranges={name:{'minimum':m[3][0], 'maximum':m[3][1]} for name,m in METRICS.items()}
 r=c.put(f'/api/greenhouses/{gh}/gateway',headers=h,json={'enabled':True,'interval_seconds':5,'ranges':ranges})
 assert r.status_code==200,r.text
 start=time.monotonic()
 while time.monotonic()-start<60:
  once()
  time.sleep(0.5)
 with SessionLocal() as db:
  timestamps=db.scalars(select(GatewayReading.recorded_at).where(GatewayReading.greenhouse_id==gh).distinct().order_by(GatewayReading.recorded_at)).all()
  # Every batch inserts timestamp-identical metric rows.
  count=len(timestamps)
  print('60-second batch count:',count,flush=True)
  assert count>=12,f'Expected 12 batches, got {count}'
  assert timestamps[0] != timestamps[-1]
  plot_status=c.get(f'/api/greenhouses/{gh}/gateway/latest').json()
  assert plot_status['measurements']
  assert any(r['status']=='fresh' for r in plot_status['measurements'])
  print('PASS 60-second 5-sec cadence, current plot data fresh',flush=True)
