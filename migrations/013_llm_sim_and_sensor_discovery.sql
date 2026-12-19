-- Migration 013: LLM Growth Simulation & AI Plug-and-Play Sensor Auto-Discovery

CREATE TABLE IF NOT EXISTS simulation_states (
    id SERIAL PRIMARY KEY,
    greenhouse_id INTEGER NOT NULL UNIQUE REFERENCES greenhouses(id) ON DELETE CASCADE,
    batch_id INTEGER NULL REFERENCES planting_batches(id) ON DELETE SET NULL,
    current_day INTEGER NOT NULL DEFAULT 0,
    stage VARCHAR(32) NOT NULL DEFAULT 'seedling',
    height_cm DOUBLE PRECISION NOT NULL DEFAULT 4.0,
    health_score INTEGER NOT NULL DEFAULT 100,
    auto_pilot_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    last_narrative TEXT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS simulation_runs (
    id SERIAL PRIMARY KEY,
    greenhouse_id INTEGER NOT NULL REFERENCES greenhouses(id) ON DELETE CASCADE,
    batch_id INTEGER NULL REFERENCES planting_batches(id) ON DELETE SET NULL,
    sim_day INTEGER NOT NULL,
    stage VARCHAR(32) NOT NULL,
    growth_delta_cm DOUBLE PRECISION NOT NULL DEFAULT 0.0,
    health_delta INTEGER NOT NULL DEFAULT 0,
    height_cm DOUBLE PRECISION NOT NULL,
    health_score INTEGER NOT NULL,
    daily_narrative TEXT NOT NULL DEFAULT '',
    recommended_thresholds_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    used_fallback BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_simulation_runs_greenhouse_id ON simulation_runs(greenhouse_id);

CREATE TABLE IF NOT EXISTS sensor_registry (
    id SERIAL PRIMARY KEY,
    greenhouse_id INTEGER NOT NULL REFERENCES greenhouses(id) ON DELETE CASCADE,
    metric_key VARCHAR(80) NOT NULL,
    display_name VARCHAR(120) NOT NULL,
    unit VARCHAR(32) NOT NULL DEFAULT '',
    category VARCHAR(40) NOT NULL DEFAULT 'custom',
    icon VARCHAR(40) NOT NULL DEFAULT 'activity',
    min_threshold DOUBLE PRECISION NULL,
    max_threshold DOUBLE PRECISION NULL,
    mapped_actuator VARCHAR(60) NULL,
    auto_discovered BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_sensor_registry_gh_key UNIQUE (greenhouse_id, metric_key)
);

CREATE INDEX IF NOT EXISTS ix_sensor_registry_greenhouse_id ON sensor_registry(greenhouse_id);
CREATE INDEX IF NOT EXISTS ix_sensor_registry_metric_key ON sensor_registry(metric_key);

CREATE TABLE IF NOT EXISTS dynamic_sensor_readings (
    id SERIAL PRIMARY KEY,
    greenhouse_id INTEGER NOT NULL REFERENCES greenhouses(id) ON DELETE CASCADE,
    metric_key VARCHAR(80) NOT NULL,
    value DOUBLE PRECISION NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS ix_dynamic_sensor_readings_gh_key ON dynamic_sensor_readings(greenhouse_id, metric_key);
CREATE INDEX IF NOT EXISTS ix_dynamic_sensor_readings_recorded_at ON dynamic_sensor_readings(recorded_at);
