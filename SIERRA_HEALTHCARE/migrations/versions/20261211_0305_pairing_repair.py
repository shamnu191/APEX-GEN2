"""Auditable pairing-only repairs; no identity or business data changes."""
from alembic import op
from apex_runtime.pairing_migration_0305 import upgrade as migrate, downgrade as preserve
revision = '20261211_0305_pairing_repair'
down_revision = '20261210_0304_business_cache'
branch_labels = None
depends_on = None

def upgrade():
    migrate(op, 'healthcare')

def downgrade():
    preserve()

def precheck(connection, applied=False):
    if not applied:
        return []
    from apex_runtime.pairing_migration_0305 import schema_problems
    return schema_problems(connection, 'healthcare')
