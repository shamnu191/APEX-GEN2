"""Authenticated independent-application transport and central login. No business data move."""
from alembic import op
import sqlalchemy as sa
revision='life_0008_federation'
down_revision='life_0007_routing'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('federation_nonces',sa.Column('nonce',sa.String(64),primary_key=True),sa.Column('created_at',sa.DateTime(timezone=True),nullable=False))
    op.create_index('ix_federation_nonces_created_at','federation_nonces',['created_at'])

def downgrade():
    raise RuntimeError("Use a reviewed rollback; do not delete active authorization or audit state automatically.")
