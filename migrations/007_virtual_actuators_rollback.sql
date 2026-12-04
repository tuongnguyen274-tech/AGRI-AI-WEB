-- DANGER: running this deletes recorded virtual controls and virtual action history.
-- Only run when explicitly rolling back the demonstration-only feature.
BEGIN;
DROP TABLE IF EXISTS virtual_actions;
DROP TABLE IF EXISTS virtual_actuators;
COMMIT;
