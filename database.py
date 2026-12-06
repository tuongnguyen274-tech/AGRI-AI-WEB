"""Database engine, session dependency and ORM table definitions.

Edit model classes here for *new* databases. Existing databases require migrations;
create_all does not update existing tables.
"""
import os
from datetime import datetime, timezone
from sqlalchemy import create_engine, String, ForeignKey, DateTime, UniqueConstraint, Boolean
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

DATABASE_URL = os.getenv('DATABASE_URL', 'sqlite:///./agri.db').replace('postgres://', 'postgresql+psycopg://', 1)
if DATABASE_URL.startswith('postgresql://'):
    DATABASE_URL = DATABASE_URL.replace('postgresql://', 'postgresql+psycopg://', 1)
engine = create_engine(DATABASE_URL, connect_args={'check_same_thread': False} if DATABASE_URL.startswith('sqlite') else {}, pool_pre_ping=True)
SessionLocal = sessionmaker(engine)

class Base(DeclarativeBase):
    pass

class User(Base):
    __tablename__ = 'users'
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class AuthSession(Base):
    __tablename__ = 'auth_sessions'
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey('users.id', ondelete='CASCADE'), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class Greenhouse(Base):
    __tablename__ = 'greenhouses'
    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey('users.id'), index=True)
    is_simulator: Mapped[bool] = mapped_column(default=False, nullable=False)
    name: Mapped[str] = mapped_column(String(100))
    location: Mapped[str] = mapped_column(String(150), default='')
    crop: Mapped[str] = mapped_column(String(100), default='')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class RealTelemetryDisplayConfig(Base):
    """Owner-editable freshness display timeout for a real greenhouse.

    No telemetry, thresholds, MQTT settings or history are modified.
    """
    __tablename__ = 'real_telemetry_display_configs'
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), primary_key=True)
    freshness_seconds: Mapped[int] = mapped_column(default=45, nullable=False)

class IoTDevice(Base):
    __tablename__ = 'iot_devices'
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True)
    hardware_id: Mapped[str] = mapped_column(String(100), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64))
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class DevicePairing(Base):
    __tablename__ = 'device_pairings'
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

class Zone(Base):
    __tablename__ = 'zones'
    __table_args__ = (UniqueConstraint('greenhouse_id', 'external_id', name='uq_zone_greenhouse_external'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True)
    external_id: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(120))
    display_order: Mapped[int] = mapped_column(default=0)

class Plot(Base):
    __tablename__ = 'plots'
    __table_args__ = (UniqueConstraint('zone_id', 'external_id', name='uq_plot_zone_external'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    zone_id: Mapped[int] = mapped_column(ForeignKey('zones.id', ondelete='CASCADE'), index=True)
    external_id: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(120))
    display_order: Mapped[int] = mapped_column(default=0)

class PlotMeasurement(Base):
    __tablename__ = 'plot_measurements'
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey('iot_devices.id', ondelete='CASCADE'), index=True)
    plot_id: Mapped[int] = mapped_column(ForeignKey('plots.id', ondelete='CASCADE'), index=True)
    metric: Mapped[str] = mapped_column(String(60))
    value: Mapped[float] = mapped_column()
    unit: Mapped[str] = mapped_column(String(30), default='')
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    provenance: Mapped[str] = mapped_column(String(12), default='REAL', server_default='REAL')
    quality: Mapped[str] = mapped_column(String(12), default='OK', server_default='OK')
    message_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class SensorQualityEvent(Base):
    """Append-only sensor state events, including INVALID/MISSING (null value)."""
    __tablename__ = 'sensor_quality_events'
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey('iot_devices.id', ondelete='CASCADE'), index=True)
    plot_id: Mapped[int] = mapped_column(ForeignKey('plots.id', ondelete='CASCADE'), index=True)
    metric: Mapped[str] = mapped_column(String(60))
    value: Mapped[float | None] = mapped_column(nullable=True)
    unit: Mapped[str] = mapped_column(String(30), default='')
    quality: Mapped[str] = mapped_column(String(12))
    provenance: Mapped[str] = mapped_column(String(12))
    message_id: Mapped[str] = mapped_column(String(100))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

class TelemetryReceipt(Base):
    __tablename__ = 'telemetry_receipts'
    __table_args__ = (UniqueConstraint('device_id', 'message_id', name='uq_telemetry_device_message'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[int] = mapped_column(ForeignKey('iot_devices.id', ondelete='CASCADE'), index=True)
    message_id: Mapped[str] = mapped_column(String(100))
    sequence: Mapped[int] = mapped_column()
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))

def db_session():
    with SessionLocal() as db:
        yield db

def init_db():
    """Bootstrap tables only; use SQL migrations for existing schema changes."""
    Base.metadata.create_all(bind=engine)
