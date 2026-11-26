"""Durable historical Sales PO balance corrections; preserve all saved statuses."""
from alembic import op
import sqlalchemy as sa
revision = '20261126_0226_po_corrections'
down_revision = '20261125_0225_direct_excel'
branch_labels = None
depends_on = None

def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    if 'apex_database_identity' not in tables or 'alembic_version_life' in tables:
        return ['0226 requires an identified Healthcare database.']
    if connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1')) != 'healthcare':
        return ['0226 must never run against Sierra Life.']
    if not {'operations_orders', 'operations_order_lines'}.issubset(tables):
        return ['Canonical Sales PO tables are required.']
    columns = {c['name']: c for c in inspector.get_columns('operations_order_lines', schema='public')}
    col = columns.get('historical_remaining_adjustment')
    if applied and (not col or not isinstance(col['type'], sa.BigInteger) or col['nullable']):
        return ['The historical Remaining adjustment must be a non-null BIGINT.']
    if not applied and col:
        return ['Unexpected correction column; review migration history.']
    return []

def upgrade():
    connection = op.get_bind()
    if errors := precheck(connection):
        raise RuntimeError('0226 precheck: ' + ' '.join(errors))
    op.add_column('operations_order_lines', sa.Column('historical_remaining_adjustment', sa.BigInteger(), nullable=False, server_default='0'))
    # Defaults initialize new rows only. Never reactivate existing PO headers or lines.
    op.alter_column('operations_orders', 'po_status', server_default='Active')
    op.alter_column('operations_order_lines', 'is_cancelled', server_default=sa.text('false'))
    if errors := precheck(connection, applied=True):
        raise RuntimeError('0226 verification: ' + ' '.join(errors))

def downgrade():
    raise RuntimeError('0226 is forward-only. Preserve audited historical corrections.')
