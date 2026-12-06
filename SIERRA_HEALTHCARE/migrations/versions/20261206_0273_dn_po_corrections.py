"""Retain revisions of Delivery Note PO relationships in the existing audit ledger."""
from alembic import op
import sqlalchemy as sa

revision = '20261206_0273_dn_po_corrections'
down_revision = '20261206_0273_dn_workflow'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    for name in ('created_correction_id', 'revoked_correction_id'):
        op.add_column('delivery_note_po_links', sa.Column(name, sa.BigInteger(), nullable=True))
        op.create_foreign_key('fk_dn_po_' + name, 'delivery_note_po_links',
            'customer_delivery_connection_corrections', [name], ['id'], ondelete='RESTRICT')
    op.create_index('ix_delivery_note_po_active', 'delivery_note_po_links', ['delivery_note_id', 'revoked_correction_id', 'id'])


def downgrade():
    raise RuntimeError('Delivery Note PO correction identities are retained audit history. Use a reviewed forward migration.')
