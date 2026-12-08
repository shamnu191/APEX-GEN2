"""Celiac in-place response claims and exact Delivery Note identity lookup.

Additive only: historical holdings remain GENERAL, historical responses retain
legacy acceptance behavior, and no stock or financial rows are rewritten.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261208_0289_celiac_response'
down_revision = '20261208_0288_po_routing'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column('warehouse_stock_holdings', sa.Column('purpose', sa.String(16), nullable=False, server_default='GENERAL'))
    op.create_check_constraint('ck_whh_purpose', 'warehouse_stock_holdings', "purpose IN ('GENERAL','CELIAC')")
    op.create_check_constraint('ck_whh_celiac_in_place', 'warehouse_stock_holdings', "purpose <> 'CELIAC' OR reservation_mode = 'IN_PLACE'")
    op.create_index('ix_whh_celiac_pool', 'warehouse_stock_holdings', ['warehouse_id', 'status', 'id'],
                    postgresql_where=sa.text("purpose = 'CELIAC' AND reservation_mode = 'IN_PLACE'"))
    op.add_column('delivery_request_lines', sa.Column('warehouse_replacement_allowed', sa.Boolean(), nullable=True))
    op.add_column('delivery_request_offers', sa.Column('celiac_holding_response', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('delivery_request_offer_lines', sa.Column('celiac_replacement_allowed', sa.Boolean(), nullable=True))
    op.create_table('celiac_response_preparations',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('delivery_request_id', sa.BigInteger(), sa.ForeignKey('delivery_requests.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('workflow_cycle', sa.BigInteger(), nullable=False),
        sa.Column('version', sa.BigInteger(), nullable=False, server_default='1'),
        sa.Column('status', sa.String(16), nullable=False, server_default='PREPARING'),
        sa.Column('offer_id', sa.BigInteger(), sa.ForeignKey('delivery_request_offers.id', ondelete='RESTRICT')),
        sa.Column('state', postgresql.JSONB(), nullable=False, server_default='{}'),
        sa.Column('created_by_user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('updated_by_user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('delivery_request_id', 'workflow_cycle', name='uq_celiac_prep_request_cycle'),
        sa.CheckConstraint('workflow_cycle >= 1 AND version >= 1', name='ck_celiac_prep_version'),
        sa.CheckConstraint("status IN ('PREPARING','SUBMITTED','ACCEPTED','RELEASED')", name='ck_celiac_prep_status'))
    op.create_index('ix_celiac_prep_offer', 'celiac_response_preparations', ['offer_id', 'id'])
    op.create_index('ix_celiac_prep_status_request', 'celiac_response_preparations', ['status', 'delivery_request_id', 'workflow_cycle'])
    op.create_table('celiac_response_allocations',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('preparation_id', sa.BigInteger(), sa.ForeignKey('celiac_response_preparations.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('group_anchor_id', sa.BigInteger(), sa.ForeignKey('celiac_response_allocations.id', ondelete='RESTRICT')),
        sa.Column('request_line_id', sa.BigInteger(), sa.ForeignKey('delivery_request_lines.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('item_id', sa.BigInteger(), sa.ForeignKey('items.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('holding_position_id', sa.BigInteger(), sa.ForeignKey('warehouse_stock_holding_positions.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('inventory_receipt_id', sa.BigInteger(), sa.ForeignKey('inventory_receipts.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('inventory_allocation_id', sa.BigInteger(), sa.ForeignKey('inventory_receipt_locations.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('location_id', sa.BigInteger(), sa.ForeignKey('locations.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('offer_allocation_id', sa.BigInteger(), sa.ForeignKey('delivery_request_offer_allocation_lines.id', ondelete='SET NULL')),
        sa.Column('quantity', sa.BigInteger(), nullable=False),
        sa.Column('covered_qty', sa.BigInteger(), nullable=False, server_default='0'),
        sa.Column('selection_method', sa.String(8), nullable=False),
        sa.Column('created_by_user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('released_at', sa.DateTime(timezone=True)),
        sa.Column('released_by_user_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='RESTRICT')),
        sa.Column('release_reason', sa.Text()),
        sa.CheckConstraint('quantity > 0 AND covered_qty >= 0', name='ck_celiac_claim_qty'),
        sa.CheckConstraint("selection_method IN ('FEFO','MANUAL')", name='ck_celiac_claim_method'))
    for name, columns in (
        ('ix_celiac_claim_prep_live', ['preparation_id', 'released_at', 'id']),
        ('ix_celiac_claim_position_live', ['holding_position_id', 'released_at', 'preparation_id']),
        ('ix_celiac_claim_anchor', ['group_anchor_id', 'id']),
        ('ix_celiac_claim_offer_allocation', ['offer_allocation_id', 'id']),
        ('ix_celiac_claim_request_line', ['request_line_id', 'id']),
        ('ix_celiac_claim_inventory', ['inventory_allocation_id', 'id'])):
        op.create_index(name, 'celiac_response_allocations', columns)
    # Non-unique: preserve legacy references, reject ambiguity in exact lookup.
    op.create_index('ix_delivery_notes_number_norm', 'delivery_notes', [sa.text('upper(btrim(note_ref))')])


def downgrade():
    raise RuntimeError('Celiac allocation and movement audit identities must be retained; use a reviewed forward correction.')
