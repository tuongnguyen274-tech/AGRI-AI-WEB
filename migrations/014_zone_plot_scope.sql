-- Migration 014: Scope Growth Simulation & Dynamic Sensor Auto-Discovery by (greenhouse_id, zone_id, plot_id)

ALTER TABLE simulation_states ADD COLUMN IF NOT EXISTS zone_id VARCHAR(80) NOT NULL DEFAULT '';
ALTER TABLE simulation_states ADD COLUMN IF NOT EXISTS plot_id VARCHAR(80) NOT NULL DEFAULT '';
ALTER TABLE simulation_states DROP CONSTRAINT IF EXISTS simulation_states_greenhouse_id_key;
DROP INDEX IF EXISTS ix_simulation_states_greenhouse_id;
CREATE INDEX IF NOT EXISTS ix_simulation_states_greenhouse_id ON simulation_states(greenhouse_id);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_sim_state_gh_zone_plot') THEN
        ALTER TABLE simulation_states
        ADD CONSTRAINT uq_sim_state_gh_zone_plot UNIQUE (greenhouse_id, zone_id, plot_id);
    END IF;
END$$;

ALTER TABLE simulation_runs ADD COLUMN IF NOT EXISTS zone_id VARCHAR(80) NOT NULL DEFAULT '';
ALTER TABLE simulation_runs ADD COLUMN IF NOT EXISTS plot_id VARCHAR(80) NOT NULL DEFAULT '';

ALTER TABLE sensor_registry ADD COLUMN IF NOT EXISTS zone_id VARCHAR(80) NOT NULL DEFAULT '';
ALTER TABLE sensor_registry ADD COLUMN IF NOT EXISTS plot_id VARCHAR(80) NOT NULL DEFAULT '';
ALTER TABLE sensor_registry DROP CONSTRAINT IF EXISTS uq_sensor_registry_gh_key;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'uq_sensor_registry_gh_zp_key') THEN
        ALTER TABLE sensor_registry
        ADD CONSTRAINT uq_sensor_registry_gh_zp_key UNIQUE (greenhouse_id, zone_id, plot_id, metric_key);
    END IF;
END$$;

ALTER TABLE dynamic_sensor_readings ADD COLUMN IF NOT EXISTS zone_id VARCHAR(80) NOT NULL DEFAULT '';
ALTER TABLE dynamic_sensor_readings ADD COLUMN IF NOT EXISTS plot_id VARCHAR(80) NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS ix_dynamic_sensor_readings_gh_zp_key
    ON dynamic_sensor_readings(greenhouse_id, zone_id, plot_id, metric_key);
