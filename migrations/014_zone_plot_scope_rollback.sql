-- Rollback 014: Revert zone/plot columns on simulation and dynamic sensor tables

ALTER TABLE sensor_registry DROP CONSTRAINT IF EXISTS uq_sensor_registry_gh_zp_key;
ALTER TABLE simulation_states DROP CONSTRAINT IF EXISTS uq_sim_state_gh_zone_plot;
DROP INDEX IF EXISTS ix_dynamic_sensor_readings_gh_zp_key;
