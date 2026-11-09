"""Customer receipt acknowledgements preserve Factory commitment floors without owning customer stock."""
from alembic import op
import sqlalchemy as sa
revision='life_0003_receipt_ack'
down_revision='life_0002_cutover'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('life_receipt_acknowledgements',
        sa.Column('id',sa.BigInteger,sa.Identity(),primary_key=True),
        sa.Column('source_receipt_id',sa.BigInteger,nullable=False,unique=True),
        sa.Column('purchase_order_id',sa.BigInteger,sa.ForeignKey('purchase_orders.id'),nullable=False),
        sa.Column('purchase_order_line_id',sa.BigInteger,sa.ForeignKey('purchase_order_lines.id')),
        sa.Column('dispatch_id',sa.BigInteger,sa.ForeignKey('purchase_order_dispatches.id')),
        sa.Column('dispatch_line_id',sa.BigInteger,sa.ForeignKey('purchase_order_dispatch_lines.id')),
        sa.Column('source_shipment_id',sa.BigInteger),
        *(sa.Column(name,sa.BigInteger,nullable=False) for name in ('accounted','received','good','damage')),
        sa.Column('occurred_at',sa.DateTime(timezone=True),nullable=False),
        sa.CheckConstraint('accounted >= 0 AND received >= 0 AND good >= 0 AND damage >= 0 AND received = good + damage',name='ck_life_ack_quantities'))
    for col in ('purchase_order_id','purchase_order_line_id','dispatch_line_id'):
        op.create_index('ix_life_receipt_acknowledgements_'+col,'life_receipt_acknowledgements',[col])

def downgrade(): raise RuntimeError('Receipt acknowledgements require reviewed recovery.')
