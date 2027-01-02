"""Optional per-item capacity in the Healthcare stock unit. No inferred values."""
from alembic import op
import sqlalchemy as sa

revision = '20270101_0400_pallets'
down_revision = '20261231_0398_proofs'
branch_labels = depends_on = None


def upgrade():
    op.add_column('items', sa.Column('pallet_capacity', sa.Numeric(24, 9), nullable=True))


def downgrade():
    raise RuntimeError('Roll back the application with the compatible capacity column retained.')
