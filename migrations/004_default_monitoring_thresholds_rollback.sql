-- Intentional no-op rollback: this migration does not alter tables, only adds
-- profile rows. Deleting rows could remove user-customized thresholds.
-- For an exact data rollback, restore a database backup made before migration 004.
-- Downgrading the application code alone is safe; profile rows are compatible.
SELECT 1;
