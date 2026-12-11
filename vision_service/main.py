"""Microservice nhận diện tình trạng xà lách bằng YOLOv8."""
import base64
import io
import os
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from PIL import Image
from ultralytics import YOLO

MODEL_PATH = os.getenv('YOLO_MODEL_PATH', '/app/models/best.pt')
app = FastAPI(title='AGRI-AI Vision Service')

_model: YOLO | None = None


def get_model() -> YOLO:
    global _model
    if _model is None:
        if not Path(MODEL_PATH).is_file():
            raise RuntimeError(f'Model file not found at {MODEL_PATH}')
        _model = YOLO(MODEL_PATH)
    return _model


@app.get('/health')
def health():
    exists = Path(MODEL_PATH).is_file()
    return {'status': 'ok' if exists else 'missing_model', 'model_path': MODEL_PATH}


@app.post('/predict')
async def predict(
    file: UploadFile = File(...),
    conf: float = Query(default=0.35, ge=0.05, le=0.95),
):
    raw = await file.read()
    if not raw:
        raise HTTPException(400, 'Empty image file')

    try:
        image = Image.open(io.BytesIO(raw)).convert('RGB')
    except Exception as exc:
        raise HTTPException(400, f'Invalid image: {exc}') from exc

    try:
        model = get_model()
        results = model.predict(source=image, conf=conf, verbose=False)
    except Exception as exc:
        raise HTTPException(500, f'Inference failed: {exc}') from exc

    result = results[0]
    names = result.names
    findings = []
    counts: dict[str, int] = {}

    for box in result.boxes:
        cls_id = int(box.cls[0].item())
        label = str(names.get(cls_id, cls_id))
        score = round(float(box.conf[0].item()), 3)
        x1, y1, x2, y2 = [round(float(v), 1) for v in box.xyxy[0].tolist()]
        findings.append({
            'label': label,
            'confidence': score,
            'bbox': [x1, y1, x2, y2],
        })
        counts[label] = counts.get(label, 0) + 1

    # Vẽ khung nhận diện và mã hóa JPEG base64 (tương thích sẵn CSP img-src data: của web)
    plotted_bgr = result.plot()
    plotted_rgb = Image.fromarray(plotted_bgr[:, :, ::-1])
    plotted_rgb.thumbnail((960, 960))
    buf = io.BytesIO()
    plotted_rgb.save(buf, format='JPEG', quality=85)
    annotated_b64 = base64.b64encode(buf.getvalue()).decode('ascii')

    return {
        'total_detections': len(findings),
        'summary_counts': counts,
        'findings': findings,
        'annotated_image_data_url': f'data:image/jpeg;base64,{annotated_b64}',
    }