"""Reversible closure on the canonical Sales PO; no quantity/history changes."""
from alembic import op
import sqlalchemy as sa

revision = '20261105_0137_po_closed'
down_revision = '20261104_0134_workflow'
branch_labels = None
depends_on = None
NEW_TABLES = frozenset()
ADDITIONS = {'operations_orders': {'is_closed': ('BOOLEAN', False, 'false'), 'closed_version': ('BIGINT', False, '1')}}
APPROVED_CHANGED_COLUMNS = {}


def precheck(connection, *, applied=False, verify_empty=False):
    if connection.dialect.name != 'postgresql':
        return ['0137 requires centralized PostgreSQL.']
    columns = {c['name']: c for c in sa.inspect(connection).get_columns('operations_orders')}
    problems = []
    for name in ADDITIONS['operations_orders']:
        if applied != (name in columns):
            problems.append('0137 column does not match revision: ' + name)
    if applied:
        if not isinstance(columns.get('is_closed', {}).get('type'), sa.Boolean):
            problems.append('PO Closed must be Boolean.')
        if not isinstance(columns.get('closed_version', {}).get('type'), sa.BigInteger):
            problems.append('PO closure version must be BIGINT.')
        if any(columns.get(n, {}).get('nullable', True) for n in ADDITIONS['operations_orders']):
            problems.append('PO closure state/version cannot be nullable.')
    return problems


def upgrade():
    problems = precheck(op.get_bind())
    if problems:
        raise RuntimeError('; '.join(problems))
    op.add_column('operations_orders', sa.Column('is_closed', sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column('operations_orders', sa.Column('closed_version', sa.BigInteger(), nullable=False, server_default='1'))
    op.create_check_constraint('ck_operations_order_closed_version', 'operations_orders', 'closed_version > 0')


def downgrade():
    raise RuntimeError('0137 is forward-only: reopening a PO is an authorized business edit, not a schema rollback.')
