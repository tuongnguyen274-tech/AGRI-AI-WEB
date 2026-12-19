import os, hashlib, hmac, secrets, time
from datetime import datetime, timezone, timedelta
from fastapi import FastAPI, HTTPException, Request, Response, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from database import User, AuthSession, Greenhouse, IoTDevice, RealTelemetryDisplayConfig, DevicePairing, Zone, Plot, PlotMeasurement, SensorQualityEvent, db_session, init_db, engine
from telemetry import Telemetry, save_telemetry, METRICS as TELEMETRY_V1_METRICS
from dummy_database import DummyReading, DummyLayout, create_demo_reading, build_dummy_zones
from sensor_database import SensorReading
from gateway import GatewayReading, GatewayConfig, MonitoringProfile, DailyAverage
from gateway_api import make_gateway_router
from default_thresholds import add_missing_default_profiles
from growth_tracker import PlantingBatch, GrowthCheckin, GrowthNote
from growth_api import make_growth_router
# Import operational models BEFORE init_db so fresh installations create the tables.
from operations import Actuator, DeviceCommand, AutomationRule, Alert, MqttEvent, MqttSimulatorConfig
from operations_api import make_operations_router, Feedback, StateReport, AdapterEvent
from health_api import make_health_router
from operations_service import apply_feedback
from virtual_devices import VirtualActuator, VirtualAction, make_virtual_router
from vision_api import VisionScan, make_vision_router
from assistant_api import make_assistant_router
from sim_models import (
    SimulationState,
    SimulationRun,
    SensorRegistry,
    DynamicSensorReading,
    PlotThresholdOverride,
    PlotActuatorState,
    effective_profile,
    load_plot_overrides,
    ensure_sim_zone_plot_schema,
)
from sim_api import make_sim_router, register_or_discover_sensor
from auto_control_service import evaluate_hysteresis_control, start_auto_control_background_loop
from edge_vision_api import make_edge_vision_router

SECRET_KEY = os.getenv('SECRET_KEY', '')
if os.getenv('ENVIRONMENT') == 'production' and len(SECRET_KEY) < 32:
    raise RuntimeError('Set a strong SECRET_KEY (32+ characters) for production')
SECRET_KEY = SECRET_KEY or 'dev-only-not-for-production-change-this-secret'
secure_cookie = os.getenv('ENVIRONMENT') == 'production'
signer = URLSafeTimedSerializer(SECRET_KEY, salt='agri-ai-auth-v1')
SENSOR_MODE = os.getenv('SENSOR_MODE', 'dummy').strip().lower()
if SENSOR_MODE not in ('dummy', 'real'):
    raise RuntimeError('SENSOR_MODE must be dummy or real')
init_db()
ensure_sim_zone_plot_schema(engine)
app = FastAPI(title='AGRI-AI Starter', docs_url='/api/docs' if not secure_cookie else None, redoc_url=None)

class AuthInput(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)
class RegisterInput(AuthInput):
    name: str = Field(min_length=2, max_length=100)
class GreenhouseInput(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    location: str = Field(default='', max_length=150)
    crop: str = Field(default='', max_length=100)

def password_hash(password):
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f'{salt.hex()}:{derived.hex()}'
def verify(password, stored):
    try:
        s, key = stored.split(':')
        derived=hashlib.scrypt(password.encode(), salt=bytes.fromhex(s), n=2**14, r=8, p=1)
        return hmac.compare_digest(derived, bytes.fromhex(key))
    except (ValueError, TypeError): return False

SESSION_LIFETIME = timedelta(days=7)

def decode_session(request, db):
    token = request.cookies.get('agri_session')
    if not token:
        raise HTTPException(401, 'Please log in')
    try:
        payload = signer.loads(token, max_age=int(SESSION_LIFETIME.total_seconds()))
        user_id = int(payload['uid'])
        session_id = payload['sid']
        if not isinstance(session_id, str) or len(session_id) < 32:
            raise ValueError('Invalid session')
    except (BadSignature, SignatureExpired, ValueError, TypeError, KeyError):
        raise HTTPException(401, 'Session expired')
    digest = hashlib.sha256(session_id.encode()).hexdigest()
    row = db.get(AuthSession, digest)
    now = datetime.now(timezone.utc)
    if not row or row.user_id != user_id:
        raise HTTPException(401, 'Session revoked')
    expiry = row.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if expiry <= now:
        raise HTTPException(401, 'Session expired')
    return user_id, row

def current_user(request:Request, db:Session=Depends(db_session)):
    user_id, _ = decode_session(request, db)
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(401, 'Account not found')
    return user

def cookie(response, user_id, db):
    session_id = secrets.token_urlsafe(32)
    db.add(AuthSession(token_hash=hashlib.sha256(session_id.encode()).hexdigest(),
                       user_id=user_id,
                       expires_at=datetime.now(timezone.utc) + SESSION_LIFETIME))
    db.commit()
    # No max_age/expires: browser-session cookie (browser restore can preserve it).
    response.set_cookie('agri_session', signer.dumps({'uid':user_id,'sid':session_id}),
                        httponly=True, secure=secure_cookie, samesite='lax', path='/')

def user_json(u): return {'id':u.id,'name':u.name,'email':u.email}
def greenhouse_json(g):
    return {'id':g.id, 'name':g.name, 'location':g.location,
            'crop':g.crop, 'is_simulator':bool(g.is_simulator),
            'source':'dummy' if g.is_simulator else 'real',
            'can_delete':not g.is_simulator}


def ensure_simulator_greenhouse(db, user_id):
    # An owner gets exactly one permanent simulator greenhouse. The migration
    # adds a database-level unique partial index to prevent concurrent duplicates.
    # Serialize first-time provisioning for concurrent logins (PostgreSQL).
    db.scalar(select(User).where(User.id == user_id).with_for_update())
    greenhouse = db.scalar(select(Greenhouse).where(
        Greenhouse.owner_id == user_id, Greenhouse.is_simulator.is_(True)))
    if greenhouse is None:
        greenhouse = Greenhouse(owner_id=user_id, name='IoT Gateway Simulator',
                                location='Virtual', crop='Demo', is_simulator=True)
        db.add(greenhouse)
        db.flush()
    fixture = db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id == greenhouse.id))
    if fixture is None:
        db.add(DummyLayout(greenhouse_id=greenhouse.id, zones=build_dummy_zones()))
    add_missing_default_profiles(db, greenhouse.id, 'dummy')
    db.commit()
    return greenhouse


def check_greenhouse_mode(g, mode=None):
    expected = 'dummy' if g.is_simulator else 'real'
    if mode is not None and mode != expected:
        raise HTTPException(403, 'The data source is fixed for this greenhouse')
    return expected


@app.middleware('http')
async def security_headers(request:Request, call_next):
    if request.url.path.startswith('/api/') and request.method in ('POST','PUT','PATCH','DELETE'):
        # Custom header + same-origin policy prevents cross-site HTML-form CSRF.
        if not (request.url.path in ('/api/device/ingest', '/api/device/telemetry', '/api/device/telemetry-dynamic', '/api/device/command-feedback', '/api/device/state-report', '/api/device/adapter-event') and request.headers.get('x-device-key')) and request.headers.get('x-agri-client') != 'web':
            return Response('Missing request header',status_code=403)

        origin = request.headers.get('origin')
        if origin and request.headers.get('x-agri-client') == 'web':
            from urllib.parse import urlparse
            parsed = urlparse(origin)
            host = request.headers.get('host','')
            if parsed.scheme not in ('http','https') or parsed.netloc != host:
                return Response('Invalid origin', status_code=403)

    response=await call_next(request)
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Referrer-Policy']='strict-origin-when-cross-origin'
    response.headers['X-Frame-Options']='DENY'
    if not secure_cookie and request.url.path == '/api/docs':
        response.headers['Content-Security-Policy']="default-src 'self'; style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data: https://fastapi.tiangolo.com; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    else:
        response.headers['Content-Security-Policy']="default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data: https://images.unsplash.com; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    if secure_cookie: response.headers['Strict-Transport-Security']='max-age=31536000; includeSubDomains'
    return response

@app.post('/api/auth/register',status_code=201)
def register(body:RegisterInput,response:Response,db:Session=Depends(db_session)):
    email=body.email.strip().lower()
    if '@' not in email or '.' not in email.split('@')[-1]: raise HTTPException(422,'Invalid email address')
    if db.scalar(select(User).where(User.email==email)): raise HTTPException(409,'Email is already registered')
    user=User(name=body.name.strip(),email=email,password_hash=password_hash(body.password))
    db.add(user);db.commit();db.refresh(user);ensure_simulator_greenhouse(db,user.id);cookie(response,user.id,db)
    return {'user':user_json(user)}
@app.post('/api/auth/login')
def login(body:AuthInput,response:Response,db:Session=Depends(db_session)):
    user=db.scalar(select(User).where(User.email==body.email.strip().lower()))
    if not user or not verify(body.password,user.password_hash): raise HTTPException(401,'Invalid email or password')
    ensure_simulator_greenhouse(db,user.id)
    cookie(response,user.id,db)
    return {'user':user_json(user)}
@app.post('/api/auth/logout')
def logout(request:Request, response:Response, db:Session=Depends(db_session)):
    # Invalidate the exact server-side session, even if the browser retained a copy.
    try:
        _, session = decode_session(request, db)
        db.delete(session)
        db.commit()
    except HTTPException:
        pass
    response.delete_cookie('agri_session', path='/', secure=secure_cookie, samesite='lax')
    return {'ok':True}
@app.get('/api/auth/me')
def me(user:User=Depends(current_user)): return {'user':user_json(user)}
@app.get('/api/greenhouses')
def list_greenhouses(user:User=Depends(current_user),db:Session=Depends(db_session)):
    ensure_simulator_greenhouse(db,user.id)
    from sqlalchemy import func
    greenhouses = db.scalars(
        select(Greenhouse).where(Greenhouse.owner_id == user.id)
        .order_by(Greenhouse.is_simulator.desc(), Greenhouse.id.desc())
    ).all()
    counts = {}
    if greenhouses:
        counts = dict(db.execute(
            select(Alert.greenhouse_id, func.count(func.distinct(Alert.fingerprint)))
            .where(Alert.greenhouse_id.in_([g.id for g in greenhouses]))
            .where(Alert.lifecycle.in_(['active', 'acknowledged']))
            .group_by(Alert.greenhouse_id)
        ).all())
    return {'greenhouses': [
        {**greenhouse_json(g), 'current_alert_count': counts.get(g.id, 0)}
        for g in greenhouses
    ]}
@app.post('/api/greenhouses',status_code=201)
def add_greenhouse(body:GreenhouseInput,user:User=Depends(current_user),db:Session=Depends(db_session)):
    g=Greenhouse(owner_id=user.id,name=body.name.strip(),location=body.location.strip(),crop=body.crop.strip())
    db.add(g)
    db.flush()
    add_missing_default_profiles(db, g.id, 'real')
    db.commit()
    db.refresh(g)
    return {'greenhouse':greenhouse_json(g)}
@app.get('/api/greenhouses/{greenhouse_id}')
def greenhouse_detail(greenhouse_id:int,user:User=Depends(current_user),db:Session=Depends(db_session)):
    g=db.scalar(select(Greenhouse).where(Greenhouse.id==greenhouse_id,Greenhouse.owner_id==user.id))
    if not g: raise HTTPException(404,'Greenhouse not found')
    return {'greenhouse':greenhouse_json(g),'monitoring':None,'message':'Use /api/greenhouses/{id}/readings for sensor data'}
@app.delete('/api/greenhouses/{greenhouse_id}')
def remove_greenhouse(greenhouse_id:int,user:User=Depends(current_user),db:Session=Depends(db_session)):
    g=db.scalar(select(Greenhouse).where(Greenhouse.id==greenhouse_id,Greenhouse.owner_id==user.id))
    if not g: raise HTTPException(404,'Greenhouse not found')
    if g.is_simulator: raise HTTPException(403,'The default simulator greenhouse cannot be deleted')
    db.delete(g);db.commit();return {'ok':True}

def reading_json(r):
    data = {'id':r.id,'greenhouse_id':r.greenhouse_id,
            'temperature_c':r.temperature_c,'humidity_pct':r.humidity_pct,
            'soil_moisture_pct':r.soil_moisture_pct,'ph':r.ph,'ec_ms_cm':r.ec_ms_cm,
            'recorded_at':r.recorded_at.isoformat()}
    if isinstance(r, SensorReading): data['device_id'] = r.device_id
    return data

def normalize_sensor_mode(mode: str | None) -> str:
    source = mode or SENSOR_MODE
    if source not in ('dummy', 'real'):
        raise HTTPException(422, 'mode must be dummy or real')
    return source

def owned_greenhouse(greenhouse_id: int, user: User, db: Session) -> Greenhouse:
    greenhouse = db.scalar(select(Greenhouse).where(Greenhouse.id == greenhouse_id, Greenhouse.owner_id == user.id))
    if not greenhouse:
        raise HTTPException(404, 'Greenhouse not found')
    return greenhouse

@app.post('/api/greenhouses/{greenhouse_id}/dummy/generate')
def generate_dummy_greenhouse(greenhouse_id: int, user: User = Depends(current_user), db: Session = Depends(db_session)):
    # Idempotent fixture: never inserts real hardware data.
    g=owned_greenhouse(greenhouse_id, user, db)
    check_greenhouse_mode(g,'dummy')
    fixture = db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id == greenhouse_id))
    if fixture is None:
        fixture = DummyLayout(greenhouse_id=greenhouse_id, zones=build_dummy_zones())
        db.add(fixture)
    else:
        fixture.zones = build_dummy_zones()
        fixture.updated_at = datetime.now(timezone.utc)
    db.add(create_demo_reading(greenhouse_id))
    db.commit()
    return {'ok': True, 'source': 'dummy', 'is_demo': True, 'zones': fixture.zones}

@app.get('/api/greenhouses/{greenhouse_id}/readings')
def greenhouse_readings(greenhouse_id:int, limit:int=50, mode:str | None=None, user:User=Depends(current_user), db:Session=Depends(db_session)):
    greenhouse = db.scalar(select(Greenhouse).where(Greenhouse.id==greenhouse_id, Greenhouse.owner_id==user.id))
    if not greenhouse: raise HTTPException(404, 'Greenhouse not found')
    if not 1 <= limit <= 500: raise HTTPException(422, 'limit must be 1..500')
    source = check_greenhouse_mode(greenhouse,mode)
    model = DummyReading if source == 'dummy' else SensorReading
    records = db.scalars(select(model).where(model.greenhouse_id==greenhouse_id)
                         .order_by(model.recorded_at.desc(), model.id.desc()).limit(limit)).all()
    return {'source':source, 'is_demo':source=='dummy', 'readings':[reading_json(r) for r in records]}

@app.post('/api/greenhouses/{greenhouse_id}/demo-reading', status_code=201)
def seed_demo_reading(greenhouse_id:int, user:User=Depends(current_user), db:Session=Depends(db_session)):
    greenhouse = db.scalar(select(Greenhouse).where(Greenhouse.id==greenhouse_id, Greenhouse.owner_id==user.id))
    if not greenhouse: raise HTTPException(404, 'Greenhouse not found')
    check_greenhouse_mode(greenhouse,'dummy')
    reading = create_demo_reading(greenhouse_id)
    db.add(reading); db.commit(); db.refresh(reading)
    return {'source':'dummy', 'is_demo':True, 'reading':reading_json(reading)}

# A device can be assigned only by a signed-in greenhouse owner using an expiring one-time code.
class PairInput(BaseModel):
    code: str = Field(min_length=16, max_length=128)
    hardware_id: str = Field(min_length=3, max_length=100, pattern=r'^[a-zA-Z0-9_-]+$')
class MetricInput(BaseModel):
    metric: str = Field(min_length=1, max_length=60, pattern=r'^[a-zA-Z0-9_-]+$')
    value: float = Field(allow_inf_nan=False)
    unit: str = Field(default='', max_length=30)
class PlotInput(BaseModel):
    id: str = Field(min_length=1, max_length=80, pattern=r'^[a-zA-Z0-9_-]+$')
    name: str = Field(min_length=1, max_length=120)
    metrics: list[MetricInput] = Field(default_factory=list, max_length=30)
class ZoneInput(BaseModel):
    id: str = Field(min_length=1, max_length=80, pattern=r'^[a-zA-Z0-9_-]+$')
    name: str = Field(min_length=1, max_length=120)
    plots: list[PlotInput] = Field(default_factory=list, max_length=100)
class IngestInput(BaseModel):
    zones: list[ZoneInput] = Field(min_length=1, max_length=50)

def token_digest(value: str) -> str:
    return hashlib.sha256(value.encode('utf-8')).hexdigest()

@app.post('/api/greenhouses/{greenhouse_id}/pairing-code')
def generate_pairing_code(greenhouse_id:int,user:User=Depends(current_user),db:Session=Depends(db_session)):
    g=db.scalar(select(Greenhouse).where(Greenhouse.id==greenhouse_id,Greenhouse.owner_id==user.id))
    if not g: raise HTTPException(404,'Greenhouse not found')
    check_greenhouse_mode(g,'real')
    code=secrets.token_urlsafe(24)
    db.add(DevicePairing(greenhouse_id=g.id,code_hash=token_digest(code),expires_at=datetime.now(timezone.utc)+timedelta(minutes=10)))
    db.commit()
    return {'pairing_code':code,'expires_in_seconds':600,'note':'Send only over a trusted setup channel; shown once'}

@app.post('/api/device/pair')
def pair_device(body:PairInput,db:Session=Depends(db_session)):
    p=db.scalar(select(DevicePairing).where(DevicePairing.code_hash==token_digest(body.code)).with_for_update())
    if not p or p.expires_at.replace(tzinfo=timezone.utc) <= datetime.now(timezone.utc):
        raise HTTPException(401,'Invalid or expired pairing code')
    if db.scalar(select(IoTDevice).where(IoTDevice.hardware_id==body.hardware_id)):
        raise HTTPException(409,'Device is already paired; revoke it before re-pairing')
    if db.get(Greenhouse,p.greenhouse_id).is_simulator:
        raise HTTPException(403,'Cannot pair MQTT devices with the database-only simulator greenhouse')
    # A real greenhouse used for MQTT hardware simulation must not contain
    # actual physical hardware devices. Use a separate demo greenhouse.
    existing_ids=db.scalars(select(IoTDevice.hardware_id).where(IoTDevice.greenhouse_id==p.greenhouse_id)).all()
    incoming_sim=body.hardware_id.startswith('ESP32-SIM-')
    if any(h.startswith('ESP32-SIM-') != incoming_sim for h in existing_ids):
        raise HTTPException(409,'Use a separate greenhouse for virtual MQTT hardware and real devices')
    token=secrets.token_urlsafe(32)
    device=IoTDevice(greenhouse_id=p.greenhouse_id,hardware_id=body.hardware_id,token_hash=token_digest(token))
    db.add(device);db.delete(p);db.commit()
    return {'device_key':token,'greenhouse_id':device.greenhouse_id,'note':'Store the key securely; it is returned once'}

@app.get('/api/greenhouses/{greenhouse_id}/layout')
def greenhouse_layout(greenhouse_id:int,mode:str | None=None,user:User=Depends(current_user),db:Session=Depends(db_session)):
    g=db.scalar(select(Greenhouse).where(Greenhouse.id==greenhouse_id,Greenhouse.owner_id==user.id))
    if not g: raise HTTPException(404,'Greenhouse not found')
    source = check_greenhouse_mode(g,mode)
    if source == 'dummy':
        fixture = db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id == g.id))
        return {'greenhouse_id': g.id, 'source': 'dummy', 'is_demo': True,
                'zones': fixture.zones if fixture else [], 'devices': []}
    zones=db.scalars(select(Zone).where(Zone.greenhouse_id==g.id).order_by(Zone.display_order,Zone.id)).all()
    layout=[]
    for zone in zones:
        plots=db.scalars(select(Plot).where(Plot.zone_id==zone.id).order_by(Plot.display_order,Plot.id)).all()
        layout.append({'id':zone.external_id,'name':zone.name,'plots':[{'id':plot.external_id,'name':plot.name} for plot in plots]})
    devices=db.scalars(select(IoTDevice).where(IoTDevice.greenhouse_id==g.id)).all()
    return {'greenhouse_id':g.id,'source':'real','is_demo':False,'zones':layout,'devices':[{'hardware_id':dev.hardware_id,'last_seen_at':dev.last_seen_at.isoformat() if dev.last_seen_at else None} for dev in devices]}

@app.post('/api/device/ingest')
def device_ingest(body:IngestInput,request:Request,db:Session=Depends(db_session)):
    key=request.headers.get('x-device-key','')
    if len(key)<32: raise HTTPException(401,'Missing device key')
    device=db.scalar(select(IoTDevice).where(IoTDevice.token_hash==token_digest(key)))
    if not device: raise HTTPException(401,'Unknown device key')
    device_gh=db.get(Greenhouse,device.greenhouse_id)
    if not device_gh: raise HTTPException(403,'Device greenhouse does not exist')
    check_greenhouse_mode(device_gh,'real')
    if len({z.id for z in body.zones})!=len(body.zones): raise HTTPException(422,'Duplicate zone IDs')
    count=0
    for zi, incoming_zone in enumerate(body.zones):
        if len({p.id for p in incoming_zone.plots})!=len(incoming_zone.plots): raise HTTPException(422,'Duplicate plot IDs')
        zone=db.scalar(select(Zone).where(Zone.greenhouse_id==device.greenhouse_id,Zone.external_id==incoming_zone.id))
        if zone is None:
            zone=Zone(greenhouse_id=device.greenhouse_id,external_id=incoming_zone.id,name=incoming_zone.name)
            db.add(zone);db.flush()
        zone.name=incoming_zone.name;zone.display_order=zi
        for pi, incoming_plot in enumerate(incoming_zone.plots):
            plot=db.scalar(select(Plot).where(Plot.zone_id==zone.id,Plot.external_id==incoming_plot.id))
            if plot is None:
                plot=Plot(zone_id=zone.id,external_id=incoming_plot.id,name=incoming_plot.name)
                db.add(plot);db.flush()
            plot.name=incoming_plot.name;plot.display_order=pi
            for metric in incoming_plot.metrics:
                db.add(PlotMeasurement(device_id=device.id,plot_id=plot.id,metric=metric.metric,value=metric.value,unit=metric.unit))
                count+=1
    device.last_seen_at=datetime.now(timezone.utc)
    db.commit()
    return {'ok':True,'greenhouse_id':device.greenhouse_id,'measurements_saved':count}

class DeviceDynamicTelemetryInput(BaseModel):
    zone_id: str = Field(min_length=1, max_length=80, pattern=r'^[A-Za-z0-9_-]+$')
    plot_id: str = Field(min_length=1, max_length=80, pattern=r'^[A-Za-z0-9_-]+$')
    metrics: dict[str, float] = Field(min_length=1, max_length=24)

@app.post('/api/device/telemetry')
async def device_telemetry(request:Request, db:Session=Depends(db_session)):
    key=request.headers.get('x-device-key','')
    if len(key)<32: raise HTTPException(401,'Missing device key')
    device=db.scalar(select(IoTDevice).where(IoTDevice.token_hash==token_digest(key)))
    if device is None: raise HTTPException(401,'Unknown device key')
    gh=db.get(Greenhouse,device.greenhouse_id)
    check_greenhouse_mode(gh,'real')

    raw_payload = await request.json()
    if not isinstance(raw_payload, dict):
        raise HTTPException(422, 'Expected JSON object')

    # Split out any Plug-and-Play unknown sensor keys so core Telemetry v1 validation stays strict
    raw_metrics = raw_payload.get('metrics')
    dynamic_extras: dict[str, float] = {}
    core_metrics: dict = {}
    if isinstance(raw_metrics, dict):
        for m_name, m_val in raw_metrics.items():
            if m_name in TELEMETRY_V1_METRICS:
                core_metrics[m_name] = m_val
            elif isinstance(m_val, (int, float)):
                dynamic_extras[m_name] = float(m_val)
            elif isinstance(m_val, dict) and m_val.get('quality', 'OK') == 'OK' and isinstance(m_val.get('value'), (int, float)):
                dynamic_extras[m_name] = float(m_val['value'])

    extra_field = raw_payload.get('extra_metrics')
    if isinstance(extra_field, dict):
        for m_name, m_val in extra_field.items():
            if isinstance(m_val, (int, float)):
                dynamic_extras[m_name] = float(m_val)

    clean_payload = {k: v for k, v in raw_payload.items() if k != 'extra_metrics'}
    result = {'ok': True, 'measurements_saved': 0}
    if core_metrics or not dynamic_extras:
        clean_payload['metrics'] = core_metrics if core_metrics else raw_metrics
        try:
            validated = Telemetry.model_validate(clean_payload)
        except Exception as exc:
            raise HTTPException(422, str(exc)) from exc
        result = save_telemetry(db, device, validated)
        z_ext, p_ext = validated.zone_id, validated.plot_id
    else:
        z_ext = str(raw_payload.get('zone_id') or 'zone-1').strip()
        p_ext = str(raw_payload.get('plot_id') or '01').strip()

    if dynamic_extras:
        discovered_list = []
        for d_key, d_val in dynamic_extras.items():
            reg, is_new = register_or_discover_sensor(
                db, gh, z_ext, p_ext, d_key, d_val, device=device
            )
            discovered_list.append({'metric_key': d_key, 'newly_discovered': is_new})
        db.commit()
        result['auto_discovered_sensors'] = discovered_list

    # Run closed-loop Auto-Pilot Hysteresis check on incoming real hardware telemetry
    st = db.scalar(
        select(SimulationState).where(
            SimulationState.greenhouse_id == gh.id,
            SimulationState.zone_id == z_ext,
            SimulationState.plot_id == p_ext,
        )
    )
    if st and st.auto_pilot_enabled:
        evaluate_hysteresis_control(db, gh, None, z_ext, p_ext)
        db.commit()

    return result

@app.post('/api/device/telemetry-dynamic')
def device_telemetry_dynamic(body:DeviceDynamicTelemetryInput, request:Request, db:Session=Depends(db_session)):
    key=request.headers.get('x-device-key','')
    if len(key)<32: raise HTTPException(401,'Missing device key')
    device=db.scalar(select(IoTDevice).where(IoTDevice.token_hash==token_digest(key)))
    if device is None: raise HTTPException(401,'Unknown device key')
    gh=db.get(Greenhouse,device.greenhouse_id)
    check_greenhouse_mode(gh,'real')
    zone=db.scalar(select(Zone).where(Zone.greenhouse_id==gh.id,Zone.external_id==body.zone_id))
    if zone is None:
        zone=Zone(greenhouse_id=gh.id,external_id=body.zone_id,name=body.zone_id)
        db.add(zone);db.flush()
    plot=db.scalar(select(Plot).where(Plot.zone_id==zone.id,Plot.external_id==body.plot_id))
    if plot is None:
        plot=Plot(zone_id=zone.id,external_id=body.plot_id,name=body.plot_id)
        db.add(plot);db.flush()
    discovered=[]
    for m_key,val in body.metrics.items():
        reg,is_new=register_or_discover_sensor(db,gh,body.zone_id,body.plot_id,m_key,float(val),device=device)
        discovered.append({'metric_key':m_key,'newly_discovered':is_new,'unit':reg.unit if reg else ''})
    db.commit()
    return {'ok':True,'greenhouse_id':gh.id,'zone_id':body.zone_id,'plot_id':body.plot_id,'sensors':discovered}

# Presentation-only freshness settings; not a device-heartbeat or broker timeout.
DEFAULT_REAL_FRESHNESS_SECONDS = 45
MIN_REAL_FRESHNESS_SECONDS = 30
MAX_REAL_FRESHNESS_SECONDS = 7200

class RealFreshnessInput(BaseModel):
    freshness_seconds: int = Field(ge=MIN_REAL_FRESHNESS_SECONDS, le=MAX_REAL_FRESHNESS_SECONDS)

def real_freshness_seconds(db: Session, greenhouse_id: int) -> int:
    row = db.get(RealTelemetryDisplayConfig, greenhouse_id)
    return row.freshness_seconds if row is not None else DEFAULT_REAL_FRESHNESS_SECONDS

@app.get('/api/greenhouses/{greenhouse_id}/telemetry/freshness')
def get_real_freshness(greenhouse_id: int, user: User=Depends(current_user), db: Session=Depends(db_session)):
    check_greenhouse_mode(owned_greenhouse(greenhouse_id, user, db), 'real')
    return {'freshness_seconds': real_freshness_seconds(db, greenhouse_id),
            'minimum': MIN_REAL_FRESHNESS_SECONDS, 'maximum': MAX_REAL_FRESHNESS_SECONDS}

@app.put('/api/greenhouses/{greenhouse_id}/telemetry/freshness')
def put_real_freshness(greenhouse_id: int, body: RealFreshnessInput,
                       user: User=Depends(current_user), db: Session=Depends(db_session)):
    check_greenhouse_mode(owned_greenhouse(greenhouse_id, user, db), 'real')
    row = db.get(RealTelemetryDisplayConfig, greenhouse_id)
    if row is None:
        row = RealTelemetryDisplayConfig(greenhouse_id=greenhouse_id,
                                         freshness_seconds=body.freshness_seconds)
        db.add(row)
    else:
        row.freshness_seconds = body.freshness_seconds
    db.commit()
    return {'freshness_seconds': row.freshness_seconds}

@app.get('/api/greenhouses/{greenhouse_id}/telemetry/latest')
def latest_telemetry(greenhouse_id:int, user:User=Depends(current_user), db:Session=Depends(db_session)):
    """Newest measurement EVENT wins, including quality failures; never mix greenhouses."""
    from gateway import profile_for, evaluate, describe_threshold, plot_health_status
    check_greenhouse_mode(owned_greenhouse(greenhouse_id,user,db),'real')
    devices=db.scalars(select(IoTDevice).where(IoTDevice.greenhouse_id==greenhouse_id)).all()
    now=datetime.now(timezone.utc)
    freshness_limit=real_freshness_seconds(db,greenhouse_id)
    disconnected_after=max(180,freshness_limit*3)
    def aware(ts):return ts.replace(tzinfo=timezone.utc) if ts and ts.tzinfo is None else ts
    result={}
    for dev in devices:
        seen=aware(dev.last_seen_at)
        age=(now-seen).total_seconds() if seen else None
        result[dev.id]={'hardware_id':dev.hardware_id,'last_seen_at':seen.isoformat() if seen else None,
                        'status':'never_seen' if age is None else ('online' if age<=freshness_limit else 'disconnected' if age>disconnected_after else 'stale')}
    device_ids=set(result)
    found={}
    if device_ids:
        events=db.scalars(select(SensorQualityEvent).where(SensorQualityEvent.device_id.in_(device_ids))
             .order_by(SensorQualityEvent.recorded_at.desc(),SensorQualityEvent.id.desc()).limit(10000)).all()
        for e in events:
            plot=db.get(Plot,e.plot_id)
            zone=db.get(Zone,plot.zone_id) if plot else None
            if not zone or zone.greenhouse_id!=greenhouse_id:continue
            k=(e.device_id,zone.external_id,plot.external_id,e.metric)
            if k not in found:found[k]=e
        # Backward compatibility with historic valid readings predating quality-event persistence.
        old=db.scalars(select(PlotMeasurement).where(PlotMeasurement.device_id.in_(device_ids))
            .order_by(PlotMeasurement.recorded_at.desc(),PlotMeasurement.id.desc()).limit(10000)).all()
        for r in old:
            plot=db.get(Plot,r.plot_id)
            zone=db.get(Zone,plot.zone_id) if plot else None
            if not zone or zone.greenhouse_id!=greenhouse_id:continue
            k=(r.device_id,zone.external_id,plot.external_id,r.metric)
            if k not in found or aware(r.recorded_at)>aware(found[k].recorded_at):found[k]=r
    profiles=profile_for(db,greenhouse_id,'real')
    overrides=load_plot_overrides(db,greenhouse_id)
    dyn_label_map={r.metric_key:(r.display_name,r.unit) for r in db.scalars(select(SensorRegistry).where(SensorRegistry.greenhouse_id==greenhouse_id)).all()}
    measurements=[];plots={};seen_zp_metric=set()
    for (device_id,zone_id,plot_id,metric),reading in found.items():
        seen_zp_metric.add((zone_id,plot_id,metric))
        ts=aware(reading.recorded_at);age=(now-ts).total_seconds()
        device_state=result[device_id]['status']
        quality=reading.quality
        if quality=='INVALID':status='invalid'
        elif quality=='MISSING':status='missing'
        elif device_state=='disconnected':status='disconnected'
        elif not -300<=age<=freshness_limit:status='stale'
        else:status='fresh'
        valid=status=='fresh' and quality=='OK'
        value=reading.value if valid else None
        eff_prof=effective_profile(profiles,overrides,zone_id,plot_id,metric)
        classification=evaluate(value,eff_prof) if valid else 'unknown'
        reason=({'invalid':'Invalid sensor event','missing':'Missing sensor event',
                 'stale':'Stale reading','disconnected':'Device disconnected'}
                .get(status,describe_threshold(value,eff_prof,classification,reading.unit)))
        lbl=dyn_label_map.get(metric,(None,''))[0]
        item={'zone_id':zone_id,'plot_id':plot_id,'metric':metric,'value':value,
            'unit':reading.unit,'quality':quality,'provenance':reading.provenance,'timestamp':ts.isoformat(),
            'status':status,'classification':classification,'reason':reason,'device_id':result[device_id]['hardware_id']}
        if lbl:item['label']=lbl
        measurements.append(item)
        identity=(zone_id,plot_id)
        plots.setdefault(identity,[]).append((status,classification,reason))

    # Also surface DynamicSensorReadings on Real Greenhouses even before an IoTDevice is paired
    dyn_rows=db.scalars(select(DynamicSensorReading).where(DynamicSensorReading.greenhouse_id==greenhouse_id)
        .order_by(DynamicSensorReading.recorded_at.desc(),DynamicSensorReading.id.desc()).limit(500)).all()
    for dr in dyn_rows:
        z_id,p_id=dr.zone_id or 'zone-1',dr.plot_id or '01'
        if (z_id,p_id,dr.metric_key) in seen_zp_metric:continue
        seen_zp_metric.add((z_id,p_id,dr.metric_key))
        ts=aware(dr.recorded_at);age=(now-ts).total_seconds()
        status='fresh' if -300<=age<=max(freshness_limit,300) else 'stale'
        val=dr.value if status=='fresh' else None
        eff_prof=effective_profile(profiles,overrides,z_id,p_id,dr.metric_key)
        classification=evaluate(val,eff_prof) if status=='fresh' else 'unknown'
        lbl,u_str=dyn_label_map.get(dr.metric_key,(dr.metric_key,''))
        reason=describe_threshold(val,eff_prof,classification,u_str) if status=='fresh' else 'Stale reading'
        measurements.append({'zone_id':z_id,'plot_id':p_id,'metric':dr.metric_key,'label':lbl,'value':val,
            'unit':u_str,'quality':'OK','provenance':'REAL','timestamp':ts.isoformat(),
            'status':status,'classification':classification,'reason':reason,'device_id':'DYNAMIC-NODE'})
        plots.setdefault((z_id,p_id),[]).append((status,classification,reason))
    plot_statuses=[]
    for (zone_id,plot_id),states in plots.items():
        overall=plot_health_status([(status,health) for status,health,_ in states])
        plot_statuses.append({'zone_id':zone_id,'plot_id':plot_id,'status':overall,
                              'reason':next((reason for status,st,reason in states if status!='fresh'),'Unconfigured / unavailable sensor')})
    return {'source':'real','devices':list(result.values()),'measurements':measurements,
            'plot_statuses':plot_statuses,'freshness_seconds':freshness_limit}

from analytics_api import make_router
app.include_router(make_router(current_user))
app.include_router(make_gateway_router(current_user))
app.include_router(make_growth_router(current_user))
app.include_router(make_operations_router(current_user))
app.include_router(make_health_router(current_user))
app.include_router(make_virtual_router(current_user))
app.include_router(make_vision_router(current_user))
app.include_router(make_assistant_router(current_user))
app.include_router(make_sim_router(current_user))
app.include_router(make_edge_vision_router(current_user))


@app.on_event('startup')
def _start_autopilot_worker():
    start_auto_control_background_loop(3.0)

@app.post('/api/device/command-feedback')
def command_feedback(body:Feedback, request:Request, db:Session=Depends(db_session)):
    if body.schema_version != 1 or body.status not in ('acknowledged','applied','failed') or body.timestamp.tzinfo is None:
        raise HTTPException(422,'Invalid feedback schema/status/timestamp')
    from datetime import timedelta
    if abs((datetime.now(timezone.utc)-body.timestamp).total_seconds()) > 300:
        raise HTTPException(422,'Feedback timestamp outside accepted window')
    key=request.headers.get('x-device-key','')
    if len(key)<32:raise HTTPException(401,'Missing device key')
    device=db.scalar(select(IoTDevice).where(IoTDevice.token_hash==token_digest(key)))
    if not device or device.hardware_id!=body.device_id:raise HTTPException(403,'Device authentication failed')
    result=apply_feedback(db,device,body)
    db.add(MqttEvent(greenhouse_id=device.greenhouse_id,device_id=device.id,
       direction='RX',topic=f'agri/v1/devices/{device.hardware_id}/ack',
       event_type='command_ack',qos=1,message_id=body.command_id,
       processing_status=result['status'],source='SIMULATED' if device.hardware_id.startswith('ESP32-SIM-') else 'REAL',
       payload={'actuator_key':body.actuator_key,'status':body.status,'reported_state':body.reported_state}))
    db.commit()
    return result

@app.post('/api/device/adapter-event')
def report_adapter_event(body:AdapterEvent,request:Request,db:Session=Depends(db_session)):
    # Store a sanitized adapter validation rejection, never the raw payload.
    if body.event_type not in ('sensor_telemetry','command_ack','reported_actuator_state'):
        raise HTTPException(422,'Invalid event type')
    if body.status not in ('rejected','validation_error'):
        raise HTTPException(422,'Invalid processing status')
    key=request.headers.get('x-device-key','')
    if len(key)<32:raise HTTPException(401,'Missing device key')
    dev=db.scalar(select(IoTDevice).where(IoTDevice.token_hash==token_digest(key)))
    if dev is None or dev.hardware_id!=body.device_id:
        raise HTTPException(403,'Device identity mismatch')
    if body.topic not in [f'agri/v1/devices/{dev.hardware_id}/{t}' for t in ('telemetry','ack','state')]:
        raise HTTPException(422,'Topic not owned by device')
    db.add(MqttEvent(greenhouse_id=dev.greenhouse_id,device_id=dev.id,direction='RX',
        topic=body.topic,event_type=body.event_type,processing_status=body.status,
        error=body.error,source='SIMULATED' if dev.hardware_id.startswith('ESP32-SIM-') else 'REAL'))
    db.commit()
    return {'ok':True}

@app.post('/api/device/state-report')
def device_state_report(body:StateReport,request:Request,db:Session=Depends(db_session)):
    from operations_service import ACTIONS
    if body.schema_version != 1 or body.timestamp.tzinfo is None:
        raise HTTPException(422,'Invalid device state schema')
    if abs((datetime.now(timezone.utc)-body.timestamp).total_seconds())>300:
        raise HTTPException(422,'Device state timestamp outside window')
    key=request.headers.get('x-device-key','')
    if len(key)<32:raise HTTPException(401,'Missing device key')
    device=db.scalar(select(IoTDevice).where(IoTDevice.token_hash==token_digest(key)))
    if not device or body.device_id!=device.hardware_id:raise HTTPException(403,'Device identity mismatch')
    actuator=db.scalar(select(Actuator).where(Actuator.device_id==device.id,
                         Actuator.actuator_key==body.actuator_key))
    if not actuator or body.reported_state not in ACTIONS[actuator.kind]:
        raise HTTPException(422,'Unregistered actuator or invalid state')
    incoming=body.timestamp.astimezone(timezone.utc)
    old=actuator.reported_at
    if old and old.tzinfo is None:old=old.replace(tzinfo=timezone.utc)
    if old and incoming<old:return {'status':'out_of_order','updated':False}
    actuator.reported_state=body.reported_state
    actuator.reported_at=incoming
    device.last_seen_at=datetime.now(timezone.utc)
    db.add(MqttEvent(greenhouse_id=device.greenhouse_id,device_id=device.id,direction='RX',
        topic=f'agri/v1/devices/{device.hardware_id}/state',event_type='reported_actuator_state',qos=1,
        message_id=body.last_command_id,source='SIMULATED' if device.hardware_id.startswith('ESP32-SIM-') else 'REAL',
        processing_status='accepted',payload={'actuator_key':body.actuator_key,
        'reported_state':body.reported_state,'reason':body.reason}))
    db.commit()
    return {'status':'accepted','updated':True}

@app.get('/api/notifications/summary')
def notifications_summary(user:User=Depends(current_user),db:Session=Depends(db_session)):
    from sqlalchemy import func
    count=db.scalar(select(func.count(Alert.id)).join(Greenhouse,Greenhouse.id==Alert.greenhouse_id)
        .where(Greenhouse.owner_id==user.id,Alert.read_at.is_(None),Alert.lifecycle!='resolved'))
    return {'unread':count or 0}

@app.get('/api/health')
def health():return {'status':'ok'}
# Keep webpage routes separate from the database and MQTT API.
from page_routes import router as website_router
app.include_router(website_router)
