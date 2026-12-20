"""LLM Farming Assistant API sử dụng Gemini 4 Hydrogen (Actionable + Human-in-the-loop)."""
import base64
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from math import exp
from typing import Literal
import urllib.request

from fastapi import APIRouter, Depends, Header, HTTPException
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import Greenhouse, IoTDevice, Plot, PlotMeasurement, SensorQualityEvent, Zone, db_session
from dummy_database import DummyLayout, GatewayReading
from gateway import DailyAverage, METRICS, evaluate, local_day, profile_for
from growth_tracker import GrowthCheckin, GrowthNote, PlantingBatch
from operations import Actuator, Alert
from operations_service import ACTIONS
from virtual_devices import VirtualActuator
from vision_api import VisionScan
from rag_service import retrieve_agronomy_context
from llm_services import (
    SensorDiscoveryOutput,
    ThresholdUpdate,
    apply_llm_thresholds,
    discover_sensor_with_llm,
)
from sim_models import (
    DynamicSensorReading,
    SensorRegistry,
    SimulationState,
    effective_profile,
    load_plot_overrides,
)
from auto_control_service import evaluate_hysteresis_control, sync_system_autopilot_mode

VIRTUAL_ACTIONS = {
    'fan': ('ON', 'OFF'),
    'pump': ('ON', 'OFF'),
    'light': ('ON', 'OFF'),
    'roof': ('OPEN', 'CLOSE', 'STOP'),
}

_client_cache: dict[str, genai.Client] = {}


def _norm_loc_id(raw: str, prefix: str) -> str:
    """Chuẩn hóa mọi biến thể ('zone2', 'zone 2', 'zone_2') về chuẩn 'zone-2' / 'plot-1'."""
    s = (raw or '').strip().lower().replace('_', '-')
    if not s:
        return ''
    m = re.match(rf'^{prefix}\s*-?\s*(\d+)$', s)
    return f'{prefix}-{m.group(1)}' if m else s


def _extract_zone_plot_from_text(text: str) -> tuple[str, str]:
    """Tách trực tiếp zone-X và plot-Y từ câu hỏi người dùng làm fallback an toàn."""
    s = (text or '').lower()
    zm = re.search(r'zone\s*[-_]?\s*(\d+)', s)
    pm = re.search(r'plot\s*[-_]?\s*(\d+)', s)
    return (f'zone-{zm.group(1)}' if zm else ''), (f'plot-{pm.group(1)}' if pm else '')


def _detect_autopilot_command(text: str) -> bool | None:
    """Detect explicit user command in Vietnamese/English to turn Auto-Pilot ON or OFF."""
    s = (text or '').lower()
    if not any(k in s for k in ('auto-pilot', 'autopilot', 'auto pilot', 'pilot', 'tự động ổn định', 'ổn định tự động')):
        return None
    if any(off_kw in s for off_kw in ('tắt ', 'tat ', 'dừng ', 'ngừng ', 'disable', 'turn off')):
        return False
    if any(on_kw in s for on_kw in ('bật ', 'bat ', 'kích hoạt', 'mở ', 'enable', 'turn on', 'chạy ')):
        return True
    return None


def _match_greenhouse_zone_plot(
    db: Session, gh: Greenhouse, raw_z: str, raw_p: str
) -> tuple[str, str]:
    """Match normalized or numeric zone/plot strings (e.g. 'plot-1' vs '01') against existing greenhouse layout."""
    cand_z = _norm_loc_id(raw_z, 'zone')
    cand_p = _norm_loc_id(raw_p, 'plot')
    if not cand_z and not cand_p:
        return '', ''

    def _num(val: str) -> int | None:
        m = re.search(r'(\d+)$', val or '')
        return int(m.group(1)) if m else None

    z_num = _num(cand_z)
    p_num = _num(cand_p)

    existing_pairs: list[tuple[str, str]] = []
    if gh.is_simulator:
        layout = db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id == gh.id))
        for z in (layout.zones if layout else []):
            zid = str(z.get('id', ''))
            for p in (z.get('plots') or []):
                existing_pairs.append((zid, str(p.get('id', ''))))
    else:
        for z_row in db.scalars(select(Zone).where(Zone.greenhouse_id == gh.id)).all():
            for p_row in db.scalars(select(Plot).where(Plot.zone_id == z_row.id)).all():
                existing_pairs.append((z_row.external_id, p_row.external_id))

    matched_z = cand_z
    for ez, _ in existing_pairs:
        if ez.lower() == cand_z.lower() or (z_num is not None and _num(ez) == z_num):
            matched_z = ez
            break

    matched_p = cand_p
    for ez, ep in existing_pairs:
        if matched_z and ez != matched_z:
            continue
        if ep.lower() == cand_p.lower() or (p_num is not None and _num(ep) == p_num):
            matched_p = ep
            break

    return matched_z, matched_p


def get_gemini_client(api_key: str) -> genai.Client:
    client = _client_cache.get(api_key)
    if client is None:
        client = genai.Client(api_key=api_key)
        _client_cache.clear()
        _client_cache[api_key] = client
    return client


def is_gemini_unavailable_error(exc: Exception) -> bool:
    code = getattr(exc, 'code', None)
    code = getattr(code, 'value', code)
    if code in (401, 403, 429):
        return True

    message = str(exc).lower()
    return (
        'permission_denied' in message
        or 'free tier is not available' in message
        or 'quota' in message
    )


class ChatMessage(BaseModel):
    role: str = Field(pattern=r'^(user|model)$')
    text: str = Field(min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)
    scope: str = Field(default='greenhouse')
    zone_id: str = Field(default='')
    plot_id: str = Field(default='')
    history: list[ChatMessage] = Field(default_factory=list, max_length=12)
    vision_findings: list[dict] | None = None


class SuggestedAction(BaseModel):
    target_type: Literal['actuator', 'virtual']
    actuator_id: int | None = None
    virtual_kind: str | None = None
    label: str = Field(max_length=120)
    action: str = Field(max_length=16)
    reason: str = Field(default='', max_length=200)


class AssistantOutput(BaseModel):
    answer: str
    suggested_actions: list[SuggestedAction] = Field(default_factory=list)
    threshold_updates: list[ThresholdUpdate] = Field(default_factory=list)
    auto_stabilize: bool = False
    target_zone_id: str = ''
    target_plot_id: str = ''


SYSTEM_PROMPT = """Bạn là AGRI-AI Assistant — chuyên gia vận hành nhà kính và hỗ trợ nông nghiệp dựa trên loài cây khai báo trong ngữ cảnh.

Quy tắc bắt buộc:
1. Chỉ dựa vào dữ liệu thực tế trong [Dữ liệu nhà kính hiện tại], hình ảnh đính kèm (nếu có) và phác đồ trong [Tài liệu kỹ thuật nông học tham khảo (RAG)]. Tuyệt đối không tự bịa chỉ số cảm biến.
2. Khi có ảnh từ YOLOv8 đính kèm, hãy quan sát trực tiếp các vùng lá được khoanh khung `abnormal_leaf`: mô tả dấu hiệu thấy trên ảnh (vàng lá/mất diệp lục, cháy mép/tipburn, đốm nâu/nấm, xoăn lá, héo rũ hay sâu ăn lá), sau đó đối chiếu với nhiệt độ, độ ẩm, VPD, pH, EC để dự đoán nguyên nhân khả thi nhất (nêu rõ đây là chẩn đoán sơ bộ dựa trên ảnh + cảm biến).
3. Không khẳng định đã tự động bật/tắt thiết bị. Chỉ đề xuất hành động trong mảng `suggested_actions` cho các thiết bị ĐƯỢC PHÉP điều khiển và trạng thái mong muốn KHÁC trạng thái hiện tại. Nếu không cần thao tác thiết bị, trả `suggested_actions: []`.
4. Nếu người dùng yêu cầu chỉnh ngưỡng (threshold) hoặc giai đoạn cây trồng cần cập nhật ngưỡng an toàn, điền vào `threshold_updates` (tên metric chuẩn: `air_temperature`, `air_humidity`, `soil_moisture`, `soil_temperature`, `ph`, `ec`, `light_lux`, `co2_ppm`) và đặt `auto_stabilize: true` nếu người dùng yêu cầu bật auto-pilot hoặc tự động ổn định môi trường. Nếu không cần đổi ngưỡng, trả `threshold_updates: []`. Nếu người dùng chỉ định cụ thể Zone/Plot trong câu hỏi (ví dụ "zone2plot1", "zone 2 plot 1", "zone-2 plot-1"), BẮT BUỘC điền đúng ID chuẩn có dấu gạch ngang dạng `zone-2` vào `target_zone_id` và `plot-1` vào `target_plot_id` (để rỗng nếu áp dụng cho phạm vi đang xem).
5. Trả lời bằng tiếng Việt trong trường `answer` (tối thiểu 4-6 câu đầy đủ, không chỉ ghi tiêu đề rồi dừng), dùng Markdown gọn gàng (`**in đậm**`, gạch đầu dòng `- `) gồm đủ 3 phần:
   - **Đánh giá nhanh & quan sát hình ảnh:** ...
   - **Dự đoán nguyên nhân (kết hợp ảnh + cảm biến):** ...
   - **Hành động đề xuất:** (2-3 gạch đầu dòng cụ thể).
"""


def collect_greenhouse_context(
    db: Session, gh: Greenhouse, zone_id: str, plot_id: str
) -> tuple[str, dict]:
    """Gom dữ liệu đầy đủ và danh sách thiết bị hợp lệ để kiểm duyệt suggested_actions."""
    mode = 'dummy' if gh.is_simulator else 'real'
    profiles = profile_for(db, gh.id, mode)
    overrides = load_plot_overrides(db, gh.id)

    lines = [
        f"Nhà kính: {gh.name} | Cây trồng: {gh.crop or 'Chưa khai báo'} | "
        f"Vị trí: {gh.location or 'N/A'} | Nguồn: {'SIMULATED' if gh.is_simulator else 'REAL'}"
    ]

    # Liệt kê danh sách Zone/Plot chuẩn (dạng zone-1/plot-1, zone-2/plot-1) cho LLM
    if gh.is_simulator:
        layout = db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id == gh.id))
        if layout and layout.zones:
            loc_list = [
                f"{z.get('id')}/{p.get('id')}"
                for z in layout.zones
                for p in (z.get('plots') or [])
            ]
            if loc_list:
                lines.append(f"Danh sách Zone/Plot hợp lệ: {', '.join(loc_list)}")
    else:
        zones_db = db.scalars(
            select(Zone).where(Zone.greenhouse_id == gh.id).order_by(Zone.display_order, Zone.id)
        ).all()
        loc_list = []
        for z_row in zones_db:
            for p_row in db.scalars(
                select(Plot).where(Plot.zone_id == z_row.id).order_by(Plot.display_order, Plot.id)
            ).all():
                loc_list.append(f"{z_row.external_id}/{p_row.external_id}")
        if loc_list:
            lines.append(f"Danh sách Zone/Plot hợp lệ: {', '.join(loc_list)}")

    if zone_id:
        lines.append(f"Phạm vi đang xem: Zone={zone_id}" + (f", Plot={plot_id}" if plot_id else ""))

    # 1. Cảm biến hiện tại + tính VPD
    latest: dict[str, str] = {}
    numeric_latest: dict[str, float] = {}
    if gh.is_simulator:
        q = select(GatewayReading).where(GatewayReading.greenhouse_id == gh.id)
        if zone_id:
            q = q.where(GatewayReading.zone_id == zone_id)
        if plot_id:
            q = q.where(GatewayReading.plot_id == plot_id)
        for r in db.scalars(q.order_by(GatewayReading.recorded_at.desc()).limit(500)).all():
            if r.metric not in latest:
                eff = effective_profile(profiles, overrides, zone_id, plot_id, r.metric)
                status = evaluate(r.value, eff)
                unit = METRICS.get(r.metric, ('', ''))[1]
                latest[r.metric] = f"{r.value} {unit} ({status})".strip()
                numeric_latest[r.metric] = r.value
    else:
        devices = db.scalars(select(IoTDevice.id).where(IoTDevice.greenhouse_id == gh.id)).all()
        if devices:
            q = (
                select(SensorQualityEvent)
                .join(Plot, Plot.id == SensorQualityEvent.plot_id)
                .join(Zone, Zone.id == Plot.zone_id)
                .where(Zone.greenhouse_id == gh.id, SensorQualityEvent.device_id.in_(devices))
            )
            if zone_id:
                q = q.where(Zone.external_id == zone_id)
            if plot_id:
                q = q.where(Plot.external_id == plot_id)
            for r in db.scalars(q.order_by(SensorQualityEvent.recorded_at.desc()).limit(500)).all():
                if r.metric not in latest:
                    if r.quality != 'OK' or r.value is None:
                        latest[r.metric] = f"Lỗi cảm biến ({r.quality})"
                    else:
                        eff = effective_profile(profiles, overrides, zone_id, plot_id, r.metric)
                        status = evaluate(r.value, eff)
                        latest[r.metric] = f"{r.value} {r.unit} ({status})".strip()
                        numeric_latest[r.metric] = r.value

            q2 = (
                select(PlotMeasurement)
                .join(Plot, Plot.id == PlotMeasurement.plot_id)
                .join(Zone, Zone.id == Plot.zone_id)
                .where(Zone.greenhouse_id == gh.id, PlotMeasurement.device_id.in_(devices))
            )
            if zone_id:
                q2 = q2.where(Zone.external_id == zone_id)
            if plot_id:
                q2 = q2.where(Plot.external_id == plot_id)
            for r in db.scalars(q2.order_by(PlotMeasurement.recorded_at.desc()).limit(500)).all():
                if r.metric not in latest and r.value is not None:
                    eff = effective_profile(profiles, overrides, zone_id, plot_id, r.metric)
                    status = evaluate(r.value, eff)
                    latest[r.metric] = f"{r.value} {r.unit} ({status})".strip()
                    numeric_latest[r.metric] = r.value

    # Bổ sung cảm biến Plug-and-Play (SensorRegistry) theo đúng Zone/Plot đang xem
    reg_q = select(SensorRegistry).where(SensorRegistry.greenhouse_id == gh.id)
    if zone_id:
        reg_q = reg_q.where(SensorRegistry.zone_id == zone_id)
    if plot_id:
        reg_q = reg_q.where(SensorRegistry.plot_id == plot_id)
    dyn_regs = db.scalars(reg_q).all()
    for reg in dyn_regs:
        if reg.metric_key in latest:
            continue
        dq = select(DynamicSensorReading).where(
            DynamicSensorReading.greenhouse_id == gh.id,
            DynamicSensorReading.metric_key == reg.metric_key,
        )
        if zone_id:
            dq = dq.where(DynamicSensorReading.zone_id == zone_id)
        if plot_id:
            dq = dq.where(DynamicSensorReading.plot_id == plot_id)
        latest_dyn = db.scalar(
            dq.order_by(DynamicSensorReading.recorded_at.desc(), DynamicSensorReading.id.desc()).limit(1)
        )
        if latest_dyn is not None:
            eff = effective_profile(profiles, overrides, zone_id, plot_id, reg.metric_key)
            status = evaluate(latest_dyn.value, eff)
            loc_str = f" [{latest_dyn.zone_id}/{latest_dyn.plot_id}]" if (latest_dyn.zone_id and latest_dyn.plot_id) else ""
            latest[reg.metric_key] = (
                f"{latest_dyn.value} {reg.unit} ({reg.display_name}{loc_str} · {status})".strip()
            )
            numeric_latest[reg.metric_key] = latest_dyn.value

    lines.append("\n[Cảm biến hiện tại]")
    lines.extend([f"- {k}: {v}" for k, v in latest.items()] or ["- Chưa có dữ liệu cảm biến."])

    t = numeric_latest.get('air_temperature')
    rh = numeric_latest.get('air_humidity')
    if t is not None and rh is not None and 0 <= rh <= 100:
        sat = 0.6108 * exp(17.27 * t / (t + 237.3))
        vpd = round(sat * (1.0 - rh / 100.0), 3)
        lines.append(f"- VPD ước tính (từ nhiệt/ẩm không khí): {vpd} kPa (không phải ngưỡng khuyến cáo tự động; cần chuẩn hóa theo cây trồng)")

    # 2. Xu hướng 7 ngày gần nhất từ DailyAverage
    today = local_day()
    since = today - timedelta(days=6)
    trend_q = select(DailyAverage).where(
        DailyAverage.greenhouse_id == gh.id,
        DailyAverage.mode == mode,
        DailyAverage.day >= since,
        DailyAverage.metric.in_(['air_temperature', 'air_humidity', 'soil_moisture', 'soil_temperature']),
    )
    if zone_id:
        trend_q = trend_q.where(DailyAverage.zone_id == zone_id)
    if plot_id:
        trend_q = trend_q.where(DailyAverage.plot_id == plot_id)
    by_metric: dict[str, list[float]] = {}
    for row in db.scalars(trend_q).all():
        by_metric.setdefault(row.metric, []).append(row.mean)
    lines.append("\n[Xu hướng trung bình 7 ngày gần nhất]")
    if by_metric:
        for m, vals in by_metric.items():
            unit = METRICS.get(m, ('', ''))[1]
            lines.append(f"- {m}: TB={sum(vals)/len(vals):.1f}{unit}, min={min(vals):.1f}, max={max(vals):.1f}")
    else:
        lines.append("- Chưa có đủ lịch sử trung bình ngày.")

    # 3. Thiết bị chấp hành (Actuators / VirtualActuators) + bản đồ kiểm duyệt
    valid_targets: dict = {'is_simulator': bool(gh.is_simulator), 'actuators': {}, 'virtual': {}}
    lines.append("\n[Thiết bị chấp hành & Thiết bị có thể đề xuất thao tác]")
    if gh.is_simulator:
        vrows = {
            v.kind: v.state
            for v in db.scalars(select(VirtualActuator).where(VirtualActuator.greenhouse_id == gh.id)).all()
        }
        for kind, allowed in VIRTUAL_ACTIONS.items():
            state = vrows.get(kind, 'OFF')
            valid_targets['virtual'][kind] = set(allowed)
            lines.append(
                f"- target_type='virtual', virtual_kind='{kind}', trạng thái={state}, "
                f"lệnh hợp lệ={list(allowed)} (CÓ THỂ đề xuất)"
            )
    else:
        acts = db.scalars(select(Actuator).where(Actuator.greenhouse_id == gh.id).order_by(Actuator.id)).all()
        if not acts:
            lines.append("- Chưa đăng ký thiết bị chấp hành nào.")
        for a in acts:
            allowed = list(ACTIONS.get(a.kind, ()))
            can_control = bool(a.authorized and a.mode == 'manual')
            if can_control:
                valid_targets['actuators'][a.id] = {'allowed': set(allowed), 'label': a.label}
            status_note = "CÓ THỂ đề xuất" if can_control else f"CHỈ XEM (authorized={a.authorized}, mode={a.mode})"
            lines.append(
                f"- target_type='actuator', actuator_id={a.id}, key='{a.actuator_key}', tên='{a.label}', "
                f"loại={a.kind}, mode={a.mode}, reported_state={a.reported_state or 'chưa rõ'}, "
                f"lệnh hợp lệ={allowed} -> {status_note}"
            )

    # 4. Cảnh báo đang mở
    alerts = db.scalars(
        select(Alert)
        .where(Alert.greenhouse_id == gh.id, Alert.lifecycle.in_(['active', 'acknowledged']))
        .order_by(Alert.last_seen_at.desc())
        .limit(10)
    ).all()
    lines.append("\n[Cảnh báo đang mở]")
    if alerts:
        for a in alerts:
            lines.append(
                f"- [{a.severity.upper()}/{a.lifecycle}] {a.metric}: {a.message} "
                f"(Zone {a.zone_id or '-'}/Plot {a.plot_id or '-'})"
            )
    else:
        lines.append("- Không có cảnh báo nào.")

    # 5. Nhật ký sinh trưởng, đo định kỳ (GrowthCheckin) & ghi chú (GrowthNote)
    batches = db.scalars(
        select(PlantingBatch).where(PlantingBatch.greenhouse_id == gh.id).order_by(PlantingBatch.id.desc()).limit(3)
    ).all()
    lines.append("\n[Nhật ký sinh trưởng, đo định kỳ & chăm sóc]")
    if batches:
        today_utc = datetime.now(timezone.utc).date()
        for b in batches:
            age_days = (today_utc - b.planted_on).days
            lines.append(
                f"- Vụ {b.crop}: trồng {b.planted_on} ({age_days} ngày tuổi), giai đoạn={b.stage}, "
                f"mục tiêu VPD={b.vpd_min_kpa}-{b.vpd_max_kpa} kPa"
            )
            checkins = db.scalars(
                select(GrowthCheckin)
                .where(GrowthCheckin.batch_id == b.id)
                .order_by(GrowthCheckin.checked_on.desc(), GrowthCheckin.id.desc())
                .limit(3)
            ).all()
            for c in checkins:
                lines.append(
                    f"  * Đo {c.checked_on}: cao={c.height_cm or '-'}cm, lá={c.leaf_count or '-'}, "
                    f"sức khỏe={c.health_score or '-'}/5"
                )
            notes = db.scalars(
                select(GrowthNote)
                .where(GrowthNote.batch_id == b.id)
                .order_by(GrowthNote.occurred_on.desc(), GrowthNote.id.desc())
                .limit(3)
            ).all()
            for n in notes:
                lines.append(f"  + {n.occurred_on} [{n.category}]: {n.text}")
    else:
        lines.append("- Chưa ghi nhận vụ trồng nào.")

    latest_scan = db.scalar(
        select(VisionScan)
        .where(VisionScan.greenhouse_id == gh.id)
        .order_by(VisionScan.created_at.desc(), VisionScan.id.desc())
        .limit(1)
    )
    lines.append("\n[Kết quả nhận diện Camera/YOLOv8 gần nhất]")
    if latest_scan:
        summary = ", ".join(f"{k}: {v}" for k, v in (latest_scan.summary_counts or {}).items()) or "Không phát hiện đối tượng nào"
        loc = f" (Zone {latest_scan.zone_id or '-'}/Plot {latest_scan.plot_id or '-'})" if latest_scan.zone_id else ""
        lines.append(f"- Thời gian quét: {latest_scan.created_at.strftime('%Y-%m-%d %H:%M UTC')}{loc}")
        lines.append(f"- Tổng phát hiện: {latest_scan.total_detections} | Chi tiết: {summary}")
    else:
        lines.append("- Chưa có ảnh nào được phân tích bằng YOLOv8.")

    return "\n".join(lines), valid_targets


def filter_valid_actions(raw_actions: list[SuggestedAction], valid_targets: dict) -> list[dict]:
    """Chỉ giữ lại các hành động khớp thiết bị hợp lệ, tránh LLM bịa ID hoặc lệnh sai."""
    safe: list[dict] = []
    seen = set()
    for item in raw_actions[:4]:
        act = item.action.strip().upper()
        if valid_targets['is_simulator']:
            kind = (item.virtual_kind or '').strip().lower()
            if kind in valid_targets['virtual'] and act in valid_targets['virtual'][kind]:
                key = ('virtual', kind, act)
                if key not in seen:
                    seen.add(key)
                    safe.append({
                        'target_type': 'virtual',
                        'virtual_kind': kind,
                        'label': item.label,
                        'action': act,
                        'reason': item.reason,
                    })
        else:
            aid = item.actuator_id
            info = valid_targets['actuators'].get(aid)
            if info and act in info['allowed']:
                key = ('actuator', aid, act)
                if key not in seen:
                    seen.add(key)
                    safe.append({
                        'target_type': 'actuator',
                        'actuator_id': aid,
                        'label': item.label or f"{info['label']} ({act})",
                        'action': act,
                        'reason': item.reason,
                    })
    return safe


def call_ollama(messages: list[dict]) -> str:
    ollama_url = os.getenv('OLLAMA_URL', 'http://host.docker.internal:11434').rstrip('/')
    model_name = os.getenv('OLLAMA_MODEL', 'qwen2.5vl:3b').strip()
    payload = json.dumps({
        'model': model_name,
        'messages': messages,
        'stream': False,
        'keep_alive': '15m',
        'options': {
            'temperature': 0.3,
            'num_ctx': 8192,
            'num_predict': 1024,
        },
    }).encode('utf-8')
    req = urllib.request.Request(
        f'{ollama_url}/api/chat',
        data=payload,
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read().decode('utf-8'))
    return (data.get('message', {}).get('content') or '').strip()


VISION_KEYWORDS = (
    'ảnh', 'hình', 'yolo', 'lá', 'bệnh', 'abnormal', 'vàng',
    'cháy', 'đốm', 'héo', 'sâu', 'nấm', 'quét', 'camera', 'vision', 'phân tích',
)


def get_latest_vision_image_b64(db: Session, gh_id: int, question: str) -> str | None:
    """Chỉ đính kèm ảnh YOLOv8 mới nhất khi câu hỏi liên quan đến lá/ảnh/bệnh."""
    q_lower = question.lower()
    if not any(kw in q_lower for kw in VISION_KEYWORDS):
        return None
    scan = db.scalar(
        select(VisionScan)
        .where(VisionScan.greenhouse_id == gh_id)
        .order_by(VisionScan.created_at.desc(), VisionScan.id.desc())
        .limit(1)
    )
    if not scan or not scan.annotated_image_data_url:
        return None
    data_url = scan.annotated_image_data_url
    return data_url.split(',', 1)[1] if ',' in data_url else data_url


def make_assistant_router(get_user):
    router = APIRouter(prefix='/api/greenhouses/{greenhouse_id}/assistant')

    @router.post('/chat')
    def chat(
        greenhouse_id: int,
        body: ChatRequest,
        _client: str = Header(default='web', alias='x-agri-client'),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        gh = db.scalar(
            select(Greenhouse).where(Greenhouse.id == greenhouse_id, Greenhouse.owner_id == user.id)
        )
        if gh is None:
            raise HTTPException(404, 'Greenhouse not found')

        provider = os.getenv('LLM_PROVIDER', 'gemini').strip().lower()

        # Tách zone-X / plot-Y ngay từ câu hỏi để gom đúng context cảm biến của plot đó
        q_z, q_p = _extract_zone_plot_from_text(body.question)
        ctx_z, ctx_p = _match_greenhouse_zone_plot(
            db, gh, q_z or body.zone_id, q_p or body.plot_id
        )

        context_text, valid_targets = collect_greenhouse_context(db, gh, ctx_z, ctx_p)
        if body.vision_findings:
            context_text += f"\n\n[Kết quả nhận diện Camera/YOLOv8]\n{body.vision_findings}"
        rag_text, rag_sources = retrieve_agronomy_context(body.question, context_text, top_k=3)
        current_prompt = (
            f"[Dữ liệu nhà kính hiện tại]\n{context_text}\n\n"
            + (f"{rag_text}\n\n" if rag_text else "")
            + f"[Câu hỏi của người trồng]\n{body.question}"
        )
        image_b64 = get_latest_vision_image_b64(db, gh.id, body.question)

        try:
            if provider == 'ollama':
                ollama_msgs = [{'role': 'system', 'content': SYSTEM_PROMPT}]
                for m in body.history[-10:]:
                    ollama_msgs.append({
                        'role': 'assistant' if m.role == 'model' else 'user',
                        'content': m.text,
                    })
                user_msg: dict = {'role': 'user', 'content': current_prompt}
                if image_b64:
                    user_msg['images'] = [image_b64]
                ollama_msgs.append(user_msg)
                raw_text = call_ollama(ollama_msgs)
            else:
                api_key = os.getenv('GEMINI_API_KEY', '').strip()
                if not api_key:
                    raise HTTPException(503, 'GEMINI_API_KEY is not configured on the server')
                contents = [
                    types.Content(role=m.role, parts=[types.Part.from_text(text=m.text)])
                    for m in body.history[-10:]
                ]
                user_parts = [types.Part.from_text(text=current_prompt)]
                if image_b64:
                    user_parts.append(
                        types.Part.from_bytes(
                            data=base64.b64decode(image_b64),
                            mime_type='image/jpeg',
                        )
                    )
                contents.append(types.Content(role='user', parts=user_parts))
                client = get_gemini_client(api_key)
                response = None
                models_to_try = ['gemini-3.5-flash-lite', 'gemini-4-hydrogen']
                for idx, model_name in enumerate(models_to_try):
                    try:
                        response = client.models.generate_content(
                            model=model_name,
                            contents=contents,
                            config=types.GenerateContentConfig(
                                system_instruction=SYSTEM_PROMPT,
                                temperature=0.3,
                                response_mime_type='application/json',
                                response_schema=AssistantOutput,
                            ),
                        )
                        break
                    except Exception as exc:
                        print(f'Gemini attempt {idx + 1} ({model_name}) failed:', repr(exc), flush=True)
                        err_name = type(exc).__name__
                        if idx < len(models_to_try) - 1 and ('ServerError' in err_name or 'ClientError' in err_name):
                            time.sleep(0.5)
                            continue
                        raise
                raw_text = (response.text or '').strip() if response else ''

            if not raw_text:
                return {
                    'answer': 'AI tạm thời không xuất được nội dung. Vui lòng thử lại.',
                    'suggested_actions': [],
                    'source': 'SIMULATED' if gh.is_simulator else 'REAL',
                }

            applied_thresholds: list[dict] = []
            auto_stabilize = False
            az, ap = ctx_z, ctx_p
            parsed = None

            if provider == 'ollama':
                try:
                    parsed = AssistantOutput.model_validate(json.loads(raw_text))
                except Exception:
                    answer = raw_text
                    actions = []
            else:
                parsed = AssistantOutput.model_validate(json.loads(raw_text))

            explicit_pilot_cmd = _detect_autopilot_command(body.question)
            if parsed is not None:
                actions = filter_valid_actions(parsed.suggested_actions, valid_targets)
                answer = parsed.answer.strip() or 'Không có nội dung phản hồi.'
                auto_stabilize = (
                    explicit_pilot_cmd
                    if explicit_pilot_cmd is not None
                    else bool(parsed.auto_stabilize)
                )

                raw_z = q_z or parsed.target_zone_id or ctx_z
                raw_p = q_p or parsed.target_plot_id or ctx_p
                req_z, req_p = _match_greenhouse_zone_plot(db, gh, raw_z, raw_p)

                az, ap = req_z, req_p
                if req_z or req_p or auto_stabilize or explicit_pilot_cmd is False:
                    from sim_env_service import resolve_zone_plot
                    try:
                        az, ap, _ = resolve_zone_plot(db, gh, req_z, req_p)
                    except Exception:
                        az, ap = req_z, req_p

                applied_thresholds = apply_llm_thresholds(
                    db,
                    gh,
                    parsed.threshold_updates,
                    source='assistant',
                    zone_id=az,
                    plot_id=ap,
                )

                if auto_stabilize or explicit_pilot_cmd is False:
                    desired_pilot = bool(auto_stabilize)
                    st = db.scalar(
                        select(SimulationState).where(
                            SimulationState.greenhouse_id == gh.id,
                            SimulationState.zone_id == az,
                            SimulationState.plot_id == ap,
                        )
                    )
                    if st is None:
                        st = SimulationState(
                            greenhouse_id=gh.id, zone_id=az, plot_id=ap, auto_pilot_enabled=desired_pilot
                        )
                        db.add(st)
                        db.flush()
                    else:
                        st.auto_pilot_enabled = desired_pilot
                    if desired_pilot:
                        sync_system_autopilot_mode(db, gh, True, az, ap)
                        evaluate_hysteresis_control(db, gh, None, az, ap)
                    else:
                        db.flush()
                        sync_system_autopilot_mode(db, gh, False, az, ap)
                    db.commit()

        except HTTPException:
            raise
        except Exception as exc:
            print(f'{provider} LLM error:', repr(exc), flush=True)
            if provider == 'gemini' and is_gemini_unavailable_error(exc):
                raise HTTPException(
                    503,
                    'Dịch vụ Gemini tạm thời không khả dụng. '
                    'Kiểm tra GEMINI_API_KEY và bật billing cho project Gemini.',
                ) from exc
            raise HTTPException(502, f'LLM service error ({provider}): {type(exc).__name__}') from exc

        return {
            'answer': answer,
            'suggested_actions': actions,
            'threshold_updates': applied_thresholds,
            'auto_stabilize': auto_stabilize,
            'target_zone_id': az,
            'target_plot_id': ap,
            'source': 'SIMULATED' if gh.is_simulator else 'REAL',
            'provider': provider,
            'rag_sources': rag_sources,
        }

    return router