-- AGRI-AI: existing PostgreSQL installations only.
-- Keep all telemetry, greenhouse records, and control safety settings unchanged.
-- This migration only expands the real sensor DISPLAY timeout check to 30..7200.
-- Run with psql -v ON_ERROR_STOP=1; transactional and safe to rerun.
BEGIN;
DO $migration$
DECLARE
    c RECORD;
BEGIN
    IF to_regclass('real_telemetry_display_configs') IS NULL THEN
        RAISE EXCEPTION 'real_telemetry_display_configs is missing; initialize schema before migration 009';
    END IF;

    IF EXISTS (
        SELECT 1 FROM real_telemetry_display_configs
        WHERE freshness_seconds < 30 OR freshness_seconds > 7200
    ) THEN
        RAISE EXCEPTION 'Existing freshness value lies outside 30..7200; review data manually; no changes applied';
    END IF;

    FOR c IN
        SELECT conname, pg_get_constraintdef(oid) AS definition
        FROM pg_constraint
        WHERE conrelid = 'real_telemetry_display_configs'::regclass
          AND contype = 'c'
          AND pg_get_constraintdef(oid) LIKE '%freshness_seconds%'
    LOOP
        IF c.conname NOT IN (
            'real_telemetry_display_configs_freshness_seconds_check',
            'real_telemetry_freshness_range_chk'
        ) THEN
            RAISE EXCEPTION 'Unknown freshness constraint % (%). Review it before migration', c.conname, c.definition;
        END IF;
        EXECUTE format('ALTER TABLE real_telemetry_display_configs DROP CONSTRAINT %I', c.conname);
    END LOOP;

    ALTER TABLE real_telemetry_display_configs
        ADD CONSTRAINT real_telemetry_freshness_range_chk
        CHECK (freshness_seconds BETWEEN 30 AND 7200);
END
$migration$;
COMMIT;
