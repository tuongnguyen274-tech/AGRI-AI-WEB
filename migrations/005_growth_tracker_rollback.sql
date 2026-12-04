-- DESTRUCTIVE: deletes growth tracking records; NEVER run unless explicitly choosing rollback.
BEGIN;
DROP TABLE IF EXISTS growth_notes;
DROP TABLE IF EXISTS growth_checkins;
DROP TABLE IF EXISTS planting_batches;
COMMIT;
