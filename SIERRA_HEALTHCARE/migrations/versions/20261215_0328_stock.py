from alembic import op
revision='20261215_0328_stock'
down_revision='20261215_0327_perf'
branch_labels=depends_on=None

def upgrade():
    op.execute("""
    ALTER TABLE items ADD COLUMN stock_uom text, ADD COLUMN stock_confirmed boolean NOT NULL DEFAULT false;
    ALTER TABLE raw_lines ALTER COLUMN received TYPE numeric, ALTER COLUMN damaged TYPE numeric, ALTER COLUMN missing TYPE numeric;
    ALTER TABLE raw_lots ALTER COLUMN received TYPE numeric, ALTER COLUMN damaged TYPE numeric, ALTER COLUMN missing TYPE numeric;
    ALTER TABLE raw_parts ALTER COLUMN good TYPE numeric, ALTER COLUMN damage TYPE numeric, ALTER COLUMN missing TYPE numeric;
    ALTER TABLE raw_lines ADD COLUMN original_unit_code text;
    UPDATE raw_lines SET original_unit_code=unit_code WHERE dispatched=0;
    CREATE INDEX ix_open_raw_unit ON raw_lines(healthcare_item_id) WHERE dispatched=0 AND original_unit_code IS NOT NULL;
    CREATE FUNCTION apex_raw_pending() RETURNS trigger LANGUAGE plpgsql AS $$
    DECLARE resolved text;
    BEGIN
        IF NEW.unit_code='PENDING' THEN
            NEW.original_unit_code='PENDING';
            SELECT stock_uom INTO resolved FROM items WHERE id=NEW.healthcare_item_id FOR SHARE;
            NEW.unit_code=coalesce(resolved,'PENDING');
        END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER raw_pending BEFORE INSERT ON raw_lines FOR EACH ROW EXECUTE FUNCTION apex_raw_pending();
    CREATE FUNCTION apex_reconcile_raw_unit() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        UPDATE raw_lines SET unit_code=NEW.stock_uom
        WHERE raw_lines.healthcare_item_id=NEW.id
          AND raw_lines.original_unit_code IS NOT NULL AND raw_lines.dispatched=0
          AND NEW.stock_uom<>'PENDING' AND raw_lines.unit_code IS DISTINCT FROM NEW.stock_uom;
        RETURN NEW;
    END $$;
    CREATE TRIGGER reconcile_unit AFTER UPDATE OF stock_uom ON items
        FOR EACH ROW EXECUTE FUNCTION apex_reconcile_raw_unit();
    CREATE TABLE stock_custom_units(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        code text UNIQUE NOT NULL,name text NOT NULL,identity_key text UNIQUE NOT NULL,
        created_by bigint NOT NULL REFERENCES users(id),created_at timestamptz NOT NULL DEFAULT now());
    UPDATE items i SET stock_uom='H87' WHERE NOT EXISTS(SELECT FROM item_types t WHERE t.id=i.item_type_id AND t.raw_material);
    CREATE TABLE raw_catalog_changes(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,item_id bigint UNIQUE NOT NULL REFERENCES items(id) ON DELETE CASCADE);
    INSERT INTO raw_catalog_changes(item_id) SELECT i.id FROM items i JOIN item_types t ON t.id=i.item_type_id WHERE t.raw_material;
    CREATE FUNCTION apex_stock_default() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP='UPDATE' AND OLD.stock_confirmed AND (NEW.stock_uom IS DISTINCT FROM OLD.stock_uom OR NOT NEW.stock_confirmed) THEN
        RAISE EXCEPTION 'Changing an established inventory unit requires a reviewed conversion';
      END IF;
      IF NOT NEW.stock_confirmed THEN
        NEW.stock_uom=CASE WHEN EXISTS(SELECT FROM item_types WHERE id=NEW.item_type_id AND raw_material) THEN NULL ELSE 'H87' END;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER stock_default BEFORE INSERT OR UPDATE OF stock_uom,stock_confirmed,item_type_id ON items FOR EACH ROW EXECUTE FUNCTION apex_stock_default();
    CREATE FUNCTION apex_queue_raw() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_TABLE_NAME='suppliers' THEN
        INSERT INTO raw_catalog_changes(item_id) SELECT i.id FROM items i JOIN item_types t ON t.id=i.item_type_id WHERE i.supplier_id=NEW.id AND t.raw_material ORDER BY i.id ON CONFLICT(item_id) DO UPDATE SET item_id=excluded.item_id;
      ELSIF TG_TABLE_NAME='item_types' THEN
        UPDATE items SET stock_confirmed=stock_confirmed WHERE item_type_id=NEW.id;
        INSERT INTO raw_catalog_changes(item_id) SELECT id FROM items WHERE item_type_id=NEW.id ORDER BY id ON CONFLICT(item_id) DO UPDATE SET item_id=excluded.item_id;
      ELSIF EXISTS(SELECT FROM item_types WHERE raw_material AND id IN (NEW.item_type_id,OLD.item_type_id)) THEN
        INSERT INTO raw_catalog_changes(item_id) VALUES(NEW.id) ON CONFLICT(item_id) DO UPDATE SET item_id=excluded.item_id;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER stock_item AFTER INSERT OR UPDATE OF item_code,item_name,is_active,stock_uom,supplier_id,item_type_id ON items FOR EACH ROW EXECUTE FUNCTION apex_queue_raw();
    CREATE TRIGGER stock_supplier AFTER UPDATE OF name,email,is_active ON suppliers FOR EACH ROW EXECUTE FUNCTION apex_queue_raw();
    CREATE TRIGGER stock_type AFTER UPDATE OF raw_material ON item_types FOR EACH ROW WHEN (OLD.raw_material IS DISTINCT FROM NEW.raw_material) EXECUTE FUNCTION apex_queue_raw();
    """)

    op.execute("""
    CREATE FUNCTION apex_stock_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        SELECT stock_uom INTO NEW.stock_uom FROM items WHERE id=NEW.item_id FOR SHARE;
        RETURN NEW;
    END $$;
    """)
    for table in ('purchase_order_lines','purchase_order_dispatch_lines','shipment_lines','inbound_receipt_lines','inventory_receipts','stock_activities'):
        op.execute(f"""ALTER TABLE {table} ADD COLUMN stock_uom text;
        CREATE TRIGGER stock_snapshot BEFORE INSERT ON {table} FOR EACH ROW EXECUTE FUNCTION apex_stock_snapshot()""")

def downgrade():
    raise RuntimeError('Restore a paired backup to preserve stock history.')
