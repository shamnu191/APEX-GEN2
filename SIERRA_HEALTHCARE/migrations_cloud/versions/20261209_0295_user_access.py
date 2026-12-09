"""Workspace-specific submodule access with preserved legacy capability snapshots."""
from alembic import op
from apex_runtime.access_migration_0295 import upgrade as migrate_access, downgrade as preserve_access
revision = '20261209_0295_user_access'
down_revision = '20261208_0293_arrival_routing'
branch_labels = None
depends_on = None

def upgrade():
    migrate_access(op, 'healthcare')

def downgrade():
    preserve_access()
