"""Shared LLM schemas, Hard Safety Bounds threshold applier, Growth Simulator LLM, and Sensor Auto-Discovery."""
import json
import os
import time
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import Greenhouse
from gateway import MonitoringProfile
from operations import Actuator, Alert, AutomationRule
from sim_models import PlotThresholdOverride, SensorRegistry

_client_cache: dict[str, Any] = {}

# Hard Safety Bounds per metric to prevent LLM hallucinations from setting unsafe thresholds.
HARD_SAFETY_BOUNDS: dict[str, tuple[float, float]] = {
    'air_temperature': (10.0, 40.0),
    'soil_temperature': (10.0, 38.0),
    'air_humidity': (20.0, 95.0),
    'soil_moisture': (10.0, 95.0),
    'ph': (4.0, 8.5),
    'ec': (0.2, 5.0),
    'light_lux': (0.0, 100000.0),
    'bh1750_lx': (0.0, 100000.0),
    'co2_ppm': (250.0, 3000.0),
}

STAGE_DEFAULT_THRESHOLDS: dict[str, list[dict]] = {
    'seedling': [
        {'metric': 'air_temperature', 'min': 20.0, 'max': 25.0, 'reason': 'Giai đoạn cây con (seedling) cần nhiệt độ mát ổn định'},
        {'metric': 'air_humidity', 'min': 65.0, 'max': 85.0, 'reason': 'Cây con cần độ ẩm không khí cao để tránh héo'},
        {'metric': 'soil_moisture', 'min': 55.0, 'max': 75.0, 'reason': 'Giữ ẩm đất đều cho rễ non phát triển'},
    ],
    'vegetative': [
        {'metric': 'air_temperature', 'min': 18.0, 'max': 26.0, 'reason': 'Giai đoạn sinh trưởng thân lá (vegetative)'},
        {'metric': 'air_humidity', 'min': 55.0, 'max': 75.0, 'reason': 'Giảm nhẹ độ ẩm để tăng thoát hơi nước và hấp thu khoáng'},
        {'metric': 'soil_moisture', 'min': 45.0, 'max': 70.0, 'reason': 'Độ ẩm đất tối ưu cho phát triển tán lá'},
    ],
    'harvest': [
        {'metric': 'air_temperature', 'min': 16.0, 'max': 24.0, 'reason': 'Giai đoạn cận thu hoạch (harvest) giúp lá giòn và ít đắng'},
        {'metric': 'air_humidity', 'min': 50.0, 'max': 70.0, 'reason': 'Hạn chế nấm bệnh trước khi thu hoạch'},
        {'metric': 'soil_moisture', 'min': 40.0, 'max': 65.0, 'reason': 'Giảm nhẹ ẩm đất để tích lũy chất khô'},
    ],
}


class ThresholdUpdate(BaseModel):
    metric: str = Field(min_length=1, max_length=60)
    min: float
    max: float
    reason: str = Field(default='', max_length=300)


class SimStepOutput(BaseModel):
    growth_delta_cm: float
    health_delta: int
    stage: Literal['seedling', 'vegetative', 'harvest']
    recommended_thresholds: list[ThresholdUpdate] = Field(default_factory=list)
    daily_narrative: str = Field(min_length=1, max_length=600)


class SensorDiscoveryOutput(BaseModel):
    metric_key: str
    display_name: str
    unit: str = ''
    category: str = 'custom'
    icon: str = 'activity'
    default_min: float | None = None
    default_max: float | None = None
    mapped_actuator: str | None = None


def _get_gemini_client(api_key: str):
    from google import genai

    client = _client_cache.get(api_key)
    if client is None:
        client = genai.Client(api_key=api_key)
        _client_cache.clear()
        _client_cache[api_key] = client
    return client


def _call_gemini_json(
    prompt: str,
    schema: type[BaseModel],
    system_instruction: str,
    temperature: float = 0.2,
) -> BaseModel:
    from google.genai import types

    api_key = os.getenv('GEMINI_API_KEY', '').strip()
    if not api_key:
        raise RuntimeError('GEMINI_API_KEY is not configured')

    client = _get_gemini_client(api_key)
    models_to_try = ['gemini-3.5-flash-lite', 'gemini-4-hydrogen']
    last_exc: Exception | None = None
    for idx, model_name in enumerate(models_to_try):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=[types.Content(role='user', parts=[types.Part.from_text(text=prompt)])],
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    temperature=temperature,
                    response_mime_type='application/json',
                    response_schema=schema,
                ),
            )
            raw_text = (response.text or '').strip()
            if not raw_text:
                raise ValueError(f'Empty response from {model_name}')
            return schema.model_validate(json.loads(raw_text))
        except Exception as exc:
            last_exc = exc
            if idx < len(models_to_try) - 1:
                time.sleep(0.4)
                continue
            raise
    raise last_exc or RuntimeError('Gemini call failed')


def clamp_threshold_bounds(metric: str, min_val: float, max_val: float) -> tuple[float, float] | None:
    """Clamp proposed min/max to Hard Safety Bounds; return None if invalid."""
    bounds = HARD_SAFETY_BOUNDS.get(metric)
    if bounds is not None:
        hard_min, hard_max = bounds
        min_val = max(hard_min, min(hard_max, float(min_val)))
        max_val = max(hard_min, min(hard_max, float(max_val)))
    else:
        min_val = float(min_val)
        max_val = float(max_val)

    if min_val >= max_val:
        return None
    return round(min_val, 2), round(max_val, 2)


def sync_actuator_hysteresis_rules(
    db: Session,
    gh_id: int,
    metric: str,
    safe_min: float,
    safe_max: float,
    enable_if_auto: bool = True,
) -> int:
    """Sync `AutomationRule` (operations.py) on registered real Actuators to match updated thresholds."""
    span = max(0.5, safe_max - safe_min)
    # Map metric -> (target actuator kinds, on_above, trigger, recovery)
    rule_specs: list[tuple[tuple[str, ...], bool, float, float]] = []
    if metric == 'air_temperature':
        deadband = round(max(1.5, 0.25 * span), 2)
        rule_specs.append((('fan', 'roof'), True, safe_max, round(safe_max - deadband, 2)))
    elif metric == 'soil_moisture':
        deadband = round(max(4.0, 0.30 * span), 2)
        rule_specs.append((('pump',), False, safe_min, round(safe_min + deadband, 2)))
    elif metric in ('light_lux', 'bh1750_lx'):
        deadband = round(max(1500.0, 0.25 * span), 0)
        rule_specs.append((('light',), False, safe_min, round(safe_min + deadband, 0)))
    elif metric == 'air_humidity':
        deadband = round(max(3.0, 0.25 * span), 2)
        rule_specs.append((('fan',), True, safe_max, round(safe_max - deadband, 2)))

    if not rule_specs:
        return 0

    synced = 0
    for kinds, on_above, trig, recov in rule_specs:
        acts = db.scalars(
            select(Actuator).where(
                Actuator.greenhouse_id == gh_id,
                Actuator.kind.in_(kinds),
            )
        ).all()
        for act in acts:
            rule = db.scalar(
                select(AutomationRule).where(AutomationRule.actuator_id == act.id)
            )
            if rule is None:
                rule = AutomationRule(
                    greenhouse_id=gh_id,
                    actuator_id=act.id,
                    metric=metric,
                    on_above=on_above,
                    trigger_value=trig,
                    recovery_value=recov,
                    enabled=bool(enable_if_auto and act.mode == 'auto' and act.authorized),
                    min_interval_seconds=15,
                )
                db.add(rule)
                synced += 1
            elif rule.metric == metric or metric in ('air_temperature', 'soil_moisture', 'light_lux'):
                rule.metric = metric
                rule.on_above = on_above
                rule.trigger_value = trig
                rule.recovery_value = recov
                if enable_if_auto and act.mode == 'auto' and act.authorized:
                    rule.enabled = True
                synced += 1
    return synced


def apply_llm_thresholds(
    db: Session,
    gh: Greenhouse,
    updates: list[ThresholdUpdate],
    source: str = 'llm',
    zone_id: str = '',
    plot_id: str = '',
    sync_system_wide: bool = True,
) -> list[dict]:
    """Validate threshold updates via Hard Safety Bounds and persist system-wide (MonitoringProfile + AutomationRule + PlotOverride)."""
    if not updates:
        return []

    mode = 'dummy' if gh.is_simulator else 'real'
    z_clean = (zone_id or '').strip()
    p_clean = (plot_id or '').strip()
    is_plot_scoped = bool(z_clean and p_clean)
    now = datetime.now(timezone.utc)
    applied: list[dict] = []

    for item in updates:
        clamped = clamp_threshold_bounds(item.metric, item.min, item.max)
        if clamped is None:
            continue
        safe_min, safe_max = clamped

        span = safe_max - safe_min
        margin = round(max(span * 0.25, 0.5), 2)
        bounds = HARD_SAFETY_BOUNDS.get(item.metric)
        crit_min = round(safe_min - margin, 2)
        crit_max = round(safe_max + margin, 2)
        if bounds is not None:
            crit_min = max(bounds[0], crit_min)
            crit_max = min(bounds[1], crit_max)

        reason_txt = item.reason.strip() or 'AI tự động tối ưu theo giai đoạn sinh trưởng'

        # 1. Always update greenhouse-wide MonitoringProfile when sync_system_wide=True
        #    so Settings -> Thresholds, alert_service.py, Overview, and Charts update immediately!
        if sync_system_wide or not is_plot_scoped:
            profile = db.scalar(
                select(MonitoringProfile).where(
                    MonitoringProfile.greenhouse_id == gh.id,
                    MonitoringProfile.mode == mode,
                    MonitoringProfile.metric == item.metric,
                )
            )
            if profile is None:
                profile = MonitoringProfile(
                    greenhouse_id=gh.id,
                    mode=mode,
                    metric=item.metric,
                    warning_min=safe_min,
                    warning_max=safe_max,
                    critical_min=crit_min,
                    critical_max=crit_max,
                )
                db.add(profile)
            else:
                profile.warning_min = safe_min
                profile.warning_max = safe_max
                profile.critical_min = crit_min
                profile.critical_max = crit_max

            # Also sync real Actuator AutomationRules (Hysteresis trigger & recovery) in Operations!
            if not gh.is_simulator:
                sync_actuator_hysteresis_rules(db, gh.id, item.metric, safe_min, safe_max)

        # 2. Also persist per-(zone, plot) override when a specific plot was targeted
        if is_plot_scoped:
            ovr = db.scalar(
                select(PlotThresholdOverride).where(
                    PlotThresholdOverride.greenhouse_id == gh.id,
                    PlotThresholdOverride.zone_id == z_clean,
                    PlotThresholdOverride.plot_id == p_clean,
                    PlotThresholdOverride.metric == item.metric,
                )
            )
            if ovr is None:
                ovr = PlotThresholdOverride(
                    greenhouse_id=gh.id,
                    zone_id=z_clean,
                    plot_id=p_clean,
                    metric=item.metric,
                    warning_min=safe_min,
                    warning_max=safe_max,
                    critical_min=crit_min,
                    critical_max=crit_max,
                    source=source[:20],
                    reason=reason_txt[:300],
                )
                db.add(ovr)
            else:
                ovr.warning_min = safe_min
                ovr.warning_max = safe_max
                ovr.critical_min = crit_min
                ovr.critical_max = crit_max
                ovr.source = source[:20]
                ovr.reason = reason_txt[:300]

            reg = db.scalar(
                select(SensorRegistry).where(
                    SensorRegistry.greenhouse_id == gh.id,
                    SensorRegistry.zone_id == z_clean,
                    SensorRegistry.plot_id == p_clean,
                    SensorRegistry.metric_key == item.metric,
                )
            )
            if reg is not None:
                reg.min_threshold = safe_min
                reg.max_threshold = safe_max
        else:
            for reg in db.scalars(
                select(SensorRegistry).where(
                    SensorRegistry.greenhouse_id == gh.id,
                    SensorRegistry.metric_key == item.metric,
                )
            ).all():
                reg.min_threshold = safe_min
                reg.max_threshold = safe_max

        loc_tag = f' [{z_clean}/{p_clean}]' if is_plot_scoped else ''
        fp = f'ai-threshold:{gh.id}:{z_clean}:{p_clean}:{item.metric}'
        db.add(
            Alert(
                greenhouse_id=gh.id,
                zone_id=z_clean or None,
                plot_id=p_clean or None,
                metric=item.metric,
                fingerprint=fp,
                severity='info',
                value=safe_min,
                threshold=safe_max,
                message=f'[AI Threshold{loc_tag}] {item.metric}: {safe_min}–{safe_max} ({reason_txt})'[:500],
                source=source[:12],
                lifecycle='resolved',
                first_seen_at=now,
                last_seen_at=now,
                resolved_at=now,
            )
        )

        applied.append({
            'metric': item.metric,
            'min': safe_min,
            'max': safe_max,
            'critical_min': crit_min,
            'critical_max': crit_max,
            'zone_id': z_clean,
            'plot_id': p_clean,
            'reason': reason_txt,
        })

    if applied:
        db.commit()
    return applied


class ThresholdAdaptOutput(BaseModel):
    crop_summary: str
    updates: list[ThresholdUpdate] = Field(default_factory=list)


def adapt_thresholds_for_crop_with_llm(
    crop: str,
    stage: str = 'vegetative',
    current_readings: dict[str, float] | None = None,
) -> tuple[list[ThresholdUpdate], str, bool]:
    """Generate optimal system-wide sensor thresholds for a crop & growth stage via Gemini (with agronomy fallback)."""
    sys_prompt = (
        'Bạn là chuyên gia nông học nhà kính thông minh. Hãy đề xuất bộ ngưỡng an toàn (min/max) '
        'cho các cảm biến chính (`air_temperature`, `air_humidity`, `soil_moisture`, `ph`, `ec`, `light_lux`) '
        'phù hợp nhất với loại cây trồng và giai đoạn sinh trưởng hiện tại. Trả về JSON chuẩn theo schema.'
    )
    user_prompt = (
        f'Loại cây trồng: {crop or "Xà lách (lettuce)"}\n'
        f'Giai đoạn hiện tại: {stage}\n'
        f'Số đo môi trường hiện tại: {json.dumps(current_readings or {}, ensure_ascii=False)}'
    )
    try:
        out = _call_gemini_json(user_prompt, ThresholdAdaptOutput, sys_prompt, temperature=0.2)
        assert isinstance(out, ThresholdAdaptOutput)
        if out.updates:
            return out.updates, out.crop_summary, False
    except Exception:
        pass

    # Deterministic agronomy fallback by crop family & stage
    c_low = (crop or 'lettuce').lower()
    if any(k in c_low for k in ('tomato', 'cà chua', 'pepper', 'ớt', 'cucumber', 'dưa')):
        fallback_list = [
            ThresholdUpdate(metric='air_temperature', min=21.0, max=29.0, reason=f'Tối ưu cho {crop} ({stage})'),
            ThresholdUpdate(metric='air_humidity', min=55.0, max=78.0, reason=f'Độ ẩm chuẩn hạn chế nấm trên {crop}'),
            ThresholdUpdate(metric='soil_moisture', min=50.0, max=75.0, reason=f'Độ ẩm giá thể/đất cho {crop}'),
            ThresholdUpdate(metric='ph', min=5.8, max=6.8, reason=f'pH tối ưu hấp thu dinh dưỡng cho {crop}'),
            ThresholdUpdate(metric='ec', min=1.5, max=2.8, reason=f'EC dinh dưỡng phù hợp cho {crop}'),
        ]
    else:
        base = STAGE_DEFAULT_THRESHOLDS.get(stage) or STAGE_DEFAULT_THRESHOLDS['vegetative']
        fallback_list = [ThresholdUpdate(**t) for t in base] + [
            ThresholdUpdate(metric='ph', min=5.8, max=6.5, reason=f'pH chuẩn cho {crop or "xà lách"}'),
            ThresholdUpdate(metric='ec', min=1.2, max=2.0, reason=f'EC chuẩn cho {crop or "xà lách"}'),
        ]
    summary = f'Đã tối ưu bộ ngưỡng chuẩn nông học cho cây {crop or "xà lách"} (giai đoạn {stage}).'
    return fallback_list, summary, True


def _deterministic_sim_fallback(
    day: int,
    prev_stage: str,
    in_range_pct: float,
    heat_shock: bool,
    dry_soil: bool,
) -> SimStepOutput:
    if day < 12:
        next_stage: Literal['seedling', 'vegetative', 'harvest'] = 'seedling'
    elif day < 25:
        next_stage = 'vegetative'
    else:
        next_stage = 'harvest'

    if in_range_pct >= 70.0 and not heat_shock and not dry_soil:
        health_delta = 2
        growth_delta_cm = 0.8
        narrative = (
            f'Ngày {day}: Môi trường duy trì ổn định ({in_range_pct:.0f}% trong ngưỡng), '
            'cây sinh trưởng khỏe và tăng trưởng tốt.'
        )
    else:
        health_delta = -5
        growth_delta_cm = 0.1
        issues = []
        if heat_shock:
            issues.append('sốc nhiệt')
        if dry_soil:
            issues.append('khô đất')
        if not issues:
            issues.append('dao động ngoài ngưỡng')
        narrative = (
            f'Ngày {day}: Cây gặp stress nhẹ do {", ".join(issues)} '
            f'(chỉ {in_range_pct:.0f}% thời gian đạt ngưỡng), tốc độ phát triển chậm lại.'
        )

    recs: list[ThresholdUpdate] = []
    if next_stage != prev_stage or day == 1:
        recs = [ThresholdUpdate(**t) for t in STAGE_DEFAULT_THRESHOLDS.get(next_stage, [])]
        narrative += f' Chuyển giai đoạn {prev_stage} → {next_stage}, cập nhật ngưỡng tối ưu.'

    return SimStepOutput(
        growth_delta_cm=growth_delta_cm,
        health_delta=health_delta,
        stage=next_stage,
        recommended_thresholds=recs,
        daily_narrative=narrative,
    )


def evaluate_sim_day_with_llm(
    day: int,
    prev_stage: str,
    health_score: int,
    height_cm: float,
    crop: str,
    in_range_pct: float = 85.0,
    heat_shock: bool = False,
    dry_soil: bool = False,
    avg_temp: float | None = None,
    avg_humidity: float | None = None,
    avg_soil_moisture: float | None = None,
) -> tuple[SimStepOutput, bool]:
    """Evaluate one simulated day via Gemini, falling back to deterministic Python rules."""
    sys_prompt = (
        'Bạn là chuyên gia nông học mô phỏng sinh trưởng cây trồng trong nhà kính. '
        'Đánh giá 1 ngày ảo dựa trên số liệu môi trường và trả về JSON đúng schema. '
        'Quy tắc giai đoạn cho xà lách (30 ngày): ngày 1-11 là seedling, ngày 12-24 là vegetative, ngày >=25 là harvest. '
        'Chỉ trả recommended_thresholds khi giai đoạn thay đổi hoặc cần điều chỉnh ngưỡng rõ rệt. '
        'daily_narrative viết bằng tiếng Việt, ngắn gọn 1-2 câu.'
    )
    user_prompt = (
        f'Cây trồng: {crop or "Xà lách (lettuce)"}\n'
        f'Ngày mô phỏng: {day}/30 | Giai đoạn trước đó: {prev_stage}\n'
        f'Chiều cao hiện tại: {height_cm:.1f} cm | Điểm sức khỏe: {health_score}/100\n'
        f'Tỷ lệ thời gian trong ngưỡng: {in_range_pct:.1f}%\n'
        f'Sốc nhiệt: {heat_shock} | Khô đất: {dry_soil}\n'
        f'Trung bình ngày: temp={avg_temp}°C, humidity={avg_humidity}%, soil_moisture={avg_soil_moisture}%'
    )
    try:
        result = _call_gemini_json(user_prompt, SimStepOutput, sys_prompt, temperature=0.25)
        assert isinstance(result, SimStepOutput)
        # Bound deltas safely
        result.growth_delta_cm = round(max(0.0, min(3.5, float(result.growth_delta_cm))), 2)
        result.health_delta = max(-20, min(10, int(result.health_delta)))
        return result, False
    except Exception:
        return _deterministic_sim_fallback(day, prev_stage, in_range_pct, heat_shock, dry_soil), True


def _sensor_discovery_fallback(raw_key: str) -> SensorDiscoveryOutput:
    key_lower = raw_key.lower()
    known = {
        'co2_ppm': SensorDiscoveryOutput(
            metric_key='co2_ppm',
            display_name='Nồng độ CO₂',
            unit='ppm',
            category='gas',
            icon='wind',
            default_min=400.0,
            default_max=1200.0,
            mapped_actuator='fan',
        ),
        'bh1750_lx': SensorDiscoveryOutput(
            metric_key='bh1750_lx',
            display_name='Cường độ ánh sáng',
            unit='lux',
            category='light',
            icon='sun',
            default_min=10000.0,
            default_max=25000.0,
            mapped_actuator='grow_light',
        ),
    }
    if key_lower in known:
        return known[key_lower]
    return SensorDiscoveryOutput(
        metric_key=raw_key,
        display_name=f'Sensor {raw_key}',
        unit='',
        category='custom',
        icon='activity',
        default_min=None,
        default_max=None,
        mapped_actuator=None,
    )


def discover_sensor_with_llm(
    raw_key: str,
    sample_value: float,
    crop: str = 'lettuce',
) -> tuple[SensorDiscoveryOutput, bool]:
    """Identify an unknown sensor key via Gemini once, with safe fallback."""
    sys_prompt = (
        'Bạn là kỹ sư IoT nông nghiệp. Dựa vào raw_key cảm biến, sample_value và loại cây trồng, '
        'hãy suy đoán ý nghĩa cảm biến, đơn vị chuẩn, tên hiển thị tiếng Việt, icon (sun, droplet, thermometer, wind, zap, activity), '
        'ngưỡng default_min/default_max phù hợp cho cây trồng, và mapped_actuator (fan, pump, mist, grow_light hoặc null). '
        'Nếu key hoàn toàn vô nghĩa, vẫn giữ metric_key=raw_key, display_name="Sensor <raw_key>", unit="", default_min=null, default_max=null.'
    )
    user_prompt = (
        f'raw_key: {raw_key}\n'
        f'sample_value: {sample_value}\n'
        f'crop: {crop or "lettuce"}'
    )
    try:
        out = _call_gemini_json(user_prompt, SensorDiscoveryOutput, sys_prompt, temperature=0.1)
        assert isinstance(out, SensorDiscoveryOutput)
        out.metric_key = raw_key
        if out.default_min is not None and out.default_max is not None:
            clamped = clamp_threshold_bounds(raw_key, out.default_min, out.default_max)
            if clamped is None:
                out.default_min, out.default_max = None, None
            else:
                out.default_min, out.default_max = clamped
        return out, False
    except Exception:
        return _sensor_discovery_fallback(raw_key), True
