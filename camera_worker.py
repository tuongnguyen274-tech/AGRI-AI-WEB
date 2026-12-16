"""Optional periodic ESP32-CAM captures. Works while browser is closed."""
import asyncio
import logging
import os
from datetime import datetime, timezone, timedelta
from sqlalchemy import select, text
from database import SessionLocal, init_db
from vision_api import CameraConfig, analyze_and_store
from esp32cam import fetch_camera_frame

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
log = logging.getLogger('camera_worker')

async def run_once():
    with SessionLocal() as db:
        # One scheduler leader across containers. On PostgreSQL, transactional
        # lock protects configuration claims; at most one worker should be run.
        if db.bind.dialect.name == 'postgresql':
            if not db.scalar(text('SELECT pg_try_advisory_xact_lock(79119042)')):
                return
        now = datetime.now(timezone.utc)
        configs = db.scalars(select(CameraConfig).where(CameraConfig.auto_enabled.is_(True))).all()
        due = []
        for c in configs:
            if not c.ip:
                continue
            last = c.last_capture_at
            if last and last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if last is None or now - last >= timedelta(seconds=c.interval_seconds):
                due.append((c.greenhouse_id, c.ip, c.capture_port, c.stream_port, c.zone_id, c.plot_id))
                c.last_capture_at = now  # Claim before network request.
        db.commit()
    for gh_id, ip, cap_port, stream_port, zone_id, plot_id in due:
        try:
            image = await fetch_camera_frame(ip, cap_port, stream_port)
            with SessionLocal() as db:
                # The user may have changed/disabled config during capture.
                c = db.get(CameraConfig, gh_id)
                if not c or not c.auto_enabled or c.ip != ip or c.zone_id != zone_id or c.plot_id != plot_id:
                    continue
                await analyze_and_store(image, gh_id, zone_id, plot_id, 0.35, db)
                c.last_error = ''
                db.commit()
            log.info('ESP32-CAM analyzed greenhouse=%s', gh_id)
        except Exception as exc:
            log.warning('ESP32-CAM greenhouse=%s capture failed: %s', gh_id, type(exc).__name__)
            with SessionLocal() as db:
                c = db.get(CameraConfig, gh_id)
                if c:
                    c.last_error = str(exc)[:250]
                    db.commit()

async def main():
    init_db()
    while True:
        try:
            await run_once()
        except Exception:
            log.exception('Camera scheduler error')
        await asyncio.sleep(5)

if __name__ == '__main__':
    asyncio.run(main())
