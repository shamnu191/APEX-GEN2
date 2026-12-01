"""Preserve invoice remarks while recording author-only logical removal."""
from alembic import op
import sqlalchemy as sa

revision = '20261201_0253_invoice_remarks'
down_revision = '20261201_0252_invoice_vat_review'
branch_labels = None
depends_on = None

_AUDIT_CHECK = (
    '(removed_at IS NULL AND removed_by_user_id IS NULL AND removed_by_name IS NULL AND removal_history_id IS NULL) OR '
    '(removed_at IS NOT NULL AND removed_by_name IS NOT NULL AND length(btrim(removed_by_name)) > 0 AND removal_history_id IS NOT NULL)'
)


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    if ('apex_database_identity' not in tables
            or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1')) != 'healthcare'
            or 'alembic_version_life' in tables):
        return ['Invoice remark removal belongs only to the identified Healthcare database.']
    if not {'invoices', 'invoice_remarks', 'invoice_history', 'users'} <= tables:
        return ['Canonical invoice remarks, their audit history and users are required.']
    columns = {c['name'] for c in inspector.get_columns('invoice_remarks', schema='public')}
    if not {'id', 'remark_ref', 'invoice_id', 'actor_user_id', 'actor_name', 'text', 'created_at', 'legacy'} <= columns:
        return ['Canonical remark identity and attribution columns are incomplete.']
    if applied:
        if not {'removed_at', 'removed_by_user_id', 'removed_by_name', 'removal_history_id'} <= columns:
            return ['Invoice remark removal audit columns are incomplete.']
        checks = {c['name'] for c in inspector.get_check_constraints('invoice_remarks', schema='public')}
        indexes = {i['name'] for i in inspector.get_indexes('invoice_remarks', schema='public')}
        if 'ck_invoice_remark_removal_audit' not in checks or 'ix_invoice_remark_active_date' not in indexes:
            return ['Invoice remark audit consistency or active-list index is missing.']
    return []


def upgrade():
    connection = op.get_bind()
    op.execute("SET LOCAL lock_timeout='5s'")
    if errors := precheck(connection):
        raise RuntimeError('0253 invoice remark precheck: ' + ' '.join(errors))
    # Nullable metadata leaves every historical remark, author and text intact.
    op.add_column('invoice_remarks', sa.Column('removed_at', sa.DateTime(timezone=True)))
    op.add_column('invoice_remarks', sa.Column('removed_by_user_id', sa.BigInteger()))
    op.add_column('invoice_remarks', sa.Column('removed_by_name', sa.String(200)))
    op.add_column('invoice_remarks', sa.Column('removal_history_id', sa.BigInteger()))
    op.create_foreign_key('fk_invoice_remark_removed_by', 'invoice_remarks', 'users', ['removed_by_user_id'], ['id'], ondelete='SET NULL')
    op.create_foreign_key('fk_invoice_remark_removal_history', 'invoice_remarks', 'invoice_history', ['removal_history_id'], ['id'], ondelete='RESTRICT')
    op.create_unique_constraint('uq_invoice_remark_removal_history', 'invoice_remarks', ['removal_history_id'])
    op.create_check_constraint('ck_invoice_remark_removal_audit', 'invoice_remarks', _AUDIT_CHECK)
    op.create_index('ix_invoice_remark_active_date', 'invoice_remarks', ['invoice_id', 'created_at', 'id'], postgresql_where=sa.text('removed_at IS NULL'))
    if errors := precheck(connection, applied=True):
        raise RuntimeError('0253 invoice remark verification: ' + ' '.join(errors))


def downgrade():
    raise RuntimeError('Forward-only invoice remark audit; preserve logical removal and its original evidence.')
