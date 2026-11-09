"""Sales PO comparison snapshots and retained field-change audit.

Revision ID: 20261030_0114_smart_import
Revises: 20261030_0113_celiac

Additive only. Existing import batches retain comparison version zero. No
Sales Order, Invoice, Booking, Hold, opening or historical value is rewritten.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261030_0114_smart_import'
down_revision = '20261030_0113_celiac'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('operations_opening_import_batches', sa.Column(
        'comparison_version', sa.Integer(), nullable=False, server_default=sa.text('0')))
    op.add_column('operations_opening_import_batches', sa.Column(
        'compared_at', sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint('ck_ops_import_comparison_version',
        'operations_opening_import_batches', 'comparison_version IN (0, 1)')

    op.add_column('operations_opening_import_rows', sa.Column(
        'operations_order_id', sa.BigInteger(), nullable=True))
    op.add_column('operations_opening_import_rows', sa.Column(
        'expected_record_hash', sa.String(64), nullable=True))
    op.add_column('operations_opening_import_rows', sa.Column(
        'proposal_hash', sa.String(64), nullable=True))
    op.create_foreign_key('fk_ops_import_stage_order', 'operations_opening_import_rows',
        'operations_orders', ['operations_order_id'], ['id'], ondelete='RESTRICT')
    op.create_index('ix_ops_import_stage_order', 'operations_opening_import_rows', ['operations_order_id'])

    op.create_table(
        'operations_po_import_changes',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('batch_id', sa.BigInteger(), sa.ForeignKey('operations_opening_import_batches.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('stage_row_id', sa.BigInteger(), sa.ForeignKey('operations_opening_import_rows.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('operations_order_id', sa.BigInteger(), sa.ForeignKey('operations_orders.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('operations_line_id', sa.BigInteger(), sa.ForeignKey('operations_order_lines.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('field_name', sa.String(64), nullable=False),
        sa.Column('column_label', sa.String(120), nullable=False),
        sa.Column('value_type', sa.String(16), nullable=False),
        sa.Column('change_type', sa.String(24), nullable=False),
        sa.Column('old_value', sa.Text(), nullable=True),
        sa.Column('new_value', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.text('now()')),
        sa.Column('applied_by', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=True),
        sa.Column('applied_at', sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint('stage_row_id', 'field_name', name='uq_ops_po_import_change_field'),
        sa.CheckConstraint("value_type IN ('text','integer','decimal','date','reference')", name='ck_ops_po_import_change_value_type'),
    )
    op.create_index('ix_ops_po_import_change_batch', 'operations_po_import_changes', ['batch_id', 'id'])
    op.create_index('ix_ops_po_import_change_line', 'operations_po_import_changes', ['operations_line_id', 'applied_at', 'id'])
    op.create_index('ix_ops_po_import_change_stage', 'operations_po_import_changes', ['stage_row_id'])
    op.create_index('ix_ops_po_import_change_actor', 'operations_po_import_changes', ['applied_by', 'applied_at', 'id'])


def downgrade():
    raise RuntimeError('Smart import comparison and audit history are retained. Restore a verified database backup for rollback.')
