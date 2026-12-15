"""Quiesce obsolete supplier-dependent retries pending a fresh signed item page."""
from alembic import op

revision = 'life_0044_catalog'
down_revision = 'life_0043_refs'
branch_labels = depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='8s'")
    # 0325 combined the supplier status and item status. Never replay that
    # derived value as a current item decision. Retain the old evidence, stable
    # catalog IDs, revision fences, product mappings and original audit events.
    op.execute("""UPDATE flow_catalog_state SET retry_at=NULL, last_result=NULL
                  WHERE problem IS NOT NULL AND (retry_at IS NOT NULL OR last_result IS NOT NULL)""")


def downgrade():
    raise RuntimeError('Preserve catalog identity and evidence with a reviewed forward migration.')
