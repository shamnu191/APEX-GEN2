"""Audited invoice quantity amendments without replacing issued snapshots.

Every existing header, line, cancellation and financial snapshot is retained.
The existing BIGINT InvoiceHistory ID/reference identifies each amendment.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261204_0263_invoice_amend'
down_revision = '20261203_0260_private_delivery'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    op.add_column('invoice_lines', sa.Column('amendment_qty_delta', sa.BigInteger(),
        nullable=False, server_default='0'))
    op.drop_constraint('ck_invoice_lines_cancelled_qty', 'invoice_lines', type_='check')
    op.create_check_constraint('ck_invoice_lines_cancelled_qty', 'invoice_lines',
        'cancelled_qty >= 0 AND cancelled_qty <= invoice_qty + amendment_qty_delta')


def downgrade():
    raise RuntimeError('Invoice amendments are retained financial history. Use a reviewed forward migration.')
