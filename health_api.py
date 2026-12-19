"""Environmental plant-health assessment: measurements, not image diagnosis."""
from datetime import datetime, timezone
from collections import defaultdict
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from database import Greenhouse, Zone, Plot, IoTDevice, SensorQualityEvent, RealTelemetryDisplayConfig, db_session
from dummy_database import GatewayReading
from gateway import GatewayConfig, METRICS, profile_for, evaluate, describe_threshold
from operations import Alert
from sim_models import SensorRegistry, DynamicSensorReading, effective_profile, load_plot_overrides

RECOMMENDATIONS = {
    'air_temperature': ('Check ventilation, shading or cooling', 'Check heating or protection from cold'),
    'air_humidity': ('Check ventilation and condensation; persistent high humidity can favor fungi', 'Check humidity control and irrigation conditions'),
    'soil_moisture': ('Check irrigation/sensor placement', 'Check irrigation; growing medium may be too wet'),
    'light_lux': ('Check light schedule and sensor exposure', 'Check excessive light or shading needs'),
    'soil_temperature': ('Check soil heating/cooling', 'Check growing-medium temperature'),
    'ph': ('Check nutrient solution / substrate pH', 'Check nutrient solution / substrate pH'),
    'ec': ('Check nutrient concentration and EC calibration', 'Check nutrient concentration and EC calibration'),
    'air_quality': ('Check raw MQ135 calibration before interpreting this', 'Check raw MQ135 calibration before interpreting this'),
}


def make_health_router(get_user):
    router=APIRouter(prefix='/api/greenhouses/{greenhouse_id}')

    @router.get('/health-v11')
    def health(greenhouse_id:int,user=Depends(get_user),db:Session=Depends(db_session)):
        gh=db.scalar(select(Greenhouse).where(Greenhouse.id==greenhouse_id,Greenhouse.owner_id==user.id))
        if gh is None:raise HTTPException(404,'Greenhouse not found')
        mode='dummy' if gh.is_simulator else 'real'
        profiles=profile_for(db,greenhouse_id,mode)
        overrides=load_plot_overrides(db,greenhouse_id)
        now=datetime.now(timezone.utc)
        observations=[]
        connectivity=[]
        if gh.is_simulator:
            cfg=db.get(GatewayConfig,greenhouse_id)
            freshness_limit=max(45,(cfg.interval_seconds*3 if cfg else 45))
            rows=db.scalars(select(GatewayReading).where(GatewayReading.greenhouse_id==greenhouse_id)
                .order_by(GatewayReading.recorded_at.desc(),GatewayReading.id.desc()).limit(10000)).all()
            seen=set()
            for r in rows:
                key=(r.zone_id,r.plot_id,r.metric)
                if key in seen:continue
                seen.add(key)
                observations.append((r.zone_id,r.plot_id,r.metric,r.value,'OK',r.recorded_at,
                                     'SIMULATED',METRICS.get(r.metric,('', '', None, None))[1]))
            connectivity.append({'name':'Database gateway simulator','status':'running' if cfg and cfg.enabled else 'stopped'})
        else:
            display_config=db.get(RealTelemetryDisplayConfig,greenhouse_id)
            freshness_limit=display_config.freshness_seconds if display_config else 45
            devices=db.scalars(select(IoTDevice).where(IoTDevice.greenhouse_id==greenhouse_id)).all()
            device_ids={d.id for d in devices}
            for dev in devices:
                seen=dev.last_seen_at
                if seen and seen.tzinfo is None:seen=seen.replace(tzinfo=timezone.utc)
                connectivity.append({'name':dev.hardware_id,'status':'online' if seen and (now-seen).total_seconds()<=freshness_limit else 'stale/disconnected'})
            if device_ids:
                rows=db.scalars(select(SensorQualityEvent).where(SensorQualityEvent.device_id.in_(device_ids))
                    .order_by(SensorQualityEvent.recorded_at.desc(),SensorQualityEvent.id.desc()).limit(10000)).all()
                seen=set()
                for r in rows:
                    p=db.get(Plot,r.plot_id); z=db.get(Zone,p.zone_id) if p else None
                    if not z or z.greenhouse_id!=greenhouse_id:continue
                    key=(z.external_id,p.external_id,r.metric)
                    if key in seen:continue
                    seen.add(key)
                    observations.append((z.external_id,p.external_id,r.metric,r.value,r.quality,r.recorded_at,
                                         r.provenance,r.unit))
        # Append AI auto-discovered sensors with their actual (zone_id, plot_id)
        dyn_regs=db.scalars(select(SensorRegistry).where(SensorRegistry.greenhouse_id==greenhouse_id).order_by(SensorRegistry.id.asc())).all()
        for reg in dyn_regs:
            if reg.metric_key in METRICS:continue
            latest_dyn=db.scalar(select(DynamicSensorReading).where(
                DynamicSensorReading.greenhouse_id==greenhouse_id,
                DynamicSensorReading.zone_id==reg.zone_id,
                DynamicSensorReading.plot_id==reg.plot_id,
                DynamicSensorReading.metric_key==reg.metric_key)
                .order_by(DynamicSensorReading.recorded_at.desc(),DynamicSensorReading.id.desc()).limit(1))
            if latest_dyn is not None:
                z_lbl=reg.zone_id or 'greenhouse'
                p_lbl=reg.plot_id or 'auto-discovered'
                if not any(o[0]==z_lbl and o[1]==p_lbl and o[2]==reg.metric_key for o in observations):
                    observations.append((z_lbl,p_lbl,reg.metric_key,latest_dyn.value,'OK',
                                         latest_dyn.recorded_at,'AI_DISCOVERED',reg.unit))
        readings=[]
        for zone,plot,metric,value,quality,stamp,source,unit in observations:
            stamp=stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp
            fresh=0<=(now-stamp).total_seconds()<=freshness_limit
            status='fresh' if fresh and quality=='OK' else ('invalid' if quality=='INVALID' else 'missing' if quality=='MISSING' else 'stale')
            eff_prof=effective_profile(profiles,overrides,zone,plot,metric)
            classification=evaluate(value,eff_prof) if status=='fresh' else 'unknown'
            recommendation=''
            if classification in ('critical','warning'):
                profile=eff_prof
                upper=(profile and ((profile.critical_max is not None and value>profile.critical_max) or
                                    (profile.warning_max is not None and value>profile.warning_max)))
                rec=RECOMMENDATIONS.get(metric,('Check sensor and crop conditions','Check sensor and crop conditions'))
                recommendation=rec[0] if upper else rec[1]
            elif status!='fresh':recommendation='Check device connection and sensor quality'
            readings.append({'zone_id':zone,'plot_id':plot,'metric':metric,
                             'value':value if status=='fresh' else None,'unit':unit,
                             'status':status,'classification':classification,
                             'reason':describe_threshold(value,eff_prof,classification,unit) if status=='fresh' else status.upper(),
                             'recommendation':recommendation,'timestamp':stamp.isoformat(),'source':source})
        def aggregate(items):
            statuses=[item['classification'] for item in items if item['status']=='fresh']
            if 'critical' in statuses:return 'critical'
            if 'warning' in statuses:return 'warning'
            if statuses and any(x=='healthy' for x in statuses) and all(r['status']=='fresh' for r in items):return 'healthy'
            return 'unknown'
        zones=defaultdict(list);plots=defaultdict(list)
        for r in readings:
            zones[r['zone_id']].append(r)
            plots[(r['zone_id'],r['plot_id'])].append(r)
        alerts=db.scalars(select(Alert).where(Alert.greenhouse_id==greenhouse_id)
                          .order_by(Alert.last_seen_at.desc()).limit(25)).all()
        return {'greenhouse_id':greenhouse_id,'source':'SIMULATED' if gh.is_simulator else 'REAL',
                'overall':aggregate(readings),'readings':readings,
                'zones':[{'zone_id':z,'status':aggregate(items)} for z,items in zones.items()],
                'plots':[{'zone_id':z,'plot_id':p,'status':aggregate(items)} for (z,p),items in plots.items()],
                'devices':connectivity,
                'history':[{'id':a.id,'severity':a.severity,'metric':a.metric,'message':a.message,
                            'lifecycle':a.lifecycle,'timestamp':a.last_seen_at.isoformat()} for a in alerts],
                'image_diagnosis':{'available':False,'reason':'Camera/disease AI model not connected'}}
    return router
