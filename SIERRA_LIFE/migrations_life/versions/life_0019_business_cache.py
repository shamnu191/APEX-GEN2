"""Transactional business display revisions; local database only."""
from alembic import op
from apex_runtime.business_cache_migration_0304 import upgrade as migrate, downgrade as preserve
revision = 'life_0019_business_cache'
down_revision = 'life_0018_user_access'
branch_labels = None
depends_on = None

def upgrade():
    migrate(op, 'life')

def downgrade():
    preserve()


def precheck(connection, applied=False):
    if not applied:
        return []
    from apex_runtime.business_cache_migration_0304 import schema_problems
    return schema_problems(connection, 'life')
