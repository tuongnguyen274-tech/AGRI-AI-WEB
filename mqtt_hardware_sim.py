"""Backend-managed virtual ESP32 (separate from database-only gateway simulator).

Run this single provisioned device service with a private MQTT password file.
Website controls its settings using /mqtt/simulator APIs. Never exposes secrets.
"""
import json
import logging
import os
import random
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import select
from database import SessionLocal, IoTDevice
from operations import MqttSimulatorConfig
from esp32_simulator import make_metrics
import paho.mqtt.client as mqtt

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log=logging.getLogger('agri-mqtt-hardware-sim')
DEVICE_ID=os.getenv('MQTT_SIM_DEVICE_ID','ESP32-SIM-001')


def utc_now():return datetime.now(timezone.utc).isoformat()


def config():
    with SessionLocal() as db:
        device=db.scalar(select(IoTDevice).where(IoTDevice.hardware_id==DEVICE_ID))
        if not device:return None
        cfg=db.get(MqttSimulatorConfig,device.id)
        if not cfg:return None
        return {'enabled':cfg.enabled,'scenario':cfg.scenario,'interval':cfg.interval_seconds,
                'zones':cfg.zones,'plots':cfg.plots_per_zone,'ranges':cfg.ranges or {},
                'delay':cfg.ack_delay_seconds,'fail':cfg.fail_commands,'trigger_count':cfg.trigger_count}


def main():
    password=Path(os.environ['MQTT_SIM_PASSWORD_FILE']).read_text(encoding='utf-8').strip()
    username=os.getenv('MQTT_SIM_USERNAME','agri_sim_001')
    client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='agri-virtual-device-'+uuid.uuid4().hex[:8])
    client.username_pw_set(username,password)
    client.reconnect_delay_set(min_delay=1,max_delay=30)
    topic_base=f'agri/v1/devices/{DEVICE_ID}'
    processed={}
    actuator_states={}
    pump_off_at={}

    def publish_state(key, state, reason='command',command_id=None):
        report={'schema':1,'device_id':DEVICE_ID,'actuator_key':key,
                'reported_state':state,'timestamp':utc_now(),
                'reason':reason,'last_command_id':command_id}
        client.publish(topic_base+'/state',json.dumps(report),qos=1,retain=False)

    def publish_ack(command, status, reported_state=None, error=None):
        body={'schema':1,'command_id':command['command_id'],'device_id':DEVICE_ID,
              'actuator_key':command['actuator_key'],'status':status,
              'reported_state':reported_state,'timestamp':utc_now(),'error':error}
        client.publish(topic_base+'/ack',json.dumps(body),qos=1,retain=False)
        if status=='applied':publish_state(command['actuator_key'],reported_state,'command',command['command_id'])
        return body

    def on_connect(c,u,flags,reason,properties):
        if not reason.is_failure:
            c.subscribe(topic_base+'/command',qos=1)
            log.info('Subscribed command for %s',DEVICE_ID)

    def on_message(c,u,msg):
        try:
            command=json.loads(msg.payload)
            if msg.topic!=topic_base+'/command' or msg.retain or not isinstance(command,dict):return
            command_id=command.get('command_id')
            if not isinstance(command_id,str) or len(command_id)!=36 or command.get('device_id')!=DEVICE_ID:return
            key=command.get('actuator_key')
            action=command.get('action')
            if not isinstance(key,str) or not key.replace('_','').replace('-','').isalnum():return
            if action not in ('ON','OFF','OPEN','CLOSE','STOP'):return
            expires=datetime.fromisoformat(command['expires_at'].replace('Z','+00:00'))
            if expires.tzinfo is None or datetime.now(timezone.utc)>expires:return
            if command_id in processed:
                client.publish(topic_base+'/ack',json.dumps(processed[command_id]),qos=1,retain=False)
                return
            cfg=config()
            if not cfg or not cfg['enabled'] or cfg['scenario']=='offline':return
            if cfg['delay']:time.sleep(cfg['delay'])
            publish_ack(command,'acknowledged')
            if cfg['fail']:
                result=publish_ack(command,'failed',error='Virtual actuator failure scenario')
            else:
                actuator_states[key]=action
                result=publish_ack(command,'applied',reported_state=action)
                if key.lower().startswith('pump') and action=='ON':
                    pump_off_at[key]=time.monotonic()+min(120,max(1,int(command.get('max_runtime_seconds') or 30)))
            processed[command_id]=result
            if len(processed)>1000:processed.pop(next(iter(processed)))
            log.info('Command %s status=%s action=%s',command_id,result['status'],action)
        except (ValueError,KeyError,TypeError) as exc:
            log.warning('Rejected command: %s',exc)

    client.on_connect=on_connect
    client.on_message=on_message
    client.connect_async(os.getenv('MQTT_HOST','mqtt'),int(os.getenv('MQTT_PORT','1883')))
    client.loop_start()
    last=0
    last_trigger=None
    rng=random.Random()
    run_id=uuid.uuid4().hex[:8]
    counter=0
    try:
        while True:
            cfg=config()
            for key,deadline in list(pump_off_at.items()):
                if time.monotonic()>=deadline:
                    actuator_states[key]='OFF';del pump_off_at[key]
                    publish_state(key,'OFF','local_max_runtime')
                    log.warning('Local virtual pump watchdog forced %s OFF',key)
            triggered = cfg and cfg['trigger_count'] != last_trigger
            if cfg and cfg['enabled'] and cfg['scenario']!='offline' and (time.monotonic()-last>=cfg['interval'] or triggered):
                for z in range(1,cfg['zones']+1):
                    for p in range(1,cfg['plots']+1):
                        counter+=1
                        metrics=make_metrics(cfg['scenario'] if cfg['scenario'] in ('normal','warning','critical','invalid') else 'normal',rng)
                        for k,limits in cfg['ranges'].items():
                            if k in metrics and metrics[k]['quality']=='OK' and len(limits)==2:
                                value=rng.uniform(limits[0],limits[1])
                                if k=='mq135_raw':value=round(value)
                                metrics[k]['value']=round(value,2)
                        msg={'schema':1,'message_id':f'mqsim-{run_id}-{counter}',
                             'device_id':DEVICE_ID,'timestamp':utc_now(),'sequence':counter,
                             'simulated':True,'zone_id':f'zone-{z}','plot_id':f'plot-{p}',
                             'metrics':metrics}
                        payload=json.dumps(msg,separators=(',',':'))
                        client.publish(topic_base+'/telemetry',payload,qos=1,retain=False)
                        if cfg['scenario']=='duplicate':
                            client.publish(topic_base+'/telemetry',payload,qos=1,retain=False)
                        log.info('TX telemetry %s zone=%s plot=%s scenario=%s',msg['message_id'],z,p,cfg['scenario'])
                last=time.monotonic()
                last_trigger=cfg['trigger_count']
            time.sleep(0.5)
    except KeyboardInterrupt:pass
    finally:client.disconnect();client.loop_stop()

if __name__=='__main__':main()
