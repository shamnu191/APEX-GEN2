"""Auditable pairing-only repairs within the independent Life database."""
from alembic import op
from apex_runtime.pairing_migration_0305 import upgrade as migrate, downgrade as preserve
revision = 'life_0020_pairing_repair'
down_revision = 'life_0019_business_cache'
branch_labels = None
depends_on = None

def upgrade():
    migrate(op, 'life')

def downgrade():
    preserve()

def precheck(connection, applied=False):
    if not applied:
        return []
    from apex_runtime.pairing_migration_0305 import schema_problems
    return schema_problems(connection, 'life')
