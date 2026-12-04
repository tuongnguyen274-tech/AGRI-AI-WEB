-- v0.11.3: isolated demo-only virtual controls, additive database migration.
BEGIN;
CREATE TABLE IF NOT EXISTS virtual_actuators (
    id SERIAL PRIMARY KEY,
    greenhouse_id INTEGER NOT NULL REFERENCES greenhouses(id) ON DELETE CASCADE,
    kind VARCHAR(20) NOT NULL,
    state VARCHAR(10) NOT NULL DEFAULT 'OFF',
    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_virtual_greenhouse_kind UNIQUE (greenhouse_id, kind)
);
CREATE INDEX IF NOT EXISTS ix_virtual_actuators_greenhouse_id ON virtual_actuators(greenhouse_id);
CREATE TABLE IF NOT EXISTS virtual_actions (
    id SERIAL PRIMARY KEY,
    greenhouse_id INTEGER NOT NULL REFERENCES greenhouses(id) ON DELETE CASCADE,
    kind VARCHAR(20) NOT NULL,
    action VARCHAR(10) NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_virtual_actions_greenhouse_id ON virtual_actions(greenhouse_id);
COMMIT;
