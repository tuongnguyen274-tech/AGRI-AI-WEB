"""Single command publisher and automatic-control authority.

Requires the existing adapter broker account, plus a PostgreSQL session.
No credentials are returned to the browser. Device must ACK before status=applied.
"""
import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import select, delete
from database import SessionLocal, IoTDevice, PlotMeasurement, Plot, Zone, SensorQualityEvent
from operations import Actuator, AutomationRule, DeviceCommand, MqttEvent, Alert, now_utc
from operations_service import enqueue_command
from alert_service import update_alert
import paho.mqtt.client as mqtt

logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
log=logging.getLogger('agri-control-worker')


def aware(ts):
    return ts.replace(tzinfo=timezone.utc) if ts and ts.tzinfo is None else ts


def run_automation(db):
    rules=db.scalars(select(AutomationRule).where(AutomationRule.enabled.is_(True))).all()
    now=now_utc()
    for rule in rules:
        actuator=db.get(Actuator,rule.actuator_id)
        if not actuator or actuator.mode!='auto' or not actuator.authorized:continue
        device=db.get(IoTDevice,actuator.device_id)
        if not device or not device.last_seen_at or (now-aware(device.last_seen_at)).total_seconds()>45:continue
        if rule.last_command_at and (now-aware(rule.last_command_at)).total_seconds()<rule.min_interval_seconds:continue
        reading=db.scalar(select(SensorQualityEvent).join(Plot,SensorQualityEvent.plot_id==Plot.id)
          .join(Zone,Plot.zone_id==Zone.id).where(SensorQualityEvent.device_id==device.id,
             Zone.greenhouse_id==rule.greenhouse_id,SensorQualityEvent.metric==rule.metric)
          .order_by(SensorQualityEvent.recorded_at.desc(),SensorQualityEvent.id.desc()).limit(1))
        if not reading or reading.quality!='OK' or reading.provenance!='REAL' and not device.hardware_id.startswith('ESP32-SIM-'):
            continue
        if not reading.recorded_at or (now-aware(reading.recorded_at)).total_seconds()>45:continue
        value=reading.value
        if value is None:continue
        if rule.on_above:
            action='ON' if value>=rule.trigger_value else 'OFF' if value<=rule.recovery_value else None
        else:
            action='ON' if value<=rule.trigger_value else 'OFF' if value>=rule.recovery_value else None
        if actuator.kind=='roof':action='OPEN' if action=='ON' else 'CLOSE' if action=='OFF' else None
        if not action or actuator.reported_state==action:continue
        # Don't make further decisions while waiting for device feedback.
        if db.scalar(select(DeviceCommand.id).where(DeviceCommand.actuator_id==actuator.id,
                     DeviceCommand.status.in_(['pending','published','acknowledged']))):continue
        try:
            enqueue_command(db,actuator,action,source='AUTO')
            rule.last_command_at=now
            db.commit()
        except Exception as exc:
            db.rollback()
            log.warning('Automation blocked rule=%s reason=%s',rule.id,exc)


def monitor_safety_and_connection(db):
    """Stale/disconnected alerts and best-effort backend pump watchdog.

    Physical devices MUST also implement independent local cutoffs: MQTT may fail.
    """
    now=now_utc()
    devices=db.scalars(select(IoTDevice)).all()
    for dev in devices:
        if not dev.last_seen_at:
            continue
        elapsed=(now-aware(dev.last_seen_at)).total_seconds()
        update_alert(db,greenhouse_id=dev.greenhouse_id,
            fingerprint=f'device:disconnected:{dev.id}',
            severity='warning' if elapsed>180 else None,
            metric='device_connectivity',message=f'{dev.hardware_id} disconnected for {int(elapsed)} seconds',
            device_id=dev.id,source='SIMULATED' if dev.hardware_id.startswith('ESP32-SIM-') else 'REAL')
    # A disconnected sensor cannot remain classified as healthy indefinitely.
    latest=db.scalars(select(SensorQualityEvent).order_by(SensorQualityEvent.recorded_at.desc(),
                           SensorQualityEvent.id.desc()).limit(10000)).all()
    handled=set()
    for e in latest:
        plot=db.get(Plot,e.plot_id)
        zone=db.get(Zone,plot.zone_id) if plot else None
        dev=db.get(IoTDevice,e.device_id)
        if not plot or not zone or not dev:continue
        key=(dev.id,zone.external_id,plot.external_id,e.metric)
        if key in handled:continue
        handled.add(key)
        age=(now-aware(e.recorded_at)).total_seconds()
        if age<=45:continue
        update_alert(db,greenhouse_id=zone.greenhouse_id,
             fingerprint=f'sensor:{zone.external_id}:{plot.external_id}:{e.metric}',
             severity='warning',metric=e.metric,
             message=f'{e.metric} has not reported a fresh value for {int(age)} seconds',
             zone_id=zone.external_id,plot_id=plot.external_id,device_id=dev.id,
             source=e.provenance)
    # Pump safety is a backstop, not a substitute for device firmware max-on timer.
    pumps=db.scalars(select(Actuator).where(Actuator.kind=='pump',Actuator.reported_state=='ON')).all()
    for actuator in pumps:
        if not actuator.reported_at:continue
        runtime=(now-aware(actuator.reported_at)).total_seconds()
        if runtime<actuator.max_runtime_seconds:continue
        if db.scalar(select(DeviceCommand.id).where(DeviceCommand.actuator_id==actuator.id,
                     DeviceCommand.status.in_(['pending','published','acknowledged']))):continue
        # Don't flood repeated safety requests while the device reports ON.
        previous=db.scalar(select(DeviceCommand).where(DeviceCommand.actuator_id==actuator.id,
              DeviceCommand.source=='SAFETY').order_by(DeviceCommand.created_at.desc()).limit(1))
        if previous and (now-aware(previous.created_at)).total_seconds()<60:continue
        try:enqueue_command(db,actuator,'OFF',source='SAFETY')
        except Exception:
            update_alert(db,greenhouse_id=actuator.greenhouse_id,
                fingerprint=f'pump:safety:{actuator.id}',severity='critical',
                metric='pump',message='Pump max runtime reached; automatic OFF blocked (device may be offline)',
                device_id=actuator.device_id,source='REAL')

def process_commands(client):
    with SessionLocal() as db:
        now=now_utc()
        expired=db.scalars(select(DeviceCommand).where(DeviceCommand.status.in_(['pending','published','acknowledged']),
                                                     DeviceCommand.expires_at<now)).all()
        for command in expired:
            command.status='timed_out';command.resolved_at=now
            update_alert(db,greenhouse_id=command.greenhouse_id,fingerprint=f'command:{command.id}',
                         severity='warning',metric='device_command',message='Command timed out without device-applied feedback',
                         source='REAL',device_id=command.device_id)
        db.commit()
        commands=db.scalars(select(DeviceCommand).where(DeviceCommand.status=='pending')
            .order_by(DeviceCommand.created_at).with_for_update(skip_locked=True).limit(10)).all()
        for cmd in commands:
            dev=db.get(IoTDevice,cmd.device_id)
            actuator=db.get(Actuator,cmd.actuator_id)
            if not dev or not actuator or not actuator.authorized:
                cmd.status='failed';cmd.error='Device or actuator no longer authorized';cmd.resolved_at=now_utc();continue
            topic=f'agri/v1/devices/{dev.hardware_id}/command'
            payload={'schema':1,'command_id':cmd.id,'device_id':dev.hardware_id,
                     'actuator_key':actuator.actuator_key,'action':cmd.action,
                     'expires_at':aware(cmd.expires_at).isoformat(),
                     'max_runtime_seconds':actuator.max_runtime_seconds if actuator.kind=='pump' else None}
            raw=json.dumps(payload,separators=(',',':'))
            result=client.publish(topic,raw,qos=1,retain=False)
            result.wait_for_publish(timeout=5)
            if result.rc!=mqtt.MQTT_ERR_SUCCESS or not result.is_published():
                log.warning('Command publish unavailable: %s',cmd.id)
                continue
            cmd.status='published';cmd.published_at=now_utc()
            db.add(MqttEvent(greenhouse_id=cmd.greenhouse_id,device_id=cmd.device_id,
                             direction='TX',topic=topic,event_type='control_command',
                             message_id=cmd.id,processing_status='published',payload=payload,
                             source='SIMULATED' if dev.hardware_id.startswith('ESP32-SIM-') else 'REAL'))
        db.commit()
        run_automation(db)
        monitor_safety_and_connection(db)
        db.commit()
        # Bound stored MQTT history, not operational alerts and commands.
        max_id=db.scalar(select(MqttEvent.id).order_by(MqttEvent.id.desc()).offset(10000).limit(1))
        if max_id:
            db.execute(delete(MqttEvent).where(MqttEvent.id<=max_id))
            db.commit()


def main():
    username=os.environ['MQTT_ADAPTER_USERNAME']
    password=Path(os.environ['MQTT_ADAPTER_PASSWORD_FILE']).read_text(encoding='utf-8').strip()
    client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='agri-command-publisher')
    client.username_pw_set(username,password)
    client.reconnect_delay_set(min_delay=1,max_delay=30)
    client.connect_async(os.getenv('MQTT_HOST','mqtt'),int(os.getenv('MQTT_PORT','1883')))
    client.loop_start()
    try:
        while True:
            try:process_commands(client)
            except Exception:log.exception('Command processing iteration failed')
            time.sleep(2)
    finally:
        client.disconnect();client.loop_stop()

if __name__=='__main__':main()
