"""Zone/Plot-scoped API router for Closed-Loop Auto-Control, LLM Growth Simulator & Sensor Auto-Discovery."""
from datetime import date, datetime, timedelta, timezone
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from auto_control_service import (
    ACTUATOR_VI_NAMES,
    evaluate_hysteresis_control,
    run_autopilot_tick,
    sync_system_autopilot_mode,
)
from database import (
    Greenhouse,
    IoTDevice,
    Plot,
    PlotMeasurement,
    SensorQualityEvent,
    Zone,
    db_session,
)
from default_thresholds import add_missing_default_profiles
from gateway import MonitoringProfile
from growth_tracker import GrowthCheckin, PlantingBatch
from llm_services import (
    adapt_thresholds_for_crop_with_llm,
    apply_llm_thresholds,
    discover_sensor_with_llm,
    evaluate_sim_day_with_llm,
)
from operations import Actuator, Alert
from sim_env_service import (
    CORE_SENSOR_META,
    consume_daily_env_summary,
    ensure_plot_actuators,
    ensure_virtual_actuators,
    get_or_init_env,
    inject_environment_fault,
    reset_env_runtime,
    resolve_zone_plot,
    update_env_metric,
)
from sim_models import (
    DynamicSensorReading,
    SensorRegistry,
    SimulationRun,
    SimulationState,
    effective_profile,
    load_plot_overrides,
)

# In-memory cache of known (greenhouse_id, zone_id, plot_id, metric_key) registrations
_registry_cache: set[tuple[int, str, str, str]] = set()


class SimStepRequest(BaseModel):
    greenhouse_id: int
    zone_id: str = ''
    plot_id: str = ''
    batch_id: int | None = None
    in_range_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    heat_shock: bool | None = None
    dry_soil: bool | None = None
    avg_temp: float | None = None
    avg_humidity: float | None = None
    avg_soil_moisture: float | None = None


class AutoPilotToggleRequest(BaseModel):
    greenhouse_id: int
    zone_id: str = ''
    plot_id: str = ''
    enabled: bool


class SimTickRequest(BaseModel):
    greenhouse_id: int
    zone_id: str = ''
    plot_id: str = ''


class FaultInjectRequest(BaseModel):
    greenhouse_id: int
    zone_id: str = ''
    plot_id: str = ''
    fault: str = Field(default='heatwave', max_length=40)
    custom_values: dict[str, float] | None = None


class AiAdaptThresholdsRequest(BaseModel):
    zone_id: str = ''
    plot_id: str = ''
    stage: str = ''


class DynamicDiscoverRequest(BaseModel):
    greenhouse_id: int
    zone_id: str = ''
    plot_id: str = ''
    readings: dict[str, float] = Field(min_length=1)


def get_or_create_sim_state(
    db: Session,
    greenhouse_id: int,
    zone_id: str,
    plot_id: str,
    batch_id: int | None = None,
) -> SimulationState:
    state = db.scalar(
        select(SimulationState).where(
            SimulationState.greenhouse_id == greenhouse_id,
            SimulationState.zone_id == zone_id,
            SimulationState.plot_id == plot_id,
        )
    )
    if state is None:
        state = SimulationState(
            greenhouse_id=greenhouse_id,
            zone_id=zone_id,
            plot_id=plot_id,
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
    zone_id: str,
    plot_id: str,
    metric_key: str,
    value: float,
    crop_hint: str | None = None,
    device: IoTDevice | None = None,
) -> tuple[SensorRegistry | None, bool]:
    """Attach & record sensor reading strictly to `(gh.id, zone_id, plot_id)`."""
    now = datetime.now(timezone.utc)
    fval = float(value)

    if gh.is_simulator:
        update_env_metric(db, gh, zone_id, plot_id, metric_key, fval)

    # Core sensor: update real/sim plot measurement without marking as auto-discovered
    if metric_key in CORE_SENSOR_META:
        if not gh.is_simulator:
            db.add(
                DynamicSensorReading(
                    greenhouse_id=gh.id,
                    zone_id=zone_id,
                    plot_id=plot_id,
                    metric_key=metric_key,
                    value=fval,
                    recorded_at=now,
                )
            )
            target_dev = device or db.scalar(
                select(IoTDevice).where(IoTDevice.greenhouse_id == gh.id).limit(1)
            )
            if target_dev is not None:
                _record_real_plot_measurement(
                    db, gh.id, target_dev, zone_id, plot_id, metric_key, fval, CORE_SENSOR_META[metric_key]['unit'], now
                )
        return None, False

    cache_key = (gh.id, zone_id, plot_id, metric_key)
    reg = None
    newly_discovered = False

    if cache_key not in _registry_cache:
        reg = db.scalar(
            select(SensorRegistry).where(
                SensorRegistry.greenhouse_id == gh.id,
                SensorRegistry.zone_id == zone_id,
                SensorRegistry.plot_id == plot_id,
                SensorRegistry.metric_key == metric_key,
            )
        )
        if reg is None:
            # Reuse metadata if another plot in the same greenhouse already discovered this metric_key
            sibling = db.scalar(
                select(SensorRegistry)
                .where(
                    SensorRegistry.greenhouse_id == gh.id,
                    SensorRegistry.metric_key == metric_key,
                )
                .limit(1)
            )
            if sibling is not None:
                reg = SensorRegistry(
                    greenhouse_id=gh.id,
                    zone_id=zone_id,
                    plot_id=plot_id,
                    metric_key=metric_key,
                    display_name=sibling.display_name,
                    unit=sibling.unit,
                    category=sibling.category,
                    icon=sibling.icon,
                    min_threshold=sibling.min_threshold,
                    max_threshold=sibling.max_threshold,
                    mapped_actuator=sibling.mapped_actuator,
                    auto_discovered=True,
                )
            else:
                discovered, _used_fallback = discover_sensor_with_llm(
                    raw_key=metric_key,
                    sample_value=fval,
                    crop=crop_hint or gh.crop or 'lettuce',
                )
                reg = SensorRegistry(
                    greenhouse_id=gh.id,
                    zone_id=zone_id,
                    plot_id=plot_id,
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
            db.add(reg)
            db.flush()
            newly_discovered = True
        _registry_cache.add(cache_key)
    else:
        reg = db.scalar(
            select(SensorRegistry).where(
                SensorRegistry.greenhouse_id == gh.id,
                SensorRegistry.zone_id == zone_id,
                SensorRegistry.plot_id == plot_id,
                SensorRegistry.metric_key == metric_key,
            )
        )
        if reg is None:
            _registry_cache.discard(cache_key)
            return register_or_discover_sensor(
                db, gh, zone_id, plot_id, metric_key, fval, crop_hint=crop_hint, device=device
            )

    db.add(
        DynamicSensorReading(
            greenhouse_id=gh.id,
            zone_id=zone_id,
            plot_id=plot_id,
            metric_key=metric_key,
            value=fval,
            recorded_at=now,
        )
    )

    if not gh.is_simulator:
        target_dev = device or db.scalar(
            select(IoTDevice).where(IoTDevice.greenhouse_id == gh.id).limit(1)
        )
        if target_dev is not None:
            _record_real_plot_measurement(
                db, gh.id, target_dev, zone_id, plot_id, metric_key, fval, reg.unit, now
            )

    return reg, newly_discovered


def _record_real_plot_measurement(
    db: Session,
    greenhouse_id: int,
    device: IoTDevice,
    zone_id: str,
    plot_id: str,
    metric_key: str,
    value: float,
    unit: str,
    now: datetime,
) -> None:
    z_row = db.scalar(
        select(Zone).where(Zone.greenhouse_id == greenhouse_id, Zone.external_id == zone_id)
    )
    if z_row is None:
        z_row = Zone(greenhouse_id=greenhouse_id, external_id=zone_id, name=zone_id)
        db.add(z_row)
        db.flush()
    p_row = db.scalar(
        select(Plot).where(Plot.zone_id == z_row.id, Plot.external_id == plot_id)
    )
    if p_row is None:
        p_row = Plot(zone_id=z_row.id, external_id=plot_id, name=plot_id)
        db.add(p_row)
        db.flush()

    prov = 'SIMULATED' if device.hardware_id.upper().startswith('ESP32-SIM-') else 'REAL'
    msg_id = f'dyn-{int(now.timestamp() * 1000)}-{metric_key}'[:100]
    db.add(
        SensorQualityEvent(
            device_id=device.id,
            plot_id=p_row.id,
            metric=metric_key,
            value=value,
            unit=unit,
            quality='OK',
            provenance=prov,
            message_id=msg_id,
            recorded_at=now,
        )
    )
    db.add(
        PlotMeasurement(
            device_id=device.id,
            plot_id=p_row.id,
            metric=metric_key,
            value=value,
            unit=unit,
            recorded_at=now,
            provenance=prov,
            quality='OK',
            message_id=msg_id,
            received_at=now,
        )
    )
    device.last_seen_at = now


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
        zone_id: str = Query(default=''),
        plot_id: str = Query(default=''),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(greenhouse_id, user, db)
        try:
            z_id, p_id, plot_crop = resolve_zone_plot(db, gh, zone_id, plot_id)
        except HTTPException as exc:
            if exc.status_code == 409:
                return {
                    'state': {
                        'greenhouse_id': greenhouse_id,
                        'zone_id': '',
                        'plot_id': '',
                        'crop': gh.crop or '',
                        'waiting_for_node': True,
                        'current_day': 0,
                        'stage': 'seedling',
                        'height_cm': 4.0,
                        'health_score': 100,
                        'auto_pilot_enabled': False,
                        'last_narrative': None,
                    },
                    'runs': [],
                }
            raise

        state = db.scalar(
            select(SimulationState).where(
                SimulationState.greenhouse_id == greenhouse_id,
                SimulationState.zone_id == z_id,
                SimulationState.plot_id == p_id,
            )
        )
        runs = db.scalars(
            select(SimulationRun)
            .where(
                SimulationRun.greenhouse_id == greenhouse_id,
                SimulationRun.zone_id == z_id,
                SimulationRun.plot_id == p_id,
            )
            .order_by(SimulationRun.sim_day.asc(), SimulationRun.id.asc())
        ).all()
        return {
            'state': {
                'greenhouse_id': greenhouse_id,
                'zone_id': z_id,
                'plot_id': p_id,
                'crop': plot_crop,
                'waiting_for_node': False,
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
                    'zone_id': r.zone_id,
                    'plot_id': r.plot_id,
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
        z_id, p_id, _ = resolve_zone_plot(db, gh, body.zone_id, body.plot_id)
        state = get_or_create_sim_state(db, gh.id, z_id, p_id)
        state.auto_pilot_enabled = bool(body.enabled)
        db.flush()
        synced_actuators = sync_system_autopilot_mode(
            db, gh, state.auto_pilot_enabled, z_id, p_id
        )
        events = []
        if state.auto_pilot_enabled:
            events = evaluate_hysteresis_control(db, gh, None, z_id, p_id)
        db.commit()
        return {
            'greenhouse_id': gh.id,
            'zone_id': z_id,
            'plot_id': p_id,
            'auto_pilot_enabled': state.auto_pilot_enabled,
            'synced_actuators': synced_actuators,
            'events': events,
        }

    @router.post('/api/greenhouses/{greenhouse_id}/thresholds/ai-adapt')
    def ai_adapt_system_thresholds(
        greenhouse_id: int,
        body: AiAdaptThresholdsRequest | None = None,
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(greenhouse_id, user, db)
        req_z = body.zone_id if body else ''
        req_p = body.plot_id if body else ''
        z_id, p_id, plot_crop = resolve_zone_plot(db, gh, req_z, req_p)
        state = get_or_create_sim_state(db, gh.id, z_id, p_id)
        stage = (body.stage.strip() if (body and body.stage.strip()) else state.stage) or 'vegetative'
        rt = get_or_init_env(db, gh, z_id, p_id)

        updates, summary, used_fallback = adapt_thresholds_for_crop_with_llm(
            crop=plot_crop or gh.crop or 'lettuce',
            stage=stage,
            current_readings=dict(rt.values),
        )
        # Apply system-wide (MonitoringProfile + AutomationRules) AND to selected plot if specified
        target_z = z_id if (req_z and req_p) else ''
        target_p = p_id if (req_z and req_p) else ''
        applied = apply_llm_thresholds(
            db,
            gh,
            updates,
            source='llm',
            zone_id=target_z,
            plot_id=target_p,
            sync_system_wide=True,
        )
        events = []
        if state.auto_pilot_enabled:
            events = evaluate_hysteresis_control(db, gh, None, z_id, p_id)
            db.commit()
        return {
            'greenhouse_id': gh.id,
            'zone_id': z_id,
            'plot_id': p_id,
            'crop': plot_crop or gh.crop or 'lettuce',
            'stage': stage,
            'summary': summary,
            'applied_thresholds': applied,
            'used_fallback': used_fallback,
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
        return run_autopilot_tick(db, gh, body.zone_id, body.plot_id)

    @router.post('/api/sim/inject-fault')
    def inject_fault_endpoint(
        body: FaultInjectRequest,
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(body.greenhouse_id, user, db)
        z_id, p_id, _ = resolve_zone_plot(db, gh, body.zone_id, body.plot_id)
        try:
            label, values = inject_environment_fault(
                db, gh, z_id, p_id, body.fault, body.custom_values
            )
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

        state = get_or_create_sim_state(db, gh.id, z_id, p_id)
        events = []
        if state.auto_pilot_enabled:
            events = evaluate_hysteresis_control(db, gh, values, z_id, p_id)
            db.commit()

        return {
            'greenhouse_id': gh.id,
            'zone_id': z_id,
            'plot_id': p_id,
            'fault_label': label,
            'values': values,
            'auto_pilot_enabled': state.auto_pilot_enabled,
            'events': events,
        }

    @router.post('/api/sim/reset/{greenhouse_id}')
    def reset_sim_state(
        greenhouse_id: int,
        zone_id: str = Query(default=''),
        plot_id: str = Query(default=''),
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(greenhouse_id, user, db)
        z_id, p_id, _ = resolve_zone_plot(db, gh, zone_id, plot_id)
        state = db.scalar(
            select(SimulationState).where(
                SimulationState.greenhouse_id == greenhouse_id,
                SimulationState.zone_id == z_id,
                SimulationState.plot_id == p_id,
            )
        )
        if state is not None:
            state.current_day = 0
            state.stage = 'seedling'
            state.height_cm = 4.0
            state.health_score = 100
            state.last_narrative = None
        db.query(SimulationRun).filter(
            SimulationRun.greenhouse_id == greenhouse_id,
            SimulationRun.zone_id == z_id,
            SimulationRun.plot_id == p_id,
        ).delete()
        if gh.is_simulator:
            acts = ensure_plot_actuators(db, gh.id, z_id, p_id)
            for kind, act in acts.items():
                act.state = 'CLOSE' if kind == 'roof' else 'OFF'
            v_acts = ensure_virtual_actuators(db, gh.id)
            for kind, v_act in v_acts.items():
                v_act.state = 'CLOSE' if kind == 'roof' else 'OFF'
        reset_env_runtime(greenhouse_id, z_id, p_id)
        db.commit()
        return {'status': 'reset', 'greenhouse_id': greenhouse_id, 'zone_id': z_id, 'plot_id': p_id}

    @router.post('/api/sim/step')
    def step_simulation(
        body: SimStepRequest,
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(body.greenhouse_id, user, db)
        z_id, p_id, plot_crop = resolve_zone_plot(db, gh, body.zone_id, body.plot_id)
        state = get_or_create_sim_state(db, gh.id, z_id, p_id, body.batch_id)

        next_day = state.current_day + 1
        prev_stage = state.stage

        env_summary = consume_daily_env_summary(db, gh, z_id, p_id)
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
            crop=plot_crop,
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
            db.scalar(
                select(PlantingBatch).where(
                    PlantingBatch.id == batch_id,
                    PlantingBatch.greenhouse_id == gh.id,
                )
            )
            if batch_id
            else db.scalar(
                select(PlantingBatch)
                .where(
                    PlantingBatch.greenhouse_id == gh.id,
                    PlantingBatch.zone_id == z_id,
                    PlantingBatch.plot_id == p_id,
                )
                .order_by(PlantingBatch.id.desc())
            )
        )
        if batch is None:
            batch = PlantingBatch(
                greenhouse_id=gh.id,
                crop=plot_crop,
                zone_id=z_id,
                plot_id=p_id,
                planted_on=date.today(),
                stage=sim_out.stage,
            )
            db.add(batch)
            db.flush()
        else:
            batch.stage = sim_out.stage

        state.batch_id = batch.id
        checkin_condition_1_to_5 = max(1, min(5, round(new_health / 20)))
        db.add(
            GrowthCheckin(
                batch_id=batch.id,
                checked_on=batch.planted_on + timedelta(days=next_day),
                sample_count=3,
                height_cm=new_height,
                health_score=checkin_condition_1_to_5,
            )
        )

        rec_dicts = [t.model_dump() for t in sim_out.recommended_thresholds]
        db.add(
            SimulationRun(
                greenhouse_id=gh.id,
                zone_id=z_id,
                plot_id=p_id,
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
                db,
                gh,
                sim_out.recommended_thresholds,
                source='sim_llm',
                zone_id=z_id,
                plot_id=p_id,
            )
            if state.auto_pilot_enabled:
                evaluate_hysteresis_control(db, gh, None, z_id, p_id)
                db.commit()

        return {
            'greenhouse_id': gh.id,
            'zone_id': z_id,
            'plot_id': p_id,
            'crop': plot_crop,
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

    def _ingest_dynamic_payload(
        db: Session,
        gh: Greenhouse,
        zone_id: str,
        plot_id: str,
        readings: dict[str, float],
    ) -> dict:
        z_id, p_id, plot_crop = resolve_zone_plot(db, gh, zone_id, plot_id)
        results = []
        for metric_key, value in readings.items():
            reg, newly_discovered = register_or_discover_sensor(
                db, gh, z_id, p_id, metric_key, float(value), crop_hint=plot_crop
            )
            if reg is not None:
                results.append(
                    {
                        'metric_key': reg.metric_key,
                        'zone_id': z_id,
                        'plot_id': p_id,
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
                        'zone_id': z_id,
                        'plot_id': p_id,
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
        state = get_or_create_sim_state(db, gh.id, z_id, p_id)
        events = []
        if state.auto_pilot_enabled:
            events = evaluate_hysteresis_control(db, gh, None, z_id, p_id)
        db.commit()
        return {
            'greenhouse_id': gh.id,
            'zone_id': z_id,
            'plot_id': p_id,
            'sensors': results,
            'events': events,
        }

    @router.post('/api/sensors/discover')
    def ingest_and_discover_sensors(
        body: DynamicDiscoverRequest,
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(body.greenhouse_id, user, db)
        return _ingest_dynamic_payload(db, gh, body.zone_id, body.plot_id, body.readings)

    @router.post('/api/greenhouses/{greenhouse_id}/telemetry/dynamic')
    def ingest_greenhouse_dynamic_telemetry(
        greenhouse_id: int,
        readings: dict[str, float],
        zone_id: str = Query(default=''),
        plot_id: str = Query(default=''),
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        if not readings:
            raise HTTPException(422, 'Readings dictionary cannot be empty')
        gh = _owned_greenhouse(greenhouse_id, user, db)
        return _ingest_dynamic_payload(db, gh, zone_id, plot_id, readings)

    @router.get('/api/greenhouses/{greenhouse_id}/sensors/live')
    def get_live_dynamic_sensors(
        greenhouse_id: int,
        zone_id: str = Query(default=''),
        plot_id: str = Query(default=''),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = _owned_greenhouse(greenhouse_id, user, db)
        mode = 'dummy' if gh.is_simulator else 'real'
        add_missing_default_profiles(db, gh.id, mode)

        # Greenhouse-wide summary mode (used by main Overview page when no specific plot is requested)
        is_overview_summary = not zone_id.strip() and not plot_id.strip()
        try:
            z_id, p_id, plot_crop = resolve_zone_plot(db, gh, zone_id, plot_id)
            waiting_for_node = False
        except HTTPException as exc:
            if exc.status_code == 409:
                z_id, p_id, plot_crop = '', '', gh.crop or ''
                waiting_for_node = True
            else:
                raise

        if not waiting_for_node and z_id and p_id:
            actuators = ensure_plot_actuators(db, gh.id, z_id, p_id)
        else:
            actuators = ensure_virtual_actuators(db, gh.id)

        state = (
            get_or_create_sim_state(db, gh.id, z_id, p_id)
            if (z_id and p_id)
            else None
        )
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
        overrides = load_plot_overrides(db, gh.id)

        ai_alert_q = select(Alert.metric).where(
            Alert.greenhouse_id == gh.id,
            Alert.source.in_(('sim_llm', 'assistant', 'llm')),
        )
        if not is_overview_summary and z_id and p_id:
            ai_alert_q = ai_alert_q.where(
                or_(
                    Alert.zone_id.is_(None),
                    (Alert.zone_id == z_id) & (Alert.plot_id == p_id),
                )
            )
        recent_ai_metrics = set(
            db.scalars(ai_alert_q.order_by(Alert.id.desc()).limit(15)).all()
        )

        def _is_ai_updated(m_key: str) -> bool:
            ovr = overrides.get((z_id, p_id, m_key))
            if ovr is not None and ovr.source in ('sim_llm', 'assistant', 'llm'):
                return True
            return m_key in recent_ai_metrics

        sensors = []
        if not waiting_for_node and z_id and p_id:
            rt = get_or_init_env(db, gh, z_id, p_id)
            for key, meta in CORE_SENSOR_META.items():
                prof = effective_profile(profiles, overrides, z_id, p_id, key)
                val = rt.values.get(key, meta['default_val'] if gh.is_simulator else None)
                sensors.append(
                    {
                        'metric_key': key,
                        'zone_id': z_id,
                        'plot_id': p_id,
                        'display_name': meta['display_name'],
                        'unit': meta['unit'],
                        'category': meta['category'],
                        'icon': meta['icon'],
                        'min_threshold': prof.warning_min if prof else None,
                        'max_threshold': prof.warning_max if prof else None,
                        'mapped_actuator': meta['mapped_actuator'],
                        'auto_discovered': False,
                        'ai_updated_threshold': _is_ai_updated(key),
                        'value': val,
                        'recorded_at': rt.updated_at.isoformat(),
                    }
                )

            if is_overview_summary:
                # Aggregate dynamic sensors across all plots in this greenhouse for Overview cards
                all_regs = db.scalars(
                    select(SensorRegistry)
                    .where(SensorRegistry.greenhouse_id == gh.id)
                    .order_by(SensorRegistry.id.asc())
                ).all()
                grouped: dict[str, list[SensorRegistry]] = {}
                for r in all_regs:
                    if r.metric_key not in CORE_SENSOR_META:
                        grouped.setdefault(r.metric_key, []).append(r)

                for m_key, reg_list in grouped.items():
                    rep = reg_list[0]
                    vals = []
                    latest_ts = None
                    locations = []
                    for r in reg_list:
                        locations.append(f'{r.zone_id}/{r.plot_id}')
                        ld = db.scalar(
                            select(DynamicSensorReading)
                            .where(
                                DynamicSensorReading.greenhouse_id == gh.id,
                                DynamicSensorReading.zone_id == r.zone_id,
                                DynamicSensorReading.plot_id == r.plot_id,
                                DynamicSensorReading.metric_key == m_key,
                            )
                            .order_by(DynamicSensorReading.recorded_at.desc(), DynamicSensorReading.id.desc())
                            .limit(1)
                        )
                        if ld is not None:
                            vals.append(ld.value)
                            if latest_ts is None or ld.recorded_at > latest_ts:
                                latest_ts = ld.recorded_at
                    prof = effective_profile(profiles, overrides, rep.zone_id, rep.plot_id, m_key)
                    min_t = prof.warning_min if (prof and prof.warning_min is not None) else rep.min_threshold
                    max_t = prof.warning_max if (prof and prof.warning_max is not None) else rep.max_threshold
                    avg_val = round(sum(vals) / len(vals), 2) if vals else None
                    sensors.append(
                        {
                            'metric_key': m_key,
                            'zone_id': rep.zone_id,
                            'plot_id': rep.plot_id,
                            'locations': locations,
                            'display_name': rep.display_name,
                            'unit': rep.unit,
                            'category': rep.category,
                            'icon': rep.icon,
                            'min_threshold': min_t,
                            'max_threshold': max_t,
                            'mapped_actuator': rep.mapped_actuator,
                            'auto_discovered': True,
                            'ai_updated_threshold': _is_ai_updated(m_key),
                            'value': avg_val,
                            'recorded_at': latest_ts.isoformat() if latest_ts else rt.updated_at.isoformat(),
                        }
                    )
            else:
                # Strict single (zone_id, plot_id) mode
                regs = db.scalars(
                    select(SensorRegistry)
                    .where(
                        SensorRegistry.greenhouse_id == gh.id,
                        SensorRegistry.zone_id == z_id,
                        SensorRegistry.plot_id == p_id,
                    )
                    .order_by(SensorRegistry.id.asc())
                ).all()
                for reg in regs:
                    if reg.metric_key in CORE_SENSOR_META:
                        continue
                    latest = db.scalar(
                        select(DynamicSensorReading)
                        .where(
                            DynamicSensorReading.greenhouse_id == gh.id,
                            DynamicSensorReading.zone_id == z_id,
                            DynamicSensorReading.plot_id == p_id,
                            DynamicSensorReading.metric_key == reg.metric_key,
                        )
                        .order_by(DynamicSensorReading.recorded_at.desc(), DynamicSensorReading.id.desc())
                        .limit(1)
                    )
                    prof = effective_profile(profiles, overrides, z_id, p_id, reg.metric_key)
                    min_t = prof.warning_min if (prof and prof.warning_min is not None) else reg.min_threshold
                    max_t = prof.warning_max if (prof and prof.warning_max is not None) else reg.max_threshold
                    val = rt.values.get(reg.metric_key, latest.value if latest else None)
                    sensors.append(
                        {
                            'metric_key': reg.metric_key,
                            'zone_id': z_id,
                            'plot_id': p_id,
                            'display_name': reg.display_name,
                            'unit': reg.unit,
                            'category': reg.category,
                            'icon': reg.icon,
                            'min_threshold': min_t,
                            'max_threshold': max_t,
                            'mapped_actuator': reg.mapped_actuator,
                            'auto_discovered': reg.auto_discovered,
                            'ai_updated_threshold': _is_ai_updated(reg.metric_key),
                            'value': val,
                            'recorded_at': latest.recorded_at.isoformat() if latest else rt.updated_at.isoformat(),
                        }
                    )

        log_query = select(Alert).where(
            Alert.greenhouse_id == gh.id,
            Alert.source.in_(('auto_ctrl', 'sim_llm', 'assistant', 'llm')),
        )
        if not is_overview_summary and z_id and p_id:
            log_query = log_query.where(
                or_(
                    Alert.zone_id.is_(None),
                    (Alert.zone_id == z_id) & (Alert.plot_id == p_id),
                )
            )
        logs = db.scalars(log_query.order_by(Alert.id.desc()).limit(14)).all()

        real_hw_acts = {}
        if not gh.is_simulator:
            for hw_a in db.scalars(select(Actuator).where(Actuator.greenhouse_id == gh.id)).all():
                if hw_a.kind not in real_hw_acts:
                    real_hw_acts[hw_a.kind] = hw_a

        def _act_state(k: str) -> str:
            p_state = actuators[k].state
            if not gh.is_simulator and k in real_hw_acts:
                hw = real_hw_acts[k]
                hw_st = hw.reported_state or hw.requested_state
                if p_state in ('ON', 'OPEN'):
                    return p_state
                if hw_st:
                    return hw_st
            return p_state

        return {
            'greenhouse_id': gh.id,
            'is_simulator': gh.is_simulator,
            'waiting_for_node': waiting_for_node,
            'zone_id': z_id,
            'plot_id': p_id,
            'crop': plot_crop,
            'auto_pilot_enabled': state.auto_pilot_enabled if state else False,
            'sensors': sensors,
            'actuators': [
                {
                    'kind': kind,
                    'label': ACTUATOR_VI_NAMES.get(kind, kind),
                    'state': _act_state(kind),
                    'updated_at': actuators[kind].updated_at.isoformat(),
                }
                for kind in ('fan', 'pump', 'light', 'roof')
            ],
            'control_logs': [
                {
                    'id': a.id,
                    'source': a.source,
                    'metric': a.metric,
                    'zone_id': a.zone_id,
                    'plot_id': a.plot_id,
                    'message': a.message,
                    'at': a.last_seen_at.isoformat(),
                }
                for a in logs
            ],
        }

    return router