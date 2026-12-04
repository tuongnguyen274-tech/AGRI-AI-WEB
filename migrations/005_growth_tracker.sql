-- Additive growth-tracking tables. Run after migrations 001-004.
BEGIN;
CREATE TABLE IF NOT EXISTS planting_batches (
 id SERIAL PRIMARY KEY,
 greenhouse_id INTEGER NOT NULL REFERENCES greenhouses(id) ON DELETE CASCADE,
 crop VARCHAR(100) NOT NULL,
 zone_id VARCHAR(80) NOT NULL DEFAULT '',
 plot_id VARCHAR(80) NOT NULL DEFAULT '',
 planted_on DATE NOT NULL,
 stage VARCHAR(32) NOT NULL DEFAULT 'seeded',
 base_temperature_c DOUBLE PRECISION NOT NULL DEFAULT 10,
 target_gdd DOUBLE PRECISION NOT NULL DEFAULT 1000,
 vpd_min_kpa DOUBLE PRECISION NOT NULL DEFAULT 0.8,
 vpd_max_kpa DOUBLE PRECISION NOT NULL DEFAULT 1.2,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_planting_batches_greenhouse_id ON planting_batches(greenhouse_id);
CREATE TABLE IF NOT EXISTS growth_checkins (
 id SERIAL PRIMARY KEY,
 batch_id INTEGER NOT NULL REFERENCES planting_batches(id) ON DELETE CASCADE,
 checked_on DATE NOT NULL,
 sample_count INTEGER NOT NULL DEFAULT 3,
 height_cm DOUBLE PRECISION,
 leaf_count DOUBLE PRECISION,
 health_score INTEGER,
 harvest_weight_g DOUBLE PRECISION,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_growth_checkins_batch_id ON growth_checkins(batch_id);
CREATE TABLE IF NOT EXISTS growth_notes (
 id SERIAL PRIMARY KEY,
 batch_id INTEGER NOT NULL REFERENCES planting_batches(id) ON DELETE CASCADE,
 occurred_on DATE NOT NULL,
 category VARCHAR(24) NOT NULL DEFAULT 'other',
 text TEXT NOT NULL,
 created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS ix_growth_notes_batch_id ON growth_notes(batch_id);
COMMIT;
