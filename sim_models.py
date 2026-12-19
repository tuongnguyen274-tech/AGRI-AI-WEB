"""SQLAlchemy models for LLM Growth Simulation & AI Plug-and-Play Sensor Auto-Discovery."""
from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from database import Base


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


class SimulationState(Base):
    __tablename__ = 'simulation_states'

    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(
        ForeignKey('greenhouses.id', ondelete='CASCADE'), unique=True, index=True
    )
    batch_id: Mapped[int | None] = mapped_column(
        ForeignKey('planting_batches.id', ondelete='SET NULL'), nullable=True
    )
    current_day: Mapped[int] = mapped_column(Integer, default=0)
    stage: Mapped[str] = mapped_column(String(32), default='seedling')
    height_cm: Mapped[float] = mapped_column(Float, default=4.0)
    health_score: Mapped[int] = mapped_column(Integer, default=100)
    auto_pilot_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    last_narrative: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now_utc, onupdate=_now_utc
    )


class SimulationRun(Base):
    __tablename__ = 'simulation_runs'

    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(
        ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True
    )
    batch_id: Mapped[int | None] = mapped_column(
        ForeignKey('planting_batches.id', ondelete='SET NULL'), nullable=True
    )
    sim_day: Mapped[int] = mapped_column(Integer)
    stage: Mapped[str] = mapped_column(String(32))
    growth_delta_cm: Mapped[float] = mapped_column(Float, default=0.0)
    health_delta: Mapped[int] = mapped_column(Integer, default=0)
    height_cm: Mapped[float] = mapped_column(Float)
    health_score: Mapped[int] = mapped_column(Integer)
    daily_narrative: Mapped[str] = mapped_column(Text, default='')
    recommended_thresholds_json: Mapped[list] = mapped_column(JSON, default=list)
    used_fallback: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now_utc
    )


class SensorRegistry(Base):
    __tablename__ = 'sensor_registry'
    __table_args__ = (
        UniqueConstraint('greenhouse_id', 'metric_key', name='uq_sensor_registry_gh_key'),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(
        ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True
    )
    metric_key: Mapped[str] = mapped_column(String(80), index=True)
    display_name: Mapped[str] = mapped_column(String(120))
    unit: Mapped[str] = mapped_column(String(32), default='')
    category: Mapped[str] = mapped_column(String(40), default='custom')
    icon: Mapped[str] = mapped_column(String(40), default='activity')
    min_threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    mapped_actuator: Mapped[str | None] = mapped_column(String(60), nullable=True)
    auto_discovered: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now_utc
    )


class DynamicSensorReading(Base):
    __tablename__ = 'dynamic_sensor_readings'

    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(
        ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True
    )
    metric_key: Mapped[str] = mapped_column(String(80), index=True)
    value: Mapped[float] = mapped_column(Float)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now_utc, index=True
    )
