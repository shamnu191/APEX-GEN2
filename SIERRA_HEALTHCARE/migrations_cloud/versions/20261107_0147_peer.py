"""Pin integration delivery to a reviewed peer database identity, including during outages."""
from alembic import op
import sqlalchemy as sa
revision='20261107_0147_peer'
down_revision='20261107_0147_intercompany'
branch_labels=None
depends_on=None

def upgrade():
    op.create_table('intercompany_peers',sa.Column('workspace',sa.String(16),primary_key=True),
        sa.Column('instance_id',sa.String(36),nullable=False,unique=True),sa.Column('paired_at',sa.DateTime(timezone=True),nullable=False))

def downgrade():raise RuntimeError('Peer identity cannot be removed by an automatic downgrade.')

NEW_TABLES = frozenset(['intercompany_peers'])
ADDITIONS = {}
APPROVED_CHANGED_COLUMNS = frozenset()

def precheck(connection, *, applied=False, **kwargs):
    from tools.independent_schema_contract import check
    return check(connection, revision, applied)
