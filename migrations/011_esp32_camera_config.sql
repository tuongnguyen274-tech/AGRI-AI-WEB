-- Optional new camera config table; no existing telemetry or image records modified.
CREATE TABLE IF NOT EXISTS esp32_camera_configs (
  greenhouse_id INTEGER PRIMARY KEY REFERENCES greenhouses(id) ON DELETE CASCADE,
  ip VARCHAR(45) NOT NULL DEFAULT '',
  capture_port INTEGER NOT NULL DEFAULT 80,
  stream_port INTEGER NOT NULL DEFAULT 81,
  auto_enabled BOOLEAN NOT NULL DEFAULT FALSE,
  interval_seconds INTEGER NOT NULL DEFAULT 300,
  last_capture_at TIMESTAMPTZ,
  last_error VARCHAR(250) NOT NULL DEFAULT '',
  CONSTRAINT ck_esp32cam_capture_port CHECK (capture_port IN (80,81,8080,8081)),
  CONSTRAINT ck_esp32cam_stream_port CHECK (stream_port IN (80,81,8080,8081)),
  CONSTRAINT ck_esp32cam_interval CHECK (interval_seconds BETWEEN 60 AND 86400)
);
