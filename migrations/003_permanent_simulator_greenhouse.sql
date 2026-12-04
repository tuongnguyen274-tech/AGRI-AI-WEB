-- Apply after migration 002. Back up first. Idempotent for existing installations.
ALTER TABLE greenhouses ADD COLUMN IF NOT EXISTS is_simulator BOOLEAN NOT NULL DEFAULT FALSE;
INSERT INTO greenhouses (owner_id,name,location,crop,created_at,is_simulator)
SELECT u.id,'IoT Gateway Simulator','Virtual','Demo',CURRENT_TIMESTAMP,TRUE
FROM users u WHERE NOT EXISTS (
 SELECT 1 FROM greenhouses g WHERE g.owner_id=u.id AND g.is_simulator=TRUE);
CREATE UNIQUE INDEX IF NOT EXISTS ux_greenhouses_one_simulator_per_owner
ON greenhouses(owner_id) WHERE is_simulator=TRUE;

-- Disable legacy simulator workers on ordinary greenhouses, without deleting
-- their historical simulator readings or altering their real telemetry.
UPDATE gateway_configs SET enabled=FALSE
WHERE greenhouse_id IN (SELECT id FROM greenhouses WHERE is_simulator=FALSE);
