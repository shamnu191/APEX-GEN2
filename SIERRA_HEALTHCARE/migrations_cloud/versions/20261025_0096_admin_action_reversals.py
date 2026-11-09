"""Append-only, typed Admin reversal lineage. No historical snapshots/backfills.

Revision ID: 20261025_0096
Revises: 20261025_0095
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261025_0096'
down_revision = '20261025_0095'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('admin_action_reversals',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('original_event_id', sa.BigInteger(), sa.ForeignKey('audit_events.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('reversal_event_id', sa.BigInteger(), sa.ForeignKey('audit_events.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('compensation_event_id', sa.BigInteger(), sa.ForeignKey('audit_events.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('po_type_id', sa.BigInteger(), sa.ForeignKey('po_types.id', ondelete='RESTRICT')),
        sa.Column('purchase_order_id', sa.BigInteger(), sa.ForeignKey('purchase_orders.id', ondelete='RESTRICT')),
        sa.Column('holding_id', sa.BigInteger(), sa.ForeignKey('warehouse_stock_holdings.id', ondelete='RESTRICT')),
        sa.Column('handler_key', sa.String(40), nullable=False),
        sa.Column('handler_version', sa.Integer(), nullable=False),
        sa.Column('request_key', sa.String(36), nullable=False),
        sa.Column('request_hash', sa.String(64), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('before_values', postgresql.JSONB(), nullable=False),
        sa.Column('after_values', postgresql.JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('original_event_id', name='uq_admin_reversal_original'),
        sa.UniqueConstraint('actor_id','request_key', name='uq_admin_reversal_request'),
        sa.UniqueConstraint('reversal_event_id', name='uq_admin_reversal_event'),
        sa.UniqueConstraint('compensation_event_id', name='uq_admin_reversal_compensation'),
        sa.CheckConstraint('length(btrim(reason)) BETWEEN 1 AND 1000', name='ck_admin_reversal_reason'),
        sa.CheckConstraint('handler_version = 1', name='ck_admin_reversal_version'),
        sa.CheckConstraint("(handler_key='PO_TYPE_EDIT' AND po_type_id IS NOT NULL AND purchase_order_id IS NULL AND holding_id IS NULL) OR (handler_key='ORDER_ETD_EDIT' AND purchase_order_id IS NOT NULL AND po_type_id IS NULL AND holding_id IS NULL) OR (handler_key='UNUSED_HOLDING_CREATE' AND holding_id IS NOT NULL AND po_type_id IS NULL AND purchase_order_id IS NULL)", name='ck_admin_reversal_target'),
        sa.CheckConstraint('original_event_id <> reversal_event_id AND original_event_id <> compensation_event_id AND reversal_event_id <> compensation_event_id', name='ck_admin_reversal_distinct_events'),
    )
    op.create_index('ix_admin_reversal_created','admin_action_reversals',['created_at','id'])
    op.create_index('ix_audit_events_entity_order','audit_events',['entity_type','entity_id','id'])
    # A real activation event at migration time, not a fabricated past snapshot.
    # Build JSON server-side: text() treats compact JSON ":1" as bind parameter 1.
    op.execute(sa.text("""INSERT INTO audit_events
        (created_at, module, action, summary, entity_type, reference, metadata)
        VALUES (CURRENT_TIMESTAMP, 'admin_reversals', 'tracking_enabled',
        'Admin reversal tracking enabled for explicitly supported audit action families. Other history remains read-only.',
        'admin_reversal_capability', '20261025_0096',
        jsonb_build_object('handler_version', 1,
            'scope', 'PO Type edits, pre-dispatch Order ETD edits, unused Holding creation'))"""))

def downgrade():
    raise RuntimeError('Forward-only data-preserving migration: automatic deletion of reversal history is prohibited.')
