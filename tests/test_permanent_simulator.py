import os,tempfile,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
fd,path=tempfile.mkstemp(suffix='.db');os.close(fd);os.unlink(path)
os.environ['DATABASE_URL']='sqlite:///'+path
os.environ['SECRET_KEY']='test-secret-for-isolated-local-suite'
from fastapi.testclient import TestClient
from app import app
from sqlalchemy import select
from database import SessionLocal,Greenhouse

with TestClient(app) as c:
 def signup(i):
  r=c.post('/api/auth/register',headers={'X-Agri-Client':'web'},json={'email':f'test{i}@example.com','name':f'Test {i}','password':'test_password_123'})
  assert r.status_code==201,r.text
  gs=c.get('/api/greenhouses').json()['greenhouses']
  assert len(gs)==1 and gs[0]['is_simulator'],gs
  return gs[0]['id']
 sim=signup(1)
 assert c.delete(f'/api/greenhouses/{sim}',headers={'X-Agri-Client':'web'}).status_code==403
 assert c.get(f'/api/greenhouses/{sim}/layout?mode=real').status_code==403
 assert c.get(f'/api/greenhouses/{sim}/gateway/latest').status_code==200
 assert c.get(f'/api/greenhouses/{sim}/analytics/scopes?mode=real').status_code==403
 assert c.get(f'/api/greenhouses/{sim}/analytics/scopes?mode=dummy').status_code==200
 r=c.post('/api/greenhouses',headers={'X-Agri-Client':'web'},json={'name':'Farm A','location':'','crop':'Tomato'})
 assert r.status_code==201,r.text
 real=r.json()['greenhouse']['id']
 assert c.get(f'/api/greenhouses/{real}/gateway/latest').status_code==403
 assert c.get(f'/api/greenhouses/{real}/layout?mode=dummy').status_code==403
 assert c.get(f'/api/greenhouses/{real}/analytics/history?mode=dummy').status_code==403
 assert c.get(f'/api/greenhouses/{real}/analytics/scopes?mode=real').status_code==200
 assert c.get(f'/api/greenhouses/{real}/thresholds?mode=dummy').status_code==403
 assert c.get(f'/api/greenhouses/{sim}/thresholds?mode=real').status_code==403
 assert c.get(f'/api/greenhouses/{real}/pairing-code').status_code==405
 assert c.delete(f'/api/greenhouses/{real}',headers={'X-Agri-Client':'web'}).status_code==200
 assert len(c.get('/api/greenhouses').json()['greenhouses'])==1
 # Re-login should not duplicate simulator greenhouse.
 r=c.post('/api/auth/login',headers={'X-Agri-Client':'web'},json={'email':'test1@example.com','password':'test_password_123'})
 assert r.status_code==200,r.text
 assert len(c.get('/api/greenhouses').json()['greenhouses'])==1
 other=signup(2)
 assert sim!=other
 assert c.get(f'/api/greenhouses/{sim}').status_code==404
 assert c.get(f'/api/greenhouses/{sim}/gateway/latest').status_code==404
 print('PASS: new account creates one simulator, undeletable')
 print('PASS: real and dummy sources reject cross-type requests')
 print('PASS: real greenhouse deletion remains supported')
 print('PASS: login idempotency and cross-account isolation')
