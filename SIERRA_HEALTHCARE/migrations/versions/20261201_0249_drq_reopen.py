"""Preserve rejected Delivery Requests while enabling controlled new cycles."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '20261201_0249_drq_reopen'
down_revision = '20261201_0249_invoicing'
branch_labels = None
depends_on = None


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    if ('apex_database_identity' not in tables
            or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1')) != 'healthcare'
            or 'alembic_version_life' in tables):
        return ['Delivery Request reopening belongs only to the identified Healthcare database.']
    required = {'delivery_requests', 'delivery_request_offers', 'delivery_request_approvals',
                'delivery_request_approval_events', 'audit_events', 'users'}
    if not required <= tables:
        return ['Canonical Delivery Request approval/history tables are missing.']
    errors = []
    for table in ('delivery_requests', 'delivery_request_offers'):
        columns = {column['name'] for column in inspector.get_columns(table, schema='public')}
        if applied != ('workflow_cycle' in columns):
            errors.append(f'{table} cycle schema does not match this migration state.')
    if applied != ('delivery_request_reopenings' in tables):
        errors.append('Reopening history schema does not match this migration state.')
    return errors


def upgrade():
    connection = op.get_bind()
    if errors := precheck(connection):
        raise RuntimeError('0249 reopening precheck: ' + ' '.join(errors))
    for table, constraint in (('delivery_requests', 'ck_drq_workflow_cycle'),
                              ('delivery_request_offers', 'ck_drq_offer_workflow_cycle')):
        op.add_column(table, sa.Column('workflow_cycle', sa.BigInteger(), nullable=False, server_default='1'))
        op.create_check_constraint(constraint, table, 'workflow_cycle >= 1')
    op.create_index('ix_drq_action_owner_status', 'delivery_requests', ['requested_by_user_id', 'status', 'id'])
    op.drop_constraint('ck_drq_approval_event_action', 'delivery_request_approval_events', type_='check')
    op.create_check_constraint('ck_drq_approval_event_action', 'delivery_request_approval_events',
        "action IN ('SUBMITTED','APPROVED','REJECTED','RETURNED','EDITED','RESUBMITTED','REOPENED')")
    op.create_table('delivery_request_reopenings',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('reopen_ref', sa.String(32), nullable=False),
        sa.Column('delivery_request_id', sa.BigInteger(), sa.ForeignKey('delivery_requests.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('workflow_cycle', sa.BigInteger(), nullable=False),
        sa.Column('previous_status', sa.String(32), nullable=False),
        sa.Column('new_status', sa.String(32), nullable=False),
        sa.Column('previous_rejection_reason', sa.Text()),
        sa.Column('previous_offer_id', sa.BigInteger(), sa.ForeignKey('delivery_request_offers.id', ondelete='RESTRICT')),
        sa.Column('previous_offer_version', sa.BigInteger()),
        sa.Column('reason', sa.Text(), nullable=False),
        sa.Column('actor_id', sa.BigInteger(), sa.ForeignKey('users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('audit_event_id', sa.BigInteger(), sa.ForeignKey('audit_events.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('previous_snapshot', postgresql.JSONB(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('reopen_ref', name='uq_drq_reopening_ref'),
        sa.UniqueConstraint('delivery_request_id', 'workflow_cycle', name='uq_drq_reopening_cycle'),
        sa.UniqueConstraint('audit_event_id', name='uq_drq_reopening_audit'),
        sa.CheckConstraint('workflow_cycle > 1', name='ck_drq_reopening_cycle'),
        sa.CheckConstraint("previous_status IN ('REJECTED','REJECTED_BY_WAREHOUSE')", name='ck_drq_reopening_previous_status'),
        sa.CheckConstraint("new_status = 'PENDING_DELIVERY_APPROVAL'", name='ck_drq_reopening_new_status'),
        sa.CheckConstraint('length(btrim(reason)) > 0', name='ck_drq_reopening_reason'))
    op.create_index('ix_drq_reopening_request_created', 'delivery_request_reopenings', ['delivery_request_id', 'created_at', 'id'])
    op.create_index('ix_drq_reopening_ref', 'delivery_request_reopenings', ['reopen_ref'])
    if errors := precheck(connection, applied=True):
        raise RuntimeError('0249 reopening verification: ' + ' '.join(errors))


def downgrade():
    raise RuntimeError('Forward-only Delivery Request history migration; preserve all cycles and audit records.')
