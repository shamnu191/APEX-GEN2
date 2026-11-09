"""Add reliable intercompany delivery; existing Healthcare business tables untouched."""
from pathlib import Path
from uuid import uuid4
from alembic import op
import sqlalchemy as sa
revision = '20261107_0147_intercompany'
down_revision = '20261105_0138_line_cancelled'
branch_labels = None
depends_on = None

def upgrade():
    op.execute("CREATE TABLE apex_database_identity (id BIGINT PRIMARY KEY CHECK (id=1), workspace VARCHAR(16) NOT NULL CHECK(workspace IN ('healthcare','life')), instance_id UUID NOT NULL UNIQUE)")
    op.get_bind().execute(sa.text("INSERT INTO apex_database_identity VALUES (1, 'healthcare', :identity)"), {'identity': str(uuid4())})
    op.execute((Path(__file__).resolve().parents[1]/'schema/integration_0147.sql').read_text())

def downgrade():
    raise RuntimeError('Intercompany mappings and delivery history cannot be dropped by an automatic downgrade. A reviewed recovery is required.')

NEW_TABLES = frozenset(['apex_database_identity', 'intercompany_inbox', 'intercompany_mappings', 'intercompany_outbox', 'intercompany_streams'])
ADDITIONS = {}
APPROVED_CHANGED_COLUMNS = frozenset()

def precheck(connection, *, applied=False, **kwargs):
    from tools.independent_schema_contract import check
    return check(connection, revision, applied)
