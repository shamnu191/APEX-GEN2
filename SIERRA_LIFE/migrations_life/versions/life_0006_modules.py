"""Independent Sales customer identity; no source master or transaction import."""
from alembic import op
import sqlalchemy as sa
revision = 'life_0006_modules'
down_revision = 'life_0005_queue'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('life_sales_order_customers',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('customer_id', sa.BigInteger(), sa.ForeignKey('life_customers.id'), nullable=False),
        sa.Column('operations_order_id', sa.BigInteger(), sa.ForeignKey('operations_orders.id'), nullable=False, unique=True),
        sa.Column('customer_order_reference', sa.String(120), nullable=False),
        sa.UniqueConstraint('customer_id','customer_order_reference'))
    op.create_index('ix_life_sales_order_customers_customer_id','life_sales_order_customers',['customer_id'])


def downgrade():
    raise RuntimeError('Life business history is forward-only; use a reviewed restore plan.')
