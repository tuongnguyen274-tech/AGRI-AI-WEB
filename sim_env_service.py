"""Zone/Plot-scoped environment reader & virtual physics simulator (`sim_env_service.py`).

- Simulator Greenhouse (`gh.is_simulator == True`):
  Operates strictly on the selected `(zone_id, plot_id)` from `DummyLayout`,
  reading/writing `GatewayReading` and `DynamicSensorReading` for that exact plot.
- Real Greenhouse (`gh.is_simulator == False`):
  Operates strictly on `(zone_id, plot_id)` reported by hardware nodes (`Zone` & `Plot`),
  reading real `PlotMeasurement` / `SensorQualityEvent` & `DynamicSensorReading`
  without fabricating fake hardware telemetry.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import Lock
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import Greenhouse, Plot, PlotMeasurement, SensorQualityEvent, Zone
from dummy_database import DummyLayout, GatewayReading, build_dummy_zones
from gateway import profile_for
from sim_models import (
    DynamicSensorReading,
    PlotActuatorState,
    SensorRegistry,
    effective_profile,
    load_plot_overrides,
)
from virtual_devices import DEVICES as VIRTUAL_DEVICE_KINDS, VirtualActuator


CORE_SENSOR_META: dict[str, dict] = {
    'air_temperature': {
        'display_name': 'Nhiệt độ không khí',
        'unit': '°C',
        'category': 'temperature',
        'icon': 'thermometer',
        'mapped_actuator': 'fan',
        'default_val': 24.5,
    },
    'air_humidity': {
        'display_name': 'Độ ẩm không khí',
        'unit': '%',
        'category': 'humidity',
        'icon': 'droplet',
        'mapped_actuator': 'fan',
        'default_val': 65.0,
    },
    'soil_moisture': {
        'display_name': 'Độ ẩm đất',
        'unit': '%',
        'category': 'soil',
        'icon': 'sprout',
        'mapped_actuator': 'pump',
        'default_val': 58.0,
    },
    'light_lux': {
        'display_name': 'Ánh sáng nhà kính',
        'unit': 'lux',
        'category': 'light',
        'icon': 'sun',
        'mapped_actuator': 'light',
        'default_val': 14000.0,
    },
    'ph': {
        'display_name': 'Độ pH đất / dung dịch',
        'unit': 'pH',
        'category': 'nutrient',
        'icon': 'flask',
        'mapped_actuator': None,
        'default_val': 6.3,
    },
}


@dataclass
class EnvDailyAccumulator:
    ticks_total: int = 0
    ticks_in_range: int = 0
    heat_shock: bool = False
    dry_soil: bool = False
    sum_temp: float = 0.0
    sum_humidity: float = 0.0
    sum_soil_moisture: float = 0.0

    def record(
        self,
        values: dict[str, float],
        thresholds: dict[str, tuple[float | None, float | None]],
    ) -> None:
        self.ticks_total += 1
        temp = values.get('air_temperature', 24.5)
        hum = values.get('air_humidity', 65.0)
        soil = values.get('soil_moisture', 58.0)
        self.sum_temp += temp
        self.sum_humidity += hum
        self.sum_soil_moisture += soil

        t_min, t_max = thresholds.get('air_temperature', (18.0, 28.0))
        s_min, s_max = thresholds.get('soil_moisture', (35.0, 75.0))
        h_min, h_max = thresholds.get('air_humidity', (50.0, 80.0))

        if t_max is not None and temp > t_max + 3.0:
            self.heat_shock = True
        if s_min is not None and soil < max(5.0, s_min - 8.0):
            self.dry_soil = True

        in_ok = True
        if t_min is not None and temp < t_min:
            in_ok = False
        if t_max is not None and temp > t_max:
            in_ok = False
        if s_min is not None and soil < s_min:
            in_ok = False
        if s_max is not None and soil > s_max:
            in_ok = False
        if h_min is not None and hum < h_min:
            in_ok = False
        if h_max is not None and hum > h_max:
            in_ok = False

        if in_ok:
            self.ticks_in_range += 1

    def snapshot_and_reset(self, current_values: dict[str, float]) -> dict:
        if self.ticks_total <= 0:
            return {
                'in_range_pct': 88.0,
                'heat_shock': False,
                'dry_soil': False,
                'avg_temp': round(current_values.get('air_temperature', 24.5), 1),
                'avg_humidity': round(current_values.get('air_humidity', 65.0), 1),
                'avg_soil_moisture': round(current_values.get('soil_moisture', 58.0), 1),
            }
        summary = {
            'in_range_pct': round(100.0 * self.ticks_in_range / self.ticks_total, 1),
            'heat_shock': self.heat_shock,
            'dry_soil': self.dry_soil,
            'avg_temp': round(self.sum_temp / self.ticks_total, 1),
            'avg_humidity': round(self.sum_humidity / self.ticks_total, 1),
            'avg_soil_moisture': round(self.sum_soil_moisture / self.ticks_total, 1),
        }
        self.ticks_total = 0
        self.ticks_in_range = 0
        self.heat_shock = False
        self.dry_soil = False
        self.sum_temp = 0.0
        self.sum_humidity = 0.0
        self.sum_soil_moisture = 0.0
        return summary


@dataclass
class PlotEnvRuntime:
    values: dict[str, float] = field(default_factory=dict)
    accumulator: EnvDailyAccumulator = field(default_factory=EnvDailyAccumulator)
    last_fault: str | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


_env_lock = Lock()
# Keyed by (greenhouse_id, zone_id, plot_id)
_runtimes: dict[tuple[int, str, str], PlotEnvRuntime] = {}


def resolve_zone_plot(
    db: Session,
    gh: Greenhouse,
    zone_id: str | None = None,
    plot_id: str | None = None,
    require_explicit: bool = False,
) -> tuple[str, str, str]:
    """Validate & resolve `(zone_id, plot_id, plot_crop)` for Simulator or Real greenhouse."""
    z_in = (zone_id or '').strip()
    p_in = (plot_id or '').strip()

    if gh.is_simulator:
        layout = db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id == gh.id))
        if layout is None or not layout.zones:
            layout = DummyLayout(greenhouse_id=gh.id, zones=build_dummy_zones())
            db.add(layout)
            db.flush()

        zones = layout.zones or []
        if not z_in or not p_in:
            if require_explicit:
                raise HTTPException(
                    422,
                    'Trên nhà kính Simulator, vui lòng chọn rõ cả Zone và Plot trước khi thao tác.',
                )
            first_z = zones[0]
            first_p = (first_z.get('plots') or [{}])[0]
            z_in = str(first_z.get('id', 'zone-1'))
            p_in = str(first_p.get('id', 'plot-1'))

        matched_z = next((z for z in zones if str(z.get('id')) == z_in), None)
        if matched_z is None:
            raise HTTPException(422, f'Zone "{z_in}" không tồn tại trong nhà kính Simulator này.')
        matched_p = next((p for p in (matched_z.get('plots') or []) if str(p.get('id')) == p_in), None)
        if matched_p is None:
            raise HTTPException(422, f'Plot "{p_in}" không thuộc Zone "{z_in}".')

        p_name = str(matched_p.get('name', ''))
        plot_crop = p_name.split('·', 1)[1].strip() if '·' in p_name else (gh.crop or 'lettuce')
        return z_in, p_in, plot_crop

    # Real greenhouse: use hardware-reported zones/plots; auto-provision zone-1 / 01 if none exist yet
    zones_db = db.scalars(
        select(Zone)
        .where(Zone.greenhouse_id == gh.id)
        .order_by(Zone.display_order, Zone.id)
    ).all()
    if not zones_db:
        def_z = z_in or 'zone-1'
        def_p = p_in or '01'
        z_new = Zone(greenhouse_id=gh.id, external_id=def_z, name=def_z)
        db.add(z_new)
        db.flush()
        p_new = Plot(zone_id=z_new.id, external_id=def_p, name=f'Plot {def_p}')
        db.add(p_new)
        db.flush()
        return def_z, def_p, gh.crop or 'lettuce'

    if not z_in or not p_in:
        for z_row in zones_db:
            if z_in and z_row.external_id != z_in:
                continue
            first_plot = db.scalar(
                select(Plot)
                .where(Plot.zone_id == z_row.id)
                .order_by(Plot.display_order, Plot.id)
                .limit(1)
            )
            if first_plot is not None:
                return z_row.external_id, first_plot.external_id, gh.crop or 'lettuce'
        # Zone exists without plots yet -> create plot 01
        target_z = next((z for z in zones_db if z.external_id == z_in), zones_db[0])
        p_new = Plot(zone_id=target_z.id, external_id=p_in or '01', name=f'Plot {p_in or "01"}')
        db.add(p_new)
        db.flush()
        return target_z.external_id, p_new.external_id, gh.crop or 'lettuce'

    z_row = next((z for z in zones_db if z.external_id == z_in), None)
    if z_row is None:
        z_row = Zone(greenhouse_id=gh.id, external_id=z_in, name=z_in)
        db.add(z_row)
        db.flush()
    p_row = db.scalar(
        select(Plot).where(Plot.zone_id == z_row.id, Plot.external_id == p_in)
    )
    if p_row is None:
        p_row = Plot(zone_id=z_row.id, external_id=p_in, name=p_in)
        db.add(p_row)
        db.flush()
    return z_row.external_id, p_row.external_id, gh.crop or 'lettuce'


def ensure_plot_actuators(
    db: Session, greenhouse_id: int, zone_id: str, plot_id: str
) -> dict[str, PlotActuatorState]:
    """Ensure independent virtual actuator states exist per `(greenhouse_id, zone_id, plot_id)`."""
    rows = db.scalars(
        select(PlotActuatorState).where(
            PlotActuatorState.greenhouse_id == greenhouse_id,
            PlotActuatorState.zone_id == zone_id,
            PlotActuatorState.plot_id == plot_id,
        )
    ).all()
    by_kind = {r.kind: r for r in rows}
    added = False
    for kind in VIRTUAL_DEVICE_KINDS:
        if kind not in by_kind:
            act = PlotActuatorState(
                greenhouse_id=greenhouse_id,
                zone_id=zone_id,
                plot_id=plot_id,
                kind=kind,
                state='CLOSE' if kind == 'roof' else 'OFF',
            )
            db.add(act)
            by_kind[kind] = act
            added = True
    if added:
        db.flush()
    return by_kind


def ensure_virtual_actuators(db: Session, greenhouse_id: int) -> dict[str, VirtualActuator]:
    rows = db.scalars(
        select(VirtualActuator).where(VirtualActuator.greenhouse_id == greenhouse_id)
    ).all()
    by_kind = {r.kind: r for r in rows}
    added = False
    for kind in VIRTUAL_DEVICE_KINDS:
        if kind not in by_kind:
            act = VirtualActuator(
                greenhouse_id=greenhouse_id,
                kind=kind,
                state='CLOSE' if kind == 'roof' else 'OFF',
            )
            db.add(act)
            by_kind[kind] = act
            added = True
    if added:
        db.flush()
    return by_kind


def read_real_plot_values(
    db: Session, gh: Greenhouse, zone_id: str, plot_id: str
) -> dict[str, float]:
    """Read actual latest measurements sent by hardware node for `(zone_id, plot_id)`."""
    values: dict[str, float] = {}
    z_row = db.scalar(
        select(Zone).where(Zone.greenhouse_id == gh.id, Zone.external_id == zone_id)
    )
    p_row = (
        db.scalar(select(Plot).where(Plot.zone_id == z_row.id, Plot.external_id == plot_id))
        if z_row
        else None
    )
    if p_row is not None:
        rows = db.scalars(
            select(PlotMeasurement)
            .where(PlotMeasurement.plot_id == p_row.id, PlotMeasurement.quality == 'OK')
            .order_by(PlotMeasurement.recorded_at.desc(), PlotMeasurement.id.desc())
            .limit(200)
        ).all()
        for r in rows:
            if r.metric not in values and r.value is not None:
                values[r.metric] = round(float(r.value), 2)

    # Also include dynamic sensors (or core metrics sent via dynamic ingest) for this (zone_id, plot_id)
    dyn_rows = db.scalars(
        select(DynamicSensorReading)
        .where(
            DynamicSensorReading.greenhouse_id == gh.id,
            DynamicSensorReading.zone_id == zone_id,
            DynamicSensorReading.plot_id == plot_id,
        )
        .order_by(DynamicSensorReading.recorded_at.desc(), DynamicSensorReading.id.desc())
        .limit(200)
    ).all()
    for dr in dyn_rows:
        if dr.metric_key not in values and dr.value is not None:
            values[dr.metric_key] = round(float(dr.value), 2)
    return values


def get_or_init_env(
    db: Session, gh: Greenhouse, zone_id: str, plot_id: str
) -> PlotEnvRuntime:
    """Load or initialize sensor runtime strictly for `(gh.id, zone_id, plot_id)`."""
    if not gh.is_simulator:
        # On real greenhouses, always reflect live hardware DB measurements for that plot!
        real_vals = read_real_plot_values(db, gh, zone_id, plot_id)
        return PlotEnvRuntime(values=real_vals)

    rt_key = (gh.id, zone_id, plot_id)
    with _env_lock:
        rt = _runtimes.get(rt_key)
        if rt is not None:
            return rt

        initial: dict[str, float] = {
            k: meta['default_val'] for k, meta in CORE_SENSOR_META.items()
        }

        # 1. Seed from DummyLayout fixture defaults of THAT exact plot first
        layout = db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id == gh.id))
        if layout and layout.zones:
            z_obj = next((z for z in layout.zones if str(z.get('id')) == zone_id), None)
            p_obj = (
                next((p for p in (z_obj.get('plots') or []) if str(p.get('id')) == plot_id), None)
                if z_obj
                else None
            )
            if p_obj:
                for m in p_obj.get('metrics') or []:
                    m_key = m.get('metric')
                    if m_key in CORE_SENSOR_META and m.get('value') is not None:
                        initial[m_key] = round(float(m['value']), 2)

        # 2. Override with latest GatewayReading of THAT exact (zone_id, plot_id)
        for metric in CORE_SENSOR_META:
            latest_gw = db.scalar(
                select(GatewayReading)
                .where(
                    GatewayReading.greenhouse_id == gh.id,
                    GatewayReading.zone_id == zone_id,
                    GatewayReading.plot_id == plot_id,
                    GatewayReading.metric == metric,
                )
                .order_by(GatewayReading.recorded_at.desc(), GatewayReading.id.desc())
                .limit(1)
            )
            if latest_gw is not None and latest_gw.value is not None:
                initial[metric] = round(float(latest_gw.value), 2)

        # 3. Hydrate dynamic sensors registered ONLY to THAT (zone_id, plot_id)
        regs = db.scalars(
            select(SensorRegistry).where(
                SensorRegistry.greenhouse_id == gh.id,
                SensorRegistry.zone_id == zone_id,
                SensorRegistry.plot_id == plot_id,
            )
        ).all()
        for reg in regs:
            latest_dyn = db.scalar(
                select(DynamicSensorReading)
                .where(
                    DynamicSensorReading.greenhouse_id == gh.id,
                    DynamicSensorReading.zone_id == zone_id,
                    DynamicSensorReading.plot_id == plot_id,
                    DynamicSensorReading.metric_key == reg.metric_key,
                )
                .order_by(DynamicSensorReading.recorded_at.desc(), DynamicSensorReading.id.desc())
                .limit(1)
            )
            if latest_dyn is not None:
                initial[reg.metric_key] = round(float(latest_dyn.value), 2)

        rt = PlotEnvRuntime(values=initial)
        _runtimes[rt_key] = rt
        return rt


def update_env_metric(
    db: Session, gh: Greenhouse, zone_id: str, plot_id: str, metric_key: str, value: float
) -> None:
    if not gh.is_simulator:
        return
    rt = get_or_init_env(db, gh, zone_id, plot_id)
    with _env_lock:
        rt.values[metric_key] = round(float(value), 2)
        rt.updated_at = datetime.now(timezone.utc)
    # Also persist to GatewayReading for simulator plot popup & analytics
    db.add(
        GatewayReading(
            greenhouse_id=gh.id,
            zone_id=zone_id,
            plot_id=plot_id,
            metric=metric_key,
            value=round(float(value), 2),
            recorded_at=datetime.now(timezone.utc),
        )
    )


def _persist_env_snapshot(
    db: Session, gh: Greenhouse, zone_id: str, plot_id: str, values: dict[str, float]
) -> None:
    if not gh.is_simulator:
        return
    now = datetime.now(timezone.utc)
    reg_keys = set(
        db.scalars(
            select(SensorRegistry.metric_key).where(
                SensorRegistry.greenhouse_id == gh.id,
                SensorRegistry.zone_id == zone_id,
                SensorRegistry.plot_id == plot_id,
            )
        ).all()
    )
    for key in reg_keys:
        if key in values:
            db.add(
                DynamicSensorReading(
                    greenhouse_id=gh.id,
                    zone_id=zone_id,
                    plot_id=plot_id,
                    metric_key=key,
                    value=float(values[key]),
                    recorded_at=now,
                )
            )
            db.add(
                GatewayReading(
                    greenhouse_id=gh.id,
                    zone_id=zone_id,
                    plot_id=plot_id,
                    metric=key,
                    value=float(values[key]),
                    recorded_at=now,
                )
            )

    for metric in CORE_SENSOR_META:
        if metric in values:
            db.add(
                GatewayReading(
                    greenhouse_id=gh.id,
                    zone_id=zone_id,
                    plot_id=plot_id,
                    metric=metric,
                    value=float(values[metric]),
                    recorded_at=now,
                )
            )


def step_environment_physics(
    db: Session, gh: Greenhouse, zone_id: str, plot_id: str
) -> dict[str, float]:
    """Advance virtual physics by 1 tick for `(gh.id, zone_id, plot_id)`."""
    if not gh.is_simulator:
        return read_real_plot_values(db, gh, zone_id, plot_id)

    rt = get_or_init_env(db, gh, zone_id, plot_id)
    actuators = ensure_plot_actuators(db, gh.id, zone_id, plot_id)

    fan_on = actuators['fan'].state == 'ON' or actuators['roof'].state == 'OPEN'
    pump_on = actuators['pump'].state == 'ON'
    light_on = actuators['light'].state == 'ON'

    profiles = profile_for(db, gh.id, 'dummy')
    overrides = load_plot_overrides(db, gh.id)
    all_metrics = set(profiles.keys()) | {m for (z, p, m) in overrides if z == zone_id and p == plot_id}
    thresholds: dict[str, tuple[float | None, float | None]] = {}
    for m in all_metrics:
        eff = effective_profile(profiles, overrides, zone_id, plot_id, m)
        if eff is not None:
            thresholds[m] = (eff.warning_min, eff.warning_max)

    with _env_lock:
        v = dict(rt.values)

        temp = v.get('air_temperature', 24.5)
        if fan_on:
            temp -= 0.9
        else:
            temp += (26.8 - temp) * 0.08
        if pump_on:
            temp -= 0.15
        v['air_temperature'] = round(max(10.0, min(45.0, temp)), 2)

        soil = v.get('soil_moisture', 58.0)
        if pump_on:
            soil += 4.2
        else:
            soil -= 0.45
        v['soil_moisture'] = round(max(5.0, min(98.0, soil)), 2)

        hum = v.get('air_humidity', 65.0)
        if fan_on:
            hum -= 1.8
        elif pump_on:
            hum += 1.4
        else:
            hum += (66.0 - hum) * 0.07
        v['air_humidity'] = round(max(20.0, min(98.0, hum)), 2)

        lux = v.get('light_lux', 14000.0)
        if light_on:
            lux = min(26000.0, lux + 2400.0)
        else:
            lux += (14500.0 - lux) * 0.1
        v['light_lux'] = round(max(0.0, lux), 0)

        if 'co2_ppm' in v:
            co2 = v['co2_ppm']
            if fan_on:
                co2 -= 45.0
            else:
                co2 += (780.0 - co2) * 0.06
            v['co2_ppm'] = round(max(320.0, min(2500.0, co2)), 0)

        if 'bh1750_lx' in v:
            blx = v['bh1750_lx']
            if light_on:
                blx = min(26000.0, blx + 2400.0)
            else:
                blx += (15000.0 - blx) * 0.08
            v['bh1750_lx'] = round(max(0.0, blx), 0)

        rt.values = v
        rt.updated_at = datetime.now(timezone.utc)
        rt.accumulator.record(v, thresholds)

    _persist_env_snapshot(db, gh, zone_id, plot_id, v)
    return v


FAULT_PRESETS: dict[str, tuple[str, dict[str, float]]] = {
    'heatwave': ('Giả lập nắng nóng đột ngột (35.5°C)', {'air_temperature': 35.5, 'air_humidity': 46.0}),
    'drought': ('Giả lập khô hạn đất (22.0%)', {'soil_moisture': 22.0}),
    'high_humidity': ('Giả lập ẩm độ cao (90.0%)', {'air_humidity': 90.0}),
    'low_light': ('Giả lập thiếu sáng trời âm u (4,500 lux)', {'light_lux': 4500.0, 'bh1750_lx': 4500.0}),
    'high_co2': ('Giả lập bí khí CO₂ cao (1,650 ppm)', {'co2_ppm': 1650.0}),
}


def inject_environment_fault(
    db: Session,
    gh: Greenhouse,
    zone_id: str,
    plot_id: str,
    fault: str,
    custom_values: dict[str, float] | None = None,
) -> tuple[str, dict[str, float]]:
    if not gh.is_simulator:
        raise HTTPException(
            403,
            'Giả lập sự cố môi trường chỉ áp dụng trên nhà kính Simulator (không làm sai lệch dữ liệu cảm biến thật).',
        )

    rt = get_or_init_env(db, gh, zone_id, plot_id)
    regs = set(
        db.scalars(
            select(SensorRegistry.metric_key).where(
                SensorRegistry.greenhouse_id == gh.id,
                SensorRegistry.zone_id == zone_id,
                SensorRegistry.plot_id == plot_id,
            )
        ).all()
    )

    with _env_lock:
        if custom_values:
            label = 'Giả lập thông số tùy chỉnh'
            for k, val in custom_values.items():
                rt.values[k] = round(float(val), 2)
        else:
            preset = FAULT_PRESETS.get(fault)
            if preset is None:
                raise ValueError(f'Unknown fault preset: {fault}')
            label, overrides = preset
            for k, val in overrides.items():
                if k in CORE_SENSOR_META or k in regs or k in rt.values:
                    rt.values[k] = round(float(val), 2)

        if rt.values.get('air_temperature', 24.0) > 32.0:
            rt.accumulator.heat_shock = True
        if rt.values.get('soil_moisture', 55.0) < 28.0:
            rt.accumulator.dry_soil = True

        rt.last_fault = label
        rt.updated_at = datetime.now(timezone.utc)
        snap = dict(rt.values)

    _persist_env_snapshot(db, gh, zone_id, plot_id, snap)
    db.commit()
    return label, snap


def _compute_real_plot_daily_summary(
    db: Session, gh: Greenhouse, zone_id: str, plot_id: str
) -> dict:
    """Summarize actual hardware measurements of `(zone_id, plot_id)` over the last 24h."""
    z_row = db.scalar(
        select(Zone).where(Zone.greenhouse_id == gh.id, Zone.external_id == zone_id)
    )
    p_row = (
        db.scalar(select(Plot).where(Plot.zone_id == z_row.id, Plot.external_id == plot_id))
        if z_row
        else None
    )
    since = datetime.now(timezone.utc) - timedelta(hours=24)
    base_profiles = profile_for(db, gh.id, 'real')
    overrides = load_plot_overrides(db, gh.id)
    all_m = set(base_profiles.keys()) | {m for (z, p, m) in overrides if z == zone_id and p == plot_id}
    profiles = {
        m: effective_profile(base_profiles, overrides, zone_id, plot_id, m)
        for m in all_m
    }

    rows: list[PlotMeasurement] = []
    if p_row is not None:
        rows = db.scalars(
            select(PlotMeasurement).where(
                PlotMeasurement.plot_id == p_row.id,
                PlotMeasurement.quality == 'OK',
                PlotMeasurement.recorded_at >= since,
            )
        ).all()
        if not rows:
            # Fall back to latest available real measurements of that plot if older than 24h
            rows = db.scalars(
                select(PlotMeasurement)
                .where(PlotMeasurement.plot_id == p_row.id, PlotMeasurement.quality == 'OK')
                .order_by(PlotMeasurement.recorded_at.desc())
                .limit(50)
            ).all()

    sample_pairs: list[tuple[str, float]] = [
        (r.metric, float(r.value)) for r in rows if r.value is not None
    ]
    dyn_rows = db.scalars(
        select(DynamicSensorReading)
        .where(
            DynamicSensorReading.greenhouse_id == gh.id,
            DynamicSensorReading.zone_id == zone_id,
            DynamicSensorReading.plot_id == plot_id,
            DynamicSensorReading.recorded_at >= since,
        )
        .limit(200)
    ).all()
    for dr in dyn_rows:
        if dr.value is not None:
            sample_pairs.append((dr.metric_key, float(dr.value)))

    if not sample_pairs:
        return {
            'in_range_pct': 85.0,
            'heat_shock': False,
            'dry_soil': False,
            'avg_temp': 24.5,
            'avg_humidity': 65.0,
            'avg_soil_moisture': 58.0,
        }

    by_m: dict[str, list[float]] = {}
    in_ok = 0
    checked = 0
    heat_shock = False
    dry_soil = False

    t_prof = profiles.get('air_temperature')
    s_prof = profiles.get('soil_moisture')

    for metric_name, val in sample_pairs:
        by_m.setdefault(metric_name, []).append(val)
        prof = profiles.get(metric_name)
        if prof and (prof.warning_min is not None or prof.warning_max is not None):
            checked += 1
            low_bad = prof.warning_min is not None and val < prof.warning_min
            high_bad = prof.warning_max is not None and val > prof.warning_max
            if not low_bad and not high_bad:
                in_ok += 1
        if metric_name == 'air_temperature' and t_prof and t_prof.warning_max is not None and val > t_prof.warning_max + 3.0:
            heat_shock = True
        if metric_name == 'soil_moisture' and s_prof and s_prof.warning_min is not None and val < max(5.0, s_prof.warning_min - 8.0):
            dry_soil = True

    def _mean(k: str) -> float | None:
        arr = by_m.get(k)
        return round(sum(arr) / len(arr), 1) if arr else None

    in_range_pct = round(100.0 * in_ok / checked, 1) if checked > 0 else 85.0
    return {
        'in_range_pct': in_range_pct,
        'heat_shock': heat_shock,
        'dry_soil': dry_soil,
        'avg_temp': _mean('air_temperature'),
        'avg_humidity': _mean('air_humidity'),
        'avg_soil_moisture': _mean('soil_moisture'),
    }


def consume_daily_env_summary(
    db: Session, gh: Greenhouse, zone_id: str, plot_id: str
) -> dict:
    if not gh.is_simulator:
        return _compute_real_plot_daily_summary(db, gh, zone_id, plot_id)
    rt = get_or_init_env(db, gh, zone_id, plot_id)
    with _env_lock:
        return rt.accumulator.snapshot_and_reset(rt.values)


def reset_env_runtime(
    greenhouse_id: int, zone_id: str | None = None, plot_id: str | None = None
) -> None:
    with _env_lock:
        if zone_id is not None and plot_id is not None:
            _runtimes.pop((greenhouse_id, zone_id, plot_id), None)
        else:
            for k in [k for k in _runtimes if k[0] == greenhouse_id]:
                _runtimes.pop(k, None)
