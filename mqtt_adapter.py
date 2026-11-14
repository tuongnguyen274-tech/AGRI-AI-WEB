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
            log.info('MQTT adapter subscribed')

    def on_message(client, userdata, msg):
        try:
            if len(msg.payload)>16384: raise ValueError('Payload too large')
            parts=msg.topic.split('/')
            if len(parts)!=5 or parts[:3]!=['agri','v1','devices'] or parts[4]!='telemetry':
                raise ValueError('Unexpected topic')
            device_id=parts[3]
            if device_id not in mappings: raise ValueError('Device not provisioned in adapter mapping')
            body=json.loads(msg.payload)
            if not isinstance(body,dict) or body.get('device_id')!=device_id:
                raise ValueError('Topic/device ID mismatch')
            if msg.retain: raise ValueError('Retained telemetry not accepted')
            raw=json.dumps(body,allow_nan=False).encode()
            req=request.Request(api,data=raw,headers={'Content-Type':'application/json','X-Device-Key':mappings[device_id]},method='POST')
            with request.urlopen(req,timeout=10) as response:
                result=json.load(response)
            log.info('Accepted device=%s message=%s duplicate=%s saved=%s',device_id,
                     body.get('message_id'),result.get('duplicate'),result.get('measurements_saved'))
        except error.HTTPError as exc:
            log.warning('Rejected telemetry topic=%s HTTP %s %s',msg.topic,exc.code,exc.read(300).decode(errors='replace'))
        except (ValueError,KeyError,TypeError) as exc:
            log.warning('Rejected MQTT message on %s: %s',msg.topic,exc)
        except (error.URLError,TimeoutError,OSError) as exc:
            # QoS 1 delivery is broker->adapter, not durable adapter->HTTP delivery.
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
