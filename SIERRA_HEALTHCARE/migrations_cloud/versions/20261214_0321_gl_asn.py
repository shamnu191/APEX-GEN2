"""Saved Healthcare GL snapshots and exact canonical ASN links; no stock ledger."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision='20261214_0321_gl_asn'
down_revision='20261214_0321_schedule_lines'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('healthcare_guarantee_letters',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('reference', sa.String(48), nullable=False),
        sa.Column('operations_order_id', sa.BigInteger, sa.ForeignKey('operations_orders.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('po_number', sa.String(120), nullable=False),
        sa.Column('issue_date', sa.Date, nullable=False),
        sa.Column('created_by', sa.BigInteger, sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('creator_name', sa.String(200), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('recipient', sa.String(300), nullable=False),
        sa.Column('attention', sa.String(200), nullable=False),
        sa.Column('recipient_evidence', postgresql.JSONB, nullable=False),
        sa.Column('template_version', sa.String(48), nullable=False),
        sa.Column('wording', sa.Text, nullable=False),
        sa.Column('closing_wording', sa.Text, nullable=False),
        sa.Column('asset_digest', sa.String(64), nullable=False),
        sa.Column('scope_digest', sa.String(64), nullable=False),
        sa.Column('document_status', sa.String(8), nullable=False, server_default='Issued'),
        sa.Column('proforma_number', sa.String(200)),
        sa.Column('voided_by', sa.BigInteger, sa.ForeignKey('users.id', ondelete='RESTRICT')),
        sa.Column('voided_at', sa.DateTime(timezone=True)),
        sa.Column('void_reason', sa.Text),
        sa.UniqueConstraint('reference', name='uq_hc_gl_reference'),
        sa.CheckConstraint("document_status IN ('Issued','Void')", name='ck_hc_gl_status'))
    op.create_index('ix_hc_gl_issued', 'healthcare_guarantee_letters', ['issue_date', 'id'])
    op.create_index('ix_hc_gl_po', 'healthcare_guarantee_letters', ['operations_order_id', 'id'])
    op.create_index('uq_hc_gl_active_scope', 'healthcare_guarantee_letters', ['scope_digest'], unique=True, postgresql_where=sa.text("document_status = 'Issued'"))
    op.create_table('healthcare_guarantee_letter_lines',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('letter_id', sa.BigInteger, sa.ForeignKey('healthcare_guarantee_letters.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('operations_entry_id', sa.BigInteger, sa.ForeignKey('operations_order_lines.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('item_id', sa.BigInteger, sa.ForeignKey('items.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('anchor_receipt_id', sa.BigInteger, sa.ForeignKey('inventory_receipts.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('line_number', sa.String(80), nullable=False),
        sa.Column('item_name', sa.String(500), nullable=False),
        sa.Column('item_code', sa.String(160), nullable=False),
        sa.Column('batch', sa.String(128), nullable=False),
        sa.Column('mfg_date', sa.Date, nullable=False),
        sa.Column('exp_date', sa.Date, nullable=False),
        sa.Column('uom', sa.String(40), nullable=False),
        sa.Column('quantity', sa.BigInteger, nullable=False),
        sa.UniqueConstraint('letter_id', 'operations_entry_id', 'item_id', 'batch', 'mfg_date', 'exp_date', 'uom', name='uq_hc_gl_print_group'),
        sa.CheckConstraint('quantity > 0', name='ck_hc_gl_line_quantity'),
        sa.CheckConstraint('exp_date > mfg_date', name='ck_hc_gl_line_dates'))
    op.create_index('ix_hc_gl_line_letter', 'healthcare_guarantee_letter_lines', ['letter_id', 'id'])
    op.create_index('ix_hc_gl_line_po', 'healthcare_guarantee_letter_lines', ['operations_entry_id', 'id'])
    op.create_index('ix_hc_gl_line_item', 'healthcare_guarantee_letter_lines', ['item_id', 'id'])
    op.create_index('ix_hc_gl_line_receipt', 'healthcare_guarantee_letter_lines', ['anchor_receipt_id'])
    op.create_table('healthcare_guarantee_letter_stock',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('letter_line_id', sa.BigInteger, sa.ForeignKey('healthcare_guarantee_letter_lines.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('inventory_receipt_id', sa.BigInteger, sa.ForeignKey('inventory_receipts.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('inventory_allocation_id', sa.BigInteger, sa.ForeignKey('inventory_receipt_locations.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('location_id', sa.BigInteger, sa.ForeignKey('locations.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('warehouse_id', sa.BigInteger, sa.ForeignKey('warehouses.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('quantity', sa.BigInteger, nullable=False),
        sa.Column('available_at_issue', sa.BigInteger, nullable=False),
        sa.UniqueConstraint('letter_line_id', 'inventory_allocation_id', name='uq_hc_gl_stock_source'),
        sa.CheckConstraint('quantity > 0 AND available_at_issue >= quantity', name='ck_hc_gl_stock_quantity'))
    op.create_index('ix_hc_gl_stock_line', 'healthcare_guarantee_letter_stock', ['letter_line_id'])
    op.create_index('ix_hc_gl_stock_receipt', 'healthcare_guarantee_letter_stock', ['inventory_receipt_id'])
    op.create_index('ix_hc_gl_stock_source', 'healthcare_guarantee_letter_stock', ['inventory_allocation_id'])
    op.create_index('ix_hc_gl_stock_location', 'healthcare_guarantee_letter_stock', ['location_id'])
    op.create_index('ix_hc_gl_stock_warehouse', 'healthcare_guarantee_letter_stock', ['warehouse_id'])
    op.create_table('healthcare_guarantee_letter_asns',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('letter_id', sa.BigInteger, sa.ForeignKey('healthcare_guarantee_letters.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('asn_id', sa.BigInteger, sa.ForeignKey('asn_booking_headers.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_by', sa.BigInteger, sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('reviewed_snapshot', sa.String(64)),
        sa.UniqueConstraint('letter_id', name='uq_hc_gl_asn_once'))
    op.create_index('ix_hc_gl_asn_header', 'healthcare_guarantee_letter_asns', ['asn_id', 'id'])
    op.create_table('healthcare_guarantee_letter_asn_allocations',
        sa.Column('id', sa.BigInteger, sa.Identity(), primary_key=True),
        sa.Column('link_id', sa.BigInteger, sa.ForeignKey('healthcare_guarantee_letter_asns.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('letter_line_id', sa.BigInteger, sa.ForeignKey('healthcare_guarantee_letter_lines.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('booking_id', sa.BigInteger, sa.ForeignKey('operations_bookings.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('allocation_line_id', sa.BigInteger, sa.ForeignKey('operations_batch_allocation_lines.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('quantity', sa.BigInteger, nullable=False),
        sa.UniqueConstraint('link_id', 'letter_line_id', 'allocation_line_id', name='uq_hc_gl_asn_allocation'),
        sa.CheckConstraint('quantity > 0', name='ck_hc_gl_asn_quantity'))
    op.create_index('ix_hc_gl_asn_alloc_link', 'healthcare_guarantee_letter_asn_allocations', ['link_id'])
    op.create_index('ix_hc_gl_asn_alloc_line', 'healthcare_guarantee_letter_asn_allocations', ['letter_line_id'])
    op.create_index('ix_hc_gl_asn_alloc_booking', 'healthcare_guarantee_letter_asn_allocations', ['booking_id'])
    op.create_index('ix_hc_gl_asn_alloc_source', 'healthcare_guarantee_letter_asn_allocations', ['allocation_line_id'])

    op.execute("""
    CREATE FUNCTION hc_gl_protect_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_TABLE_NAME = 'healthcare_guarantee_letters' AND TG_OP = 'UPDATE' THEN
        IF (to_jsonb(NEW) - ARRAY['document_status','proforma_number','voided_by','voided_at','void_reason'])
          IS DISTINCT FROM (to_jsonb(OLD) - ARRAY['document_status','proforma_number','voided_by','voided_at','void_reason']) THEN
          RAISE EXCEPTION 'Issued GL document details are immutable; use authorized void/reissue';
        END IF;
        IF OLD.document_status = 'Void' AND NEW IS DISTINCT FROM OLD THEN
          RAISE EXCEPTION 'A void GL is historical and immutable';
        END IF;
        IF NEW.document_status='Void' AND (NEW.voided_by IS NULL OR NEW.voided_at IS NULL OR length(btrim(coalesce(NEW.void_reason,'')))=0) THEN
          RAISE EXCEPTION 'GL void requires actor, timestamp and audit reason';
        END IF;
        RETURN NEW;
      END IF;
      RAISE EXCEPTION 'GL document and linkage history cannot be rewritten or deleted';
    END $$;
    CREATE TRIGGER hc_gl_snapshot_immutable BEFORE UPDATE OR DELETE ON healthcare_guarantee_letters FOR EACH ROW EXECUTE FUNCTION hc_gl_protect_snapshot();
    CREATE TRIGGER hc_gl_lines_immutable BEFORE UPDATE OR DELETE ON healthcare_guarantee_letter_lines FOR EACH ROW EXECUTE FUNCTION hc_gl_protect_snapshot();
    CREATE TRIGGER hc_gl_stock_immutable BEFORE UPDATE OR DELETE ON healthcare_guarantee_letter_stock FOR EACH ROW EXECUTE FUNCTION hc_gl_protect_snapshot();
    CREATE TRIGGER hc_gl_asns_immutable BEFORE UPDATE OR DELETE ON healthcare_guarantee_letter_asns FOR EACH ROW EXECUTE FUNCTION hc_gl_protect_snapshot();
    CREATE TRIGGER hc_gl_asn_allocations_immutable BEFORE UPDATE OR DELETE ON healthcare_guarantee_letter_asn_allocations FOR EACH ROW EXECUTE FUNCTION hc_gl_protect_snapshot();
    CREATE FUNCTION hc_gl_validate_lineage() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_TABLE_NAME = 'healthcare_guarantee_letter_lines' THEN
        IF NOT EXISTS (SELECT 1 FROM healthcare_guarantee_letters g JOIN operations_order_lines l ON l.operations_order_id=g.operations_order_id
          JOIN inventory_receipts r ON r.id=NEW.anchor_receipt_id
          WHERE g.id=NEW.letter_id AND l.id=NEW.operations_entry_id AND l.item_id=NEW.item_id
          AND r.item_id=NEW.item_id AND r.batch=NEW.batch AND r.mfg_date=NEW.mfg_date AND r.exp_date=NEW.exp_date) THEN
          RAISE EXCEPTION 'GL line must retain exact canonical PO, Item and batch/date identities';
        END IF;
      ELSIF TG_TABLE_NAME = 'healthcare_guarantee_letter_stock' THEN
        IF NOT EXISTS (SELECT 1 FROM healthcare_guarantee_letter_lines l JOIN inventory_receipts r ON r.item_id=l.item_id
          AND r.batch=l.batch AND r.mfg_date=l.mfg_date AND r.exp_date=l.exp_date
          JOIN inventory_receipt_locations p ON p.receipt_id=r.id JOIN locations loc ON loc.id=p.location_id
          WHERE l.id=NEW.letter_line_id AND r.id=NEW.inventory_receipt_id AND p.id=NEW.inventory_allocation_id
          AND loc.id=NEW.location_id AND loc.warehouse_id=NEW.warehouse_id) THEN
          RAISE EXCEPTION 'GL stock evidence must retain the exact matching source identities';
        END IF;
      ELSIF TG_TABLE_NAME = 'healthcare_guarantee_letter_asn_allocations' THEN
        IF NOT EXISTS (SELECT 1 FROM healthcare_guarantee_letter_asns k
          JOIN healthcare_guarantee_letter_lines l ON l.letter_id=k.letter_id
          JOIN operations_bookings b ON b.booking_header_id=k.asn_id AND b.operations_entry_id=l.operations_entry_id AND b.item_id=l.item_id
          JOIN operations_batch_allocations a ON a.operations_booking_id=b.id
          JOIN operations_batch_allocation_lines p ON p.allocation_id=a.id
          JOIN inventory_receipts r ON r.id=p.inventory_receipt_id
          WHERE k.id=NEW.link_id AND l.id=NEW.letter_line_id AND b.id=NEW.booking_id AND p.id=NEW.allocation_line_id
          AND r.item_id=l.item_id AND r.batch=l.batch AND r.mfg_date=l.mfg_date AND r.exp_date=l.exp_date
          AND NEW.quantity<=p.allocated_qty) THEN
          RAISE EXCEPTION 'GL ASN link must name its exact canonical booking and batch allocation';
        END IF;
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER hc_gl_lineage_lines BEFORE INSERT ON healthcare_guarantee_letter_lines FOR EACH ROW EXECUTE FUNCTION hc_gl_validate_lineage();
    CREATE TRIGGER hc_gl_lineage_stock BEFORE INSERT ON healthcare_guarantee_letter_stock FOR EACH ROW EXECUTE FUNCTION hc_gl_validate_lineage();
    CREATE TRIGGER hc_gl_lineage_asn BEFORE INSERT ON healthcare_guarantee_letter_asn_allocations FOR EACH ROW EXECUTE FUNCTION hc_gl_validate_lineage();
    """)

    for table in ('healthcare_guarantee_letters','healthcare_guarantee_letter_lines','healthcare_guarantee_letter_stock','healthcare_guarantee_letter_asns','healthcare_guarantee_letter_asn_allocations'):
        op.execute(f"INSERT INTO browser_cache_sources(source_table,identity_column) VALUES ('{table}','id') ON CONFLICT DO NOTHING")
        for operation,reference in (('INSERT','REFERENCING NEW TABLE AS apex_new_rows'),('UPDATE','REFERENCING OLD TABLE AS apex_old_rows NEW TABLE AS apex_new_rows'),('DELETE','REFERENCING OLD TABLE AS apex_old_rows'),('TRUNCATE','')):
            op.execute(f"CREATE OR REPLACE TRIGGER apex_bc_{operation.lower()}_0304 AFTER {operation} ON {table} {reference} FOR EACH STATEMENT EXECUTE FUNCTION apex_business_cache_changed_0304('id')")

def downgrade():
    raise RuntimeError('Issued GLs and their canonical ASN history are permanent business records; use a reviewed forward migration.')
