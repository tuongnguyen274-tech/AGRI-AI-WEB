"""API trung gian gửi ảnh từ Web/Camera sang container YOLOv8 (vision) và lưu kết quả."""
import os
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, Response
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, JSON, String, Text, select
from sqlalchemy.orm import Mapped, Session, mapped_column
from pydantic import BaseModel, Field
from esp32cam import checked_ip, validate_port, fetch_camera_frame, url

from database import Base, Greenhouse, Zone, Plot, db_session
from dummy_database import DummyLayout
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



class CameraConfig(Base):
    __tablename__ = 'esp32_camera_configs'
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), primary_key=True)
    ip: Mapped[str] = mapped_column(String(45), nullable=False, default='')
    capture_port: Mapped[int] = mapped_column(Integer, nullable=False, default=80)
    stream_port: Mapped[int] = mapped_column(Integer, nullable=False, default=81)
    auto_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    interval_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=300)
    last_capture_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str] = mapped_column(String(250), nullable=False, default='')
    zone_id: Mapped[str] = mapped_column(String(80), nullable=False, default='')
    plot_id: Mapped[str] = mapped_column(String(80), nullable=False, default='')


class CameraSettings(BaseModel):
    ip: str = Field(default='', max_length=45)
    capture_port: int = 80
    stream_port: int = 81
    auto_enabled: bool = False
    interval_seconds: int = Field(default=300, ge=60, le=86400)
    zone_id: str = Field(default='', max_length=80)
    plot_id: str = Field(default='', max_length=80)


def camera_json(config: CameraConfig | None):
    return {
        'ip': config.ip if config else '',
        'zone_id': config.zone_id if config else '',
        'plot_id': config.plot_id if config else '',
        'capture_port': config.capture_port if config else 80,
        'stream_port': config.stream_port if config else 81,
        'auto_enabled': config.auto_enabled if config else False,
        'interval_seconds': config.interval_seconds if config else 300,
        'last_capture_at': config.last_capture_at.isoformat() if config and config.last_capture_at else None,
        'last_error': config.last_error if config else '',
    }


async def analyze_and_store(raw: bytes, greenhouse_id: int, zone_id: str, plot_id: str, conf: float, db: Session) -> VisionScan:
    try:
        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(
                f'{VISION_SERVICE_URL}/predict',
                params={'conf': conf},
                files={'file': ('esp32cam.jpg', raw, 'image/jpeg')},
            )
    except httpx.ConnectError as exc:
        raise HTTPException(503, 'Vision service offline. Start with compose.vision.yml.') from exc
    except Exception as exc:
        raise HTTPException(502, f'Vision service connection error: {type(exc).__name__}') from exc
    if resp.status_code != 200:
        if 'Model file not found' in resp.text:
            raise HTTPException(503, 'Missing best.pt model')
        raise HTTPException(502, f'Vision inference failed ({resp.status_code})')
    data = resp.json()
    scan = VisionScan(
        greenhouse_id=greenhouse_id, zone_id=zone_id.strip()[:80], plot_id=plot_id.strip()[:80],
        total_detections=int(data.get('total_detections', 0)),
        summary_counts=data.get('summary_counts', {}),
        findings=data.get('findings', []),
        annotated_image_data_url=data.get('annotated_image_data_url', ''),
    )
    db.add(scan)
    db.commit()
    db.refresh(scan)
    # Reuse existing vision alert semantics (after committing scan).
    abnormal_count = int((data.get('summary_counts') or {}).get('abnormal_leaf', 0))
    if abnormal_count > 0:
        severity = 'critical' if abnormal_count >= 3 else 'warning'
        msg = f'YOLOv8 detected {abnormal_count} abnormal leaves in {scan.total_detections} detections.'
        existing = db.scalar(select(Alert).where(
            Alert.greenhouse_id == greenhouse_id, Alert.metric == 'plant_vision',
            Alert.lifecycle.in_(('active', 'acknowledged'))))
        now = datetime.now(timezone.utc)
        if existing:
            existing.severity = severity
            existing.message = msg
            existing.last_seen_at = now
            existing.zone_id = scan.zone_id or existing.zone_id
            existing.plot_id = scan.plot_id or existing.plot_id
            alert_obj = existing
        else:
            alert_obj = Alert(
                greenhouse_id=greenhouse_id,
                fingerprint=f'vision:{scan.zone_id}:{scan.plot_id}:abnormal_leaf',
                zone_id=scan.zone_id or None, plot_id=scan.plot_id or None,
                metric='plant_vision', severity=severity, lifecycle='active',
                source='vision', message=msg, first_seen_at=now, last_seen_at=now,
            )
            db.add(alert_obj)
        db.commit()
        db.refresh(alert_obj)
        from proactive_ai_service import trigger_proactive_alert_analysis
        trigger_proactive_alert_analysis(alert_obj.id, scan_id=scan.id, force=True)
    return scan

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

    def checked_location(gh: Greenhouse, db: Session, zone_id: str, plot_id: str) -> tuple[str, str]:
        zone_id, plot_id = zone_id.strip(), plot_id.strip()
        if len(zone_id) > 80 or len(plot_id) > 80:
            raise HTTPException(422, 'Zone/plot identifier too long')
        if plot_id and not zone_id:
            raise HTTPException(422, 'Select a zone before selecting a plot')
        if not zone_id:
            return '', ''
        if gh.is_simulator:
            layout = db.scalar(select(DummyLayout).where(DummyLayout.greenhouse_id == gh.id))
            zones = layout.zones if layout else []
            chosen = next((z for z in zones if z.get('id') == zone_id), None)
            if not chosen or (plot_id and not any(p.get('id') == plot_id for p in chosen.get('plots', []))):
                raise HTTPException(422, 'Zone/plot not found in this simulator greenhouse')
        else:
            zone = db.scalar(select(Zone).where(Zone.greenhouse_id == gh.id, Zone.external_id == zone_id))
            if not zone or (plot_id and db.scalar(select(Plot.id).where(
                    Plot.zone_id == zone.id, Plot.external_id == plot_id)) is None):
                raise HTTPException(422, 'Zone/plot not found in this real greenhouse')
        return zone_id, plot_id

    @router.get('/camera/config')
    def get_camera_config(greenhouse_id: int, user=Depends(get_user), db: Session = Depends(db_session)):
        owned_greenhouse(greenhouse_id, user, db)
        return camera_json(db.get(CameraConfig, greenhouse_id))

    @router.put('/camera/config')
    def save_camera_config(greenhouse_id: int, body: CameraSettings, user=Depends(get_user), db: Session = Depends(db_session)):
        gh = owned_greenhouse(greenhouse_id, user, db)
        zone_id, plot_id = checked_location(gh, db, body.zone_id, body.plot_id)
        try:
            camera_ip = checked_ip(body.ip) if body.ip.strip() else ''
            validate_port(body.capture_port)
            validate_port(body.stream_port)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if body.auto_enabled and not camera_ip:
            raise HTTPException(422, 'Enter ESP32-CAM IP before enabling automatic capture')
        row = db.get(CameraConfig, greenhouse_id)
        if row is None:
            row = CameraConfig(greenhouse_id=greenhouse_id)
            db.add(row)
        row.ip = camera_ip
        row.capture_port = body.capture_port
        row.stream_port = body.stream_port
        row.auto_enabled = body.auto_enabled
        row.interval_seconds = body.interval_seconds
        row.last_error = ''
        row.zone_id, row.plot_id = zone_id, plot_id
        db.commit()
        db.refresh(row)
        return camera_json(row)

    @router.get('/camera/preview')
    async def camera_preview(greenhouse_id: int, user=Depends(get_user), db: Session = Depends(db_session)):
        owned_greenhouse(greenhouse_id, user, db)
        config = db.get(CameraConfig, greenhouse_id)
        if not config or not config.ip:
            raise HTTPException(409, 'ESP32-CAM IP is not configured')
        try:
            image = await fetch_camera_frame(config.ip, config.capture_port, config.stream_port)
        except RuntimeError as exc:
            raise HTTPException(502, str(exc)) from exc
        return Response(content=image, media_type='image/jpeg', headers={'Cache-Control': 'no-store'})

    @router.post('/camera/capture')
    async def capture_and_analyze(greenhouse_id: int, zone_id: str = '', plot_id: str = '', user=Depends(get_user), db: Session = Depends(db_session)):
        gh = owned_greenhouse(greenhouse_id, user, db)
        zone_id, plot_id = checked_location(gh, db, zone_id, plot_id)
        config = db.get(CameraConfig, greenhouse_id)
        if not config or not config.ip:
            raise HTTPException(409, 'Enter ESP32-CAM IP first')
        try:
            image = await fetch_camera_frame(config.ip, config.capture_port, config.stream_port)
        except RuntimeError as exc:
            raise HTTPException(502, str(exc)) from exc
        scan = await analyze_and_store(image, greenhouse_id, zone_id, plot_id, 0.35, db)
        config.last_capture_at = datetime.now(timezone.utc)
        config.last_error = ''
        db.commit()
        return scan_to_json(scan)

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
        gh = owned_greenhouse(greenhouse_id, user, db)
        zone_id, plot_id = checked_location(gh, db, zone_id, plot_id)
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