"""MQTT -> authenticated FastAPI bridge. Secrets are read from local mounted files."""
import json
import logging
import os
from pathlib import Path
from urllib import request, error

import paho.mqtt.client as mqtt

logging.basicConfig(level=os.getenv('LOG_LEVEL','INFO'), format='%(asctime)s %(levelname)s %(message)s')
log=logging.getLogger('agri-mqtt-adapter')

def secret(path):
    return Path(path).read_text(encoding='utf-8').strip()

def main():
    username=os.environ['MQTT_ADAPTER_USERNAME']
    password=secret(os.environ['MQTT_ADAPTER_PASSWORD_FILE'])
    mappings=json.loads(Path(os.environ['DEVICE_KEYS_FILE']).read_text(encoding='utf-8'))
    if not isinstance(mappings,dict) or not mappings: raise RuntimeError('Device mapping is empty')
    api=os.getenv('AGRI_API_URL','http://web:8000/api/device/telemetry')
    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            log.error('MQTT connect rejected: %s',reason_code)
        else:
            client.subscribe('agri/v1/devices/+/telemetry', qos=1)
            client.subscribe('agri/v1/devices/+/ack', qos=1)
            client.subscribe('agri/v1/devices/+/state', qos=1)
            log.info('MQTT adapter subscribed')

    def report_rejection(device_id,topic,kind,detail):
        if device_id not in mappings:return
        event_type={'telemetry':'sensor_telemetry','ack':'command_ack',
                    'state':'reported_actuator_state'}.get(kind)
        if not event_type:return
        try:
            payload=json.dumps({'device_id':device_id,'topic':topic,
                'event_type':event_type,'status':'rejected','error':str(detail)[:200]}).encode()
            req=request.Request(os.getenv('AGRI_ADAPTER_EVENT_URL','http://web:8000/api/device/adapter-event'),
                data=payload,headers={'Content-Type':'application/json','X-Device-Key':mappings[device_id]},
                method='POST')
            with request.urlopen(req,timeout=4) as response: response.read()
        except Exception as exc:
            log.warning('Could not record sanitized rejection for %s: %s',device_id,type(exc).__name__)

    def on_message(client, userdata, msg):
        try:
            if len(msg.payload)>16384: raise ValueError('Payload too large')
            parts=msg.topic.split('/')
            if len(parts)!=5 or parts[:3]!=['agri','v1','devices'] or parts[4] not in ('telemetry','ack','state'):
                raise ValueError('Unexpected topic')
            device_id, kind=parts[3],parts[4]
            if device_id not in mappings: raise ValueError('Unprovisioned device')
            if msg.retain: raise ValueError('Retained messages rejected')
            body=json.loads(msg.payload)
            if not isinstance(body,dict) or body.get('device_id')!=device_id:
                raise ValueError('Device ID does not match topic')
            if kind=='telemetry':
                endpoint=api
            elif kind=='ack':
                endpoint=os.getenv('AGRI_FEEDBACK_URL','http://web:8000/api/device/command-feedback')
            else:
                endpoint=os.getenv('AGRI_STATE_URL','http://web:8000/api/device/state-report')
            raw=json.dumps(body,allow_nan=False).encode()
            req=request.Request(endpoint,data=raw,
                headers={'Content-Type':'application/json','X-Device-Key':mappings[device_id]},method='POST')
            with request.urlopen(req,timeout=10) as response: result=json.load(response)
            log.info('Processed kind=%s device=%s id=%s result=%s',kind,device_id,
                     body.get('message_id') or body.get('command_id'),result.get('status') or 'accepted')
        except error.HTTPError as exc:
            # Log sanitized processing rejection only for a known device mapping.
            log.warning('Rejected MQTT %s HTTP %s',msg.topic,exc.code)
            parts=msg.topic.split('/')
            if len(parts)==5:report_rejection(parts[3],msg.topic,parts[4],f'HTTP {exc.code}')
        except (ValueError,KeyError,TypeError) as exc:
            log.warning('Rejected MQTT message on %s: %s',msg.topic,exc)
            parts=msg.topic.split('/')
            if len(parts)==5:report_rejection(parts[3],msg.topic,parts[4],type(exc).__name__)
        except (error.URLError,TimeoutError,OSError) as exc:
            log.error('API unreachable; message not persisted (replay required): %s',exc)

    client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='agri-backend-adapter')
    client.username_pw_set(username,password)
    client.on_connect=on_connect
    client.on_message=on_message
    client.reconnect_delay_set(min_delay=1,max_delay=60)
    client.connect_async(os.getenv('MQTT_HOST','mqtt'),int(os.getenv('MQTT_PORT','1883')),keepalive=30)
    client.loop_forever(retry_first_connection=True)

if __name__=='__main__':
    main()
