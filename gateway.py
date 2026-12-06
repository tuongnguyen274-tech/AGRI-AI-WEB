"""Gateway simulator, greenhouse-owned monitoring profiles and immutable day-close rollups.

Days use Asia/Ho_Chi_Minh local date; measurement timestamps remain timezone-aware UTC.
The simulator never inserts into real-device tables or impersonates a physical ESP32.
"""
import math
import random
from datetime import datetime, timedelta, timezone, time, date
from sqlalchemy import JSON, Date, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint, select, func
from sqlalchemy.orm import Mapped, mapped_column
from database import Base, Greenhouse, SessionLocal
from dummy_database import GatewayReading

LOCAL = timezone(timedelta(hours=7), name='Asia/Ho_Chi_Minh')  # Vietnam has no DST
METRICS = {
 'air_temperature': ('Air temperature', '°C', (18, 35), (23, 32)),
 'air_humidity': ('Air humidity', '%', (40, 85), (55, 80)),
 'soil_moisture': ('Soil moisture', '%', (25, 80), (35, 75)),
 'light_lux': ('Light intensity', 'lux', (3000, 25000), (7000, 18000)),
 'soil_temperature': ('Soil temperature', '°C', (16, 34), (20, 30)),
 'ph': ('pH', '', (5.5, 7.5), (5.8, 7.0)),
 'ec': ('Electrical conductivity', 'mS/cm', (0.8, 3.0), (1, 2.5)),
 'air_quality': ('Air quality (MQ135 raw)', 'raw', None, (250, 900)),
}

class MonitoringProfile(Base):
 __tablename__='monitoring_profiles'
 __table_args__=(UniqueConstraint('greenhouse_id','mode','metric',name='uq_profile_gh_mode_metric'),)
 id:Mapped[int]=mapped_column(primary_key=True)
 greenhouse_id:Mapped[int]=mapped_column(ForeignKey('greenhouses.id',ondelete='CASCADE'),index=True)
 mode:Mapped[str]=mapped_column(String(12))
 metric:Mapped[str]=mapped_column(String(60))
 warning_min:Mapped[float|None]=mapped_column(Float,nullable=True)
 warning_max:Mapped[float|None]=mapped_column(Float,nullable=True)
 critical_min:Mapped[float|None]=mapped_column(Float,nullable=True)
 critical_max:Mapped[float|None]=mapped_column(Float,nullable=True)

class GatewayConfig(Base):
 __tablename__='gateway_configs'
 greenhouse_id:Mapped[int]=mapped_column(ForeignKey('greenhouses.id',ondelete='CASCADE'),primary_key=True)
 enabled:Mapped[bool]=mapped_column(default=False)
 interval_seconds:Mapped[int]=mapped_column(Integer,default=60)
 ranges:Mapped[dict]=mapped_column(JSON,default=dict)
 last_generated_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)

class GatewayWorkerStatus(Base):
 __tablename__='gateway_worker_status'
 id:Mapped[int]=mapped_column(primary_key=True)
 heartbeat_at:Mapped[datetime]=mapped_column(DateTime(timezone=True))

class DailyClosure(Base):
 __tablename__='daily_closures'
 __table_args__=(UniqueConstraint('greenhouse_id','mode','day',name='uq_daily_closure_gh_mode_day'),)
 id:Mapped[int]=mapped_column(primary_key=True)
 greenhouse_id:Mapped[int]=mapped_column(ForeignKey('greenhouses.id',ondelete='CASCADE'),index=True)
 mode:Mapped[str]=mapped_column(String(12))
 day:Mapped[date]=mapped_column(Date,index=True)
 finalized_at:Mapped[datetime]=mapped_column(DateTime(timezone=True))

class DailyAverage(Base):
 __tablename__='daily_averages'
 __table_args__=(UniqueConstraint('greenhouse_id','mode','zone_id','plot_id','metric','day',name='uq_daily_gh_mode_plot_metric_date'),)
 id:Mapped[int]=mapped_column(primary_key=True)
 greenhouse_id:Mapped[int]=mapped_column(ForeignKey('greenhouses.id',ondelete='CASCADE'),index=True)
 mode:Mapped[str]=mapped_column(String(12))
 zone_id:Mapped[str]=mapped_column(String(80))
 plot_id:Mapped[str]=mapped_column(String(80))
 metric:Mapped[str]=mapped_column(String(60))
 day:Mapped[date]=mapped_column(Date,index=True)
 mean:Mapped[float]=mapped_column(Float)
 sample_count:Mapped[int]=mapped_column(Integer)
 finalized_at:Mapped[datetime]=mapped_column(DateTime(timezone=True))

# These are sample demonstration limits, not crop-specific agricultural thresholds.
def profile_for(db,gh,mode):
 rows=db.scalars(select(MonitoringProfile).where(MonitoringProfile.greenhouse_id==gh,MonitoringProfile.mode==mode)).all()
 return {r.metric:r for r in rows}

def evaluate(value, profile):
 if value is None or profile is None: return 'unknown'
 if profile.critical_min is not None and value < profile.critical_min:return 'critical'
 if profile.critical_max is not None and value > profile.critical_max:return 'critical'
 if profile.warning_min is not None and value < profile.warning_min:return 'warning'
 if profile.warning_max is not None and value > profile.warning_max:return 'warning'
 if all(getattr(profile,p) is None for p in ('warning_min','warning_max','critical_min','critical_max')):return 'unknown'
 return 'healthy'

def describe_threshold(value, profile, classification, unit=''):
 """One short reason suitable for a sensor card."""
 if classification == 'unknown':
  return 'Not configured'
 if classification == 'healthy':
  return ''
 if profile is None or value is None:
  return 'Not configured'
 direction, limit = None, None
 if classification == 'critical':
  if profile.critical_min is not None and value < profile.critical_min:
   direction, limit = 'Below critical minimum', profile.critical_min
  elif profile.critical_max is not None and value > profile.critical_max:
   direction, limit = 'Above critical maximum', profile.critical_max
 elif classification == 'warning':
  if profile.warning_min is not None and value < profile.warning_min:
   direction, limit = 'Below warning minimum', profile.warning_min
  elif profile.warning_max is not None and value > profile.warning_max:
   direction, limit = 'Above warning maximum', profile.warning_max
 return f'{direction} ({limit:g}{(" " + unit) if unit else ""})' if direction else classification.title()


def plot_health_status(states):
 """States are (freshness, classification). A valid unconfigured sensor is neutral."""
 if any(freshness == 'fresh' and status == 'critical' for freshness, status in states):
  return 'critical'
 if any(freshness == 'fresh' and status == 'warning' for freshness, status in states):
  return 'warning'
 if states and all(freshness == 'fresh' for freshness, _ in states):
  if any(status == 'healthy' for _, status in states):
   return 'healthy'
 return 'unknown'


def local_day(now=None):return (now or datetime.now(timezone.utc)).astimezone(LOCAL).date()

def bounds(day):
 start=datetime.combine(day,time.min,LOCAL).astimezone(timezone.utc)
 end=datetime.combine(day+timedelta(days=1),time.min,LOCAL).astimezone(timezone.utc)
 return start,end

def rollup_closed_days(db, greenhouse_id=None, today=None):
 """Close only fully elapsed days, exactly once; no archived day is rewritten."""
 from database import PlotMeasurement,Plot,Zone
 today=today or local_day()
 gh_ids=[greenhouse_id] if greenhouse_id is not None else list(db.scalars(select(Greenhouse.id)).all())
 result=0
 for gh in gh_ids:
  for mode in ('dummy','real'):
   earliest=(db.scalar(select(func.min(GatewayReading.recorded_at)).where(GatewayReading.greenhouse_id==gh)) if mode=='dummy' else
             db.scalar(select(func.min(PlotMeasurement.recorded_at)).join(Plot,Plot.id==PlotMeasurement.plot_id).join(Zone,Zone.id==Plot.zone_id).where(Zone.greenhouse_id==gh)))
   if earliest is None:continue
   if earliest.tzinfo is None:earliest=earliest.replace(tzinfo=timezone.utc)
   d=max(earliest.astimezone(LOCAL).date(),today-timedelta(days=45))
   closed=set(db.scalars(select(DailyClosure.day).where(DailyClosure.greenhouse_id==gh,DailyClosure.mode==mode,DailyClosure.day<today)).all())
   # Row locking serializes two web/worker closing the same greenhouse-day.
   db.scalar(select(Greenhouse).where(Greenhouse.id==gh).with_for_update())
   while d<today:
    if d in closed:
     d+=timedelta(days=1);continue
    start,end=bounds(d)
    if mode=='dummy':
     rows=db.execute(select(GatewayReading.zone_id,GatewayReading.plot_id,GatewayReading.metric,func.avg(GatewayReading.value),func.count(GatewayReading.id)).where(GatewayReading.greenhouse_id==gh,GatewayReading.recorded_at>=start,GatewayReading.recorded_at<end).group_by(GatewayReading.zone_id,GatewayReading.plot_id,GatewayReading.metric)).all()
    else:
     rows=db.execute(select(Zone.external_id,Plot.external_id,PlotMeasurement.metric,func.avg(PlotMeasurement.value),func.count(PlotMeasurement.id)).join(Plot,Plot.id==PlotMeasurement.plot_id).join(Zone,Zone.id==Plot.zone_id).where(Zone.greenhouse_id==gh,PlotMeasurement.recorded_at>=start,PlotMeasurement.recorded_at<end,PlotMeasurement.quality=='OK').group_by(Zone.external_id,Plot.external_id,PlotMeasurement.metric)).all()
    for z,p,m,avg,count in rows:
     exists=db.scalar(select(DailyAverage.id).where(DailyAverage.greenhouse_id==gh,DailyAverage.mode==mode,DailyAverage.zone_id==z,DailyAverage.plot_id==p,DailyAverage.metric==m,DailyAverage.day==d))
     if exists is None:
      db.add(DailyAverage(greenhouse_id=gh,mode=mode,zone_id=z,plot_id=p,metric=m,day=d,mean=float(avg),sample_count=count,finalized_at=datetime.now(timezone.utc)))
      result+=1
    db.add(DailyClosure(greenhouse_id=gh,mode=mode,day=d,finalized_at=datetime.now(timezone.utc)))
    db.flush()
    d+=timedelta(days=1)
 db.commit()
 return result

def generate_gateway(db,gh,now=None):
 """One sample of each configured metric for each dummy-layout plot; immutable raw observations."""
 from dummy_database import DummyLayout,build_dummy_zones
 now=now or datetime.now(timezone.utc)
 cfg=db.get(GatewayConfig,gh)
 greenhouse=db.get(Greenhouse,gh)
 if greenhouse is None or not greenhouse.is_simulator:
  raise ValueError('Only the permanent simulator greenhouse may generate simulated readings')
 if not cfg or not cfg.enabled:return 0
 fixture=db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id==gh))
 if fixture is None:
  fixture=DummyLayout(greenhouse_id=gh,zones=build_dummy_zones());db.add(fixture);db.flush()
 count=0
 from alert_service import measurement_alert
 for z in fixture.zones:
  for p in z.get('plots',[]):
   for metric,(_,unit,limits,default_range) in METRICS.items():
    low,high=(cfg.ranges or {}).get(metric,list(default_range))
    value=round(random.uniform(low,high),3)
    if metric=='air_quality':value=int(round(value))
    db.add(GatewayReading(greenhouse_id=gh,zone_id=z['id'],plot_id=p['id'],metric=metric,value=value,recorded_at=now));count+=1
    measurement_alert(db,gh,'dummy',metric,value,'OK',z['id'],p['id'],None,'SIMULATED')
 cfg.last_generated_at=now
 db.commit()
 return count
