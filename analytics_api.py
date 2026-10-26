"""Read-only, owner-scoped greenhouse analytics endpoints.

Demo history is deterministic and virtual. It is never written to the real tables.
Real history comes from authenticated device ingestion into plot_measurements.
"""
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from database import Greenhouse, Zone, Plot, PlotMeasurement, db_session
from dummy_database import DummyLayout

METRICS = {
    'air_temperature': ('Air temperature', '°C', 18, 35),
    'air_humidity': ('Air humidity', '%', 40, 85),
    'soil_moisture': ('Soil moisture', '%', 25, 80),
    'light_lux': ('Light intensity', 'lux', 3000, 25000),
    'soil_temperature': ('Soil temperature', '°C', 16, 34),
    'ph': ('pH', '', 5.5, 7.5),
    'ec': ('Electrical conductivity', 'mS/cm', 0.8, 3.0),
    'air_quality': ('Air quality (MQ135 raw)', 'raw', None, None),
}
# These are demonstration thresholds, NOT crop-specific agricultural recommendations.
# MQ135 is kept unclassified until a calibrated measurement scale and limits are configured.

def make_router(get_user):
    router = APIRouter(prefix='/api/greenhouses/{greenhouse_id}')

    def owner(greenhouse_id, user, db):
        g=db.scalar(select(Greenhouse).where(Greenhouse.id==greenhouse_id, Greenhouse.owner_id==user.id))
        if not g: raise HTTPException(404, 'Greenhouse not found')
        return g

    def data(greenhouse_id, user, db, mode):
        owner(greenhouse_id,user,db)
        if mode not in ('dummy','real'): raise HTTPException(422,'mode must be dummy or real')
        plots=[]
        if mode=='dummy':
            fixture=db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id==greenhouse_id))
            for zone in (fixture.zones if fixture else []):
                for plot in zone.get('plots',[]):
                    plots.append({'zone_id':zone['id'],'zone_name':zone['name'],'plot_id':plot['id'],
                                  'plot_name':plot['name'],'metrics':plot.get('metrics',[]),'db_id':None})
        else:
            zones=db.scalars(select(Zone).where(Zone.greenhouse_id==greenhouse_id).order_by(Zone.display_order,Zone.id)).all()
            for zone in zones:
                for plot in db.scalars(select(Plot).where(Plot.zone_id==zone.id).order_by(Plot.display_order,Plot.id)).all():
                    plots.append({'zone_id':zone.external_id,'zone_name':zone.name,'plot_id':plot.external_id,
                                  'plot_name':plot.name,'metrics':[],'db_id':plot.id})
        return plots

    def series(plots, mode, days):
        # The graph has one sample per calendar day for the last 30 days including today.
        # This helps make zone / greenhouse daily averages comparable.
        start=datetime.now(timezone.utc).date()-timedelta(days=days-1)
        per_plot=defaultdict(lambda:defaultdict(lambda:defaultdict(list)))
        if mode=='dummy':
            for p in plots:
                identity=(p['zone_id'],p['plot_id'])
                for metric in p['metrics']:
                    code=metric['metric']
                    if code not in METRICS: continue
                    base=float(metric['value'])
                    for day_number in range(days):
                        day=start+timedelta(days=day_number)
                        wave=0.035*math.sin(day_number*.67+len(p['plot_id'])+len(code))
                        per_plot[identity][code][day.isoformat()].append(round(base*(1+wave),3))
        else:
            ids=[p['db_id'] for p in plots]
            if ids:
                begin=datetime.combine(start,datetime.min.time(),tzinfo=timezone.utc)
                # Bounded query: protects worker memory. Recent rows are preferred.
                with db_session_context() as db:
                    rows=db.scalars(select(PlotMeasurement).where(PlotMeasurement.plot_id.in_(ids),PlotMeasurement.recorded_at>=begin)
                                    .order_by(PlotMeasurement.recorded_at.desc()).limit(100000)).all()
                    by_id={p['db_id']:(p['zone_id'],p['plot_id']) for p in plots}
                    for r in rows:
                        if r.metric not in METRICS: continue
                        timestamp=r.recorded_at
                        if timestamp.tzinfo is None: timestamp=timestamp.replace(tzinfo=timezone.utc)
                        day=timestamp.astimezone(timezone.utc).date().isoformat()
                        per_plot[by_id[r.plot_id]][r.metric][day].append(r.value)
        return per_plot,start

    from contextlib import contextmanager
    @contextmanager
    def db_session_context():
        from database import SessionLocal
        with SessionLocal() as db: yield db

    @router.get('/analytics/scopes')
    def scopes(greenhouse_id:int,mode:str='dummy',user=Depends(get_user),db:Session=Depends(db_session)):
        plots=data(greenhouse_id,user,db,mode)
        zones={p['zone_id']:p['zone_name'] for p in plots}
        return {'mode':mode,'is_demo':mode=='dummy', 'zones':[{'id':k,'name':v} for k,v in zones.items()],
                'plots':[{'zone_id':p['zone_id'],'zone_name':p['zone_name'],'id':p['plot_id'],'name':p['plot_name']} for p in plots],
                'metrics':[{'id':k,'label':v[0],'unit':v[1]} for k,v in METRICS.items()]}

    @router.get('/analytics/history')
    def history(greenhouse_id:int,mode:str='dummy',scope:str='greenhouse',zone_id:str='',plot_id:str='',days:int=30,
                user=Depends(get_user),db:Session=Depends(db_session)):
        if days!=30: raise HTTPException(422,'This release supports a 30-day window')
        if scope not in ('greenhouse','zone','plot'): raise HTTPException(422,'Invalid scope')
        available=data(greenhouse_id,user,db,mode)
        plots=[p for p in available if scope=='greenhouse' or (p['zone_id']==zone_id and (scope=='zone' or p['plot_id']==plot_id))]
        if scope!='greenhouse' and not plots: raise HTTPException(404,'Zone or plot not found')
        per_plot,start=series(plots,mode,days)
        labels=[(start+timedelta(days=i)).isoformat() for i in range(days)]
        chart={}
        current={}
        for metric_id,(_,unit,low,high) in METRICS.items():
            points=[]
            for day in labels:
                # Average each plot's daily readings first, then average plots equally.
                values=[sum(v)/len(v) for key in per_plot for v in [per_plot[key][metric_id].get(day,[])] if v]
                points.append({'date':day,'value':round(sum(values)/len(values),2) if values else None})
            chart[metric_id]=points
            valid=[p for p in points if p['value'] is not None]
            latest=valid[-1] if valid else None
            current[metric_id]={'value':latest['value'] if latest else None,'unit':unit,'recorded_day':latest['date'] if latest else None,
                                'status':('unknown' if not latest or low is None or high is None else ('healthy' if low<=latest['value']<=high else 'critical'))}
        return {'source':mode,'is_demo':mode=='dummy','scope':scope,'zone_id':zone_id,'plot_id':plot_id,'days':days,
                'plot_count':len(plots),'historical':chart,'current':current,
                'note':('Simulated history; not observed sensor data.' if mode=='dummy' else 'UTC daily averages from actual ingested measurements. Missing days are gaps.')}

    @router.get('/analytics/alerts')
    def alerts(greenhouse_id:int,mode:str='dummy',scope:str='greenhouse',zone_id:str='',plot_id:str='',user=Depends(get_user),db:Session=Depends(db_session)):
        # Derived from measurements, not durable notifications. No fabricated AI disease diagnosis.
        result=history(greenhouse_id,mode,scope,zone_id,plot_id,30,user,db)
        events=[]
        for metric_id,points in result['historical'].items():
            _,unit,minimum,maximum=METRICS[metric_id]
            if minimum is None or maximum is None:  # MQ135 requires calibration and site-specific thresholds
                continue
            for point in points:
                val=point['value']
                if val is None: continue
                if val<minimum or val>maximum:
                    events.append({'date':point['date'],'metric':metric_id,'value':val,'unit':unit,'level':'critical',
                                   'message':f'{METRICS[metric_id][0]} outside demo reference range ({minimum}–{maximum} {unit})'})
        events.sort(key=lambda x:x['date'],reverse=True)
        return {'source':mode,'is_demo':mode=='dummy','scope':scope,'events':events[:100],
                'counts':{'critical':len(events),'warning':0},
                'note':'Derived threshold events, not persisted or push notifications. Set crop-specific thresholds before using for decisions.'}
    return router
