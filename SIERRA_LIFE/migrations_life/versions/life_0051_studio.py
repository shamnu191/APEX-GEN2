"""Clock and draft state for the existing run. Older readers ignore nullable additions."""
from alembic import op
import sqlalchemy as sa

revision = 'life_0051_studio'
down_revision = 'life_0050_remarks'
branch_labels = depends_on = None


def upgrade():
    op.add_column('flow_production_order', sa.Column('parked_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('flow_production_order', sa.Column('clock_stop', sa.DateTime(timezone=True), nullable=True))
    op.add_column('flow_production_order', sa.Column('idle_ms', sa.BigInteger(), nullable=True))
    op.add_column('flow_production_order', sa.Column('draft_text', sa.Text(), nullable=True))
    op.add_column('flow_quality_check', sa.Column('inspection_hold', sa.Boolean(), nullable=True))


def downgrade():
    raise RuntimeError("Roll back application code and retain compatible columns.")
