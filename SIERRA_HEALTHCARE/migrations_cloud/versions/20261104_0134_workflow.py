"""Add proposed Sales line edits; preserve canonical orders and history."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision = '20261104_0134_workflow'
down_revision = '20261104_0133_stock_planning'
branch_labels = None
depends_on = None
NEW_TABLES = frozenset(('sales_order_line_changes',))
ADDITIONS = {}
APPROVED_CHANGED_COLUMNS = {}


def precheck(connection, *, applied=False, verify_empty=False):
    if connection.dialect.name != 'postgresql':
        return ['0134 requires centralized PostgreSQL.']
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    problems = []
    for name in ('users', 'operations_order_lines'):
        if name not in tables:
            problems.append('Missing canonical table: ' + name)
        elif not isinstance(next(c for c in inspector.get_columns(name) if c['name']=='id')['type'], sa.BigInteger):
            problems.append('Canonical BIGINT identity required: ' + name)
    name = 'sales_order_line_changes'
    if applied != (name in tables):
        problems.append('0134 table does not match revision: ' + name)
    elif applied:
        columns = {c['name']: c for c in inspector.get_columns(name)}
        for field in ('id', 'operations_order_line_id', 'requester_id', 'reviewed_by_user_id'):
            if not isinstance(columns.get(field, {}).get('type'), sa.BigInteger):
                problems.append('0134 BIGINT identity missing: ' + field)
        if inspector.get_pk_constraint(name).get('constrained_columns') != ['id']:
            problems.append('0134 primary key is missing.')
        actual = {(tuple(f['constrained_columns']), f['referred_table'], tuple(f['referred_columns'])) for f in inspector.get_foreign_keys(name)}
        expected = {(('operations_order_line_id',),'operations_order_lines',('id',)), (('requester_id',),'users',('id',)), (('reviewed_by_user_id',),'users',('id',))}
        if actual != expected: problems.append('0134 canonical foreign keys do not match.')
        if not columns.get('id', {}).get('identity'):
            problems.append('0134 identity generator is missing.')
        if not isinstance(columns.get('changes', {}).get('type'), postgresql.JSONB):
            problems.append('0134 reviewed change payload must be JSONB.')
        for field in ('operations_order_line_id', 'requester_id', 'submission_token', 'payload_digest', 'source_version', 'changes', 'reason', 'status', 'version', 'created_at'):
            if columns.get(field, {}).get('nullable', True):
                problems.append('0134 required field is nullable: ' + field)
        uniques = {tuple(c['column_names']) for c in inspector.get_unique_constraints(name)}
        if ('requester_id', 'submission_token') not in uniques:
            problems.append('0134 idempotency constraint is missing.')
        checks = {c['name'] for c in inspector.get_check_constraints(name)}
        if not {'ck_sales_line_change_status', 'ck_sales_line_change_version'} <= checks:
            problems.append('0134 decision/version constraints are missing.')
        indexed = {tuple(i['column_names']) for i in inspector.get_indexes(name)}
        if not {('operations_order_line_id',), ('requester_id',), ('reviewed_by_user_id',), ('status',)} <= indexed:
            problems.append('0134 workflow indexes are missing.')
        if verify_empty and connection.execute(sa.text('SELECT EXISTS(SELECT 1 FROM sales_order_line_changes)')).scalar_one():
            problems.append('0134 must not manufacture historical proposals.')
    return problems


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    problems = precheck(connection)
    if problems: raise RuntimeError(' '.join(problems))
    # One normalized, append-only proposal/decision table.
    op.create_table('sales_order_line_changes',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=False), nullable=False),
    sa.Column('operations_order_line_id', sa.BigInteger(), nullable=False),
    sa.Column('requester_id', sa.BigInteger(), nullable=False),
    sa.Column('submission_token', sa.String(length=64), nullable=False),
    sa.Column('payload_digest', sa.String(length=64), nullable=False),
    sa.Column('source_version', sa.String(length=64), nullable=False),
    sa.Column('changes', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('reviewed_by_user_id', sa.BigInteger(), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('review_remarks', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','RETURNED')", name='ck_sales_line_change_status'),
    sa.CheckConstraint('version > 0', name='ck_sales_line_change_version'),
    sa.ForeignKeyConstraint(['operations_order_line_id'], ['operations_order_lines.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['requester_id'], ['users.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['reviewed_by_user_id'], ['users.id'], ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('requester_id', 'submission_token', name='uq_sales_line_change_submit')
    )
    op.create_index(op.f('ix_sales_order_line_changes_operations_order_line_id'), 'sales_order_line_changes', ['operations_order_line_id'], unique=False)
    op.create_index(op.f('ix_sales_order_line_changes_requester_id'), 'sales_order_line_changes', ['requester_id'], unique=False)
    op.create_index(op.f('ix_sales_order_line_changes_reviewed_by_user_id'), 'sales_order_line_changes', ['reviewed_by_user_id'], unique=False)
    op.create_index(op.f('ix_sales_order_line_changes_status'), 'sales_order_line_changes', ['status'], unique=False)
    problems = precheck(connection, applied=True, verify_empty=True)
    if problems: raise RuntimeError(' '.join(problems))


def downgrade():
    raise RuntimeError('Sales proposal and decision history is retained. Destructive downgrade is not supported.')
