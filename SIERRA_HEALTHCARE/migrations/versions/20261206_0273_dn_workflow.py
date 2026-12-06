"""Delivery Note descriptions and explicitly planned PO source assignments.

Existing documents, confirmed physical movements and reconciliation identities
are retained unchanged. Planned sources reference issued Delivery Note lines;
they never fabricate a customer_delivery_physical or Transfer Out record.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261206_0273_dn_workflow'
down_revision = '20261205_0270_booked_staging'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    for name, length in (('facility_name', 300), ('city', 180), ('customer_reference', 300)):
        op.add_column('delivery_notes', sa.Column(name, sa.String(length), nullable=True))
    op.add_column('delivery_note_po_links', sa.Column('planned', sa.Boolean(), nullable=False, server_default=sa.false()))
    table = 'delivery_note_po_link_physical'
    op.add_column(table, sa.Column('delivery_note_line_id', sa.BigInteger(), nullable=True))
    op.add_column(table, sa.Column('planned_qty', sa.BigInteger(), nullable=True))
    op.create_foreign_key('fk_dn_po_source_note_line', table, 'delivery_note_lines', ['delivery_note_line_id'], ['id'], ondelete='RESTRICT')
    op.alter_column(table, 'delivery_physical_id', existing_type=sa.BigInteger(), nullable=True)
    op.alter_column(table, 'physical_qty', existing_type=sa.BigInteger(), nullable=True)
    op.create_check_constraint('ck_delivery_note_po_source_shape', table,
        '(delivery_physical_id IS NOT NULL AND physical_qty IS NOT NULL AND physical_qty > 0 AND delivery_note_line_id IS NULL AND planned_qty IS NULL) OR '
        '(delivery_physical_id IS NULL AND physical_qty IS NULL AND delivery_note_line_id IS NOT NULL AND planned_qty IS NOT NULL AND planned_qty > 0)')
    op.create_unique_constraint('uq_delivery_note_po_planned_source', table, ['link_id', 'delivery_note_line_id'])
    op.create_index('ix_delivery_note_po_planned_source', table, ['delivery_note_line_id', 'id'])


def downgrade():
    raise RuntimeError('Delivery Note descriptions and planned PO relationships are retained business history. Use a reviewed forward migration.')
