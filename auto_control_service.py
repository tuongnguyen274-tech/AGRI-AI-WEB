"""Zone/Plot-scoped Closed-Loop Hysteresis Controller (`auto_control_service.py`)."""
import os
import threading
import time
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import Greenhouse, SessionLocal
from default_thresholds import add_missing_default_profiles
from gateway import MonitoringProfile
from llm_services import sync_actuator_hysteresis_rules
from operations import Actuator, Alert, AutomationRule, DeviceCommand
from operations_service import WAITING_FOR_DEVICE, enqueue_command
from sim_env_service import (
    ensure_plot_actuators,
    ensure_virtual_actuators,
    get_or_init_env,
    resolve_zone_plot,
    step_environment_physics,
)
from sim_models import (
    PlotActuatorState,
    SensorRegistry,
    SimulationState,
    effective_profile,
    load_plot_overrides,
)
from virtual_devices import DEVICES as VIRTUAL_LABELS, VirtualAction, VirtualActuator


ACTUATOR_VI_NAMES = {
    'fan': 'Quạt thông gió',
    'pump': 'Máy bơm tưới',
    'light': 'Đèn quang hợp',
    'roof': 'Cửa mái thông gió',
}


def _collect_thresholds(
    db: Session, gh: Greenhouse, zone_id: str = '', plot_id: str = ''
) -> dict[str, tuple[float | None, float | None]]:
    mode = 'dummy' if gh.is_simulator else 'real'
    add_missing_default_profiles(db, gh.id, mode)
    db.flush()

    rows = db.scalars(
        select(MonitoringProfile).where(
            MonitoringProfile.greenhouse_id == gh.id,
            MonitoringProfile.mode == mode,
        )
    ).all()
    base_profiles = {r.metric: r for r in rows}
    overrides = load_plot_overrides(db, gh.id)
    all_metrics = set(base_profiles.keys()) | {
        m for (z, p, m) in overrides if z == zone_id and p == plot_id
    }
    bounds: dict[str, tuple[float | None, float | None]] = {}
    for m in all_metrics:
        eff = effective_profile(base_profiles, overrides, zone_id, plot_id, m)
        if eff is not None:
            bounds[m] = (eff.warning_min, eff.warning_max)

    q = select(SensorRegistry).where(SensorRegistry.greenhouse_id == gh.id)
    if zone_id and plot_id:
        q = q.where(SensorRegistry.zone_id == zone_id, SensorRegistry.plot_id == plot_id)
    regs = db.scalars(q).all()
    for reg in regs:
        if reg.metric_key not in bounds or bounds[reg.metric_key] == (None, None):
            bounds[reg.metric_key] = (reg.min_threshold, reg.max_threshold)
    return bounds


def sync_system_autopilot_mode(
    db: Session,
    gh: Greenhouse,
    enabled: bool,
    zone_id: str = '',
    plot_id: str = '',
) -> list[dict]:
    """Synchronize Auto-Pilot state with system-wide Real Actuators & AutomationRules (Operations page)."""
    if gh.is_simulator:
        ensure_virtual_actuators(db, gh.id)
        return []

    bounds = _collect_thresholds(db, gh, zone_id, plot_id)
    for m_key, (b_min, b_max) in bounds.items():
        if b_min is not None and b_max is not None and b_max > b_min:
            sync_actuator_hysteresis_rules(
                db, gh.id, m_key, float(b_min), float(b_max), enable_if_auto=enabled
            )

    acts = db.scalars(select(Actuator).where(Actuator.greenhouse_id == gh.id)).all()
    synced_acts = []
    if enabled:
        for a in acts:
            if a.authorized:
                a.mode = 'auto'
                rule = db.scalar(select(AutomationRule).where(AutomationRule.actuator_id == a.id))
                if rule is not None:
                    rule.enabled = True
            synced_acts.append({'id': a.id, 'key': a.actuator_key, 'authorized': a.authorized, 'mode': a.mode})
    else:
        any_other_active = db.scalar(
            select(SimulationState.id).where(
                SimulationState.greenhouse_id == gh.id,
                SimulationState.auto_pilot_enabled.is_(True),
            )
        )
        if not any_other_active:
            for a in acts:
                rule = db.scalar(select(AutomationRule).where(AutomationRule.actuator_id == a.id))
                if rule is not None:
                    rule.enabled = False
                if a.mode == 'auto':
                    a.mode = 'manual'
                synced_acts.append({'id': a.id, 'key': a.actuator_key, 'authorized': a.authorized, 'mode': a.mode})
    return synced_acts


def _dispatch_system_actuators(
    db: Session,
    gh: Greenhouse,
    kind: str,
    desired: str,
) -> tuple[bool, str]:
    """Drive system-wide VirtualActuator (Simulator) or real MQTT Actuator (Real Greenhouse)."""
    now = datetime.now(timezone.utc)
    if gh.is_simulator:
        v_acts = ensure_virtual_actuators(db, gh.id)
        v_act = v_acts.get(kind)
        if v_act is not None and v_act.state != desired:
            v_act.state = desired
            v_act.updated_at = now
            return True, f' [Đã bật/tắt thiết bị hệ thống: {kind} → {desired}]'
        return False, ''

    real_acts = db.scalars(
        select(Actuator).where(
            Actuator.greenhouse_id == gh.id,
            Actuator.kind == kind,
        )
    ).all()
    if not real_acts:
        return False, ' [Chưa đăng ký Actuator phần cứng trong Operations → Device Control]'

    notes = []
    dispatched = False
    for real_act in real_acts:
        hw_action = (
            ('OPEN' if desired == 'ON' else 'CLOSE')
            if real_act.kind == 'roof' and desired in ('ON', 'OFF')
            else desired
        )
        if not real_act.authorized:
            notes.append(f'{real_act.actuator_key} chưa tích Authorized')
            continue
        if real_act.mode != 'auto':
            real_act.mode = 'auto'
        # Skip if device already reported target state or a command is already in-flight
        if real_act.reported_state == hw_action:
            continue
        pending = db.scalar(
            select(DeviceCommand.id).where(
                DeviceCommand.actuator_id == real_act.id,
                DeviceCommand.status.in_(WAITING_FOR_DEVICE),
            )
        )
        if pending:
            continue
        if real_act.requested_state == hw_action and real_act.reported_state is None:
            # Avoid spamming identical commands every 3s if device hasn't reported yet
            recent_cmd = db.scalar(
                select(DeviceCommand.id).where(
                    DeviceCommand.actuator_id == real_act.id,
                    DeviceCommand.action == hw_action,
                    DeviceCommand.created_at >= datetime.fromtimestamp(now.timestamp() - 30, tz=timezone.utc),
                )
            )
            if recent_cmd:
                continue
        try:
            enqueue_command(db, real_act, hw_action, source='AUTO')
            dispatched = True
            notes.append(f'Đã xếp hàng lệnh MQTT {hw_action} → {real_act.actuator_key}')
        except Exception as exc:
            detail = getattr(exc, 'detail', str(exc))
            notes.append(f'{real_act.actuator_key}: {detail}')

    note_str = f" [{' · '.join(notes)}]" if notes else ''
    return dispatched, note_str


def _set_actuator(
    db: Session,
    gh: Greenhouse,
    zone_id: str,
    plot_id: str,
    act: PlotActuatorState,
    desired: str,
    metric: str,
    value: float,
    threshold_ref: float,
    reason_vi: str,
) -> dict | None:
    state_changed = act.state != desired
    hw_dispatched, hw_note = _dispatch_system_actuators(db, gh, act.kind, desired)

    if not state_changed and not hw_dispatched:
        return None

    now = datetime.now(timezone.utc)
    if state_changed:
        act.state = desired
        act.updated_at = now
        db.add(VirtualAction(greenhouse_id=gh.id, kind=act.kind, action=desired, recorded_at=now))

    loc_tag = f' [{zone_id}/{plot_id}]' if (zone_id and plot_id) else ''
    msg = f'Auto-Control{loc_tag}: {reason_vi}{hw_note}'[:500]
    db.add(
        Alert(
            greenhouse_id=gh.id,
            zone_id=zone_id or None,
            plot_id=plot_id or None,
            metric=metric,
            fingerprint=f'auto-ctrl:{gh.id}:{zone_id}:{plot_id}:{act.kind}:{desired}',
            severity='info',
            value=round(float(value), 2),
            threshold=round(float(threshold_ref), 2),
            message=msg,
            source='auto_ctrl',
            lifecycle='resolved',
            first_seen_at=now,
            last_seen_at=now,
            resolved_at=now,
        )
    )
    return {
        'actuator': act.kind,
        'label': ACTUATOR_VI_NAMES.get(act.kind, VIRTUAL_LABELS.get(act.kind, act.kind)),
        'action': desired,
        'metric': metric,
        'zone_id': zone_id,
        'plot_id': plot_id,
        'value': round(float(value), 2),
        'message': msg,
    }


def evaluate_hysteresis_control(
    db: Session,
    gh: Greenhouse,
    values: dict[str, float] | None = None,
    zone_id: str = '',
    plot_id: str = '',
) -> list[dict]:
    """Run closed-loop Hysteresis check against sensor values of `(zone_id, plot_id)`."""
    if not zone_id or not plot_id:
        try:
            zone_id, plot_id, _ = resolve_zone_plot(db, gh, zone_id, plot_id)
        except Exception:
            pass

    if values is None:
        values = dict(get_or_init_env(db, gh, zone_id, plot_id).values)

    actuators = ensure_plot_actuators(db, gh.id, zone_id, plot_id)
    bounds = _collect_thresholds(db, gh, zone_id, plot_id)
    events: list[dict] = []

    # --- 1. FAN (Cooling / Dehumidifying / CO2 Venting) ---
    fan_trigger: tuple[str, float, float, str] | None = None
    fan_safe_to_stop = True
    fan_stop_note = ''

    t_val = values.get('air_temperature')
    t_min, t_max = bounds.get('air_temperature', (None, None))
    if t_val is not None and t_max is not None:
        span = (t_max - t_min) if (t_min is not None and t_max > t_min) else 6.0
        deadband = round(max(1.5, 0.25 * span), 2)
        safe_target = round(t_max - deadband, 2)
        if t_val > t_max:
            fan_trigger = (
                'air_temperature',
                t_val,
                t_max,
                f'Nhiệt độ {t_val:.1f}°C > ngưỡng {t_max:.1f}°C → Đang bật Quạt hạ nhiệt (mục tiêu ≤ {safe_target:.1f}°C)',
            )
            fan_safe_to_stop = False
        elif t_val > safe_target:
            fan_safe_to_stop = False
        else:
            fan_stop_note = f'Nhiệt độ đã ổn định về {t_val:.1f}°C (≤ {safe_target:.1f}°C) → Tự tắt Quạt'

    h_val = values.get('air_humidity')
    h_min, h_max = bounds.get('air_humidity', (None, None))
    if h_val is not None and h_max is not None:
        span = (h_max - h_min) if (h_min is not None and h_max > h_min) else 20.0
        safe_h = round(h_max - max(3.0, 0.25 * span), 2)
        if h_val > h_max and fan_trigger is None:
            fan_trigger = (
                'air_humidity',
                h_val,
                h_max,
                f'Độ ẩm khí {h_val:.1f}% > ngưỡng {h_max:.1f}% → Tự bật Quạt thông thoáng (mục tiêu ≤ {safe_h:.1f}%)',
            )
            fan_safe_to_stop = False
        elif h_val > safe_h:
            fan_safe_to_stop = False
        elif not fan_stop_note:
            fan_stop_note = f'Độ ẩm không khí đã ổn định ({h_val:.1f}% ≤ {safe_h:.1f}%) → Tự tắt Quạt'

    co2_val = values.get('co2_ppm')
    c_min, c_max = bounds.get('co2_ppm', (None, None))
    if co2_val is not None and c_max is not None:
        safe_c = round(c_max - 100.0, 1)
        if co2_val > c_max and fan_trigger is None:
            fan_trigger = (
                'co2_ppm',
                co2_val,
                c_max,
                f'Nồng độ CO₂ {co2_val:.0f} ppm > {c_max:.0f} ppm → Tự bật Quạt trao đổi khí',
            )
            fan_safe_to_stop = False
        elif co2_val > safe_c:
            fan_safe_to_stop = False

    if fan_trigger is not None:
        ev = _set_actuator(db, gh, zone_id, plot_id, actuators['fan'], 'ON', *fan_trigger)
        if ev:
            events.append(ev)
    elif fan_safe_to_stop and actuators['fan'].state == 'ON':
        ref_val = t_val if t_val is not None else (h_val or 0.0)
        ref_thr = t_max if t_max is not None else (h_max or 0.0)
        ev = _set_actuator(
            db,
            gh,
            zone_id,
            plot_id,
            actuators['fan'],
            'OFF',
            'air_temperature',
            ref_val,
            ref_thr,
            fan_stop_note or 'Môi trường đã về vùng đệm an toàn → Tự tắt Quạt',
        )
        if ev:
            events.append(ev)

    # --- 2. PUMP (Irrigation when soil_moisture < min) ---
    s_val = values.get('soil_moisture')
    s_min, s_max = bounds.get('soil_moisture', (None, None))
    if s_val is not None and s_min is not None:
        span = (s_max - s_min) if (s_max is not None and s_max > s_min) else 25.0
        deadband = round(max(4.0, 0.30 * span), 2)
        safe_soil = round(s_min + deadband, 2)
        if s_val < s_min:
            ev = _set_actuator(
                db,
                gh,
                zone_id,
                plot_id,
                actuators['pump'],
                'ON',
                'soil_moisture',
                s_val,
                s_min,
                f'Độ ẩm đất {s_val:.1f}% < ngưỡng {s_min:.1f}% → Đang bật Bơm tưới ẩm (mục tiêu ≥ {safe_soil:.1f}%)',
            )
            if ev:
                events.append(ev)
        elif s_val >= safe_soil and actuators['pump'].state == 'ON':
            ev = _set_actuator(
                db,
                gh,
                zone_id,
                plot_id,
                actuators['pump'],
                'OFF',
                'soil_moisture',
                s_val,
                safe_soil,
                f'Độ ẩm đất đã đạt {s_val:.1f}% (≥ {safe_soil:.1f}%) → Đã ổn định, tự tắt Bơm',
            )
            if ev:
                events.append(ev)

    # --- 3. GROW LIGHT ---
    light_metric = (
        'bh1750_lx'
        if 'bh1750_lx' in values and bounds.get('bh1750_lx', (None, None))[0] is not None
        else 'light_lux'
    )
    l_val = values.get(light_metric)
    l_min, l_max = bounds.get(light_metric, (None, None))
    if l_val is not None and l_min is not None:
        span = (l_max - l_min) if (l_max is not None and l_max > l_min) else 10000.0
        safe_lux = round(l_min + max(1500.0, 0.25 * span), 0)
        if l_val < l_min:
            ev = _set_actuator(
                db,
                gh,
                zone_id,
                plot_id,
                actuators['light'],
                'ON',
                light_metric,
                l_val,
                l_min,
                f'Ánh sáng {l_val:.0f} lux < ngưỡng {l_min:.0f} lux → Tự bật Đèn quang hợp (mục tiêu ≥ {safe_lux:.0f} lux)',
            )
            if ev:
                events.append(ev)
        elif l_val >= safe_lux and actuators['light'].state == 'ON':
            ev = _set_actuator(
                db,
                gh,
                zone_id,
                plot_id,
                actuators['light'],
                'OFF',
                light_metric,
                l_val,
                safe_lux,
                f'Ánh sáng đã đủ {l_val:.0f} lux (≥ {safe_lux:.0f} lux) → Tự tắt Đèn quang hợp',
            )
            if ev:
                events.append(ev)

    return events


def run_autopilot_tick(
    db: Session, gh: Greenhouse, zone_id: str = '', plot_id: str = ''
) -> dict:
    """Advance physics by 1 tick for `(zone_id, plot_id)` and run closed-loop hysteresis."""
    z_id, p_id, _ = resolve_zone_plot(db, gh, zone_id, plot_id)
    values = step_environment_physics(db, gh, z_id, p_id)
    state = db.scalar(
        select(SimulationState).where(
            SimulationState.greenhouse_id == gh.id,
            SimulationState.zone_id == z_id,
            SimulationState.plot_id == p_id,
        )
    )
    auto_enabled = bool(state and state.auto_pilot_enabled)
    events: list[dict] = []
    if auto_enabled:
        events = evaluate_hysteresis_control(db, gh, values, z_id, p_id)
    db.commit()
    return {
        'greenhouse_id': gh.id,
        'zone_id': z_id,
        'plot_id': p_id,
        'auto_pilot_enabled': auto_enabled,
        'values': values,
        'events': events,
    }


_worker_started = False
_worker_lock = threading.Lock()


def _background_loop(interval_seconds: float = 3.0) -> None:
    while True:
        time.sleep(interval_seconds)
        try:
            with SessionLocal() as db:
                active_states = db.scalars(
                    select(SimulationState).where(SimulationState.auto_pilot_enabled.is_(True))
                ).all()
                for st in active_states:
                    gh = db.get(Greenhouse, st.greenhouse_id)
                    if gh is not None:
                        run_autopilot_tick(db, gh, st.zone_id, st.plot_id)
        except Exception as exc:
            print('Auto-control background tick error:', repr(exc), flush=True)


def start_auto_control_background_loop(interval_seconds: float = 3.0) -> None:
    global _worker_started
    if os.getenv('DISABLE_AUTOPILOT_THREAD', '').strip() == '1':
        return
    with _worker_lock:
        if _worker_started:
            return
        thread = threading.Thread(
            target=_background_loop,
            args=(interval_seconds,),
            name='agri-auto-control-loop',
            daemon=True,
        )
        thread.start()
        _worker_started = True
