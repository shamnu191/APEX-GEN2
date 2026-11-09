"""Reviewed Factory cutover receipt and historical supplier access boundaries."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB
revision='life_0002_cutover'
down_revision='life_0001_independent'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('life_factory_cutover',sa.Column('id',sa.BigInteger,primary_key=True),
        sa.Column('source_instance',sa.String(36),nullable=False),sa.Column('plan_sha256',sa.String(64),nullable=False),
        sa.Column('verified_counts',JSONB,nullable=False),sa.Column('completed_at',sa.DateTime(timezone=True),nullable=False))
    op.create_table('life_factory_scopes',sa.Column('id',sa.BigInteger,sa.Identity(),primary_key=True),
        sa.Column('user_id',sa.BigInteger,sa.ForeignKey('users.id'),nullable=False),
        sa.Column('source_instance',sa.String(36),nullable=False),sa.Column('external_supplier_id',sa.BigInteger,nullable=False),
        sa.Column('active',sa.Boolean,nullable=False),sa.UniqueConstraint('user_id','source_instance','external_supplier_id'))

def downgrade(): raise RuntimeError('Factory cutover and access history require reviewed recovery, not automatic deletion.')
