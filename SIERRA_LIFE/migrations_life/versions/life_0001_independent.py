"""Independent Life business schema, frozen from reviewed 0146 model/constraint history.
No Healthcare rows, password hashes, grants or OAuth tokens are copied.
"""
from pathlib import Path
from uuid import uuid4
from alembic import op
import sqlalchemy as sa
revision='life_0001_independent'
down_revision=None
branch_labels=None
depends_on=None

def upgrade():
    root=Path(__file__).resolve().parents[1]
    op.execute((root/'schema/life_0001_business.sql').read_text())
    op.execute('SET search_path TO public')
    op.execute((root.parent/'migrations/schema/integration_0147.sql').read_text())
    op.execute((root/'schema/life_0001_extensions.sql').read_text())
    op.execute("CREATE TABLE apex_database_identity (id BIGINT PRIMARY KEY CHECK (id=1), workspace VARCHAR(16) NOT NULL CHECK(workspace IN ('healthcare','life')), instance_id UUID NOT NULL UNIQUE)")
    op.get_bind().execute(sa.text("INSERT INTO apex_database_identity VALUES (1, 'life', :identity)"),{'identity':str(uuid4())})

def downgrade():
    raise RuntimeError('Life business data cannot be dropped by an automatic downgrade.')
