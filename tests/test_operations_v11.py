"""Isolated API tests with an ephemeral SQLite database (not the user's PostgreSQL)."""
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from fastapi.testclient import TestClient

_fd, _dbfile = tempfile.mkstemp(prefix='agri-v11-', suffix='.sqlite')
os.close(_fd)
os.environ['DATABASE_URL'] = 'sqlite:///' + _dbfile
os.environ['SECRET_KEY'] = 'isolated-test-key-that-will-not-run-in-prod'

from app import app
from database import SessionLocal, IoTDevice

HEADERS={'X-Agri-Client':'web'}


class OperationsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a=TestClient(app)
        cls.b=TestClient(app)
        cls.a.post('/api/auth/register',json={'name':'Operator A','email':'a-ops@test.local','password':'password123'},headers=HEADERS)
        cls.b.post('/api/auth/register',json={'name':'Operator B','email':'b-ops@test.local','password':'password123'},headers=HEADERS)
        cls.gh=cls.a.post('/api/greenhouses',json={'name':'Real Test Greenhouse','crop':'Tomato'},headers=HEADERS).json()['greenhouse']['id']
        cls.other=cls.b.get('/api/greenhouses').json()['greenhouses'][0]['id']
        code=cls.a.post(f'/api/greenhouses/{cls.gh}/pairing-code',headers=HEADERS).json()['pairing_code']
        pairing=cls.a.post('/api/device/pair',json={'code':code,'hardware_id':'ESP32-SIM-001'},headers=HEADERS).json()
        cls.device_key=pairing['device_key']
        with SessionLocal() as db:
            cls.device_id=db.query(IoTDevice).filter_by(hardware_id='ESP32-SIM-001').first().id

    @classmethod
    def tearDownClass(cls):
        cls.a.close();cls.b.close()
        try:Path(_dbfile).unlink()
        except OSError:pass

    def test_01_ownership_and_disabled_control(self):
        r=self.b.get(f'/api/greenhouses/{self.gh}/actuators')
        self.assertEqual(r.status_code,404)
        a=self.a.post(f'/api/greenhouses/{self.gh}/actuators',json={
            'device_id':self.device_id,'actuator_key':'fan01','label':'Demo fan','kind':'fan'},headers=HEADERS)
        self.assertEqual(a.status_code,201,a.text)
        self.__class__.actuator=a.json()['id']
        self.assertFalse(a.json()['authorized'])
        blocked=self.a.post(f'/api/greenhouses/{self.gh}/actuators/{self.actuator}/commands',
                            json={'action':'ON'},headers=HEADERS)
        self.assertEqual(blocked.status_code,403,blocked.text)
        r=self.b.patch(f'/api/greenhouses/{self.gh}/actuators/{self.actuator}',
                       json={'authorized':True},headers=HEADERS)
        self.assertEqual(r.status_code,404)

    def test_02_telemetry_alert_dedup_and_recovery(self):
        message={'schema':1,'message_id':'v11-telemetry-1','device_id':'ESP32-SIM-001',
                 'timestamp':datetime.now(timezone.utc).isoformat(),'sequence':1,'simulated':True,
                 'zone_id':'zone-1','plot_id':'plot-1',
                 'metrics':{'air_temp_c':{'value':38.0,'unit':'C','quality':'OK'}}}
        r=self.a.post('/api/device/telemetry',json=message,headers={'X-Device-Key':self.device_key})
        self.assertEqual(r.status_code,200,r.text)
        duplicate=self.a.post('/api/device/telemetry',json=message,headers={'X-Device-Key':self.device_key})
        self.assertTrue(duplicate.json()['duplicate'])
        health=self.a.get(f'/api/greenhouses/{self.gh}/health-v11')
        self.assertEqual(health.json()['overall'],'critical')
        alerts=self.a.get(f'/api/greenhouses/{self.gh}/alerts-v11').json()['alerts']
        self.assertEqual(len(alerts),1)
        self.assertEqual(alerts[0]['severity'],'critical')
        ack=self.a.post(f'/api/greenhouses/{self.gh}/alerts-v11/{alerts[0]["id"]}/acknowledge',headers=HEADERS)
        self.assertEqual(ack.json()['lifecycle'],'acknowledged')
        for num in [2,3]:
            message['message_id']=f'v11-telemetry-{num}'
            message['sequence']=num
            message['timestamp']=datetime.now(timezone.utc).isoformat()
            message['metrics']['air_temp_c']['value']=25.0
            r=self.a.post('/api/device/telemetry',json=message,headers={'X-Device-Key':self.device_key})
            self.assertEqual(r.status_code,200,r.text)
        alerts=self.a.get(f'/api/greenhouses/{self.gh}/alerts-v11').json()['alerts']
        self.assertEqual(alerts, [])
        history=self.a.get(f'/api/greenhouses/{self.gh}/alerts-v11?lifecycle=resolved').json()['alerts']
        self.assertEqual(history[0]['lifecycle'],'resolved')
        self.assertEqual(self.b.get(f'/api/greenhouses/{self.gh}/alerts-v11').status_code,404)
        self.assertEqual(self.b.get(f'/api/greenhouses/{self.gh}/mqtt/events').status_code,404)

    def test_03_command_feedback_lifecycle(self):
        r=self.a.patch(f'/api/greenhouses/{self.gh}/actuators/{self.actuator}',
                       json={'authorized':True},headers=HEADERS)
        self.assertEqual(r.status_code,200,r.text)
        r=self.a.post(f'/api/greenhouses/{self.gh}/actuators/{self.actuator}/commands',
                      json={'action':'ON'},headers=HEADERS)
        self.assertEqual(r.status_code,200,r.text)
        command_id=r.json()['command_id']
        self.assertEqual(r.json()['status'],'pending')
        feedback={'schema':1,'command_id':command_id,'device_id':'ESP32-SIM-001','actuator_key':'fan01',
                  'status':'applied','reported_state':'ON','timestamp':datetime.now(timezone.utc).isoformat()}
        bad=self.a.post('/api/device/command-feedback',json=feedback,headers={'X-Device-Key':'x'*32})
        self.assertEqual(bad.status_code,403)
        good=self.a.post('/api/device/command-feedback',json=feedback,headers={'X-Device-Key':self.device_key})
        self.assertEqual(good.status_code,200,good.text)
        self.assertEqual(good.json()['status'],'applied')
        again=self.a.post('/api/device/command-feedback',json=feedback,headers={'X-Device-Key':self.device_key})
        self.assertTrue(again.json()['duplicate'])
        data=self.a.get(f'/api/greenhouses/{self.gh}/actuators').json()
        self.assertEqual(data['actuators'][0]['reported_state'],'ON')
        self.assertEqual(data['commands'][0]['status'],'applied')

    def test_04_reported_state_update_and_safety_feedback(self):
        report={'schema':1,'device_id':'ESP32-SIM-001','actuator_key':'fan01',
                'reported_state':'OFF','timestamp':datetime.now(timezone.utc).isoformat(),
                'reason':'local_max_runtime','last_command_id':None}
        response=self.a.post('/api/device/state-report',json=report,headers={'X-Device-Key':self.device_key})
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(response.json()['updated'])
        current=self.a.get(f'/api/greenhouses/{self.gh}/actuators').json()
        self.assertEqual(current['actuators'][0]['reported_state'],'OFF')
        spoof=self.a.post('/api/device/state-report',json={**report,'device_id':'ESP32-OTHER'},
                          headers={'X-Device-Key':self.device_key})
        self.assertEqual(spoof.status_code,403)
        events=self.a.get(f'/api/greenhouses/{self.gh}/mqtt/events').json()['events']
        self.assertTrue(any(e['message_type']=='reported_actuator_state' for e in events))

    def test_05_mqtt_simulator_scoped_to_real(self):
        request={'enabled':True,'scenario':'warning','interval_seconds':5,'zones':2,'plots_per_zone':2,
                 'ack_delay_seconds':0,'fail_commands':False,'ranges':{}}
        a=self.a.put(f'/api/greenhouses/{self.gh}/mqtt/simulator/{self.device_id}',json=request,headers=HEADERS)
        self.assertEqual(a.status_code,200,a.text)
        r=self.a.post(f'/api/greenhouses/{self.gh}/mqtt/simulator/{self.device_id}/sample',headers=HEADERS)
        self.assertTrue(r.json()['queued'])
        foreign=self.b.put(f'/api/greenhouses/{self.gh}/mqtt/simulator/{self.device_id}',json=request,headers=HEADERS)
        self.assertEqual(foreign.status_code,404)
        wrong_greenhouse=self.a.get(f'/api/greenhouses/{self.a.get("/api/greenhouses").json()["greenhouses"][0]["id"]}/mqtt/simulator')
        self.assertEqual(wrong_greenhouse.status_code,403)

    def test_06_auto_rule_hysteresis_validation(self):
        a=self.actuator
        r=self.a.patch(f'/api/greenhouses/{self.gh}/actuators/{a}',
            json={'mode':'auto'},headers=HEADERS)
        self.assertEqual(r.status_code,200,r.text)
        wrong=self.a.put(f'/api/greenhouses/{self.gh}/actuators/{a}/rule',json={
            'metric':'air_temperature','on_above':True,
            'trigger_value':30,'recovery_value':31,'enabled':True},headers=HEADERS)
        self.assertEqual(wrong.status_code,422)
        correct=self.a.put(f'/api/greenhouses/{self.gh}/actuators/{a}/rule',json={
            'metric':'air_temperature','on_above':True,
            'trigger_value':30,'recovery_value':28,'enabled':True},headers=HEADERS)
        self.assertEqual(correct.status_code,200,correct.text)
        manually=self.a.post(f'/api/greenhouses/{self.gh}/actuators/{a}/commands',
            json={'action':'OFF'},headers=HEADERS)
        self.assertEqual(manually.status_code,409)
        self.assertEqual(self.a.patch(f'/api/greenhouses/{self.gh}/actuators/{a}',
            json={'mode':'manual'},headers=HEADERS).status_code,200)

    def test_07_command_failure_persisted_alert(self):
        r=self.a.post(f'/api/greenhouses/{self.gh}/actuators/{self.actuator}/commands',
            json={'action':'OFF'},headers=HEADERS)
        self.assertEqual(r.status_code,200,r.text)
        feedback={'schema':1,'command_id':r.json()['command_id'],
            'device_id':'ESP32-SIM-001','actuator_key':'fan01','status':'failed',
            'reported_state':None,'error':'Virtual relay failure',
            'timestamp':datetime.now(timezone.utc).isoformat()}
        result=self.a.post('/api/device/command-feedback',json=feedback,
            headers={'X-Device-Key':self.device_key})
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(result.json()['status'],'failed')
        alerts=self.a.get(f'/api/greenhouses/{self.gh}/alerts-v11').json()['alerts']
        self.assertTrue(any(x['metric']=='device_command' and 'relay failure' in x['message'] for x in alerts))

    def test_08_virtual_real_device_mix_rejected(self):
        r=self.b.post('/api/greenhouses',json={'name':'Hardware Only'},headers=HEADERS)
        hardware=r.json()['greenhouse']['id']
        code=self.b.post(f'/api/greenhouses/{hardware}/pairing-code',headers=HEADERS).json()['pairing_code']
        r=self.b.post('/api/device/pair',json={'code':code,'hardware_id':'ESP32-PHYSICAL-TEST'},headers=HEADERS)
        self.assertEqual(r.status_code,200,r.text)
        code=self.b.post(f'/api/greenhouses/{hardware}/pairing-code',headers=HEADERS).json()['pairing_code']
        mixed=self.b.post('/api/device/pair',json={'code':code,'hardware_id':'ESP32-SIM-MIX'},headers=HEADERS)
        self.assertEqual(mixed.status_code,409)

    def test_09_authenticated_adapter_validation_event(self):
        payload={'device_id':'ESP32-SIM-001','topic':'agri/v1/devices/ESP32-SIM-001/telemetry',
                 'event_type':'sensor_telemetry','status':'rejected','error':'HTTP 422'}
        without_key=self.a.post('/api/device/adapter-event',json=payload)
        self.assertEqual(without_key.status_code,403)
        wrong_topic=self.a.post('/api/device/adapter-event',json={**payload,
            'topic':'agri/v1/devices/OTHER/telemetry'},headers={'X-Device-Key':self.device_key})
        self.assertEqual(wrong_topic.status_code,422)
        accepted=self.a.post('/api/device/adapter-event',json=payload,
                             headers={'X-Device-Key':self.device_key})
        self.assertEqual(accepted.status_code,200,accepted.text)
        events=self.a.get(f'/api/greenhouses/{self.gh}/mqtt/events').json()['events']
        self.assertTrue(any(e['status']=='rejected' and e['error']=='HTTP 422' for e in events))

if __name__=='__main__':unittest.main()
