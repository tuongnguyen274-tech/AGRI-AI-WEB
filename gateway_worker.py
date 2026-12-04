"""Optional Docker service. Generates only for explicitly enabled greenhouse simulations."""
import time
from datetime import datetime,timezone
from sqlalchemy import select
from database import SessionLocal,Greenhouse
from gateway import GatewayConfig,generate_gateway,rollup_closed_days,local_day

_last_closed_check = None

def once():
 global _last_closed_check
 with SessionLocal() as db:
  day=local_day()
  if day != _last_closed_check:
   rollup_closed_days(db)
   _last_closed_check=day
  for cfg in db.scalars(select(GatewayConfig).join(Greenhouse,Greenhouse.id==GatewayConfig.greenhouse_id).where(GatewayConfig.enabled==True,Greenhouse.is_simulator.is_(True))).all():
   now=datetime.now(timezone.utc)
   last=cfg.last_generated_at
   if last and last.tzinfo is None:last=last.replace(tzinfo=timezone.utc)
   if last is None or (now-last).total_seconds()>=cfg.interval_seconds:
    try:generate_gateway(db,cfg.greenhouse_id,now)
    except Exception as e:
     db.rollback();print(f'Gateway {cfg.greenhouse_id}: {e}',flush=True)

if __name__=='__main__':
 while True:
  try:once()
  except Exception as e:print('Gateway worker:',str(e),flush=True)
  time.sleep(2)
