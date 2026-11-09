-- Read-only diagnostic. Run through the application's actual PostgreSQL connection.
-- No credentials, Inventory values, schema changes, stamps or backfills are used.
BEGIN READ ONLY;
SELECT current_database() AS connected_database, current_schema() AS current_schema;
SELECT version_num FROM alembic_version;
SELECT c.conname AS constraint_name, pg_get_constraintdef(c.oid) AS definition
FROM pg_constraint c
WHERE c.conrelid = to_regclass('stock_activities')
  AND c.conname IN ('ck_stock_activities_one_direction',
                   'ck_stock_activities_qty_in_positive',
                   'ck_stock_activities_qty_out_positive')
ORDER BY c.conname;
ROLLBACK;
