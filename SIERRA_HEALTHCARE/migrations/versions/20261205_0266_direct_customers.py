"""Add actual Direct Customers invoice details and optional exact PO lineage.

Existing issued invoices, lines, prices, quantities and operation classifications
remain unchanged. A missing PO is never backfilled with a fabricated record.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261205_0266_direct_customers'
down_revision = '20261205_0264_recon_cont'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    for name, length in (('customer_name', 300), ('city', 180), ('customer_reference', 300)):
        op.add_column('invoices', sa.Column(name, sa.String(length), nullable=True))
        op.create_index('ix_invoices_' + name, 'invoices', [name, 'id'])
    op.alter_column('invoice_lines', 'operations_order_id', existing_type=sa.BigInteger(), nullable=True)
    op.alter_column('invoice_lines', 'operations_order_line_id', existing_type=sa.BigInteger(), nullable=True)
    op.create_check_constraint('ck_invoice_line_po_pair', 'invoice_lines',
        '(operations_order_id IS NULL) = (operations_order_line_id IS NULL)')
    # Actual Invoice customer names and existing Delivery Note destinations
    # must survive the same stock issue without truncation or artificial IDs.
    op.alter_column('transfer_outs', 'destination_name', existing_type=sa.String(255),
        type_=sa.String(500), existing_nullable=True)


def downgrade():
    raise RuntimeError('Issued Direct Customers invoices and their actual Item identities are retained business history. Use a reviewed forward migration.')
