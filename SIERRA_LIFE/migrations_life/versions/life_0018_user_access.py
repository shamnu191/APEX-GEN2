"""Workspace-specific submodule access with preserved legacy capability snapshots."""
from alembic import op
from apex_runtime.access_migration_0295 import upgrade as migrate_access, downgrade as preserve_access
revision = 'life_0018_user_access'
down_revision = 'life_0017_shipment_arrival'
branch_labels = None
depends_on = None

def upgrade():
    migrate_access(op, 'life')

def downgrade():
    preserve_access()
