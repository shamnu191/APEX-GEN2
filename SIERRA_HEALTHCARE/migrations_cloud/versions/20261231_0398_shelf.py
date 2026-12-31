"""Add warehouse set-asides and event ledger. Leave issued 0344 rows intact."""
from alembic import op
import sqlalchemy as sa

revision = '20261231_0398_shelf'
down_revision = '20261231_0398_flavours'
branch_labels = depends_on = None


def upgrade():
    op.create_table('damage_shelf_records',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('reference', sa.String(40), nullable=False),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('status', sa.String(24), nullable=False),
        sa.Column('version', sa.BigInteger(), nullable=False),
        sa.Column('item_id', sa.BigInteger(), sa.ForeignKey('items.id'), nullable=False),
        sa.Column('receipt_id', sa.BigInteger(), sa.ForeignKey('inventory_receipts.id'), nullable=False),
        sa.Column('batch', sa.String(128), nullable=False),
        sa.Column('uom', sa.String(128), nullable=False),
        sa.Column('qty', sa.BigInteger(), nullable=False),
        sa.Column('remaining_qty', sa.BigInteger(), nullable=False),
        sa.Column('remarks', sa.Text(), nullable=True),
        sa.Column('serial_number', sa.Text(), nullable=True),
        sa.Column('requested_by', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('reference', name='uq_damage_shelf_records_reference'))
    op.create_index('ix_damage_shelf_records_item_id_id', 'damage_shelf_records', ['item_id', 'id'])
    op.create_index('ix_damage_shelf_records_requested_by_id', 'damage_shelf_records', ['requested_by', 'id'])
    op.create_table('damage_shelf_positions',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('record_id', sa.BigInteger(), sa.ForeignKey('damage_shelf_records.id'), nullable=False),
        sa.Column('kind', sa.String(10), nullable=False),
        sa.Column('position_id', sa.BigInteger(), sa.ForeignKey('inventory_receipt_locations.id'), nullable=False),
        sa.Column('warehouse_id', sa.BigInteger(), sa.ForeignKey('warehouses.id'), nullable=False),
        sa.Column('location_id', sa.BigInteger(), sa.ForeignKey('locations.id'), nullable=False),
        sa.Column('qty', sa.BigInteger(), nullable=False),
        sa.Column('remaining_qty', sa.BigInteger(), nullable=False),
        sa.Column('delivered_qty', sa.BigInteger(), nullable=False),
        sa.Column('released_qty', sa.BigInteger(), nullable=False),
        sa.Column('cleared_qty', sa.BigInteger(), nullable=False),
        sa.UniqueConstraint('record_id', 'position_id', name='uq_damage_shelf_positions_record_id_position_id'))
    op.create_index('ix_damage_shelf_positions_position_id_remaining_qty', 'damage_shelf_positions', ['position_id', 'remaining_qty'])
    op.create_table('damage_shelf_events',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('record_id', sa.BigInteger(), sa.ForeignKey('damage_shelf_records.id'), nullable=False),
        sa.Column('version', sa.BigInteger(), nullable=False),
        sa.Column('action', sa.String(12), nullable=False),
        sa.Column('reference', sa.String(40), nullable=False),
        sa.Column('token', sa.String(36), nullable=False),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('qty', sa.BigInteger(), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('requester_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('customer_id', sa.BigInteger(), sa.ForeignKey('hospitals.id'), nullable=True),
        sa.Column('customer', sa.String(300), nullable=True),
        sa.Column('reverses_id', sa.BigInteger(), sa.ForeignKey('damage_shelf_events.id'), nullable=True),
        sa.UniqueConstraint('record_id', 'version', name='uq_damage_shelf_events_record_id_version'),
        sa.UniqueConstraint('reference', name='uq_damage_shelf_events_reference'),
        sa.UniqueConstraint('token', name='uq_damage_shelf_events_token'),
        sa.UniqueConstraint('reverses_id', name='uq_damage_shelf_events_reverses_id'))
    op.create_table('damage_shelf_event_lines',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('event_id', sa.BigInteger(), sa.ForeignKey('damage_shelf_events.id'), nullable=False),
        sa.Column('shelf_position_id', sa.BigInteger(), sa.ForeignKey('damage_shelf_positions.id'), nullable=False),
        sa.Column('qty', sa.BigInteger(), nullable=False),
        sa.Column('physical_before', sa.BigInteger(), nullable=False),
        sa.Column('remaining_before', sa.BigInteger(), nullable=False),
        sa.Column('remaining_after', sa.BigInteger(), nullable=False),
        sa.Column('stock_activity_id', sa.BigInteger(), sa.ForeignKey('stock_activities.id'), nullable=True),
        sa.UniqueConstraint('event_id', 'shelf_position_id', name='uq_damage_shelf_event_lines_event_id_shelf_position_id'),
        sa.UniqueConstraint('stock_activity_id', name='uq_damage_shelf_event_lines_stock_activity_id'))


def downgrade():
    raise RuntimeError('Keep set-aside records and all movement history during code rollback.')
