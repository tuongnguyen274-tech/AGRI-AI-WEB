-- Optional/manual migration, for deployments that do not allow create_all.
-- Does not modify existing readings or greenhouse rows.
CREATE TABLE IF NOT EXISTS real_telemetry_display_configs (
    greenhouse_id INTEGER PRIMARY KEY REFERENCES greenhouses(id) ON DELETE CASCADE,
    freshness_seconds INTEGER NOT NULL DEFAULT 45
        CHECK (freshness_seconds BETWEEN 30 AND 7200)
);
