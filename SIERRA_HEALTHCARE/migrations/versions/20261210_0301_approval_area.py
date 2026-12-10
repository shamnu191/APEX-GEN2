"""Line-level Area on Sales Order approval requests; retain prior header evidence."""
from alembic import op
import sqlalchemy as sa

revision = '20261210_0301_approval_area'
down_revision = '20261209_0296_e_inv_number'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column('sales_order_approval_lines', sa.Column('area', sa.String(180), nullable=True))
    op.execute("""UPDATE sales_order_approval_lines AS line SET area = request.area
        FROM sales_order_approvals AS request WHERE request.id = line.approval_id AND request.area IS NOT NULL""")


def downgrade():
    raise RuntimeError('Line-level approval Areas must be retained; use an authorized forward correction.')
