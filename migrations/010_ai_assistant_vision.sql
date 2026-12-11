-- AGRI-AI AI integration (PostgreSQL 16). REVIEW/BACKUP before applying.
-- Only add AI annotations on existing alert records. create_all() handles new vision_scans table on fresh installs.
BEGIN;
ALTER TABLE alerts_v11 ADD COLUMN IF NOT EXISTS ai_advice TEXT;
ALTER TABLE alerts_v11 ADD COLUMN IF NOT EXISTS ai_analyzed_at TIMESTAMPTZ;
CREATE TABLE IF NOT EXISTS vision_scans (
    id SERIAL PRIMARY KEY,
    greenhouse_id INTEGER NOT NULL REFERENCES greenhouses(id) ON DELETE CASCADE,
    zone_id VARCHAR(80) NOT NULL DEFAULT '',
    plot_id VARCHAR(80) NOT NULL DEFAULT '',
    total_detections INTEGER NOT NULL DEFAULT 0,
    summary_counts JSON NOT NULL DEFAULT '{}',
    findings JSON NOT NULL DEFAULT '[]',
    annotated_image_data_url TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_vision_scans_greenhouse_id ON vision_scans(greenhouse_id);
CREATE INDEX IF NOT EXISTS ix_vision_scans_created_at ON vision_scans(created_at);
COMMIT;
