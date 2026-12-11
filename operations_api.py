"""Owner-scoped MQTT debug, alert, actuator, automation and simulator APIs."""
import re
import math
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, func
from sqlalchemy.orm import Session
from database import db_session, Greenhouse, IoTDevice
from operations import (Actuator, DeviceCommand, Alert, MqttEvent, AutomationRule,
                        MqttSimulatorConfig, now_utc)
from operations_service import ACTIONS, KINDS, enqueue_command, apply_feedback
from gateway import METRICS

KEY_RE = r'^[A-Za-z0-9_-]{1,60}$'
MQTT_SENSOR_LIMITS = {
    'air_temp_c':(-20,80),'rh_pct':(0,100),'soil_moisture_pct':(0,100),
    'light_lux':(0,200000),'soil_temp_c':(-20,80),'mq135_raw':(0,4095)
}
SCENARIOS = {'normal','warning','critical','invalid','offline','duplicate'}

class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid')

class ActuatorCreate(Strict):
    device_id: int
    actuator_key: str=Field(pattern=KEY_RE)
    label: str=Field(min_length=1,max_length=120)
    kind: str
    max_runtime_seconds: int=Field(default=30,ge=1,le=120)

class ActuatorEdit(Strict):
    authorized: bool | None = None
    mode: str | None = None
    max_runtime_seconds: int | None = Field(default=None,ge=1,le=120)

class CommandRequest(Strict):
    action: str

class RuleRequest(Strict):
    metric: str
    on_above: bool
    trigger_value: float
    recovery_value: float
    enabled: bool = False
    min_interval_seconds: int=Field(default=30,ge=10,le=3600)

class Feedback(Strict):
    schema_version: int=Field(alias='schema')
    command_id: str=Field(pattern=r'^[a-f0-9-]{36}$')
    device_id: str
    actuator_key: str=Field(pattern=KEY_RE)
    status: str
    reported_state: str | None = None
    error: str | None = Field(default=None,max_length=255)
    timestamp: datetime

class AdapterEvent(Strict):
    device_id: str
    topic: str = Field(min_length=1,max_length=255)
    event_type: str
    status: str
    error: str | None = Field(default=None,max_length=200)

class StateReport(Strict):
    schema_version: int=Field(alias='schema')
    device_id: str
    actuator_key: str=Field(pattern=KEY_RE)
    reported_state: str
    timestamp: datetime
    reason: str | None=Field(default=None,max_length=100)
    last_command_id: str | None=None

class SimConfigUpdate(Strict):
    enabled: bool
    scenario: str
    interval_seconds: int=Field(ge=2,le=3600)
    zones: int=Field(ge=1,le=10)
    plots_per_zone: int=Field(ge=1,le=24)
    ack_delay_seconds: float=Field(ge=0,le=30)
    fail_commands: bool = False
    ranges: dict[str,list[float]] = Field(default_factory=dict)


def make_operations_router(get_user):
    router=APIRouter(prefix='/api/greenhouses/{greenhouse_id}')

    def owner(db, gh, user):
        g=db.scalar(select(Greenhouse).where(Greenhouse.id==gh,Greenhouse.owner_id==user.id))
        if not g: raise HTTPException(404,'Greenhouse not found')
        return g

    def actuator_for(db, gh, actuator_id):
        a=db.scalar(select(Actuator).where(Actuator.id==actuator_id,Actuator.greenhouse_id==gh))
        if not a: raise HTTPException(404,'Actuator not found')
        return a

    def act_json(a):
        return {'id':a.id,'device_id':a.device_id,'actuator_key':a.actuator_key,
                'label':a.label,'kind':a.kind,'authorized':a.authorized,'mode':a.mode,
                'requested_state':a.requested_state,'reported_state':a.reported_state,
                'reported_at':a.reported_at.isoformat() if a.reported_at else None,
                'max_runtime_seconds':a.max_runtime_seconds}

    @router.get('/actuators')
    def get_actuators(greenhouse_id:int,user=Depends(get_user),db:Session=Depends(db_session)):
        owner(db,greenhouse_id,user)
        actuators=db.scalars(select(Actuator).where(Actuator.greenhouse_id==greenhouse_id).order_by(Actuator.id)).all()
        commands=db.scalars(select(DeviceCommand).where(DeviceCommand.greenhouse_id==greenhouse_id)
            .order_by(DeviceCommand.created_at.desc()).limit(40)).all()
        devices=db.scalars(select(IoTDevice).where(IoTDevice.greenhouse_id==greenhouse_id)).all()
        rules=db.scalars(select(AutomationRule).where(AutomationRule.greenhouse_id==greenhouse_id)).all()
        return {'actuators':[act_json(a) for a in actuators],
                'commands':[{'id':c.id,'actuator_id':c.actuator_id,'action':c.action,'status':c.status,
                             'source':c.source,'error':c.error,'created_at':c.created_at.isoformat()} for c in commands],
                'devices':[{'id':d.id,'hardware_id':d.hardware_id,
                            'last_seen_at':d.last_seen_at.isoformat() if d.last_seen_at else None} for d in devices],
                'rules':[{'actuator_id':r.actuator_id,'metric':r.metric,'on_above':r.on_above,
                          'trigger_value':r.trigger_value,'recovery_value':r.recovery_value,
                          'enabled':r.enabled,'min_interval_seconds':r.min_interval_seconds} for r in rules]}

    @router.post('/actuators',status_code=201)
    def create_actuator(greenhouse_id:int,body:ActuatorCreate,user=Depends(get_user),db:Session=Depends(db_session)):
        gh=owner(db,greenhouse_id,user)
        if gh.is_simulator:raise HTTPException(403,'Database-only Simulator Greenhouse has no MQTT actuators')
        if body.kind not in KINDS: raise HTTPException(422,'Unsupported actuator type')
        device=db.scalar(select(IoTDevice).where(IoTDevice.id==body.device_id,IoTDevice.greenhouse_id==greenhouse_id))
        if not device:raise HTTPException(404,'Device not found in this greenhouse')
        if db.scalar(select(Actuator).where(Actuator.device_id==device.id,Actuator.actuator_key==body.actuator_key)):
            raise HTTPException(409,'Actuator already registered')
        a=Actuator(greenhouse_id=greenhouse_id,device_id=body.device_id,actuator_key=body.actuator_key,
                   label=body.label,kind=body.kind,authorized=False,max_runtime_seconds=body.max_runtime_seconds)
        db.add(a);db.commit();db.refresh(a)
        return act_json(a)

    @router.patch('/actuators/{actuator_id}')
    def edit_actuator(greenhouse_id:int,actuator_id:int,body:ActuatorEdit,user=Depends(get_user),db:Session=Depends(db_session)):
        owner(db,greenhouse_id,user);a=actuator_for(db,greenhouse_id,actuator_id)
        if body.mode is not None:
            if body.mode not in ('manual','auto'):raise HTTPException(422,'Invalid mode')
            if db.scalar(select(DeviceCommand.id).where(DeviceCommand.actuator_id==actuator_id,
                    DeviceCommand.status.in_(['pending','published','acknowledged']))):
                raise HTTPException(409,'Cannot change mode while command is pending')
            a.mode=body.mode
        if body.authorized is not None:a.authorized=body.authorized
        if body.max_runtime_seconds is not None:a.max_runtime_seconds=body.max_runtime_seconds
        db.commit();return act_json(a)

    @router.post('/actuators/{actuator_id}/commands')
    def command(greenhouse_id:int,actuator_id:int,body:CommandRequest,user=Depends(get_user),db:Session=Depends(db_session)):
        owner(db,greenhouse_id,user);a=actuator_for(db,greenhouse_id,actuator_id)
        c=enqueue_command(db,a,body.action)
        db.commit()
        return {'command_id':c.id,'status':'pending','message':'Not applied until device feedback confirms execution'}

    @router.put('/actuators/{actuator_id}/rule')
    def set_rule(greenhouse_id:int,actuator_id:int,body:RuleRequest,user=Depends(get_user),db:Session=Depends(db_session)):
        owner(db,greenhouse_id,user);a=actuator_for(db,greenhouse_id,actuator_id)
        if body.metric not in METRICS:raise HTTPException(422,'Unknown metric')
        if body.on_above and body.recovery_value>=body.trigger_value:raise HTTPException(422,'Recovery must be lower than trigger')
        if not body.on_above and body.recovery_value<=body.trigger_value:raise HTTPException(422,'Recovery must be higher than trigger')
        r=db.scalar(select(AutomationRule).where(AutomationRule.actuator_id==a.id))
        if r is None:r=AutomationRule(greenhouse_id=greenhouse_id,actuator_id=a.id);db.add(r)
        for key,value in body.model_dump().items():setattr(r,key,value)
        db.commit();return {'ok':True}

    @router.get('/alerts-v11')
    def get_alerts(greenhouse_id:int,severity:str|None=None,lifecycle:str|None=None,zone_id:str|None=None,
                   plot_id:str|None=None,user=Depends(get_user),db:Session=Depends(db_session)):
        owner(db,greenhouse_id,user)

        # Current problems only by default; history is available on request.
        if lifecycle not in (None, '', 'current', 'all', 'active', 'acknowledged', 'resolved'):
            raise HTTPException(422, 'Invalid alert status filter')
        stmt = select(Alert).where(Alert.greenhouse_id == greenhouse_id)
        if lifecycle in (None, '', 'current'):
            stmt = stmt.where(Alert.lifecycle.in_(['active', 'acknowledged']))
        elif lifecycle != 'all':
            stmt = stmt.where(Alert.lifecycle == lifecycle)
        if severity:
            stmt = stmt.where(Alert.severity == severity)
        if zone_id:
            stmt = stmt.where(Alert.zone_id == zone_id)
        if plot_id:
            stmt = stmt.where(Alert.plot_id == plot_id)

        # A sensor/plot is one issue. If old concurrent writes left multiple
        # open rows, display only the newest one without deleting history.
        rows = db.scalars(
            stmt.order_by(Alert.last_seen_at.desc(), Alert.id.desc()).limit(1000)
        ).all()
        distinct = {}
        for row in rows:
            key = (row.fingerprint, row.lifecycle) if lifecycle == 'all' else row.fingerprint
            if key not in distinct:
                distinct[key] = row
        visible = list(distinct.values())[:200]
        unread = sum(
            1 for alert in visible
            if alert.read_at is None and alert.lifecycle in ('active', 'acknowledged')
        )
        return {'unread': unread, 'alerts': [{
            'id': a.id, 'severity': a.severity, 'lifecycle': a.lifecycle,
            'metric': a.metric, 'zone_id': a.zone_id, 'plot_id': a.plot_id,
            'value': a.value, 'message': a.message, 'source': a.source,
            'occurrences': a.occurrences,
            'first_seen_at': a.first_seen_at.isoformat(),
            'last_seen_at': a.last_seen_at.isoformat(),
            'acknowledged_at': a.acknowledged_at.isoformat() if a.acknowledged_at else None,
            'resolved_at': a.resolved_at.isoformat() if a.resolved_at else None,
            'ai_advice': a.ai_advice,
            'ai_analyzed_at': a.ai_analyzed_at.isoformat() if a.ai_analyzed_at else None,
            'read': a.read_at is not None
        } for a in visible]}

    @router.post('/alerts-v11/{alert_id}/acknowledge')
    def ack_alert(greenhouse_id:int,alert_id:int,user=Depends(get_user),db:Session=Depends(db_session)):
        owner(db,greenhouse_id,user)
        a=db.scalar(select(Alert).where(Alert.id==alert_id,Alert.greenhouse_id==greenhouse_id))
        if not a:raise HTTPException(404,'Alert not found')
        if a.lifecycle=='active':
            a.lifecycle='acknowledged';a.acknowledged_at=now_utc();a.acknowledged_by=user.id
        db.commit();return {'lifecycle':a.lifecycle}

    @router.post('/alerts-v11/{alert_id}/read')
    def read_alert(greenhouse_id:int,alert_id:int,user=Depends(get_user),db:Session=Depends(db_session)):
        owner(db,greenhouse_id,user)
        a=db.scalar(select(Alert).where(Alert.id==alert_id,Alert.greenhouse_id==greenhouse_id))
        if not a:raise HTTPException(404,'Alert not found')
        a.read_at=now_utc();db.commit();return {'ok':True}

    @router.get('/mqtt/events')
    def events(greenhouse_id:int,after_id:int=0,direction:str|None=None,event_type:str|None=None,
               device_id:int|None=None,topic:str|None=None,user=Depends(get_user),db:Session=Depends(db_session)):
        owner(db,greenhouse_id,user)
        stmt=select(MqttEvent).where(MqttEvent.greenhouse_id==greenhouse_id,MqttEvent.id>after_id)
        if direction:stmt=stmt.where(MqttEvent.direction==direction)
        if event_type:stmt=stmt.where(MqttEvent.event_type==event_type)
        if device_id:stmt=stmt.where(MqttEvent.device_id==device_id)
        if topic:stmt=stmt.where(MqttEvent.topic.contains(topic[:100]))
        rows=db.scalars(stmt.order_by(MqttEvent.id.asc()).limit(200)).all()
        return {'events':[{'id':e.id,'timestamp':e.timestamp.isoformat(),
          'direction':e.direction,'topic':e.topic,'device_id':e.device_id,
          'message_type':e.event_type,'qos':e.qos,'message_id':e.message_id,
          'status':e.processing_status,'source':e.source,'payload':e.payload,'error':e.error}
          for e in rows],'last_id':rows[-1].id if rows else after_id}

    @router.get('/mqtt/simulator')
    def list_mqtt_sims(greenhouse_id:int,user=Depends(get_user),db:Session=Depends(db_session)):
        gh=owner(db,greenhouse_id,user)
        if gh.is_simulator:raise HTTPException(403,'Choose a Real Greenhouse for the MQTT simulator')
        devices=db.scalars(select(IoTDevice).where(IoTDevice.greenhouse_id==greenhouse_id,
                         IoTDevice.hardware_id.startswith('ESP32-SIM-'))).all()
        result=[]
        for d in devices:
            c=db.get(MqttSimulatorConfig,d.id)
            result.append({'device_id':d.id,'hardware_id':d.hardware_id,
                           'enabled':c.enabled if c else False,'scenario':c.scenario if c else 'normal',
                           'interval_seconds':c.interval_seconds if c else 10,
                           'ranges':c.ranges if c else {},
                           'zones':c.zones if c else 2,'plots_per_zone':c.plots_per_zone if c else 2,
                           'ack_delay_seconds':c.ack_delay_seconds if c else 0,
                           'fail_commands':c.fail_commands if c else False,'trigger_count':c.trigger_count if c else 0})
        return {'simulators':result}

    @router.put('/mqtt/simulator/{device_id}')
    def edit_mqtt_sim(greenhouse_id:int,device_id:int,body:SimConfigUpdate,user=Depends(get_user),db:Session=Depends(db_session)):
        gh=owner(db,greenhouse_id,user)
        if gh.is_simulator:raise HTTPException(403,'Not an MQTT hardware simulator greenhouse')
        device=db.scalar(select(IoTDevice).where(IoTDevice.id==device_id,IoTDevice.greenhouse_id==greenhouse_id,
                          IoTDevice.hardware_id.startswith('ESP32-SIM-')))
        if not device:raise HTTPException(404,'Paired MQTT simulator not found')
        if body.scenario not in SCENARIOS:raise HTTPException(422,'Invalid scenario')
        for name,limits in body.ranges.items():
            if (name not in MQTT_SENSOR_LIMITS or len(limits)!=2
                    or not all(math.isfinite(v) for v in limits)
                    or not MQTT_SENSOR_LIMITS[name][0] <= limits[0] < limits[1] <= MQTT_SENSOR_LIMITS[name][1]):
                raise HTTPException(422,'Invalid sensor range')
        c=db.get(MqttSimulatorConfig,device_id)
        if c is None:c=MqttSimulatorConfig(device_id=device_id);db.add(c)
        for name,value in body.model_dump().items():setattr(c,name,value)
        db.commit();return {'ok':True,'enabled':c.enabled}

    @router.post('/mqtt/simulator/{device_id}/sample')
    def request_mqtt_sample(greenhouse_id:int,device_id:int,user=Depends(get_user),db:Session=Depends(db_session)):
        gh=owner(db,greenhouse_id,user)
        if gh.is_simulator:raise HTTPException(403,'Choose a Real Greenhouse')
        device=db.scalar(select(IoTDevice).where(IoTDevice.id==device_id,IoTDevice.greenhouse_id==greenhouse_id,
                            IoTDevice.hardware_id.startswith('ESP32-SIM-')))
        if not device:raise HTTPException(404,'Virtual hardware not paired')
        c=db.get(MqttSimulatorConfig,device_id)
        if not c or not c.enabled:raise HTTPException(409,'Enable the MQTT simulator first')
        c.trigger_count+=1
        db.commit()
        return {'queued':True,'message':'Virtual device service will publish the sample if running'}

    return router
