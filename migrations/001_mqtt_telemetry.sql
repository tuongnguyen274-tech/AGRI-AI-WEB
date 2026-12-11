BEGIN;
ALTER TABLE plot_measurements ADD COLUMN IF NOT EXISTS provenance varchar(12) NOT NULL DEFAULT 'REAL';
ALTER TABLE plot_measurements ADD COLUMN IF NOT EXISTS quality varchar(12) NOT NULL DEFAULT 'OK';
ALTER TABLE plot_measurements ADD COLUMN IF NOT EXISTS message_id varchar(100);
ALTER TABLE plot_measurements ADD COLUMN IF NOT EXISTS received_at timestamptz;
CREATE TABLE IF NOT EXISTS telemetry_receipts (
    id serial PRIMARY KEY,
    device_id integer NOT NULL REFERENCES iot_devices(id) ON DELETE CASCADE,
    message_id varchar(100) NOT NULL,
    sequence integer NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_telemetry_device_message UNIQUE(device_id,message_id)
);
CREATE INDEX IF NOT EXISTS ix_telemetry_receipts_device_id ON telemetry_receipts(device_id);
CREATE INDEX IF NOT EXISTS ix_plot_measurements_device_time ON plot_measurements(device_id,recorded_at DESC);
COMMIT;
