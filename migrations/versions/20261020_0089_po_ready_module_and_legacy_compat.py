"""Merge the prior multi-batch MW recovery 0088 and PO-ready candidate 0088.

Revision ID: 20261020_0089
Revises: 20261019_0088

The locally prepared PO-ready build independently reused 0088. We preserve
production's original 0088 migration and add its new schema as 0089.
This upgrade is deliberately compatible with databases that may have already
applied the PO-ready version of 0088 before switching code branches.
No existing business rows are deleted or reset.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261020_0089"
down_revision = "20261019_0088"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    # Reconcile historical migration-ID collision without rewriting the deployed
    # 0088 revision. The previous one-to-one constraint can remain in a DB that
    # already applied the alternative PO migration under the same revision ID.
    cons = {x['name'] for x in inspector.get_unique_constraints('inbound_receipt_batches')}
    legacy_name = 'uq_inbound_receipt_batches_warehouse_receipt'
    multi_name = 'uq_inbound_receipt_batches_wr_lot_identity'
    if legacy_name in cons:
        op.drop_constraint(legacy_name, 'inbound_receipt_batches', type_='unique')
    if multi_name not in cons:
        op.create_unique_constraint(
            multi_name, 'inbound_receipt_batches',
            ['warehouse_receipt_id', 'batch', 'mfg_date', 'exp_date'],
        )

    if not inspector.has_table('purchase_order_ready_events'):
        op.create_table(
            'purchase_order_ready_events',
            sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
            sa.Column('purchase_order_line_id', sa.BigInteger(), sa.ForeignKey('purchase_order_lines.id', ondelete='RESTRICT'), nullable=False),
            sa.Column('ready_qty_delta', sa.BigInteger(), nullable=False),
            sa.Column('request_key', sa.String(length=64), nullable=False),
            sa.UniqueConstraint('request_key', name='uq_po_ready_request_key'),
            sa.Column('legacy_dispatched_baseline', sa.BigInteger(), nullable=True),
            sa.Column('remarks', sa.Text(), nullable=False),
            sa.Column('created_by_user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
            sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
            sa.CheckConstraint('ready_qty_delta != 0', name='ck_po_ready_delta_nonzero'),
            sa.CheckConstraint('legacy_dispatched_baseline >= 0', name='ck_po_ready_baseline_nonnegative'),
        )
    existing_indexes = {x['name'] for x in sa.inspect(bind).get_indexes('purchase_order_ready_events')}
    if 'ix_po_ready_line_created' not in existing_indexes:
        op.create_index('ix_po_ready_line_created', 'purchase_order_ready_events', ['purchase_order_line_id', 'created_at', 'id'])
    existing_columns = {x['name'] for x in sa.inspect(bind).get_columns('navigation_main_module_overrides')}
    if 'sort_order_override' not in existing_columns:
        op.add_column('navigation_main_module_overrides', sa.Column('sort_order_override', sa.Integer(), nullable=True))


def downgrade():
    # Never automatically undo earlier 0088 multi-batch recovery schema/data.
    # Use controlled backup-based rollback instead of erasing recovery lineage.
    raise RuntimeError('Automatic downgrade disabled: protect warehouse recovery and PO readiness history.')
