"""Lightweight virtual greenhouse physics simulator (Người 1 - sim_env_service.py).

Models how virtual sensors drift naturally over time and respond when virtual
actuators (fan, pump, light, roof) are switched ON/OFF, plus fault injection
for 15-second live defense demos.
"""
from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import Lock
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import Greenhouse
from dummy_database import DummyLayout, GatewayReading
from gateway import MonitoringProfile, profile_for
from sim_models import DynamicSensorReading, SensorRegistry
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
class GreenhouseEnvRuntime:
    values: dict[str, float] = field(default_factory=dict)
    accumulator: EnvDailyAccumulator = field(default_factory=EnvDailyAccumulator)
    last_fault: str | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


_env_lock = Lock()
_runtimes: dict[int, GreenhouseEnvRuntime] = {}


def ensure_virtual_actuators(db: Session, greenhouse_id: int) -> dict[str, VirtualActuator]:
    """Ensure fan, pump, light, roof exist for the greenhouse and return them by kind."""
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


def get_or_init_env(db: Session, gh: Greenhouse) -> GreenhouseEnvRuntime:
    """Load or initialize current virtual sensor values for a greenhouse."""
    with _env_lock:
        rt = _runtimes.get(gh.id)
        if rt is not None:
            return rt

        initial: dict[str, float] = {
            k: meta['default_val'] for k, meta in CORE_SENSOR_META.items()
        }

        # Hydrate from latest GatewayReading if available
        for metric in CORE_SENSOR_META:
            latest_gw = db.scalar(
                select(GatewayReading)
                .where(
                    GatewayReading.greenhouse_id == gh.id,
                    GatewayReading.metric == metric,
                )
                .order_by(GatewayReading.recorded_at.desc(), GatewayReading.id.desc())
                .limit(1)
            )
            if latest_gw is not None and latest_gw.value is not None:
                initial[metric] = round(float(latest_gw.value), 2)

        # Hydrate dynamic sensors from SensorRegistry + DynamicSensorReading
        regs = db.scalars(
            select(SensorRegistry).where(SensorRegistry.greenhouse_id == gh.id)
        ).all()
        for reg in regs:
            latest_dyn = db.scalar(
                select(DynamicSensorReading)
                .where(
                    DynamicSensorReading.greenhouse_id == gh.id,
                    DynamicSensorReading.metric_key == reg.metric_key,
                )
                .order_by(DynamicSensorReading.recorded_at.desc(), DynamicSensorReading.id.desc())
                .limit(1)
            )
            if latest_dyn is not None:
                initial[reg.metric_key] = round(float(latest_dyn.value), 2)

        rt = GreenhouseEnvRuntime(values=initial)
        _runtimes[gh.id] = rt
        return rt


def update_env_metric(db: Session, gh: Greenhouse, metric_key: str, value: float) -> None:
    rt = get_or_init_env(db, gh)
    with _env_lock:
        rt.values[metric_key] = round(float(value), 2)
        rt.updated_at = datetime.now(timezone.utc)


def _persist_env_snapshot(db: Session, gh: Greenhouse, values: dict[str, float]) -> None:
    """Persist simulated readings into DynamicSensorReading and (for simulators) GatewayReading."""
    now = datetime.now(timezone.utc)

    # Save dynamic sensor readings for registered dynamic sensors
    reg_keys = set(
        db.scalars(
            select(SensorRegistry.metric_key).where(SensorRegistry.greenhouse_id == gh.id)
        ).all()
    )
    for key in reg_keys:
        if key in values:
            db.add(
                DynamicSensorReading(
                    greenhouse_id=gh.id,
                    metric_key=key,
                    value=float(values[key]),
                    recorded_at=now,
                )
            )

    # For simulator greenhouses, also write first plot GatewayReading so Overview stays live
    if gh.is_simulator:
        layout = db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id == gh.id))
        zone_id, plot_id = 'zone-1', 'plot-1'
        if layout and layout.zones:
            z0 = layout.zones[0]
            zone_id = str(z0.get('id', 'zone-1'))
            plots = z0.get('plots') or []
            if plots:
                plot_id = str(plots[0].get('id', 'plot-1'))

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


def step_environment_physics(db: Session, gh: Greenhouse) -> dict[str, float]:
    """Advance virtual environment by 1 tick (~3s) according to actuator states."""
    rt = get_or_init_env(db, gh)
    actuators = ensure_virtual_actuators(db, gh.id)

    fan_on = actuators['fan'].state == 'ON' or actuators['roof'].state == 'OPEN'
    pump_on = actuators['pump'].state == 'ON'
    light_on = actuators['light'].state == 'ON'

    mode = 'dummy' if gh.is_simulator else 'real'
    profiles = profile_for(db, gh.id, mode)
    thresholds: dict[str, tuple[float | None, float | None]] = {
        m: (p.warning_min, p.warning_max) for m, p in profiles.items()
    }

    with _env_lock:
        v = dict(rt.values)

        # 1. Air temperature (°C)
        temp = v.get('air_temperature', 24.5)
        if fan_on:
            temp -= 0.9
        else:
            # Gentle daytime warming drift toward 26.8°C
            ambient_target = 26.8
            temp += (ambient_target - temp) * 0.08
        if pump_on:
            temp -= 0.15
        v['air_temperature'] = round(max(10.0, min(45.0, temp)), 2)

        # 2. Soil moisture (%)
        soil = v.get('soil_moisture', 58.0)
        if pump_on:
            soil += 4.2
        else:
            # Natural evapotranspiration drying
            soil -= 0.45
        v['soil_moisture'] = round(max(5.0, min(98.0, soil)), 2)

        # 3. Air humidity (%)
        hum = v.get('air_humidity', 65.0)
        if fan_on:
            hum -= 1.8
        elif pump_on:
            hum += 1.4
        else:
            hum += (66.0 - hum) * 0.07
        v['air_humidity'] = round(max(20.0, min(98.0, hum)), 2)

        # 4. Light intensity (lux)
        lux = v.get('light_lux', 14000.0)
        if light_on:
            lux = min(26000.0, lux + 2400.0)
        else:
            lux += (14500.0 - lux) * 0.1
        v['light_lux'] = round(max(0.0, lux), 0)

        # 5. Optional dynamic sensors (e.g., co2_ppm, bh1750_lx)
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

    _persist_env_snapshot(db, gh, v)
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
    fault: str,
    custom_values: dict[str, float] | None = None,
) -> tuple[str, dict[str, float]]:
    """Inject an environmental fault/spike to demonstrate closed-loop recovery."""
    rt = get_or_init_env(db, gh)
    regs = set(
        db.scalars(
            select(SensorRegistry.metric_key).where(SensorRegistry.greenhouse_id == gh.id)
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
                # Only set dynamic keys if already discovered or core
                if k in CORE_SENSOR_META or k in regs or k in rt.values:
                    rt.values[k] = round(float(val), 2)

        if rt.values.get('air_temperature', 24.0) > 32.0:
            rt.accumulator.heat_shock = True
        if rt.values.get('soil_moisture', 55.0) < 28.0:
            rt.accumulator.dry_soil = True

        rt.last_fault = label
        rt.updated_at = datetime.now(timezone.utc)
        snap = dict(rt.values)

    _persist_env_snapshot(db, gh, snap)
    db.commit()
    return label, snap


def consume_daily_env_summary(db: Session, gh: Greenhouse) -> dict:
    rt = get_or_init_env(db, gh)
    with _env_lock:
        return rt.accumulator.snapshot_and_reset(rt.values)


def reset_env_runtime(greenhouse_id: int) -> None:
    with _env_lock:
        _runtimes.pop(greenhouse_id, None)
