-- Apply AFTER migrations 002 and 003. Preserves customized profiles.
-- Separate rows for every greenhouse; source is fixed by is_simulator.
BEGIN;
INSERT INTO monitoring_profiles (greenhouse_id, mode, metric, warning_min, warning_max, critical_min, critical_max)
SELECT g.id, CASE WHEN g.is_simulator THEN 'dummy' ELSE 'real' END, defaults.metric,
       defaults.warning_min, defaults.warning_max, defaults.critical_min, defaults.critical_max
FROM greenhouses AS g
CROSS JOIN (
  VALUES
    ('air_temperature', 18.0, 30.0, 12.0, 35.0),
    ('air_humidity', 50.0, 80.0, 35.0, 90.0),
    ('soil_moisture', 30.0, 75.0, 15.0, 90.0),
    ('light_lux', NULL, NULL, NULL, NULL),
    ('soil_temperature', 18.0, 29.0, 12.0, 34.0),
    ('ph', 5.8, 7.0, 5.0, 7.8),
    ('ec', 1.0, 2.5, 0.5, 3.5),
    ('air_quality', NULL, NULL, NULL, NULL)
) AS defaults(metric, warning_min, warning_max, critical_min, critical_max)
ON CONFLICT ON CONSTRAINT uq_profile_gh_mode_metric DO NOTHING;
COMMIT;
