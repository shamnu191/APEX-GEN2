"""Forward-only changes owned by each workspace."""
from alembic import op


def upgrade(workspace):
    op.execute("SET LOCAL lock_timeout='8s'")
    if workspace == 'life':
        op.execute("""ALTER TABLE flow_catalog_state ADD COLUMN source_active boolean,
                      ADD COLUMN verified_at timestamptz""")
        return
    if workspace != 'healthcare':
        raise ValueError('Unknown workspace')
    # A previous publisher may continue running between PRE_DEPLOY and
    # replacement. It must not drain the new rescan or subsequent edits.
    op.execute("""ALTER TABLE factory_catalog_changes
                  ADD COLUMN signed_refresh boolean NOT NULL DEFAULT false""")
    op.execute("""CREATE FUNCTION apex_catalog_refresh_0327() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
          IF NEW.pending THEN
            NEW.pending := false;
            NEW.signed_refresh := true;
          END IF;
          RETURN NEW;
        END $$""")
    op.execute("""CREATE TRIGGER catalog_refresh_0327 BEFORE INSERT OR UPDATE OF pending
        ON factory_catalog_changes FOR EACH ROW EXECUTE FUNCTION apex_catalog_refresh_0327()""")
    op.execute("""INSERT INTO factory_catalog_changes(item_id, source_id, pending, signed_refresh)
        SELECT i.id,i.id,false,true FROM items i JOIN suppliers s ON s.id=i.supplier_id
        WHERE s.name ILIKE '%Sierra Life%' ORDER BY i.id
        ON CONFLICT(source_id) DO UPDATE SET item_id=excluded.item_id,
        pending=false,signed_refresh=true""")
    op.execute("""UPDATE factory_catalog_changes c SET published=true, signed_refresh=true, pending=false
        FROM (
            SELECT DISTINCT r->>'id' AS source_id
            FROM intercompany_outbox o CROSS JOIN LATERAL jsonb_array_elements(
                CASE WHEN jsonb_typeof(o.payload->'records')='array'
                     THEN o.payload->'records' ELSE '[]'::jsonb END) r
            WHERE o.acknowledged_at IS NULL AND o.payload->>'protocol'='catalog-v1'
              AND o.destination='life' AND r->>'eligible'='false'
        ) old_page
        WHERE c.source_id::text=old_page.source_id AND NOT c.published""")
    op.execute("""UPDATE factory_catalog_changes SET pending=false,signed_refresh=true
        WHERE pending OR (published AND NOT signed_refresh)""")
    op.execute("""CREATE INDEX ix_catalog_refresh_0327 ON factory_catalog_changes(id)
                  WHERE signed_refresh OR pending""")
    op.execute("""CREATE TABLE delivery_action_refresh (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        root text NOT NULL, source_id bigint NOT NULL,
        queued_at timestamptz NOT NULL DEFAULT clock_timestamp())""")
