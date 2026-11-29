"""Explicit historical delivery/invoice overlap; preserve all existing balances."""
from alembic import op
import sqlalchemy as sa
revision='20261129_0239_po_quantity'
down_revision='20261128_0235_asn_due_index'
branch_labels=None
depends_on=None
COLUMN='opening_invoiced_overlap_qty'
CONSTRAINT='ck_ops_opening_invoice_overlap'

def precheck(connection,*,applied=False):
    inspector=sa.inspect(connection);tables=set(inspector.get_table_names(schema='public'))
    if not {'apex_database_identity','operations_order_lines'}.issubset(tables):
        return ['Missing canonical Healthcare identity/Sales PO tables.']
    if connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1'))!='healthcare' or 'alembic_version_life' in tables:
        return ['Sales PO quantity reconciliation belongs only to the identified Healthcare database.']
    columns={c['name']:c for c in inspector.get_columns('operations_order_lines',schema='public')}
    checks={c['name'] for c in inspector.get_check_constraints('operations_order_lines',schema='public')}
    if not applied:
        return ['Unrecorded overlap schema already exists. Preserve migration history; do not stamp.'] if COLUMN in columns or CONSTRAINT in checks else []
    field=columns.get(COLUMN)
    if not field or field['nullable'] or str(field['type']).upper()!='BIGINT' or CONSTRAINT not in checks:
        return ['Missing or incompatible historical overlap column/constraint.']
    return []

def upgrade():
    connection=op.get_bind()
    if errors:=precheck(connection):raise RuntimeError('0239 precheck: '+' '.join(errors))
    op.add_column('operations_order_lines',sa.Column(COLUMN,sa.BigInteger(),nullable=False,server_default=sa.text('0')),schema='public')
    op.create_check_constraint(CONSTRAINT,'operations_order_lines','opening_invoiced_overlap_qty >= 0 AND opening_invoiced_overlap_qty <= opening_delivered_qty',schema='public')
    if errors:=precheck(connection,applied=True):raise RuntimeError('0239 verification: '+' '.join(errors))

def downgrade():
    raise RuntimeError('Forward-only historical reconciliation; preserve quantity correction evidence.')
