"""Bộ truy xuất tri thức nông học nhẹ (Hybrid Keyword + Sensor/Vision Trigger RAG)."""
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

KB_PATH = Path(__file__).resolve().parent / 'agronomy_kb.json'


def _normalize(text: str) -> str:
    """Chuẩn hóa chữ thường và bỏ dấu tiếng Việt để so khớp ổn định."""
    text = text.lower().replace('đ', 'd')
    decomposed = unicodedata.normalize('NFKD', text)
    stripped = ''.join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r'[^a-z0-9_]+', ' ', stripped).strip()


@lru_cache(maxsize=1)
def load_kb() -> list[dict]:
    if not KB_PATH.is_file():
        return []
    raw = json.loads(KB_PATH.read_text(encoding='utf-8'))
    docs = []
    for item in raw:
        title = item.get('title', '')
        tags = item.get('tags', [])
        content = item.get('content', '')
        docs.append({
            'id': item.get('id', ''),
            'title': title,
            'content': content,
            'norm_tags': [_normalize(t) for t in tags],
            'norm_text': _normalize(f'{title} {content}'),
        })
    return docs


def _extract_float(pattern: str, text: str) -> float | None:
    m = re.search(pattern, text)
    if not m:
        return None
    try:
        return float(m.group(1))
    except ValueError:
        return None


def _sensor_vision_boosts(context_text: str) -> dict[str, float]:
    """Tự động cộng điểm cho các phác đồ liên quan tới bất thường cảm biến & YOLOv8."""
    boosts: dict[str, float] = {}

    temp = _extract_float(r'air_temperature:\s*([0-9]+(?:\.[0-9]+)?)', context_text)
    rh = _extract_float(r'air_humidity:\s*([0-9]+(?:\.[0-9]+)?)', context_text)
    vpd = _extract_float(r'VPD ước tính[^:]*:\s*([0-9]+(?:\.[0-9]+)?)', context_text)
    ph = _extract_float(r'ph:\s*([0-9]+(?:\.[0-9]+)?)', context_text)
    ec = _extract_float(r'ec:\s*([0-9]+(?:\.[0-9]+)?)', context_text)
    has_abnormal = 'abnormal_leaf' in context_text.lower()

    if has_abnormal:
        boosts['yolo_abnormal_leaf_protocol'] = boosts.get('yolo_abnormal_leaf_protocol', 0) + 6.0
        boosts['lettuce_tipburn'] = boosts.get('lettuce_tipburn', 0) + 2.0
        boosts['lettuce_chlorosis_yellowing'] = boosts.get('lettuce_chlorosis_yellowing', 0) + 2.0
        boosts['lettuce_fungal_mildew_rot'] = boosts.get('lettuce_fungal_mildew_rot', 0) + 2.0

    if temp is not None and temp >= 28.0:
        boosts['lettuce_heat_stress_bolting'] = boosts.get('lettuce_heat_stress_bolting', 0) + 5.0
        boosts['lettuce_tipburn'] = boosts.get('lettuce_tipburn', 0) + 2.0

    if (rh is not None and rh >= 80.0) or (vpd is not None and vpd < 0.6):
        boosts['lettuce_fungal_mildew_rot'] = boosts.get('lettuce_fungal_mildew_rot', 0) + 5.0
        boosts['lettuce_tipburn'] = boosts.get('lettuce_tipburn', 0) + 3.0

    if vpd is not None and vpd > 1.35:
        boosts['lettuce_heat_stress_bolting'] = boosts.get('lettuce_heat_stress_bolting', 0) + 4.0

    if (ph is not None and (ph < 5.5 or ph > 6.8)) or (ec is not None and (ec < 0.8 or ec > 2.2)):
        boosts['lettuce_chlorosis_yellowing'] = boosts.get('lettuce_chlorosis_yellowing', 0) + 5.0

    return boosts


def retrieve_agronomy_context(
    question: str,
    context_text: str = '',
    top_k: int = 3,
) -> tuple[str, list[str]]:
    """Trả về (đoạn văn bản RAG ghép vào prompt, danh sách tiêu đề tài liệu đã chọn)."""
    docs = load_kb()
    if not docs:
        return '', []

    norm_q = _normalize(question)
    q_tokens = {tok for tok in norm_q.split() if len(tok) >= 2}
    boosts = _sensor_vision_boosts(context_text)

    scored: list[tuple[float, dict]] = []
    for doc in docs:
        score = boosts.get(doc['id'], 0.0)

        # Điểm khớp cụm tag (ưu tiên cao)
        for tag in doc['norm_tags']:
            if tag and tag in norm_q:
                score += 4.0

        # Điểm khớp từ đơn trong nội dung
        if q_tokens:
            hits = sum(1 for tok in q_tokens if tok in doc['norm_text'])
            score += min(hits, 6) * 0.8

        # Luôn giữ 1 điểm nền nhỏ cho bảng ngưỡng chuẩn nếu câu hỏi chung chung
        if doc['id'] == 'lettuce_optimal_ranges':
            score += 1.0

        if score > 0:
            scored.append((score, doc))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    selected = [doc for _, doc in scored[:top_k]]
    if not selected:
        return '', []

    lines = ['[Tài liệu kỹ thuật nông học tham khảo (RAG)]']
    titles = []
    for doc in selected:
        titles.append(doc['title'])
        lines.append(f"- **{doc['title']}**: {doc['content']}")
    return '\n'.join(lines), titles