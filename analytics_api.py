"""30-day owner-scoped analytics: finalized daily averages + provisional current day.

Every point uses Asia/Ho_Chi_Minh local date. Daily averages are per plot first,
then equally averaged across plots in selected zone/greenhouse.
No synthetic backfill: missing days are null, no cross-greenhouse mixing.
"""
from collections import defaultdict
from datetime import datetime,timedelta,timezone
from sqlalchemy import select
from sqlalchemy.orm import Session
from fastapi import APIRouter,Depends,HTTPException
from database import Greenhouse,Zone,Plot,PlotMeasurement,SensorQualityEvent,db_session
from dummy_database import DummyLayout
from gateway import METRICS,GatewayReading,DailyAverage,LOCAL,local_day,bounds,profile_for,evaluate,rollup_closed_days
from sim_models import SensorRegistry,DynamicSensorReading,effective_profile,load_plot_overrides

def make_router(get_user):
 router=APIRouter(prefix='/api/greenhouses/{greenhouse_id}')
 def plots_for(gh,mode,db):
  if mode=='dummy':
   layout=db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id==gh))
   return [{'zone_id':z['id'],'zone_name':z['name'],'plot_id':p['id'],'plot_name':p['name'],'db_id':None}
           for z in (layout.zones if layout else []) for p in z.get('plots',[])]
  zones=db.scalars(select(Zone).where(Zone.greenhouse_id==gh).order_by(Zone.display_order,Zone.id)).all()
  return [{'zone_id':z.external_id,'zone_name':z.name,'plot_id':p.external_id,'plot_name':p.name,'db_id':p.id}
    for z in zones for p in db.scalars(select(Plot).where(Plot.zone_id==z.id).order_by(Plot.display_order,Plot.id)).all()]
 def verify(gh,user,db,mode):
  if mode not in ('dummy','real'):raise HTTPException(422,'Invalid monitoring mode')
  g=db.scalar(select(Greenhouse).where(Greenhouse.id==gh,Greenhouse.owner_id==user.id))
  if g is None:raise HTTPException(404,'Greenhouse not found')
  if mode!=('dummy' if g.is_simulator else 'real'):
   raise HTTPException(403,'The data source is fixed for this greenhouse')
 def select_plots(gh,user,db,mode,scope,zone_id,plot_id):
  verify(gh,user,db,mode)
  if scope not in ('greenhouse','zone','plot'):raise HTTPException(422,'Invalid scope')
  available=plots_for(gh,mode,db)
  selected=[p for p in available if scope=='greenhouse' or (p['zone_id']==zone_id and (scope=='zone' or p['plot_id']==plot_id))]
  if scope!='greenhouse' and not selected:raise HTTPException(404,'Zone or plot not found')
  return selected
 @router.get('/analytics/scopes')
 def scopes(greenhouse_id:int,mode:str='dummy',user=Depends(get_user),db:Session=Depends(db_session)):
  verify(greenhouse_id,user,db,mode)
  plots=plots_for(greenhouse_id,mode,db)
  zones={p['zone_id']:p['zone_name'] for p in plots}
  dyn_regs=db.scalars(select(SensorRegistry).where(SensorRegistry.greenhouse_id==greenhouse_id).order_by(SensorRegistry.id.asc())).all()
  metric_list=[{'id':k,'label':v[0],'unit':v[1]} for k,v in METRICS.items()]
  seen_dyn=set()
  for reg in dyn_regs:
   if reg.metric_key not in METRICS and reg.metric_key not in seen_dyn:
    seen_dyn.add(reg.metric_key)
    metric_list.append({'id':reg.metric_key,'label':f'{reg.display_name} (AI)','unit':reg.unit})
  return {'mode':mode,'is_demo':mode=='dummy','zones':[{'id':k,'name':v} for k,v in zones.items()],
  'plots':[{'zone_id':p['zone_id'],'zone_name':p['zone_name'],'id':p['plot_id'],'name':p['plot_name']} for p in plots],
  'metrics':metric_list}
 @router.get('/analytics/history')
 def history(greenhouse_id:int,mode:str='dummy',scope:str='greenhouse',zone_id:str='',plot_id:str='',days:int=30,user=Depends(get_user),db:Session=Depends(db_session)):
  if days!=30:raise HTTPException(422,'Exactly 30 days supported')
  plots=select_plots(greenhouse_id,user,db,mode,scope,zone_id,plot_id)
  # Persist only completed local calendar days. Today's value is computed live and never archived early.
  rollup_closed_days(db,greenhouse_id)
  today=local_day();begin=today-timedelta(days=29)
  keys={(p['zone_id'],p['plot_id']) for p in plots}
  daily=defaultdict(dict)
  past=db.scalars(select(DailyAverage).where(DailyAverage.greenhouse_id==greenhouse_id,DailyAverage.mode==mode,
    DailyAverage.day>=begin,DailyAverage.day<today)).all()
  for r in past:
   if (r.zone_id,r.plot_id) in keys and r.metric in METRICS:daily[(r.zone_id,r.plot_id),r.metric][r.day.isoformat()]=r.mean
  start,end=bounds(today)
  todays=defaultdict(list)
  if mode=='dummy':
   rows=db.scalars(select(GatewayReading).where(GatewayReading.greenhouse_id==greenhouse_id,
    GatewayReading.recorded_at>=start,GatewayReading.recorded_at<end)).all()
   for r in rows:
    if (r.zone_id,r.plot_id) in keys and r.metric in METRICS:todays[(r.zone_id,r.plot_id),r.metric].append(r.value)
  else:
   plot_ids={p['db_id']:(p['zone_id'],p['plot_id']) for p in plots}
   if plot_ids:
    rows=db.scalars(select(PlotMeasurement).where(PlotMeasurement.plot_id.in_(plot_ids),
       PlotMeasurement.recorded_at>=start,PlotMeasurement.recorded_at<end,PlotMeasurement.quality=='OK')).all()
    for r in rows:
     if r.metric in METRICS:todays[(plot_ids[r.plot_id]),r.metric].append(r.value)
  for key,values in todays.items():
   if values:daily[key][today.isoformat()]=sum(values)/len(values)
  recent_quality={}
  if mode=='real':
   real_ids={p['db_id'] for p in plots}
   if real_ids:
    events=db.scalars(select(SensorQualityEvent).where(SensorQualityEvent.plot_id.in_(real_ids))
              .order_by(SensorQualityEvent.recorded_at.desc(),SensorQualityEvent.id.desc()).limit(10000)).all()
    # Never let an older valid reading hide the newest INVALID/MISSING event.
    for e in events:
     key=(e.plot_id,e.metric)
     if key not in recent_quality:recent_quality[key]=e
  profile=profile_for(db,greenhouse_id,mode)
  overrides=load_plot_overrides(db,greenhouse_id)
  dates=[(begin+timedelta(days=i)).isoformat() for i in range(30)]
  historical={};current={}
  for metric,(label,unit,limits,default_range) in METRICS.items():
   points=[]
   for day in dates:
    values=[daily.get((k,metric),{}).get(day) for k in keys]
    valid=[v for v in values if v is not None]
    points.append({'date':day,'value':round(sum(valid)/len(valid),3) if valid else None,'finalized':day!=today.isoformat()})
   historical[metric]=points
   val=points[-1]['value']
   quality='OK' if val is not None else 'NO_DATA'
   if mode=='real':
    active=[recent_quality.get((p['db_id'],metric)) for p in plots]
    failed=[e.quality for e in active if e is not None and e.quality in ('INVALID','MISSING')]
    if failed:
     quality=failed[0] if len(plots)==1 else 'PARTIAL'
     if len(plots)==1:val=None
   eff_m=effective_profile(profile,overrides,zone_id,plot_id,metric) if scope=='plot' else profile.get(metric)
   current[metric]={'value':val,'unit':unit,'recorded_day':today.isoformat() if val is not None else None,
    'status':'unknown' if quality in ('INVALID','MISSING','PARTIAL') else evaluate(val,eff_m),
    'quality':quality,'provisional':True}
  dyn_regs=db.scalars(select(SensorRegistry).where(SensorRegistry.greenhouse_id==greenhouse_id).order_by(SensorRegistry.id.asc())).all()
  if dyn_regs:
   uniq_dyn={}
   for r in dyn_regs:
    if r.metric_key not in METRICS and r.metric_key not in uniq_dyn:
     if scope=='greenhouse' or (r.zone_id,r.plot_id) in keys:
      uniq_dyn[r.metric_key]=r
   window_start,_=bounds(begin)
   _,window_end=bounds(today)
   dyn_rows=db.scalars(select(DynamicSensorReading).where(
    DynamicSensorReading.greenhouse_id==greenhouse_id,
    DynamicSensorReading.recorded_at>=window_start,
    DynamicSensorReading.recorded_at<window_end)).all()
   by_metric_day=defaultdict(list)
   for dr in dyn_rows:
    if scope!='greenhouse' and (dr.zone_id,dr.plot_id) not in keys:continue
    ts_utc=dr.recorded_at if dr.recorded_at.tzinfo else dr.recorded_at.replace(tzinfo=timezone.utc)
    d_iso=ts_utc.astimezone(LOCAL).date().isoformat()
    by_metric_day[(dr.metric_key,d_iso)].append(dr.value)
   for m_key,reg in uniq_dyn.items():
    pts=[]
    for day in dates:
     vals=by_metric_day.get((m_key,day),[])
     pts.append({'date':day,'value':round(sum(vals)/len(vals),3) if vals else None,'finalized':day!=today.isoformat()})
    historical[m_key]=pts
    val=pts[-1]['value']
    quality='OK' if val is not None else 'NO_DATA'
    eff_d=effective_profile(profile,overrides,zone_id,plot_id,m_key) if scope=='plot' else profile.get(m_key)
    current[m_key]={'value':val,'unit':reg.unit,'recorded_day':today.isoformat() if val is not None else None,
     'status':'unknown' if val is None else evaluate(val,eff_d),
     'quality':quality,'provisional':True,'auto_discovered':True,'label':reg.display_name}
  return {'source':mode,'is_demo':mode=='dummy','scope':scope,'zone_id':zone_id,'plot_id':plot_id,
   'days':30,'timezone':'Asia/Ho_Chi_Minh','plot_count':len(plots),'historical':historical,'current':current,
   'note':'29 completed local days from stored daily averages; today is a provisional mean from today-only samples. Missing dates are gaps. Simulator readings are SIMULATED.'}
 @router.get('/analytics/alerts')
 def alerts(greenhouse_id:int,mode:str='dummy',scope:str='greenhouse',zone_id:str='',plot_id:str='',user=Depends(get_user),db:Session=Depends(db_session)):
  info=history(greenhouse_id,mode,scope,zone_id,plot_id,30,user,db)
  profiles=profile_for(db,greenhouse_id,mode)
  events=[]
  for key,points in info['historical'].items():
   for point in points:
    state=evaluate(point['value'],profiles.get(key))
    if state in ('warning','critical'):
     events.append({'date':point['date'],'metric':key,'value':point['value'],'unit':METRICS[key][1],
      'level':state,'message':f'{METRICS[key][0]} outside configured {mode} threshold'})
  events.sort(key=lambda x:x['date'],reverse=True)
  return {'source':mode,'is_demo':mode=='dummy','scope':scope,'events':events[:100],
   'counts':{'critical':sum(e['level']=='critical' for e in events),'warning':sum(e['level']=='warning' for e in events)},
   'note':'Derived from daily means, not persistent event notifications; today is provisional.'}
 return router
