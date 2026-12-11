"""Dịch vụ AI phân tích chủ động khi có Alert cảm biến hoặc phát hiện abnormal_leaf."""
import base64
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

from google.genai import types
from pydantic import BaseModel
from sqlalchemy import select

from assistant_api import (
    call_ollama,
    collect_greenhouse_context,
    get_gemini_client,
)
from database import Greenhouse, SessionLocal
from operations import Alert
from rag_service import retrieve_agronomy_context
from vision_api import VisionScan

PROACTIVE_SYSTEM_PROMPT = """Bạn là AGRI-AI Assistant — hệ thống giám sát nhà kính tự động.
Hệ thống vừa phát hiện một cảnh báo bất thường (cảm biến vượt ngưỡng hoặc YOLOv8 phát hiện lá bệnh `abnormal_leaf`).

Quy tắc bắt buộc:
1. Chỉ dựa trên dữ liệu thực tế trong [Dữ liệu nhà kính hiện tại], hình ảnh đính kèm (nếu có) và [Tài liệu kỹ thuật nông học tham khảo (RAG)]. Không bịa số liệu.
2. Nếu có ảnh đính kèm: mô tả ngắn gọn dấu hiệu bất thường nhìn thấy trực tiếp trên lá `abnormal_leaf`.
3. Viết ngắn gọn, súc tích bằng tiếng Việt (tối đa 4-5 câu, dùng Markdown gọn gàng) để hiển thị ngay trong thẻ Thông báo gồm 3 ý:
   - **Tình trạng:** (tóm tắt sự cố & dấu hiệu ảnh nếu có)
   - **Nguyên nhân:** (đối chiếu chỉ số bất thường)
   - **Khuyến nghị xử lý ngay:** (2 gạch đầu dòng cụ thể).
"""


class ProactiveAdviceOutput(BaseModel):
    advice: str


# Chống gọi trùng lặp cùng 1 alert trong thời gian ngắn (Cooldown 15 phút)
_recent_runs: dict[int, float] = {}
_lock = threading.Lock()
COOLDOWN_SECONDS = 900


def trigger_proactive_alert_analysis(
    alert_id: int,
    scan_id: int | None = None,
    force: bool = False,
) -> None:
    """Kích hoạt luồng nền phân tích Alert mà không làm chậm API chính."""
    # Explicit opt-in: prevent accidental costly LLM calls for every warning.
    if os.getenv('PROACTIVE_AI_ENABLED', 'false').strip().lower() not in ('1', 'true', 'yes'):
        return
    now = time.time()
    with _lock:
        last_ts = _recent_runs.get(alert_id, 0.0)
        if not force and (now - last_ts) < COOLDOWN_SECONDS:
            return
        _recent_runs[alert_id] = now

    thread = threading.Thread(
        target=_run_analysis_worker,
        args=(alert_id, scan_id),
        daemon=True,
    )
    thread.start()


def _run_analysis_worker(alert_id: int, scan_id: int | None = None) -> None:
    db = SessionLocal()
    try:
        alert = None
        # Alert creation may not yet be committed by the ingestion request.
        # Use a fresh DB transaction after each short retry.
        for _ in range(12):
            db.expire_all()
            alert = db.scalar(select(Alert).where(Alert.id == alert_id))
            if alert is not None:
                break
            db.rollback()
            time.sleep(0.5)
        if not alert or alert.lifecycle == 'resolved':
            return

        gh = db.scalar(select(Greenhouse).where(Greenhouse.id == alert.greenhouse_id))
        if not gh:
            return

        zone_id = alert.zone_id or ''
        plot_id = alert.plot_id or ''
        context_text, _ = collect_greenhouse_context(db, gh, zone_id, plot_id)

        question = (
            f"Cảnh báo tự động [{alert.severity.upper()}] chỉ số/sự kiện '{alert.metric}': "
            f"{alert.message}. Hãy phân tích nguyên nhân và đưa ra lời khuyên xử lý ngắn gọn."
        )
        rag_text, rag_sources = retrieve_agronomy_context(question, context_text, top_k=2)

        prompt = (
            f"[Dữ liệu nhà kính hiện tại]\n{context_text}\n\n"
            + (f"{rag_text}\n\n" if rag_text else "")
            + f"[Yêu cầu phân tích tự động]\n{question}"
        )

        # Lấy ảnh YOLOv8 nếu alert xuất phát từ thị giác máy tính
        image_b64: str | None = None
        if scan_id is not None or alert.metric == 'plant_vision':
            scan_q = select(VisionScan).where(VisionScan.greenhouse_id == gh.id)
            if scan_id is not None:
                scan_q = scan_q.where(VisionScan.id == scan_id)
            else:
                scan_q = scan_q.order_by(VisionScan.created_at.desc(), VisionScan.id.desc())
            scan = db.scalar(scan_q.limit(1))
            if scan and scan.annotated_image_data_url:
                raw_url = scan.annotated_image_data_url
                image_b64 = raw_url.split(',', 1)[1] if ',' in raw_url else raw_url

        provider = os.getenv('LLM_PROVIDER', 'gemini').strip().lower()
        advice_text = ''

        if provider == 'ollama':
            user_msg: dict = {'role': 'user', 'content': prompt}
            if image_b64:
                user_msg['images'] = [image_b64]
            advice_text = call_ollama([
                {'role': 'system', 'content': PROACTIVE_SYSTEM_PROMPT},
                user_msg,
            ])
        else:
            api_key = os.getenv('GEMINI_API_KEY', '').strip()
            if not api_key:
                return
            parts = [types.Part.from_text(text=prompt)]
            if image_b64:
                parts.append(
                    types.Part.from_bytes(
                        data=base64.b64decode(image_b64),
                        mime_type='image/jpeg',
                    )
                )
            contents = [types.Content(role='user', parts=parts)]
            client = get_gemini_client(api_key)
            for idx, model_name in enumerate([os.getenv('GEMINI_MODEL', 'gemini-2.5-flash').strip()]):
                try:
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=contents,
                        config=types.GenerateContentConfig(
                            system_instruction=PROACTIVE_SYSTEM_PROMPT,
                            temperature=0.25,
                            response_mime_type='application/json',
                            response_schema=ProactiveAdviceOutput,
                        ),
                    )
                    parsed = ProactiveAdviceOutput.model_validate(json.loads((resp.text or '').strip()))
                    advice_text = parsed.advice.strip()
                    break
                except Exception as exc:
                    print(f'[Proactive AI] attempt {idx + 1} ({model_name}) failed:', repr(exc), flush=True)
                    if idx == 0:
                        time.sleep(0.5)
                        continue
                    raise

        if advice_text:
            if rag_sources:
                advice_text += f"\n\n*Nguồn tham khảo: {', '.join(rag_sources)}*"
            alert.ai_advice = advice_text
            alert.ai_analyzed_at = datetime.now(timezone.utc)
            db.commit()
            print(f'[Proactive AI] Updated advice for alert_id={alert_id}', flush=True)

    except Exception as exc:
        db.rollback()
        print(f'[Proactive AI] worker error for alert_id={alert_id}:', repr(exc), flush=True)
    finally:
        db.close()