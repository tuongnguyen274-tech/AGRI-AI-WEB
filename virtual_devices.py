"""Local demonstration actuators for the permanent Simulator Greenhouse.

These commands never contact MQTT or physical hardware. They are deliberately
separate from real device commands and stored per greenhouse.
"""
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint, select
from sqlalchemy.orm import Mapped, Session, mapped_column
from database import Base, Greenhouse, db_session


def utc_now():
    return datetime.now(timezone.utc)


class VirtualActuator(Base):
    __tablename__ = "virtual_actuators"
    __table_args__ = (UniqueConstraint("greenhouse_id", "kind", name="uq_virtual_greenhouse_kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey("greenhouses.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    state: Mapped[str] = mapped_column(String(10), default="OFF")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class VirtualAction(Base):
    __tablename__ = "virtual_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey("greenhouses.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    action: Mapped[str] = mapped_column(String(10))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


DEVICES = {"fan": "Ventilation fan", "pump": "Water pump", "light": "Grow light", "roof": "Roof window"}
ALLOWED = {"fan": {"ON", "OFF"}, "pump": {"ON", "OFF"},
           "light": {"ON", "OFF"}, "roof": {"OPEN", "CLOSE", "STOP"}}


class ActionRequest(BaseModel):
    action: str


def make_virtual_router(get_user):
    router = APIRouter(prefix="/api/greenhouses/{greenhouse_id}/virtual-devices")

    def simulator(db, greenhouse_id, user):
        greenhouse = db.scalar(select(Greenhouse).where(
            Greenhouse.id == greenhouse_id, Greenhouse.owner_id == user.id
        ))
        if greenhouse is None:
            raise HTTPException(404, "Greenhouse not found")
        if not greenhouse.is_simulator:
            raise HTTPException(403, "Virtual controls work only in your Simulator Greenhouse")
        return greenhouse

    def serialize(device):
        return {"kind": device.kind, "label": DEVICES[device.kind],
                "state": device.state, "updated_at": device.updated_at.isoformat()}

    @router.get("")
    def list_devices(greenhouse_id: int, user=Depends(get_user), db: Session=Depends(db_session)):
        simulator(db, greenhouse_id, user)
        devices = db.scalars(select(VirtualActuator).where(
            VirtualActuator.greenhouse_id == greenhouse_id
        )).all()
        existing = {device.kind: device for device in devices}
        for kind in DEVICES:
            if kind not in existing:
                device = VirtualActuator(greenhouse_id=greenhouse_id, kind=kind,
                                         state="CLOSE" if kind == "roof" else "OFF")
                db.add(device)
        db.commit()
        devices = db.scalars(select(VirtualActuator).where(
            VirtualActuator.greenhouse_id == greenhouse_id
        )).all()
        history = db.scalars(select(VirtualAction).where(
            VirtualAction.greenhouse_id == greenhouse_id
        ).order_by(VirtualAction.id.desc()).limit(10)).all()
        return {"source": "SIMULATED", "transport": "LOCAL_DATABASE_ONLY",
                "devices": [serialize(d) for d in sorted(devices, key=lambda d: list(DEVICES).index(d.kind))],
                "history": [{"kind": h.kind, "action": h.action,
                              "at": h.recorded_at.isoformat()} for h in history]}

    @router.post("/{kind}/actions")
    def change_state(greenhouse_id: int, kind: str, body: ActionRequest,
                     user=Depends(get_user), db: Session=Depends(db_session)):
        simulator(db, greenhouse_id, user)
        action = body.action.upper()
        if kind not in ALLOWED or action not in ALLOWED[kind]:
            raise HTTPException(422, "Unsupported virtual device action")
        device = db.scalar(select(VirtualActuator).where(
            VirtualActuator.greenhouse_id == greenhouse_id,
            VirtualActuator.kind == kind
        ))
        if device is None:
            raise HTTPException(409, "Load virtual devices first")
        device.state = action
        device.updated_at = utc_now()
        db.add(VirtualAction(greenhouse_id=greenhouse_id, kind=kind, action=action))
        db.commit()
        return {"source": "SIMULATED", "transport": "LOCAL_DATABASE_ONLY",
                "status": "simulated", "device": serialize(device)}

    return router
