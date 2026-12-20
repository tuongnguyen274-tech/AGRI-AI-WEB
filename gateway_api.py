"""Owner-scoped gateway simulator and threshold APIs."""
from datetime import datetime,timezone
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel,Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from database import Greenhouse,db_session
from gateway import GatewayConfig,GatewayWorkerStatus,MonitoringProfile,METRICS,generate_gateway,profile_for,rollup_closed_days,evaluate,describe_threshold,plot_health_status
from llm_services import sync_actuator_hysteresis_rules
from sim_models import PlotThresholdOverride,SensorRegistry,effective_profile,load_plot_overrides

class Range(BaseModel):
 minimum:float
 maximum:float
class SimulatorUpdate(BaseModel):
 enabled:bool=False
 interval_seconds:int=Field(default=60,ge=5,le=3600)
 ranges:dict[str,Range]
class Threshold(BaseModel):
 warning_min:float|None=None
 warning_max:float|None=None
 critical_min:float|None=None
 critical_max:float|None=None
class ThresholdUpdate(BaseModel):
 mode:str
 metrics:dict[str,Threshold]
 apply_to_all:bool=False

def make_gateway_router(get_user):
 router=APIRouter(prefix='/api/greenhouses/{greenhouse_id}')
 def owner(gh,user,db):
  g=db.scalar(select(Greenhouse).where(Greenhouse.id==gh,Greenhouse.owner_id==user.id))
  if not g:raise HTTPException(404,'Greenhouse not found')
  return g
 def only_simulator(g):
  if not g.is_simulator:raise HTTPException(403,'Not a simulator greenhouse')
 def correct_mode(g,mode):
  if mode!=('dummy' if g.is_simulator else 'real'):
   raise HTTPException(403,'Threshold mode does not match greenhouse type')
 @router.get('/gateway')
 def read_gateway(greenhouse_id:int,user=Depends(get_user),db:Session=Depends(db_session)):
  only_simulator(owner(greenhouse_id,user,db))
  c=db.get(GatewayConfig,greenhouse_id)
  worker=db.get(GatewayWorkerStatus,1)
  heartbeat=worker.heartbeat_at if worker else None
  if heartbeat and heartbeat.tzinfo is None:heartbeat=heartbeat.replace(tzinfo=timezone.utc)
  healthy=bool(heartbeat and 0 <= (datetime.now(timezone.utc)-heartbeat).total_seconds() <= 15)
  return {'worker_healthy':healthy,'worker_last_seen_at':heartbeat.isoformat() if heartbeat else None,
          'enabled':bool(c.enabled) if c else False,'interval_seconds':c.interval_seconds if c else 60,
          'ranges':c.ranges if c else {k:list(v[3]) for k,v in METRICS.items()},
          'last_generated_at':c.last_generated_at.isoformat() if c and c.last_generated_at else None,
          'is_simulated':True}
 @router.put('/gateway')
 def set_gateway(greenhouse_id:int,body:SimulatorUpdate,user=Depends(get_user),db:Session=Depends(db_session)):
  only_simulator(owner(greenhouse_id,user,db))
  if set(body.ranges)!=set(METRICS):raise HTTPException(422,'Include exactly the supported metrics')
  result={}
  for key,r in body.ranges.items():
   physical=METRICS[key][2]
   if r.minimum>=r.maximum:raise HTTPException(422,f'{key}: min must be below max')
   if physical and not(physical[0]<=r.minimum<r.maximum<=physical[1]):raise HTTPException(422,f'{key}: outside supported test limits')
   if key=='air_quality' and not(0<=r.minimum<r.maximum<=4095):raise HTTPException(422,'MQ135 ADC must be 0..4095')
   result[key]=[r.minimum,r.maximum]
  c=db.get(GatewayConfig,greenhouse_id)
  if c is None:c=GatewayConfig(greenhouse_id=greenhouse_id);db.add(c)
  c.enabled=body.enabled;c.interval_seconds=body.interval_seconds;c.ranges=result
  db.commit()
  return read_gateway(greenhouse_id,user,db)
 @router.post('/gateway/sample')
 def sample(greenhouse_id:int,user=Depends(get_user),db:Session=Depends(db_session)):
  only_simulator(owner(greenhouse_id,user,db))
  c=db.get(GatewayConfig,greenhouse_id)
  if c is None or not c.enabled:raise HTTPException(409,'Enable gateway simulator first')
  # Serialize manual sample generation with background worker (no overlapping batches).
  c=db.scalar(select(GatewayConfig).where(GatewayConfig.greenhouse_id==greenhouse_id).with_for_update())
  if c is None or not c.enabled:raise HTTPException(409,'Enable gateway simulator first')
  return {'saved':generate_gateway(db,greenhouse_id),'source':'SIMULATED'}
 @router.get('/gateway/latest')
 def latest_gateway(greenhouse_id:int,user=Depends(get_user),db:Session=Depends(db_session)):
  from dummy_database import GatewayReading
  from datetime import datetime,timezone
  only_simulator(owner(greenhouse_id,user,db))
  cfg=db.get(GatewayConfig,greenhouse_id)
  maximum_age=max(45,(cfg.interval_seconds*3 if cfg else 45))
  profiles=profile_for(db,greenhouse_id,'dummy')
  overrides=load_plot_overrides(db,greenhouse_id)
  dyn_map={r.metric_key:(r.display_name,r.unit) for r in db.scalars(select(SensorRegistry).where(SensorRegistry.greenhouse_id==greenhouse_id)).all()}
  rows=db.scalars(select(GatewayReading).where(GatewayReading.greenhouse_id==greenhouse_id)
     .order_by(GatewayReading.recorded_at.desc(),GatewayReading.id.desc()).limit(10000)).all()
  seen=set();readings=[];status_by_plot={};now=datetime.now(timezone.utc)
  for r in rows:
   key=(r.zone_id,r.plot_id,r.metric)
   if key in seen:continue
   seen.add(key)
   ts=r.recorded_at if r.recorded_at.tzinfo else r.recorded_at.replace(tzinfo=timezone.utc)
   freshness='fresh' if 0<=(now-ts).total_seconds()<=maximum_age else 'stale'
   eff_prof=effective_profile(profiles,overrides,r.zone_id,r.plot_id,r.metric)
   classification=evaluate(r.value,eff_prof) if freshness=='fresh' else 'unknown'
   unit_str=METRICS[r.metric][1] if r.metric in METRICS else dyn_map.get(r.metric,('',''))[1]
   label_str=METRICS[r.metric][0] if r.metric in METRICS else dyn_map.get(r.metric,(r.metric,''))[0]
   reason=(describe_threshold(r.value,eff_prof,classification,unit_str) if freshness=='fresh' else 'Stale')
   readings.append({'zone_id':r.zone_id,'plot_id':r.plot_id,'metric':r.metric,'label':label_str,'value':r.value if freshness=='fresh' else None,
                    'unit':unit_str, 'status':freshness,
                    'classification':classification,'reason':reason,'timestamp':ts.isoformat(),'provenance':'SIMULATED'})
   status_by_plot.setdefault((r.zone_id,r.plot_id),[]).append((freshness,classification))
  statuses=[]
  for (z,p),states in status_by_plot.items():
   classification=plot_health_status(states)
   reason='Configured greenhouse thresholds' if classification!='unknown' else 'No fresh classified readings'
   statuses.append({'zone_id':z,'plot_id':p,'status':classification,'reason':reason})
  return {'source':'dummy','is_demo':True,'measurements':readings,
          'plot_statuses':statuses,'freshness_seconds':maximum_age,
          'color_mode':'configured_thresholds'}
 @router.get('/thresholds')
 def thresholds(greenhouse_id:int,mode:str='real',user=Depends(get_user),db:Session=Depends(db_session)):
  g=owner(greenhouse_id,user,db)
  correct_mode(g,mode)
  if mode not in ('dummy','real'):raise HTTPException(422,'Invalid mode')
  current=profile_for(db,greenhouse_id,mode)
  dyn_regs=db.scalars(select(SensorRegistry).where(SensorRegistry.greenhouse_id==greenhouse_id).order_by(SensorRegistry.id.asc())).all()
  uniq_dyn={}
  for r in dyn_regs:
   if r.metric_key not in METRICS and r.metric_key not in uniq_dyn:
    uniq_dyn[r.metric_key]=r
  all_keys=list(METRICS.keys())+list(uniq_dyn.keys())
  return {'greenhouse_id':greenhouse_id,'mode':mode,
   'metrics':{k:{key:getattr(current[k],key) if k in current else None for key in ('warning_min','warning_max','critical_min','critical_max')} for k in all_keys},
   'dynamic_sensors':[{'key':r.metric_key,'name':r.display_name,'unit':r.unit} for r in uniq_dyn.values()]}
 @router.put('/thresholds')
 def set_thresholds(greenhouse_id:int,body:ThresholdUpdate,user=Depends(get_user),db:Session=Depends(db_session)):
  g=owner(greenhouse_id,user,db)
  correct_mode(g,body.mode)
  dyn_keys={r.metric_key for r in db.scalars(select(SensorRegistry).where(SensorRegistry.greenhouse_id==greenhouse_id)).all()}
  allowed_keys=set(METRICS)|dyn_keys
  if body.mode not in ('real','dummy') or not set(METRICS).issubset(set(body.metrics)) or not set(body.metrics).issubset(allowed_keys):
   raise HTTPException(422,'Invalid mode or metric list')
  for key,t in body.metrics.items():
   a,b,c,d=t.warning_min,t.warning_max,t.critical_min,t.critical_max
   if a is not None and b is not None and a>=b:raise HTTPException(422,f'{key}: invalid warning range')
   if c is not None and a is not None and c>a:raise HTTPException(422,f'{key}: critical lower > warning lower')
   if d is not None and b is not None and d<b:raise HTTPException(422,f'{key}: critical upper < warning upper')
  ids=(db.scalars(select(Greenhouse.id).where(Greenhouse.owner_id==user.id,Greenhouse.is_simulator.is_(g.is_simulator))).all() if body.apply_to_all else [greenhouse_id])
  for gh in ids:
   db.query(PlotThresholdOverride).filter(PlotThresholdOverride.greenhouse_id==gh).delete()
   current=profile_for(db,gh,body.mode)
   for metric,t in body.metrics.items():
    p=current.get(metric)
    if p is None:p=MonitoringProfile(greenhouse_id=gh,mode=body.mode,metric=metric);db.add(p)
    for field,value in t.model_dump().items():setattr(p,field,value)
    for reg in db.scalars(select(SensorRegistry).where(SensorRegistry.greenhouse_id==gh,SensorRegistry.metric_key==metric)).all():
     reg.min_threshold=t.warning_min
     reg.max_threshold=t.warning_max
    if body.mode=='real' and t.warning_min is not None and t.warning_max is not None and t.warning_max>t.warning_min:
     sync_actuator_hysteresis_rules(db,gh,metric,float(t.warning_min),float(t.warning_max))
  db.commit()
  return {'updated_greenhouses':ids,'mode':body.mode}
 return router
