"""Add explicit Sierra Life account entitlement without changing canonical users.

Revision ID: 20261103_0128_workspaces
Revises: 20261103_0127_ready_items

Existing explicit Factory grants/scope determine the one-time backfill. Being an
Administrator alone never confers Factory entitlement. No old fields are changed.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261103_0128_workspaces'
down_revision = '20261103_0127_ready_items'
branch_labels = None
depends_on = None

ADDITIONS = {'users': {'is_factory_account': ('BOOLEAN', False, 'false')}}
NEW_TABLES = frozenset()
APPROVED_CHANGED_COLUMNS = {}
FACTORY_INDEX = 'ix_users_factory_active'
ELIGIBLE_FACTORY_SQL = """(
 EXISTS (SELECT 1 FROM user_module_permissions p WHERE p.user_id=u.id
   AND p.permission_key IN ('factory_order_requests','factory_confirmed_orders')
   AND (p.can_view OR p.can_edit))
 OR EXISTS (SELECT 1 FROM factory_supplier_access a
   JOIN suppliers s ON s.id=a.supplier_id
   WHERE a.user_id=u.id AND a.is_active AND s.is_active AND s.name ILIKE '%SIERRA%')
)"""


def precheck(connection, *, applied=False, verify_backfill=False):
    if connection.dialect.name != 'postgresql':
        return ['128 requires centralized PostgreSQL.']
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    required = {'users','user_module_permissions','factory_supplier_access','suppliers','sales_profiles'}
    if not required <= tables:
        return ['128 canonical User/Factory/Permission tables are missing.']
    columns = {c['name']: c for c in inspector.get_columns('users', schema='public')}
    problems = []
    if not isinstance(columns.get('id', {}).get('type'), sa.BigInteger):
        problems.append('128 requires the existing canonical BIGINT User identity.')
    for field in ('is_admin','staff_access'):
        if not isinstance(columns.get(field, {}).get('type'), sa.Boolean):
            problems.append('128 existing account flag missing/wrong: users.' + field)
    if inspector.get_pk_constraint('users', schema='public').get('constrained_columns') != ['id']:
        problems.append('128 canonical User primary key is missing/wrong.')
    factory = columns.get('is_factory_account')
    indexes = {r['name']: r for r in inspector.get_indexes('users', schema='public')}
    index = indexes.get(FACTORY_INDEX)
    if not applied:
        if factory is not None or index is not None:
            problems.append('Future128 workspace entitlement exists under an earlier revision.')
    else:
        default = str((factory or {}).get('default') or '').lower().replace('::boolean','').strip('() ')
        if (factory is None or not isinstance(factory['type'], sa.Boolean)
                or factory.get('nullable', True) or default != 'false'
                or factory.get('computed') is not None):
            problems.append('128 Factory Account must be non-null BOOLEAN with false default.')
        if (index is None or index.get('column_names') != ['is_factory_account','is_active','access_status','id']
                or index.get('unique') or index.get('dialect_options', {}).get('postgresql_where')):
            problems.append('128 Factory Account index is missing/wrong.')
        if verify_backfill and not problems:
            bad = connection.execute(sa.text('SELECT EXISTS (SELECT 1 FROM users u WHERE '
                'u.is_factory_account IS DISTINCT FROM ' + ELIGIBLE_FACTORY_SQL + ')')).scalar_one()
            if bad:
                problems.append('128 Factory Account backfill differs from explicit prior Factory access.')
    return problems


def upgrade():
    connection = op.get_bind()
    connection.execute(sa.text("SET LOCAL lock_timeout='15s'"))
    connection.execute(sa.text("SET LOCAL statement_timeout='180s'"))
    problems = precheck(connection)
    if problems:
        raise RuntimeError('128 migration blocked: ' + ' '.join(problems))
    op.add_column('users', sa.Column('is_factory_account', sa.Boolean(), nullable=False, server_default=sa.false()))
    connection.execute(sa.text('UPDATE users u SET is_factory_account=true WHERE ' + ELIGIBLE_FACTORY_SQL))
    op.create_index(FACTORY_INDEX, 'users', ['is_factory_account','is_active','access_status','id'])
    problems = precheck(connection, applied=True, verify_backfill=True)
    if problems:
        raise RuntimeError('128 migration verification failed: ' + ' '.join(problems))


def downgrade():
    raise RuntimeError('Canonical account entitlements are retained; destructive downgrade is not supported.')
