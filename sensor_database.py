"""Real sensor readings. Insert only measurements received from authenticated devices.

This module deliberately does not fabricate readings or accept writes from browser users.
A future device ingestion endpoint should verify device credentials, ownership, units,
range and timestamps before inserting records.
"""
from datetime import datetime, timezone
from sqlalchemy import ForeignKey, DateTime, Float, String
from sqlalchemy.orm import Mapped, mapped_column
from database import Base

class SensorReading(Base):
    __tablename__ = 'sensor_readings'
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True)
    device_id: Mapped[str] = mapped_column(String(100), index=True)
    temperature_c: Mapped[float] = mapped_column(Float)
    humidity_pct: Mapped[float] = mapped_column(Float)
    soil_moisture_pct: Mapped[float] = mapped_column(Float)
    ph: Mapped[float] = mapped_column(Float)
    ec_ms_cm: Mapped[float] = mapped_column(Float)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), index=True)
