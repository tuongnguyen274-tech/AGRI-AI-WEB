"""Small, greenhouse-owned planting-batch log. All dates are local calendar dates."""
from datetime import date, datetime, timezone
from sqlalchemy import Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column
from database import Base


class PlantingBatch(Base):
    __tablename__ = 'planting_batches'
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True)
    crop: Mapped[str] = mapped_column(String(100))
    zone_id: Mapped[str] = mapped_column(String(80), default='')
    plot_id: Mapped[str] = mapped_column(String(80), default='')
    planted_on: Mapped[date] = mapped_column(Date)
    stage: Mapped[str] = mapped_column(String(32), default='seeded')
    base_temperature_c: Mapped[float] = mapped_column(Float, default=10)
    target_gdd: Mapped[float] = mapped_column(Float, default=1000)
    vpd_min_kpa: Mapped[float] = mapped_column(Float, default=0.8)
    vpd_max_kpa: Mapped[float] = mapped_column(Float, default=1.2)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class GrowthCheckin(Base):
    __tablename__ = 'growth_checkins'
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey('planting_batches.id', ondelete='CASCADE'), index=True)
    checked_on: Mapped[date] = mapped_column(Date)
    sample_count: Mapped[int] = mapped_column(Integer, default=3)
    height_cm: Mapped[float | None] = mapped_column(Float, nullable=True)
    leaf_count: Mapped[float | None] = mapped_column(Float, nullable=True)
    health_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    harvest_weight_g: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class GrowthNote(Base):
    __tablename__ = 'growth_notes'
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey('planting_batches.id', ondelete='CASCADE'), index=True)
    occurred_on: Mapped[date] = mapped_column(Date)
    category: Mapped[str] = mapped_column(String(24), default='other')
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
