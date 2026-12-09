"""Optional parent electronic-invoice reference; preserves existing invoices."""
from alembic import op
import sqlalchemy as sa

revision = '20261209_0296_e_inv_number'
down_revision = '20261209_0295_user_access'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column('invoices', sa.Column('e_inv_number', sa.String(21), nullable=True))
    op.create_check_constraint('ck_invoices_e_inv_number', 'invoices',
        "e_inv_number IS NULL OR e_inv_number ~ '^[0-9]{1,21}$'")


def downgrade():
    raise RuntimeError('Electronic invoice references are retained; use an authorized forward correction.')
