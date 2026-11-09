"""Bounded pending-delivery lookup independent of acknowledged history size."""
from alembic import op
import sqlalchemy as sa
revision='20261107_0147_queue'
down_revision='20261107_0147_peer'
branch_labels=None
depends_on=None

def upgrade():
    op.create_index('ix_intercompany_pending_delivery','intercompany_outbox',['attempts','id'],postgresql_where=sa.text('acknowledged_at IS NULL'))

def downgrade():
    op.drop_index('ix_intercompany_pending_delivery',table_name='intercompany_outbox')

NEW_TABLES = frozenset([])
ADDITIONS = {}
APPROVED_CHANGED_COLUMNS = frozenset()

def precheck(connection, *, applied=False, **kwargs):
    from tools.independent_schema_contract import check
    return check(connection, revision, applied)
