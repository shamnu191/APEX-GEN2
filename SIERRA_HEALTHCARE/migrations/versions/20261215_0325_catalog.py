"""0325 retain the raw type role and republish signed product evidence once."""
from alembic import op


revision = '20261215_0325_catalog'
down_revision = '20261214_0323_dispatch'
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='8s'")
    op.execute("ALTER TABLE item_types ADD COLUMN raw_material boolean NOT NULL DEFAULT false")
    # Apply the maintained Item Type designation once to its permanent ID.
    # Editing its display name or code later must not silently lose the role.
    op.execute("""UPDATE item_types SET raw_material=true
                  WHERE lower(regexp_replace(btrim(name),'[[:space:]]+',' ','g'))
                        IN ('raw material','raw materials')""")
    op.execute("""CREATE FUNCTION apex_raw_type_0325() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF lower(regexp_replace(btrim(NEW.name),'[[:space:]]+',' ','g')) IN ('raw material','raw materials') THEN
                NEW.raw_material := true;
            END IF;
            RETURN NEW;
        END $$""")
    op.execute("""CREATE TRIGGER apex_raw_type_0325 BEFORE INSERT OR UPDATE OF name
                  ON item_types FOR EACH ROW EXECUTE FUNCTION apex_raw_type_0325()""")
    # Reuse 0310's durable queue. Changes to classification and supplier
    # designation also need to withdraw or publish a previously unchanged SKU.
    op.execute("""CREATE FUNCTION apex_catalog_classification_0325() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_TABLE_NAME='item_types' THEN
                INSERT INTO factory_catalog_changes (item_id,source_id)
                SELECT i.id,i.id FROM catalog_new n JOIN catalog_old o USING(id)
                JOIN items i ON i.item_type_id=n.id JOIN suppliers s ON s.id=i.supplier_id
                WHERE n.raw_material IS DISTINCT FROM o.raw_material
                   AND (s.is_sierra_factory OR s.name ILIKE '%sierra%')
                ORDER BY i.id ON CONFLICT(source_id) DO UPDATE SET pending=true;
            ELSIF TG_TABLE_NAME='suppliers' THEN
                INSERT INTO factory_catalog_changes (item_id,source_id)
                SELECT i.id,i.id FROM catalog_new n JOIN catalog_old o USING(id)
                JOIN items i ON i.supplier_id=n.id
                WHERE (n.is_sierra_factory,n.supplier_ref,n.email) IS DISTINCT FROM
                      (o.is_sierra_factory,o.supplier_ref,o.email)
                  AND (n.is_sierra_factory OR o.is_sierra_factory OR n.name ILIKE '%sierra%')
                ORDER BY i.id ON CONFLICT(source_id) DO UPDATE SET pending=true;
            ELSE
                INSERT INTO factory_catalog_changes (item_id,source_id)
                SELECT n.id,n.id FROM catalog_new n JOIN catalog_old o USING(id)
                JOIN suppliers s ON s.id=n.supplier_id
                WHERE n.item_type_id IS DISTINCT FROM o.item_type_id
                  AND (s.is_sierra_factory OR s.name ILIKE '%sierra%')
                ORDER BY n.id ON CONFLICT(source_id) DO UPDATE SET pending=true;
            END IF;
            RETURN NULL;
        END $$""")
    for table in ('items','item_types','suppliers'):
        op.execute(f"""CREATE TRIGGER apex_catalog_classification_0325 AFTER UPDATE ON {table}
            REFERENCING OLD TABLE AS catalog_old NEW TABLE AS catalog_new
            FOR EACH STATEMENT EXECUTE FUNCTION apex_catalog_classification_0325()""")
    # This sweep queues identities only. The existing worker signs current
    # values in bounded pages. Never clear, acknowledge or resign old events.
    op.execute("""INSERT INTO factory_catalog_changes(item_id,source_id)
        SELECT i.id,i.id FROM items i JOIN suppliers s ON s.id=i.supplier_id
        WHERE s.name ILIKE '%sierra%'
        ORDER BY i.id ON CONFLICT(source_id) DO UPDATE SET pending=true""")
    op.execute("""UPDATE factory_catalog_changes SET pending=true WHERE published AND NOT pending""")


def downgrade():
    raise RuntimeError('Use a forward repair to preserve item type roles and delivery history.')
