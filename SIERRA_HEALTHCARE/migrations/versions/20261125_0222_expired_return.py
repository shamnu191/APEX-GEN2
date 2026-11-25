"""Healthcare expired customer return source lineage; no independent stock ledger."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision = '20261125_0222_expired_return'
down_revision = '20261124_0217_inplace_holds'
branch_labels = None
depends_on = None


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    required = {'apex_database_identity', 'inventory_receipts', 'inventory_receipt_locations', 'sales_areas', 'operations_orders', 'healthcare_workflow_actions'}
    if not required.issubset(tables): return ['The complete Healthcare schema is required.']
    if 'alembic_version_life' in tables or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1')) != 'healthcare':
        return ['0222 may only target the identified Healthcare database.']
    new_tables = {'expired_returns', 'expired_return_lines'}
    if applied and not new_tables.issubset(tables): return ['Expired return tables are missing.']
    if not applied and new_tables.intersection(tables): return ['Unexpected existing expired return schema. Review migration history.']
    if applied:
        for table, columns in {'expired_returns': ('id','area_id','operations_order_id','received_by'), 'expired_return_lines': ('id','return_id','inventory_receipt_id')}.items():
            actual = {c['name']: c for c in inspector.get_columns(table, schema='public')}
            if any(not isinstance(actual.get(c,{}).get('type'), sa.BigInteger) for c in columns): return ['Expired return keys must be BIGINT.']
    return []


def upgrade():
    connection = op.get_bind()
    if errors := precheck(connection): raise RuntimeError('0222 precheck failed: ' + ' '.join(errors))
    op.create_table('expired_returns',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('return_ref', sa.String(32), nullable=False),
        sa.Column('area_id', sa.BigInteger(), sa.ForeignKey('public.sales_areas.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('customer_name', sa.String(200), nullable=False),
        sa.Column('po_number', sa.String(120)),
        sa.Column('operations_order_id', sa.BigInteger(), sa.ForeignKey('public.operations_orders.id', ondelete='RESTRICT')),
        sa.Column('remarks', sa.Text()),
        sa.Column('received_by', sa.BigInteger(), sa.ForeignKey('public.users.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint('return_ref', name='uq_expired_returns_ref'), schema='public')
    op.create_index('ix_expired_returns_received','expired_returns',['received_at','id'],schema='public')
    op.create_index('ix_expired_returns_area','expired_returns',['area_id'],schema='public')
    op.create_table('expired_return_lines',
        sa.Column('id', sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column('return_id', sa.BigInteger(), sa.ForeignKey('public.expired_returns.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('inventory_receipt_id', sa.BigInteger(), sa.ForeignKey('public.inventory_receipts.id', ondelete='RESTRICT'), nullable=False),
        sa.Column('original_allocations', postgresql.JSONB(), nullable=False),
        sa.UniqueConstraint('inventory_receipt_id', name='uq_expired_return_receipt'), schema='public')
    op.create_index('ix_expired_return_lines_parent','expired_return_lines',['return_id'],schema='public')
    if errors := precheck(connection, applied=True): raise RuntimeError('0222 verification failed: ' + ' '.join(errors))


def downgrade():
    raise RuntimeError('0222 is forward-only. Preserve expired return receipt and clearance history.')
