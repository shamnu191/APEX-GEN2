"""Healthcare returns and location-specific expiry. No receipt or batch rewrites."""
from alembic import op
import sqlalchemy as sa

revision = '20261229_0387_returns'
down_revision = '20261227_0382_adjust_zero'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('hospital_returns',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False),
        sa.Column('return_ref', sa.String(32), nullable=False),
        sa.Column('action_id', sa.BigInteger(), sa.ForeignKey('healthcare_workflow_actions.id'), nullable=False),
        sa.Column('area_id', sa.BigInteger(), sa.ForeignKey('sales_areas.id'), nullable=False),
        sa.Column('hospital', sa.String(200), nullable=False),
        sa.Column('return_date', sa.Date(), nullable=False),
        sa.Column('reference', sa.String(120), nullable=True),
        sa.Column('remarks', sa.Text(), nullable=True),
        sa.Column('transfer_return_id', sa.BigInteger(), sa.ForeignKey('transfer_out_returns.id'), nullable=True),
        sa.Column('expired_return_id', sa.BigInteger(), sa.ForeignKey('expired_returns.id'), nullable=True),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('uq_hospital_returns_return_ref', 'hospital_returns', ['return_ref'], unique=True)
    op.create_index('uq_hospital_returns_action_id', 'hospital_returns', ['action_id'], unique=True)
    op.create_index('ix_hospital_returns_area_id', 'hospital_returns', ['area_id'], unique=False)
    op.create_index('ix_hospital_returns_return_date', 'hospital_returns', ['return_date'], unique=False)
    op.create_index('uq_hospital_returns_transfer_return_id', 'hospital_returns', ['transfer_return_id'], unique=True)
    op.create_index('uq_hospital_returns_expired_return_id', 'hospital_returns', ['expired_return_id'], unique=True)
    op.create_index('ix_hospital_returns_actor_id', 'hospital_returns', ['actor_id'], unique=False)
    op.create_index('ix_hospital_returns_created_at', 'hospital_returns', ['created_at'], unique=False)
    op.create_table('hospital_return_batches',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False),
        sa.Column('return_id', sa.BigInteger(), sa.ForeignKey('hospital_returns.id'), nullable=False),
        sa.Column('receipt_id', sa.BigInteger(), sa.ForeignKey('inventory_receipts.id'), nullable=False),
        sa.Column('item_id', sa.BigInteger(), sa.ForeignKey('items.id'), nullable=False),
        sa.Column('item_name', sa.Text(), nullable=False),
        sa.Column('item_code', sa.Text(), nullable=False),
        sa.Column('uom', sa.String(80), nullable=False),
        sa.Column('batch', sa.String(128), nullable=False),
        sa.Column('mfg_date', sa.Date(), nullable=False),
        sa.Column('exp_date', sa.Date(), nullable=False),
        sa.Column('quantity', sa.BigInteger(), nullable=False),
        sa.Column('classification', sa.String(16), nullable=False),
    )
    op.create_index('ix_hospital_return_batches_return_id', 'hospital_return_batches', ['return_id'], unique=False)
    op.create_index('ix_hospital_return_batches_receipt_id', 'hospital_return_batches', ['receipt_id'], unique=False)
    op.create_index('ix_hospital_return_batches_item_id', 'hospital_return_batches', ['item_id'], unique=False)
    op.create_table('hospital_return_places',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False),
        sa.Column('batch_id', sa.BigInteger(), sa.ForeignKey('hospital_return_batches.id'), nullable=False),
        sa.Column('position_id', sa.BigInteger(), sa.ForeignKey('inventory_receipt_locations.id'), nullable=False),
        sa.Column('location_id', sa.BigInteger(), sa.ForeignKey('locations.id'), nullable=False),
        sa.Column('warehouse', sa.String(160), nullable=False),
        sa.Column('location', sa.Text(), nullable=False),
        sa.Column('quantity', sa.BigInteger(), nullable=False),
    )
    op.create_index('ix_hospital_return_places_batch_id', 'hospital_return_places', ['batch_id'], unique=False)
    op.create_index('ix_hospital_return_places_position_id', 'hospital_return_places', ['position_id'], unique=False)
    op.create_index('ix_hospital_return_places_location_id', 'hospital_return_places', ['location_id'], unique=False)
    op.create_table('inventory_expiry_portions',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False),
        sa.Column('action_id', sa.BigInteger(), sa.ForeignKey('healthcare_workflow_actions.id'), nullable=False),
        sa.Column('receipt_id', sa.BigInteger(), sa.ForeignKey('inventory_receipts.id'), nullable=False),
        sa.Column('position_id', sa.BigInteger(), sa.ForeignKey('inventory_receipt_locations.id'), nullable=False),
        sa.Column('location_id', sa.BigInteger(), sa.ForeignKey('locations.id'), nullable=False),
        sa.Column('place_id', sa.BigInteger(), sa.ForeignKey('hospital_return_places.id'), nullable=True),
        sa.Column('quantity', sa.BigInteger(), nullable=False),
        sa.Column('pending_qty', sa.BigInteger(), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index('ix_inventory_expiry_portions_action_id', 'inventory_expiry_portions', ['action_id'], unique=False)
    op.create_index('ix_inventory_expiry_portions_receipt_id', 'inventory_expiry_portions', ['receipt_id'], unique=False)
    op.create_index('ix_inventory_expiry_portions_position_id', 'inventory_expiry_portions', ['position_id'], unique=False)
    op.create_index('ix_inventory_expiry_portions_location_id', 'inventory_expiry_portions', ['location_id'], unique=False)
    op.create_index('uq_inventory_expiry_portions_place_id', 'inventory_expiry_portions', ['place_id'], unique=True)
    op.create_index('ix_inventory_expiry_portions_actor_id', 'inventory_expiry_portions', ['actor_id'], unique=False)


def downgrade():
    raise RuntimeError('Retain return history and expiry protections on rollback.')
