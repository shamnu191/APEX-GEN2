"""Cancellation on canonical PO lines; preserve all quantities and history."""
from alembic import op
import sqlalchemy as sa
revision = '20261105_0138_line_cancelled'
down_revision = '20261105_0137_po_closed'
branch_labels = None
depends_on = None
NEW_TABLES = frozenset()
ADDITIONS = {'operations_order_lines': {'is_cancelled': ('BOOLEAN', False, 'false')}}
APPROVED_CHANGED_COLUMNS = {}

def precheck(connection, *, applied=False, verify_empty=False):
    if connection.dialect.name != 'postgresql':
        return ['0138 requires centralized PostgreSQL.']
    columns = {c['name']: c for c in sa.inspect(connection).get_columns('operations_order_lines')}
    column = columns.get('is_cancelled')
    if applied != bool(column):
        return ['0138 Line Cancelled column does not match revision.']
    if applied and (not isinstance(column['type'], sa.Boolean) or column['nullable']):
        return ['Line Cancelled must be a non-null Boolean.']
    return []

def upgrade():
    problems = precheck(op.get_bind())
    if problems:
        raise RuntimeError('; '.join(problems))
    op.add_column('operations_order_lines', sa.Column('is_cancelled', sa.Boolean(), nullable=False, server_default=sa.false()))

def downgrade():
    raise RuntimeError('0138 is forward-only. Reactivate eligible lines through Edit PO.')
