"""Retain deleted invoices and release only their normalized business numbers.

Existing IDs, numbers, financial values and relationships are unchanged. The
replacement partial unique index is created before the old constraint is
removed, so concurrent creators never lose database uniqueness protection.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261208_0285_invoice_delete'
down_revision = '20261208_0284_reference_status'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column('invoices', sa.Column('is_deleted', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('invoices', sa.Column('deleted_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('invoices', sa.Column('deleted_by_user_id', sa.BigInteger(), nullable=True))
    op.add_column('invoices', sa.Column('deleted_by_name', sa.String(200), nullable=True))
    op.add_column('invoices', sa.Column('deletion_reason', sa.Text(), nullable=True))
    op.add_column('invoices', sa.Column('deletion_reference', sa.String(40), nullable=True))
    op.add_column('invoices', sa.Column('deletion_request_key', sa.String(100), nullable=True))
    op.create_foreign_key('fk_invoices_deleted_by_user', 'invoices', 'users', ['deleted_by_user_id'], ['id'], ondelete='SET NULL')
    op.create_unique_constraint('uq_invoices_deletion_reference', 'invoices', ['deletion_reference'])
    op.create_check_constraint('ck_invoices_deletion_audit', 'invoices',
        "(is_deleted IS FALSE AND deleted_at IS NULL AND deleted_by_user_id IS NULL "
        "AND deleted_by_name IS NULL AND deletion_reason IS NULL AND deletion_reference IS NULL "
        "AND deletion_request_key IS NULL) OR (is_deleted IS TRUE AND status = 'CANCELLED' "
        "AND deleted_at IS NOT NULL AND deleted_by_name IS NOT NULL AND length(btrim(deleted_by_name)) > 0 "
        "AND deletion_reason IS NOT NULL AND length(btrim(deletion_reason)) > 0 "
        "AND deletion_reference IS NOT NULL AND deletion_request_key IS NOT NULL)")
    op.create_index('uq_invoices_number_norm_nondeleted', 'invoices', ['invoice_number_norm'], unique=True,
        postgresql_where=sa.text('is_deleted IS FALSE'))
    op.drop_constraint('uq_invoices_number_norm', 'invoices', type_='unique')
    op.execute('ALTER INDEX uq_invoices_number_norm_nondeleted RENAME TO uq_invoices_number_norm')


def downgrade():
    raise RuntimeError('Deleted invoice identities, audit and reused numbers must be retained; use a reviewed forward correction.')
