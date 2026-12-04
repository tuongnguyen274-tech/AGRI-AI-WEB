"""Planting batches, weekly check-ins, and notes scoped to the authenticated owner."""
from datetime import date, datetime, timedelta, timezone
from collections import defaultdict
from math import exp
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session
from database import Greenhouse, Zone, Plot, PlotMeasurement, db_session
from dummy_database import DummyLayout, GatewayReading
from growth_tracker import PlantingBatch, GrowthCheckin, GrowthNote
from gateway import LOCAL, bounds, local_day

STAGES = ('seeded', 'transplanted', 'flowering_fruiting', 'harvested')
NOTE_TYPES = ('watering', 'fertilizer', 'pests', 'observation', 'other')

class BatchCreate(BaseModel):
    crop: str = Field(min_length=1, max_length=100)
    planted_on: date
    zone_id: str = Field(default='', max_length=80)
    plot_id: str = Field(default='', max_length=80)
    base_temperature_c: float = Field(default=10, ge=-10, le=35)
    target_gdd: float = Field(default=1000, gt=0, le=100000)
    vpd_min_kpa: float = Field(default=0.8, ge=0, le=10)
    vpd_max_kpa: float = Field(default=1.2, ge=0, le=10)

    @model_validator(mode='after')
    def check_limits(self):
        if self.vpd_max_kpa <= self.vpd_min_kpa:
            raise ValueError('VPD maximum must exceed minimum')
        if self.plot_id and not self.zone_id:
            raise ValueError('Select a zone when specifying a plot')
        return self

class StageUpdate(BaseModel):
    stage: str

class CheckinCreate(BaseModel):
    checked_on: date
    sample_count: int = Field(ge=3, le=5)
    height_cm: float | None = Field(default=None, ge=0, le=10000)
    leaf_count: float | None = Field(default=None, ge=0, le=10000)
    health_score: int | None = Field(default=None, ge=1, le=5)
    harvest_weight_g: float | None = Field(default=None, ge=0, le=10000000)

    @model_validator(mode='after')
    def require_measurement(self):
        if all(getattr(self, key) is None for key in ('height_cm','leaf_count','health_score','harvest_weight_g')):
            raise ValueError('Enter at least one measurement')
        return self

class NoteCreate(BaseModel):
    occurred_on: date
    category: str = Field(default='other')
    text: str = Field(min_length=1, max_length=2000)


def make_growth_router(get_user):
    router = APIRouter(prefix='/api/greenhouses/{greenhouse_id}/growth')

    def owned_greenhouse(gh_id, user, db):
        gh = db.scalar(select(Greenhouse).where(Greenhouse.id == gh_id, Greenhouse.owner_id == user.id))
        if gh is None:
            raise HTTPException(404, 'Greenhouse not found')
        return gh

    def owned_batch(gh_id, batch_id, user, db):
        owned_greenhouse(gh_id, user, db)
        batch = db.scalar(select(PlantingBatch).where(
            PlantingBatch.id == batch_id, PlantingBatch.greenhouse_id == gh_id))
        if batch is None:
            raise HTTPException(404, 'Planting batch not found')
        return batch

    def validate_location(gh, zone_id, plot_id, db):
        if not zone_id:
            return
        if gh.is_simulator:
            layout = db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id == gh.id))
            zone = next((z for z in (layout.zones if layout else []) if str(z['id']) == zone_id), None)
            if zone is None or plot_id and not any(str(p['id']) == plot_id for p in zone.get('plots', [])):
                raise HTTPException(422, 'Zone or plot is not part of this greenhouse')
        else:
            zone = db.scalar(select(Zone).where(Zone.greenhouse_id == gh.id, Zone.external_id == zone_id))
            if zone is None or plot_id and not db.scalar(select(Plot.id).where(
                Plot.zone_id == zone.id, Plot.external_id == plot_id)):
                raise HTTPException(422, 'Zone or plot is not part of this greenhouse')

    def batch_json(b):
        return {'id':b.id, 'crop':b.crop, 'zone_id':b.zone_id, 'plot_id':b.plot_id,
            'planted_on':b.planted_on.isoformat(), 'stage':b.stage,
            'base_temperature_c':b.base_temperature_c, 'target_gdd':b.target_gdd,
            'vpd_min_kpa':b.vpd_min_kpa, 'vpd_max_kpa':b.vpd_max_kpa}

    @router.get('/batches')
    def batches(greenhouse_id:int, user=Depends(get_user), db:Session=Depends(db_session)):
        owned_greenhouse(greenhouse_id, user, db)
        result = db.scalars(select(PlantingBatch).where(PlantingBatch.greenhouse_id == greenhouse_id)
                            .order_by(PlantingBatch.id.desc())).all()
        return {'batches':[batch_json(item) for item in result]}

    @router.post('/batches', status_code=201)
    def create_batch(greenhouse_id:int, body:BatchCreate, user=Depends(get_user), db:Session=Depends(db_session)):
        gh = owned_greenhouse(greenhouse_id, user, db)
        validate_location(gh, body.zone_id, body.plot_id, db)
        batch = PlantingBatch(greenhouse_id=greenhouse_id, **body.model_dump())
        db.add(batch)
        db.commit(); db.refresh(batch)
        return batch_json(batch)

    @router.patch('/batches/{batch_id}')
    def update_stage(greenhouse_id:int, batch_id:int, body:StageUpdate,
                     user=Depends(get_user), db:Session=Depends(db_session)):
        batch = owned_batch(greenhouse_id,batch_id,user,db)
        if body.stage not in STAGES:
            raise HTTPException(422, 'Invalid growth stage')
        batch.stage = body.stage
        db.commit()
        return batch_json(batch)

    @router.delete('/batches/{batch_id}')
    def delete_batch(greenhouse_id: int, batch_id: int,
                     user=Depends(get_user), db: Session=Depends(db_session)):
        batch = owned_batch(greenhouse_id, batch_id, user, db)
        db.delete(batch)
        db.commit()
        return {'deleted': True, 'batch_id': batch_id}

    @router.get('/batches/{batch_id}/records')
    def records(greenhouse_id:int, batch_id:int, user=Depends(get_user), db:Session=Depends(db_session)):
        owned_batch(greenhouse_id,batch_id,user,db)
        checkins = db.scalars(select(GrowthCheckin).where(GrowthCheckin.batch_id == batch_id)
                               .order_by(GrowthCheckin.checked_on, GrowthCheckin.id)).all()
        notes = db.scalars(select(GrowthNote).where(GrowthNote.batch_id == batch_id)
                            .order_by(GrowthNote.occurred_on.desc(), GrowthNote.id.desc())).all()
        return {
            'checkins':[{'id':c.id,'checked_on':c.checked_on.isoformat(),'sample_count':c.sample_count,
                'height_cm':c.height_cm,'leaf_count':c.leaf_count,'health_score':c.health_score,
                'harvest_weight_g':c.harvest_weight_g} for c in checkins],
            'notes':[{'id':n.id,'occurred_on':n.occurred_on.isoformat(),
                'category':n.category,'text':n.text} for n in notes]
        }

    @router.post('/batches/{batch_id}/checkins', status_code=201)
    def add_checkin(greenhouse_id:int, batch_id:int, body:CheckinCreate,
                    user=Depends(get_user), db:Session=Depends(db_session)):
        owned_batch(greenhouse_id,batch_id,user,db)
        item = GrowthCheckin(batch_id=batch_id, **body.model_dump())
        db.add(item); db.commit()
        return {'id':item.id, 'saved':True}

    @router.post('/batches/{batch_id}/notes', status_code=201)
    def add_note(greenhouse_id:int, batch_id:int, body:NoteCreate,
                 user=Depends(get_user), db:Session=Depends(db_session)):
        owned_batch(greenhouse_id,batch_id,user,db)
        if body.category not in NOTE_TYPES:
            raise HTTPException(422,'Invalid note category')
        item = GrowthNote(batch_id=batch_id, **body.model_dump())
        db.add(item); db.commit()
        return {'id':item.id, 'saved':True}

    @router.get('/batches/{batch_id}/environment')
    def environment(greenhouse_id:int, batch_id:int, user=Depends(get_user), db:Session=Depends(db_session)):
        """30-day sensor context and sampled GDD, scoped to this batch's greenhouse/bed."""
        batch = owned_batch(greenhouse_id, batch_id, user, db)
        gh = owned_greenhouse(greenhouse_id, user, db)
        today = local_day()
        # Full historical growth model is deliberately out of scope. Up to 180 days of GDD
        # are calculated from actual observations; the displayed trend is last 30 days.
        first_day = max(batch.planted_on, today - timedelta(days=179))
        start, _ = bounds(first_day)
        _, end = bounds(today)
        wanted_metrics = ('air_temperature', 'air_humidity', 'soil_moisture', 'light_lux')
        samples = defaultdict(list)
        if gh.is_simulator:
            query = select(GatewayReading).where(
                GatewayReading.greenhouse_id == greenhouse_id,
                GatewayReading.recorded_at >= start,
                GatewayReading.recorded_at < end,
                GatewayReading.metric.in_(wanted_metrics))
            if batch.zone_id:
                query = query.where(GatewayReading.zone_id == batch.zone_id)
            if batch.plot_id:
                query = query.where(GatewayReading.plot_id == batch.plot_id)
            for item in db.scalars(query).all():
                timestamp = item.recorded_at
                if timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=timezone.utc)
                day = timestamp.astimezone(LOCAL).date()
                samples[(day, item.metric)].append(item.value)
        else:
            query = (select(PlotMeasurement)
                .join(Plot, Plot.id == PlotMeasurement.plot_id)
                .join(Zone, Zone.id == Plot.zone_id)
                .where(Zone.greenhouse_id == greenhouse_id,
                       PlotMeasurement.quality == 'OK',
                       PlotMeasurement.recorded_at >= start,
                       PlotMeasurement.recorded_at < end,
                       PlotMeasurement.metric.in_(wanted_metrics)))
            if batch.zone_id:
                query = query.where(Zone.external_id == batch.zone_id)
            if batch.plot_id:
                query = query.where(Plot.external_id == batch.plot_id)
            for item in db.scalars(query).all():
                timestamp = item.recorded_at
                if timestamp.tzinfo is None:
                    timestamp = timestamp.replace(tzinfo=timezone.utc)
                day = timestamp.astimezone(LOCAL).date()
                samples[(day, item.metric)].append(item.value)

        daily = []
        gdd_total = 0.0
        accumulated_days = 0
        sampled_within = sampled_total = 0
        day = first_day
        while day <= today:
            temps = samples.get((day, 'air_temperature'), [])
            humidities = samples.get((day, 'air_humidity'), [])
            moistures = samples.get((day, 'soil_moisture'), [])
            lights = samples.get((day, 'light_lux'), [])
            avg = lambda values: sum(values) / len(values) if values else None
            temp_mean, hum_mean, moisture_mean, light_mean = map(avg, (temps, humidities, moistures, lights))
            # VPD using paired daily mean T/RH: approximation, not leaf VPD.
            vpd = None
            if temp_mean is not None and hum_mean is not None and 0 <= hum_mean <= 100:
                saturation = 0.6108 * exp(17.27 * temp_mean / (temp_mean + 237.3))
                vpd = saturation * (1 - hum_mean / 100)
            gdd = None
            # Only completed days contribute to the accumulated GDD counter.
            if temps and day < today:
                gdd = max(0.0, (min(temps) + max(temps)) / 2 - batch.base_temperature_c)
                gdd_total += gdd
                accumulated_days += 1
            # Count observed temperature samples, not clock-time percentage.
            if temps:
                sampled_total += len(temps)
                sampled_within += sum(22 <= x <= 28 for x in temps)
            if day >= today-timedelta(days=29):
                daily.append({
                    'date':day.isoformat(),
                    'temperature':round(temp_mean,2) if temp_mean is not None else None,
                    'humidity':round(hum_mean,2) if hum_mean is not None else None,
                    'soil_moisture':round(moisture_mean,2) if moisture_mean is not None else None,
                    'light_lux':round(light_mean,2) if light_mean is not None else None,
                    'vpd_kpa':round(vpd,3) if vpd is not None else None,
                    'gdd':round(gdd,2) if gdd is not None else None,
                    'is_today':day==today
                })
            day += timedelta(days=1)
        # Missing days within the 30-day view are explicit nulls.
        day_map = {row['date']:row for row in daily}
        daily = [day_map.get((today-timedelta(days=i)).isoformat()) for i in range(29,-1,-1)]
        return {
            'daily':daily,
            'gdd_accumulated':round(gdd_total,2),
            'days_with_temperature':accumulated_days,
            'gdd_start_date':first_day.isoformat(),
            'gdd_limited_to_180_days':batch.planted_on < first_day,
            'temperature_samples_good':sampled_within,
            'temperature_samples_total':sampled_total,
            'temperature_sample_range_c':[22,28],
            'vpd_note':'VPD uses daily mean air temperature and RH, not leaf temperature.',
            'dli_note':'DLI is not calculated from lux; calibrated PPFD data is required.'
        }

    return router
