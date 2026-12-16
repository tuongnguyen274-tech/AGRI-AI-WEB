-- AGRI-AI: safe additive migration, pre-existing image records stay unchanged.
-- Apply after 011_esp32_camera_config.sql; back up PostgreSQL first.
BEGIN;
ALTER TABLE esp32_camera_configs
  ADD COLUMN IF NOT EXISTS zone_id VARCHAR(80) NOT NULL DEFAULT '';
ALTER TABLE esp32_camera_configs
  ADD COLUMN IF NOT EXISTS plot_id VARCHAR(80) NOT NULL DEFAULT '';
COMMIT;
