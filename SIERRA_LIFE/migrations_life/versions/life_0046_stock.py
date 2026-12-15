from alembic import op
revision='life_0046_stock'
down_revision='life_0045_perf'
branch_labels=depends_on=None

def upgrade():
    op.execute("""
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
            SELECT m.unit_code INTO resolved FROM raw_links m JOIN raw_requests r ON r.healthcare_instance=m.healthcare_instance
            WHERE r.id=NEW.request_id AND m.healthcare_item_id=NEW.healthcare_item_id FOR SHARE OF m;
            NEW.unit_code=coalesce(resolved,'PENDING');
        END IF;
        RETURN NEW;
    END $$;
    CREATE TRIGGER raw_pending BEFORE INSERT ON raw_lines FOR EACH ROW EXECUTE FUNCTION apex_raw_pending();
    CREATE FUNCTION apex_reconcile_raw_unit() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        UPDATE raw_lines SET unit_code=NEW.unit_code FROM raw_requests r
        WHERE raw_lines.request_id=r.id AND r.healthcare_instance=NEW.healthcare_instance
          AND raw_lines.healthcare_item_id=NEW.healthcare_item_id
          AND raw_lines.original_unit_code IS NOT NULL AND raw_lines.dispatched=0
          AND NEW.unit_code<>'PENDING' AND raw_lines.unit_code IS DISTINCT FROM NEW.unit_code;
        RETURN NEW;
    END $$;
    CREATE TRIGGER reconcile_unit AFTER INSERT OR UPDATE OF unit_code ON raw_links
        FOR EACH ROW EXECUTE FUNCTION apex_reconcile_raw_unit();
    ALTER TABLE inbound_receipt_lines ALTER COLUMN received_qty TYPE numeric(28,9),
        ALTER COLUMN good_qty TYPE numeric(28,9), ALTER COLUMN damage_qty TYPE numeric(28,9),
        ALTER COLUMN missing_qty TYPE numeric(28,9);
    ALTER TABLE inbound_receipt_batches ALTER COLUMN quantity TYPE numeric(28,9);
    CREATE TABLE raw_receipt_units(line_id bigint PRIMARY KEY REFERENCES inbound_receipt_lines(id),
        source_unit text NOT NULL,stock_unit text NOT NULL,factor numeric(28,9) NOT NULL CHECK(factor>0),
        source_good numeric(28,9) NOT NULL,stock_good numeric(28,9) NOT NULL CHECK(stock_good=source_good*factor));
    ALTER TABLE raw_links ALTER COLUMN verified_by DROP NOT NULL, ADD COLUMN source_revision bigint NOT NULL DEFAULT 0;
    ALTER TABLE suppliers ADD COLUMN raw_source_revision bigint NOT NULL DEFAULT 0;
    """)

def downgrade():
    raise RuntimeError('Restore a paired backup to preserve raw links.')
