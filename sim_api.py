"""API router for Closed-Loop Auto-Control, Discrete-Step LLM Growth Simulator & AI Sensor Auto-Discovery."""
from datetime import date, datetime, timedelta, timezone
from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from auto_control_service import (
    ACTUATOR_VI_NAMES,
    evaluate_hysteresis_control,
    run_autopilot_tick,
)
from database import Greenhouse, db_session
from default_thresholds import add_missing_default_profiles
from gateway import MonitoringProfile
from growth_tracker import GrowthCheckin, PlantingBatch
from llm_services import (
    apply_llm_thresholds,
    discover_sensor_with_llm,
    evaluate_sim_day_with_llm,
)
from operations import Alert
from sim_env_service import (
    CORE_SENSOR_META,
    consume_daily_env_summary,
    ensure_virtual_actuators,
    get_or_init_env,
    inject_environment_fault,
    reset_env_runtime,
    update_env_metric,
)
from sim_models import (
    DynamicSensorReading,
    SensorRegistry,
    SimulationRun,
    SimulationState,
)

# In-memory cache of known (greenhouse_id, metric_key) pairs to avoid repeated DB/LLM calls.
_registry_cache: set[tuple[int, str]] = set()


class SimStepRequest(BaseModel):
    greenhouse_id: int
    batch_id: int | None = None
    in_range_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    heat_shock: bool | None = None
    dry_soil: bool | None = None
    avg_temp: float | None = None
    avg_humidity: float | None = None
    avg_soil_moisture: float | None = None


class AutoPilotToggleRequest(BaseModel):
    greenhouse_id: int
    enabled: bool


class SimTickRequest(BaseModel):
    greenhouse_id: int


class FaultInjectRequest(BaseModel):
    greenhouse_id: int
    fault: str = Field(default='heatwave', max_length=40)
    custom_values: dict[str, float] | None = None


class DynamicDiscoverRequest(BaseModel):
    greenhouse_id: int
    readings: dict[str, float] = Field(min_length=1)


def get_or_create_sim_state(db: Session, greenhouse_id: int, batch_id: int | None = None) -> SimulationState:
    state = db.scalar(
        select(SimulationState).where(SimulationState.greenhouse_id == greenhouse_id)
    )
    if state is None:
        state = SimulationState(
            greenhouse_id=greenhouse_id,
            batch_id=batch_id,
            current_day=0,
            stage='seedling',
            height_cm=4.0,
            health_score=100,
            auto_pilot_enabled=False,
        )
        db.add(state)
        db.flush()
    return state


def register_or_discover_sensor(
    db: Session,
    gh: Greenhouse,
    metric_key: str,
    value: float,
) -> tuple[SensorRegistry | None, bool]:
    """Ensure dynamic sensor exists in sensor_registry (calling LLM once if unknown) and store reading."""
    update_env_metric(db, gh, metric_key, float(value))

    # If it is already a built-in core metric, just update its value without duplicating as auto-discovered
    if metric_key in CORE_SENSOR_META:
        return None, False

    cache_key = (gh.id, metric_key)
    reg = None
    newly_discovered = False

    if cache_key not in _registry_cache:
        reg = db.scalar(
            select(SensorRegistry).where(
                SensorRegistry.greenhouse_id == gh.id,
                SensorRegistry.metric_key == metric_key,
            )
        )
        if reg is None:
            discovered, _used_fallback = discover_sensor_with_llm(
                raw_key=metric_key,
                sample_value=value,
                crop=gh.crop or 'lettuce',
            )
            reg = SensorRegistry(
                greenhouse_id=gh.id,
                metric_key=metric_key,
                display_name=discovered.display_name,
                unit=discovered.unit,
                category=discovered.category,
                icon=discovered.icon,
                min_threshold=discovered.default_min,
                max_threshold=discovered.default_max,
                mapped_actuator=discovered.mapped_actuator,
                auto_discovered=True,
            )
            db.add(reg)
            db.flush()

            # Sync discovered min/max to MonitoringProfile so Auto-Control can use it immediately.
            if discovered.default_min is not None and discovered.default_max is not None:
                mode = 'dummy' if gh.is_simulator else 'real'
                existing_prof = db.scalar(
                    select(MonitoringProfile).where(
                        MonitoringProfile.greenhouse_id == gh.id,
                        MonitoringProfile.mode == mode,
                        MonitoringProfile.metric == metric_key,
                    )
                )
                if existing_prof is None:
                    db.add(
                        MonitoringProfile(
                            greenhouse_id=gh.id,
                            mode=mode,
                            metric=metric_key,
                            warning_min=discovered.default_min,
                            warning_max=discovered.default_max,
                        )
                    )
            newly_discovered = True
        _registry_cache.add(cache_key)
    else:
        reg = db.scalar(
            select(SensorRegistry).where(
                SensorRegistry.greenhouse_id == gh.id,
                SensorRegistry.metric_key == metric_key,
            )
        )
        if reg is None:
            _registry_cache.discard(cache_key)
            return register_or_discover_sensor(db, gh, metric_key, value)

    db.add(
        DynamicSensorReading(
            greenhouse_id=gh.id,
            metric_key=metric_key,
            value=float(value),
            recorded_at=datetime.now(timezone.utc),
        )
    )
    return reg, newly_discovered


def make_sim_router(get_user):
    router = APIRouter(tags=['llm-simulation-and-discovery'])

    def _owned_greenhouse(gh_id: int, user, db: Session) -> Greenhouse:
        gh = db.scalar(
            select(Greenhouse).where(
                Greenhouse.id == gh_id,
                Greenhouse.owner_id == user.id,
            )
        )
        if gh is None:
            raise HTTPException(404, 'Greenhouse not found')
        return gh

    @router.get('/api/sim/state/{greenhouse_id}')
    def get_sim_state(
        greenhouse_id: int,
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        _owned_greenhouse(greenhouse_id, user, db)
        state = db.scalar(
            select(SimulationState).where(SimulationState.greenhouse_id == greenhouse_id)
        )
        runs = db.scalars(
            select(SimulationRun)
            .where(SimulationRun.greenhouse_id == greenhouse_id)
            .order_by(SimulationRun.sim_day.asc(), SimulationRun.id.asc())
        ).all()
        return {
            'state': {
                'greenhouse_id': greenhouse_id,
                'current_day': state.current_day if state else 0,
                'stage': state.stage if state else 'seedling',
                'height_cm': state.height_cm if state else 4.0,
                'health_score': state.health_score if state else 100,
                'auto_pilot_enabled': state.auto_pilot_enabled if state else False,
                'last_narrative': state.last_narrative if state else None,
            },
            'runs': [
                {
                    'sim_day': r.sim_day,
                    'stage': r.stage,
                    'growth_delta_cm': r.growth_delta_cm,
                    'health_delta': r.health_delta,
                    'height_cm': r.height_cm,
                    'health_score': r.health_score,
                    'daily_narrative': r.daily_narrative,
                    'recommended_thresholds': r.recommended_thresholds_json,
                    'used_fallback': r.used_fallback,
                }
                for r in runs
            ],
        }

    @router.post('/api/sim/autopilot')
    def toggle_autopilot(
        body: AutoPilotToggleRequest,
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(body.greenhouse_id, user, db)
        state = get_or_create_sim_state(db, gh.id)
        state.auto_pilot_enabled = bool(body.enabled)
        events = []
        if state.auto_pilot_enabled:
            events = evaluate_hysteresis_control(db, gh)
        db.commit()
        return {
            'greenhouse_id': gh.id,
            'auto_pilot_enabled': state.auto_pilot_enabled,
            'events': events,
        }

    @router.post('/api/sim/tick')
    def manual_physics_tick(
        body: SimTickRequest,
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(body.greenhouse_id, user, db)
        return run_autopilot_tick(db, gh)

    @router.post('/api/sim/inject-fault')
    def inject_fault_endpoint(
        body: FaultInjectRequest,
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(body.greenhouse_id, user, db)
        try:
            label, values = inject_environment_fault(
                db, gh, body.fault, body.custom_values
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

        state = get_or_create_sim_state(db, gh.id)
        events = []
        if state.auto_pilot_enabled:
            events = evaluate_hysteresis_control(db, gh, values)
            db.commit()

        return {
            'greenhouse_id': gh.id,
            'fault_label': label,
            'values': values,
            'auto_pilot_enabled': state.auto_pilot_enabled,
            'events': events,
        }

    @router.post('/api/sim/reset/{greenhouse_id}')
    def reset_sim_state(
        greenhouse_id: int,
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(greenhouse_id, user, db)
        state = db.scalar(
            select(SimulationState).where(SimulationState.greenhouse_id == greenhouse_id)
        )
        if state is not None:
            state.current_day = 0
            state.stage = 'seedling'
            state.height_cm = 4.0
            state.health_score = 100
            state.last_narrative = None
        db.query(SimulationRun).filter(SimulationRun.greenhouse_id == greenhouse_id).delete()
        acts = ensure_virtual_actuators(db, gh.id)
        for kind, act in acts.items():
            act.state = 'CLOSE' if kind == 'roof' else 'OFF'
        reset_env_runtime(greenhouse_id)
        db.commit()
        return {'status': 'reset', 'greenhouse_id': greenhouse_id}

    @router.post('/api/sim/step')
    def step_simulation(
        body: SimStepRequest,
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(body.greenhouse_id, user, db)
        state = get_or_create_sim_state(db, gh.id, body.batch_id)

        next_day = state.current_day + 1
        prev_stage = state.stage

        env_summary = consume_daily_env_summary(db, gh)
        in_range_pct = body.in_range_pct if body.in_range_pct is not None else env_summary['in_range_pct']
        heat_shock = body.heat_shock if body.heat_shock is not None else env_summary['heat_shock']
        dry_soil = body.dry_soil if body.dry_soil is not None else env_summary['dry_soil']
        avg_temp = body.avg_temp if body.avg_temp is not None else env_summary['avg_temp']
        avg_humidity = body.avg_humidity if body.avg_humidity is not None else env_summary['avg_humidity']
        avg_soil_moisture = (
            body.avg_soil_moisture
            if body.avg_soil_moisture is not None
            else env_summary['avg_soil_moisture']
        )

        sim_out, used_fallback = evaluate_sim_day_with_llm(
            day=next_day,
            prev_stage=prev_stage,
            health_score=state.health_score,
            height_cm=state.height_cm,
            crop=gh.crop or 'lettuce',
            in_range_pct=in_range_pct,
            heat_shock=heat_shock,
            dry_soil=dry_soil,
            avg_temp=avg_temp,
            avg_humidity=avg_humidity,
            avg_soil_moisture=avg_soil_moisture,
        )

        new_height = round(max(0.5, state.height_cm + sim_out.growth_delta_cm), 2)
        new_health = max(0, min(100, state.health_score + sim_out.health_delta))

        state.current_day = next_day
        state.stage = sim_out.stage
        state.height_cm = new_height
        state.health_score = new_health
        state.last_narrative = sim_out.daily_narrative

        batch_id = body.batch_id or state.batch_id
        batch = (
            db.scalar(select(PlantingBatch).where(PlantingBatch.id == batch_id, PlantingBatch.greenhouse_id == gh.id))
            if batch_id
            else db.scalar(
                select(PlantingBatch)
                .where(PlantingBatch.greenhouse_id == gh.id)
                .order_by(PlantingBatch.id.desc())
            )
        )
        if batch is None:
            batch = PlantingBatch(
                greenhouse_id=gh.id,
                crop=gh.crop or 'lettuce',
                planted_on=date.today(),
                stage=sim_out.stage,
            )
            db.add(batch)
            db.flush()
        else:
            batch.stage = sim_out.stage

        state.batch_id = batch.id
        db.add(
            GrowthCheckin(
                batch_id=batch.id,
                checked_on=batch.planted_on + timedelta(days=next_day),
                sample_count=3,
                height_cm=new_height,
                health_score=new_health,
            )
        )

        rec_dicts = [t.model_dump() for t in sim_out.recommended_thresholds]
        db.add(
            SimulationRun(
                greenhouse_id=gh.id,
                batch_id=batch.id,
                sim_day=next_day,
                stage=sim_out.stage,
                growth_delta_cm=sim_out.growth_delta_cm,
                health_delta=sim_out.health_delta,
                height_cm=new_height,
                health_score=new_health,
                daily_narrative=sim_out.daily_narrative,
                recommended_thresholds_json=rec_dicts,
                used_fallback=used_fallback,
            )
        )
        db.commit()

        applied_thresholds = []
        if sim_out.recommended_thresholds:
            applied_thresholds = apply_llm_thresholds(
                db, gh, sim_out.recommended_thresholds, source='sim_llm'
            )
            if state.auto_pilot_enabled:
                evaluate_hysteresis_control(db, gh)
                db.commit()

        return {
            'greenhouse_id': gh.id,
            'day': next_day,
            'prev_stage': prev_stage,
            'stage': sim_out.stage,
            'growth_delta_cm': sim_out.growth_delta_cm,
            'health_delta': sim_out.health_delta,
            'height_cm': new_height,
            'health_score': new_health,
            'daily_narrative': sim_out.daily_narrative,
            'recommended_thresholds': rec_dicts,
            'applied_thresholds': applied_thresholds,
            'used_fallback': used_fallback,
        }

    def _ingest_dynamic_payload(db: Session, gh: Greenhouse, readings: dict[str, float]) -> dict:
        results = []
        for metric_key, value in readings.items():
            reg, newly_discovered = register_or_discover_sensor(db, gh, metric_key, float(value))
            if reg is not None:
                results.append(
                    {
                        'metric_key': reg.metric_key,
                        'display_name': reg.display_name,
                        'unit': reg.unit,
                        'category': reg.category,
                        'icon': reg.icon,
                        'min_threshold': reg.min_threshold,
                        'max_threshold': reg.max_threshold,
                        'mapped_actuator': reg.mapped_actuator,
                        'auto_discovered': reg.auto_discovered,
                        'newly_discovered': newly_discovered,
                        'value': float(value),
                    }
                )
            else:
                meta = CORE_SENSOR_META[metric_key]
                results.append(
                    {
                        'metric_key': metric_key,
                        'display_name': meta['display_name'],
                        'unit': meta['unit'],
                        'category': meta['category'],
                        'icon': meta['icon'],
                        'min_threshold': None,
                        'max_threshold': None,
                        'mapped_actuator': meta['mapped_actuator'],
                        'auto_discovered': False,
                        'newly_discovered': False,
                        'value': float(value),
                    }
                )
        state = get_or_create_sim_state(db, gh.id)
        events = []
        if state.auto_pilot_enabled:
            events = evaluate_hysteresis_control(db, gh)
        db.commit()
        return {'greenhouse_id': gh.id, 'sensors': results, 'events': events}

    @router.post('/api/sensors/discover')
    def ingest_and_discover_sensors(
        body: DynamicDiscoverRequest,
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(body.greenhouse_id, user, db)
        return _ingest_dynamic_payload(db, gh, body.readings)

    @router.post('/api/greenhouses/{greenhouse_id}/telemetry/dynamic')
    def ingest_greenhouse_dynamic_telemetry(
        greenhouse_id: int,
        readings: dict[str, float],
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        if not readings:
            raise HTTPException(422, 'Readings dictionary cannot be empty')
        gh = _owned_greenhouse(greenhouse_id, user, db)
        return _ingest_dynamic_payload(db, gh, readings)

    @router.get('/api/greenhouses/{greenhouse_id}/sensors/live')
    def get_live_dynamic_sensors(
        greenhouse_id: int,
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(greenhouse_id, user, db)
        mode = 'dummy' if gh.is_simulator else 'real'
        add_missing_default_profiles(db, gh.id, mode)
        state = get_or_create_sim_state(db, gh.id)
        actuators = ensure_virtual_actuators(db, gh.id)
        rt = get_or_init_env(db, gh)
        db.commit()

        profiles = {
            p.metric: p
            for p in db.scalars(
                select(MonitoringProfile).where(
                    MonitoringProfile.greenhouse_id == gh.id,
                    MonitoringProfile.mode == mode,
                )
            ).all()
        }

        recent_ai_metrics = set(
            db.scalars(
                select(Alert.metric)
                .where(
                    Alert.greenhouse_id == gh.id,
                    Alert.source.in_(('sim_llm', 'assistant', 'llm')),
                )
                .order_by(Alert.id.desc())
                .limit(15)
            ).all()
        )

        sensors = []
        # 1. Core sensors
        for key, meta in CORE_SENSOR_META.items():
            prof = profiles.get(key)
            val = rt.values.get(key, meta['default_val'])
            sensors.append(
                {
                    'metric_key': key,
                    'display_name': meta['display_name'],
                    'unit': meta['unit'],
                    'category': meta['category'],
                    'icon': meta['icon'],
                    'min_threshold': prof.warning_min if prof else None,
                    'max_threshold': prof.warning_max if prof else None,
                    'mapped_actuator': meta['mapped_actuator'],
                    'auto_discovered': False,
                    'ai_updated_threshold': key in recent_ai_metrics,
                    'value': val,
                    'recorded_at': rt.updated_at.isoformat(),
                }
            )

        # 2. Auto-discovered dynamic sensors
        regs = db.scalars(
            select(SensorRegistry)
            .where(SensorRegistry.greenhouse_id == gh.id)
            .order_by(SensorRegistry.id.asc())
        ).all()

        for reg in regs:
            if reg.metric_key in CORE_SENSOR_META:
                continue
            latest = db.scalar(
                select(DynamicSensorReading)
                .where(
                    DynamicSensorReading.greenhouse_id == gh.id,
                    DynamicSensorReading.metric_key == reg.metric_key,
                )
                .order_by(DynamicSensorReading.recorded_at.desc(), DynamicSensorReading.id.desc())
                .limit(1)
            )
            prof = profiles.get(reg.metric_key)
            min_t = prof.warning_min if (prof and prof.warning_min is not None) else reg.min_threshold
            max_t = prof.warning_max if (prof and prof.warning_max is not None) else reg.max_threshold
            val = rt.values.get(reg.metric_key, latest.value if latest else None)
            sensors.append(
                {
                    'metric_key': reg.metric_key,
                    'display_name': reg.display_name,
                    'unit': reg.unit,
                    'category': reg.category,
                    'icon': reg.icon,
                    'min_threshold': min_t,
                    'max_threshold': max_t,
                    'mapped_actuator': reg.mapped_actuator,
                    'auto_discovered': reg.auto_discovered,
                    'ai_updated_threshold': reg.metric_key in recent_ai_metrics,
                    'value': val,
                    'recorded_at': latest.recorded_at.isoformat() if latest else rt.updated_at.isoformat(),
                }
            )

        logs = db.scalars(
            select(Alert)
            .where(
                Alert.greenhouse_id == gh.id,
                Alert.source.in_(('auto_ctrl', 'sim_llm', 'assistant', 'llm')),
            )
            .order_by(Alert.id.desc())
            .limit(14)
        ).all()

        return {
            'greenhouse_id': gh.id,
            'auto_pilot_enabled': state.auto_pilot_enabled,
            'sensors': sensors,
            'actuators': [
                {
                    'kind': kind,
                    'label': ACTUATOR_VI_NAMES.get(kind, kind),
                    'state': actuators[kind].state,
                    'updated_at': actuators[kind].updated_at.isoformat(),
                }
                for kind in ('fan', 'pump', 'light', 'roof')
            ],
            'control_logs': [
                {
                    'id': a.id,
                    'source': a.source,
                    'metric': a.metric,
                    'message': a.message,
                    'at': a.last_seen_at.isoformat(),
                }
                for a in logs
            ],
        }

    return router
