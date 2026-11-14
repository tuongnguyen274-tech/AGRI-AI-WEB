BEGIN;
DROP INDEX IF EXISTS ix_plot_measurements_device_time;
DROP TABLE IF EXISTS telemetry_receipts;
ALTER TABLE plot_measurements DROP COLUMN IF EXISTS received_at;
ALTER TABLE plot_measurements DROP COLUMN IF EXISTS message_id;
ALTER TABLE plot_measurements DROP COLUMN IF EXISTS quality;
ALTER TABLE plot_measurements DROP COLUMN IF EXISTS provenance;
COMMIT;
