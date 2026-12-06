"""Persistent backend simulator generator. No browser or MQTT dependency."""
import time
from datetime import datetime, timezone
from sqlalchemy import select
from database import SessionLocal, Greenhouse
from gateway import GatewayConfig, GatewayWorkerStatus, generate_gateway, rollup_closed_days, local_day

_last_closed_check = None

def once():
    global _last_closed_check
    with SessionLocal() as db:
        now = datetime.now(timezone.utc)
        heartbeat = db.get(GatewayWorkerStatus, 1)
        if heartbeat is None:
            db.add(GatewayWorkerStatus(id=1, heartbeat_at=now))
        else:
            heartbeat.heartbeat_at = now
        db.commit()
        day = local_day(now)
        if day != _last_closed_check:
            rollup_closed_days(db)
            _last_closed_check = day
        ids = db.scalars(select(GatewayConfig.greenhouse_id).join(
            Greenhouse, Greenhouse.id == GatewayConfig.greenhouse_id).where(
            GatewayConfig.enabled.is_(True), Greenhouse.is_simulator.is_(True))).all()
    for gh in ids:
        try:
            with SessionLocal() as db:
                # PostgreSQL row lock: only one worker can generate a given interval.
                cfg = db.scalar(select(GatewayConfig).where(
                    GatewayConfig.greenhouse_id == gh).with_for_update())
                if cfg is None or not cfg.enabled:
                    db.rollback()
                    continue
                now = datetime.now(timezone.utc)
                last = cfg.last_generated_at
                if last is not None and last.tzinfo is None:
                    last = last.replace(tzinfo=timezone.utc)
                if last is None or (now - last).total_seconds() >= cfg.interval_seconds:
                    saved = generate_gateway(db, gh, now)
                    print(f'Gateway {gh}: generated {saved} sensor readings', flush=True)
                else:
                    db.rollback()
        except Exception as exc:
            print(f'Gateway {gh}: {exc}', flush=True)

if __name__ == '__main__':
    while True:
        try:
            once()
        except Exception as exc:
            print('Gateway worker:', str(exc), flush=True)
        time.sleep(1)
