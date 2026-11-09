"""Central administrative Factory scope; preserves existing assignments."""
from alembic import op
import sqlalchemy as sa
revision='life_0009_central_scope'
down_revision='life_0008_federation'
branch_labels=None
depends_on=None
def upgrade():
    op.create_table('life_factory_access_policies',sa.Column('user_id',sa.BigInteger,sa.ForeignKey('users.id',ondelete='RESTRICT'),primary_key=True),sa.Column('restricted',sa.Boolean,nullable=False))
def downgrade():
    raise RuntimeError('A reviewed authorization rollback is required.')
