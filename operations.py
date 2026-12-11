"""Persistence for v0.11 operational monitoring and command feedback.

Command publish and device-applied feedback are intentionally distinct states.
All owner routes must scope queries to Greenhouse.owner_id.
"""
from datetime import datetime, timezone
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, JSON, String, UniqueConstraint, Index, Text
from sqlalchemy.orm import Mapped, mapped_column
from database import Base


def now_utc():
    return datetime.now(timezone.utc)


class Actuator(Base):
    __tablename__ = 'actuators'
    __table_args__ = (UniqueConstraint('device_id', 'actuator_key', name='uq_device_actuator_key'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey('iot_devices.id', ondelete='CASCADE'), index=True)
    actuator_key: Mapped[str] = mapped_column(String(60))
    label: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20))
    authorized: Mapped[bool] = mapped_column(Boolean, default=False)
    mode: Mapped[str] = mapped_column(String(10), default='manual')
    requested_state: Mapped[str | None] = mapped_column(String(10), nullable=True)
    reported_state: Mapped[str | None] = mapped_column(String(10), nullable=True)
    reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    max_runtime_seconds: Mapped[int] = mapped_column(Integer, default=30)


class DeviceCommand(Base):
    __tablename__ = 'device_commands'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True)
    actuator_id: Mapped[int] = mapped_column(ForeignKey('actuators.id', ondelete='CASCADE'), index=True)
    device_id: Mapped[int] = mapped_column(ForeignKey('iot_devices.id', ondelete='CASCADE'), index=True)
    action: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(12), default='pending', index=True)
    source: Mapped[str] = mapped_column(String(15), default='MANUAL')
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(String(255), nullable=True)


class AutomationRule(Base):
    __tablename__ = 'automation_rules'
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True)
    actuator_id: Mapped[int] = mapped_column(ForeignKey('actuators.id', ondelete='CASCADE'), unique=True)
    metric: Mapped[str] = mapped_column(String(60))
    on_above: Mapped[bool] = mapped_column(Boolean, default=True)
    trigger_value: Mapped[float] = mapped_column(Float)
    recovery_value: Mapped[float] = mapped_column(Float)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    min_interval_seconds: Mapped[int] = mapped_column(Integer, default=30)
    last_command_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MqttEvent(Base):
    __tablename__ = 'mqtt_events'
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey('iot_devices.id', ondelete='CASCADE'), nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc, index=True)
    direction: Mapped[str] = mapped_column(String(2))
    topic: Mapped[str] = mapped_column(String(255))
    event_type: Mapped[str] = mapped_column(String(30))
    qos: Mapped[int] = mapped_column(Integer, default=1)
    message_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source: Mapped[str] = mapped_column(String(12), default='REAL')
    processing_status: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(String(255), nullable=True)


class Alert(Base):
    __tablename__ = 'alerts_v11'
    __table_args__ = (Index('ix_alert_gh_fingerprint_lifecycle', 'greenhouse_id','fingerprint','lifecycle'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True)
    zone_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    plot_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    device_id: Mapped[int | None] = mapped_column(ForeignKey('iot_devices.id', ondelete='SET NULL'), nullable=True)
    metric: Mapped[str] = mapped_column(String(60))
    fingerprint: Mapped[str] = mapped_column(String(255))
    severity: Mapped[str] = mapped_column(String(12))
    value: Mapped[float | None] = mapped_column(Float, nullable=True)
    threshold: Mapped[float | None] = mapped_column(Float, nullable=True)
    message: Mapped[str] = mapped_column(String(500))
    source: Mapped[str] = mapped_column(String(12))
    lifecycle: Mapped[str] = mapped_column(String(16), default='active')
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    occurrences: Mapped[int] = mapped_column(Integer, default=1)
    recovery_streak: Mapped[int] = mapped_column(Integer, default=0)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[int | None] = mapped_column(ForeignKey('users.id'), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ai_advice: Mapped[str | None] = mapped_column(Text, nullable=True)
    ai_analyzed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MqttSimulatorConfig(Base):
    __tablename__ = 'mqtt_simulator_configs'
    device_id: Mapped[int] = mapped_column(ForeignKey('iot_devices.id', ondelete='CASCADE'), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    scenario: Mapped[str] = mapped_column(String(20), default='normal')
    interval_seconds: Mapped[int] = mapped_column(Integer, default=10)
    zones: Mapped[int] = mapped_column(Integer, default=2)
    plots_per_zone: Mapped[int] = mapped_column(Integer, default=2)
    ranges: Mapped[dict] = mapped_column(JSON, default=dict)
    ack_delay_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    fail_commands: Mapped[bool] = mapped_column(Boolean, default=False)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    trigger_count: Mapped[int] = mapped_column(Integer, default=0)
