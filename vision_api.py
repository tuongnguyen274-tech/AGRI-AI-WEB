"""API trung gian gửi ảnh từ Web/Camera sang container YOLOv8 (vision) và lưu kết quả."""
import os
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, Text, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from database import Base, Greenhouse, db_session
from operations import Alert

VISION_SERVICE_URL = os.getenv('VISION_SERVICE_URL', 'http://vision:8001').rstrip('/')
MAX_IMAGE_BYTES = 10 * 1024 * 1024  # 10 MB


class VisionScan(Base):
    __tablename__ = 'vision_scans'
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True)
    zone_id: Mapped[str] = mapped_column(String(80), default='')
    plot_id: Mapped[str] = mapped_column(String(80), default='')
    total_detections: Mapped[int] = mapped_column(Integer, default=0)
    summary_counts: Mapped[dict] = mapped_column(JSON, default=dict)
    findings: Mapped[list] = mapped_column(JSON, default=list)
    annotated_image_data_url: Mapped[str] = mapped_column(Text, default='')
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True
    )


def scan_to_json(scan: VisionScan) -> dict:
    return {
        'id': scan.id,
        'zone_id': scan.zone_id,
        'plot_id': scan.plot_id,
        'total_detections': scan.total_detections,
        'summary_counts': scan.summary_counts or {},
        'findings': scan.findings or [],
        'annotated_image_data_url': scan.annotated_image_data_url,
        'created_at': scan.created_at.isoformat(),
    }


def make_vision_router(get_user):
    router = APIRouter(prefix='/api/greenhouses/{greenhouse_id}/vision')

    def owned_greenhouse(gh_id: int, user, db: Session) -> Greenhouse:
        gh = db.scalar(select(Greenhouse).where(Greenhouse.id == gh_id, Greenhouse.owner_id == user.id))
        if gh is None:
            raise HTTPException(404, 'Greenhouse not found')
        return gh

    @router.get('/latest')
    async def latest_scan(
        greenhouse_id: int,
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        owned_greenhouse(greenhouse_id, user, db)
        scan = db.scalar(
            select(VisionScan)
            .where(VisionScan.greenhouse_id == greenhouse_id)
            .order_by(VisionScan.created_at.desc(), VisionScan.id.desc())
            .limit(1)
        )
        service_status = 'offline'
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                r = await client.get(f'{VISION_SERVICE_URL}/health')
                if r.status_code == 200:
                    service_status = r.json().get('status', 'ok')
        except Exception:
            service_status = 'offline'

        return {
            'service_status': service_status,
            'latest': scan_to_json(scan) if scan else None,
        }

    @router.post('/analyze')
    async def analyze_image(
        greenhouse_id: int,
        file: UploadFile = File(...),
        zone_id: str = Form(default=''),
        plot_id: str = Form(default=''),
        conf: float = Form(default=0.35),
        user=Depends(get_user),
        db: Session = Depends(db_session),
    ):
        owned_greenhouse(greenhouse_id, user, db)
        if not (file.content_type or '').startswith('image/'):
            raise HTTPException(422, 'Vui lòng chọn file hình ảnh (JPG, PNG, WEBP).')

        raw = await file.read()
        if not raw:
            raise HTTPException(422, 'File ảnh bị rỗng.')
        if len(raw) > MAX_IMAGE_BYTES:
            raise HTTPException(413, 'Ảnh vượt quá giới hạn 10 MB.')

        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(
                    f'{VISION_SERVICE_URL}/predict',
                    params={'conf': conf},
                    files={'file': (file.filename or 'leaf.jpg', raw, file.content_type)},
                )
        except httpx.ConnectError as exc:
            raise HTTPException(
                503, 'Vision service chưa chạy. Hãy khởi động kèm file compose.vision.yml.'
            ) from exc
        except Exception as exc:
            raise HTTPException(502, f'Lỗi kết nối Vision service: {type(exc).__name__}') from exc

        if resp.status_code != 200:
            detail = resp.text[:200]
            if 'Model file not found' in detail:
                raise HTTPException(503, 'Chưa có file best.pt trong thư mục vision_service/models/.')
            raise HTTPException(502, f'Vision service trả lỗi ({resp.status_code}): {detail}')

        data = resp.json()
        scan = VisionScan(
            greenhouse_id=greenhouse_id,
            zone_id=zone_id.strip()[:80],
            plot_id=plot_id.strip()[:80],
            total_detections=int(data.get('total_detections', 0)),
            summary_counts=data.get('summary_counts', {}),
            findings=data.get('findings', []),
            annotated_image_data_url=data.get('annotated_image_data_url', ''),
        )
        db.add(scan)
        db.commit()
        db.refresh(scan)

        abnormal_count = int((data.get('summary_counts') or {}).get('abnormal_leaf', 0))
        if abnormal_count > 0:
            severity = 'critical' if abnormal_count >= 3 else 'warning'
            msg = (
                f"YOLOv8 phát hiện {abnormal_count} lá bất thường (abnormal_leaf) "
                f"trên tổng số {scan.total_detections} lá."
            )
            existing = db.scalar(
                select(Alert).where(
                    Alert.greenhouse_id == greenhouse_id,
                    Alert.metric == 'plant_vision',
                    Alert.lifecycle.in_(('active', 'acknowledged')),
                )
            )
            now_utc = datetime.now(timezone.utc)
            if existing:
                existing.severity = severity
                existing.message = msg
                existing.last_seen_at = now_utc
                existing.zone_id = scan.zone_id or existing.zone_id
                existing.plot_id = scan.plot_id or existing.plot_id
                alert_obj = existing
            else:
                alert_obj = Alert(
                    greenhouse_id=greenhouse_id,
                    fingerprint=f'vision:{scan.zone_id}:{scan.plot_id}:abnormal_leaf',
                    zone_id=scan.zone_id or None,
                    plot_id=scan.plot_id or None,
                    metric='plant_vision',
                    severity=severity,
                    lifecycle='active',
                    source='vision',
                    message=msg,
                    first_seen_at=now_utc,
                    last_seen_at=now_utc,
                )
                db.add(alert_obj)
            db.commit()
            db.refresh(alert_obj)
            from proactive_ai_service import trigger_proactive_alert_analysis
            trigger_proactive_alert_analysis(alert_obj.id, scan_id=scan.id, force=True)

        return scan_to_json(scan)

    return router