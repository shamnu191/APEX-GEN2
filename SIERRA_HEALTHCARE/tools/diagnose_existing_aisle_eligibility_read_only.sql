-- Optional read-only diagnosis. NOT a repair or migration.
-- Use only your approved SQL client for the intended database; confirm the
-- database name. No password, connection string or credential is printed.
-- Requires the existing 0093 schema. If a column/table is missing, stop and
-- reconcile source/migration history; never stamp or recreate tables.
-- This script never creates, renames, enables, merges, or deletes Locations.
BEGIN TRANSACTION READ ONLY;
SET LOCAL statement_timeout = '15s';
SELECT current_database() AS connected_database,
       current_schema() AS current_schema,
       current_setting('transaction_read_only') AS read_only;
SELECT version_num FROM alembic_version ORDER BY version_num;

SELECT l.id AS location_id, l.warehouse_id, w.warehouse_code,
       l.location_ref, l.aisle_name, l.location_kind,
       l.is_active, l.allocation_eligible, l.aisle_purpose,
       l.rack, l.level,
       CASE
         WHEN l.is_active IS NOT TRUE THEN 'INACTIVE'
         WHEN w.is_active IS NOT TRUE THEN 'WAREHOUSE_INACTIVE'
         WHEN UPPER(BTRIM(COALESCE(l.aisle_purpose, ''))) NOT IN
              ('', 'TEMPORARY_STORAGE_DESIGNATION') THEN 'NON_STORAGE_OR_UNAPPROVED_PURPOSE'
         WHEN l.allocation_eligible IS NOT TRUE THEN 'NO_EXPLICIT_STORAGE_APPROVAL'
         WHEN BTRIM(COALESCE(l.aisle_purpose, '')) = ''
              THEN 'ELIGIBLE_EXPLICIT_APPROVAL_WITH_UNSET_PURPOSE'
         ELSE 'ELIGIBLE_STORAGE_AISLE'
       END AS selector_diagnosis
FROM locations AS l
JOIN warehouses AS w ON w.id = l.warehouse_id
WHERE l.location_kind = 'AISLE'
ORDER BY w.warehouse_code, l.aisle_name, l.id;

-- Compare geometry associations to canonical IDs. Saved geometry flags are not
-- authority to allocate; the existing Location is. No inserts occur on read.
SELECT wl.warehouse_id, w.warehouse_code, wl.id AS layout_id, wl.status,
       obj.id AS layout_object_id, obj.object_key, obj.label AS geometry_label,
       obj.location_id, l.aisle_name AS canonical_name,
       obj.settings ->> 'category' AS geometry_purpose,
       obj.settings ->> 'storage_enabled' AS geometry_storage_flag,
       l.aisle_purpose AS canonical_purpose,
       l.allocation_eligible AS canonical_storage_approval,
       CASE WHEN obj.location_id IS NULL THEN 'NO_LINK'
            WHEN l.id IS NULL THEN 'MISSING_LOCATION'
            WHEN l.warehouse_id IS DISTINCT FROM wl.warehouse_id THEN 'WAREHOUSE_MISMATCH'
            ELSE 'LINK_PRESENT' END AS link_status
FROM warehouse_layout_objects obj
JOIN warehouse_layouts wl ON wl.id = obj.layout_id
JOIN warehouses w ON w.id = wl.warehouse_id
LEFT JOIN locations l ON l.id = obj.location_id
WHERE wl.status = 'PUBLISHED'
  AND obj.object_type = 'ZONE'
  AND obj.settings ->> 'zone_kind' = 'AISLE'
ORDER BY wl.warehouse_id, obj.object_key;
ROLLBACK;
