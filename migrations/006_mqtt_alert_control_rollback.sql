-- DANGER: Removes v0.11 feature records only. Run only when explicitly rolling back.
BEGIN;
DROP TABLE IF EXISTS device_commands CASCADE;
DROP TABLE IF EXISTS automation_rules CASCADE;
DROP TABLE IF EXISTS mqtt_simulator_configs CASCADE;
DROP TABLE IF EXISTS mqtt_events CASCADE;
DROP TABLE IF EXISTS alerts_v11 CASCADE;
DROP TABLE IF EXISTS actuators CASCADE;
COMMIT;
