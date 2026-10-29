"""Current upload admission and audit-only dismissal.

Revision ID: 20261026_0100
Revises: 20261026_0099

No import is executed, discarded or reclassified by this migration. New managed
attempts have one active per user. Runtime admission also checks legacy active
attempts. The historical audit and business tables/relationships are retained.
"""
from alembic import op
import sqlalchemy as sa
revision = '20261029_0101_attempt'
down_revision = '20261029_0100_import'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column('operations_opening_import_batches', sa.Column('single_attempt', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('operations_opening_import_batches', sa.Column('dismissed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('operations_opening_import_batches', sa.Column('dismissed_by', sa.BigInteger(), nullable=True))
    op.create_foreign_key('fk_ops_import_dismissed_by', 'operations_opening_import_batches', 'users', ['dismissed_by'], ['id'], ondelete='RESTRICT')
    predicate = "dismissed_at IS NULL AND source_kind = 'XLSX' AND state IN ('QUEUED','VALIDATING','REVALIDATING','VALID','COMMIT_QUEUED','COMMITTING')"
    op.create_index('uq_ops_import_single_attempt', 'operations_opening_import_batches', ['created_by'], unique=True,
                    postgresql_where=sa.text('single_attempt AND ' + predicate))
    op.create_index('ix_ops_import_current_attempt', 'operations_opening_import_batches', ['created_by', 'id'],
                    postgresql_where=sa.text(predicate))


def downgrade():
    raise RuntimeError('Do not remove import admission/audit safeguards from a populated database. Use a verified matching code/database restore or reviewed forward repair.')
