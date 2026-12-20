"""SQLAlchemy models for Zone/Plot-scoped LLM Growth Simulation & AI Sensor Auto-Discovery."""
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
    inspect,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Mapped, mapped_column
from database import Base


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


class SimulationState(Base):
    __tablename__ = 'simulation_states'
    __table_args__ = (
        UniqueConstraint(
            'greenhouse_id', 'zone_id', 'plot_id', name='uq_sim_state_gh_zone_plot'
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(
        ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True
    )
    zone_id: Mapped[str] = mapped_column(String(80), default='', index=True)
    plot_id: Mapped[str] = mapped_column(String(80), default='', index=True)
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
    zone_id: Mapped[str] = mapped_column(String(80), default='', index=True)
    plot_id: Mapped[str] = mapped_column(String(80), default='', index=True)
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
        UniqueConstraint(
            'greenhouse_id',
            'zone_id',
            'plot_id',
            'metric_key',
            name='uq_sensor_registry_gh_zp_key',
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(
        ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True
    )
    zone_id: Mapped[str] = mapped_column(String(80), default='', index=True)
    plot_id: Mapped[str] = mapped_column(String(80), default='', index=True)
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
    zone_id: Mapped[str] = mapped_column(String(80), default='', index=True)
    plot_id: Mapped[str] = mapped_column(String(80), default='', index=True)
    metric_key: Mapped[str] = mapped_column(String(80), index=True)
    value: Mapped[float] = mapped_column(Float)
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now_utc, index=True
    )


class PlotThresholdOverride(Base):
    """Per-(zone, plot) threshold set by AI or user; overrides greenhouse-wide MonitoringProfile."""
    __tablename__ = 'plot_threshold_overrides'
    __table_args__ = (
        UniqueConstraint(
            'greenhouse_id', 'zone_id', 'plot_id', 'metric', name='uq_plot_thr_gh_zp_metric'
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(
        ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True
    )
    zone_id: Mapped[str] = mapped_column(String(80), index=True)
    plot_id: Mapped[str] = mapped_column(String(80), index=True)
    metric: Mapped[str] = mapped_column(String(80))
    warning_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    warning_max: Mapped[float | None] = mapped_column(Float, nullable=True)
    critical_min: Mapped[float | None] = mapped_column(Float, nullable=True)
    critical_max: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str] = mapped_column(String(20), default='llm')
    reason: Mapped[str] = mapped_column(String(300), default='')
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now_utc, onupdate=_now_utc
    )


class PlotActuatorState(Base):
    """Virtual actuator state per (zone, plot) so Auto-Pilot on one plot never toggles another."""
    __tablename__ = 'plot_actuator_states'
    __table_args__ = (
        UniqueConstraint(
            'greenhouse_id', 'zone_id', 'plot_id', 'kind', name='uq_plot_act_gh_zp_kind'
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    greenhouse_id: Mapped[int] = mapped_column(
        ForeignKey('greenhouses.id', ondelete='CASCADE'), index=True
    )
    zone_id: Mapped[str] = mapped_column(String(80), index=True)
    plot_id: Mapped[str] = mapped_column(String(80), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    state: Mapped[str] = mapped_column(String(10), default='OFF')
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now_utc, onupdate=_now_utc
    )


def load_plot_overrides(db, greenhouse_id: int) -> dict[tuple[str, str, str], 'PlotThresholdOverride']:
    from sqlalchemy import select as _select

    rows = db.scalars(
        _select(PlotThresholdOverride).where(PlotThresholdOverride.greenhouse_id == greenhouse_id)
    ).all()
    return {(r.zone_id, r.plot_id, r.metric): r for r in rows}


def effective_profile(profiles: dict, overrides: dict, zone_id: str, plot_id: str, metric: str):
    """Single source of truth: always use greenhouse MonitoringProfile (Settings page) so thresholds never diverge."""
    return profiles.get(metric)


def ensure_sim_zone_plot_schema(engine: Engine) -> None:
    """Idempotently upgrade existing 013 tables in PostgreSQL/SQLite to include zone_id & plot_id."""
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    target_tables = (
        'simulation_states',
        'simulation_runs',
        'sensor_registry',
        'dynamic_sensor_readings',
    )
    is_pg = engine.dialect.name == 'postgresql'

    with engine.begin() as conn:
        for tbl in target_tables:
            if tbl not in tables:
                continue
            cols = {c['name'] for c in insp.get_columns(tbl)}
            if 'zone_id' not in cols:
                conn.execute(
                    text(f"ALTER TABLE {tbl} ADD COLUMN zone_id VARCHAR(80) NOT NULL DEFAULT ''")
                )
            if 'plot_id' not in cols:
                conn.execute(
                    text(f"ALTER TABLE {tbl} ADD COLUMN plot_id VARCHAR(80) NOT NULL DEFAULT ''")
                )

        if 'sensor_registry' in tables:
            conn.execute(
                text(
                    "UPDATE sensor_registry SET display_name = 'CO₂ concentration' "
                    "WHERE metric_key = 'co2_ppm' AND display_name LIKE 'N%CO%'"
                )
            )
            conn.execute(
                text(
                    "UPDATE sensor_registry SET display_name = 'Light intensity' "
                    "WHERE metric_key = 'bh1750_lx' AND display_name LIKE 'C%s%ng'"
                )
            )

        if is_pg:
            if 'simulation_states' in tables:
                # Drop legacy single-greenhouse unique constraint/index if present
                conn.execute(
                    text(
                        'ALTER TABLE simulation_states DROP CONSTRAINT IF EXISTS simulation_states_greenhouse_id_key'
                    )
                )
                conn.execute(text('DROP INDEX IF EXISTS ix_simulation_states_greenhouse_id'))
                conn.execute(
                    text(
                        'CREATE INDEX IF NOT EXISTS ix_simulation_states_greenhouse_id ON simulation_states(greenhouse_id)'
                    )
                )
                conn.execute(
                    text(
                        """
                        DO $$
                        BEGIN
                            IF NOT EXISTS (
                                SELECT 1 FROM pg_constraint WHERE conname = 'uq_sim_state_gh_zone_plot'
                            ) THEN
                                ALTER TABLE simulation_states
                                ADD CONSTRAINT uq_sim_state_gh_zone_plot UNIQUE (greenhouse_id, zone_id, plot_id);
                            END IF;
                        END$$;
                        """
                    )
                )
            if 'sensor_registry' in tables:
                conn.execute(
                    text(
                        'ALTER TABLE sensor_registry DROP CONSTRAINT IF EXISTS uq_sensor_registry_gh_key'
                    )
                )
                conn.execute(
                    text(
                        """
                        DO $$
                        BEGIN
                            IF NOT EXISTS (
                                SELECT 1 FROM pg_constraint WHERE conname = 'uq_sensor_registry_gh_zp_key'
                            ) THEN
                                ALTER TABLE sensor_registry
                                ADD CONSTRAINT uq_sensor_registry_gh_zp_key UNIQUE (greenhouse_id, zone_id, plot_id, metric_key);
                            END IF;
                        END$$;
                        """
                    )
                )
