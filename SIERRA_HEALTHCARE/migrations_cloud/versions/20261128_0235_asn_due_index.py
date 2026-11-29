"""Healthcare overdue ASN lookup indexes; no data or lifecycle changes."""
from alembic import op
import sqlalchemy as sa
revision='20261128_0235_asn_due_index'
down_revision='20261126_0233_asn_closure'
branch_labels=None
depends_on=None
INDEXES={'asn_booking_headers':('ix_asn_open_maintenance',['id']),
         'operations_bookings':('ix_operations_bookings_header_date',['booking_header_id','delivery_date'])}

def precheck(connection,*,applied=False):
    inspector=sa.inspect(connection)
    tables=set(inspector.get_table_names(schema='public'))
    if 'apex_database_identity' not in tables or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1'))!='healthcare':
        return ['ASN maintenance indexes require the identified Healthcare database.']
    errors=[]
    for table,(name,columns) in INDEXES.items():
        if table not in tables:errors.append(f'Canonical table {table} is missing.');continue
        index=next((x for x in inspector.get_indexes(table,schema='public') if x['name']==name),None)
        if index is None:
            if applied:errors.append(f'Required maintenance index {name} is missing.')
        elif index['column_names']!=columns:errors.append(f'Maintenance index {name} has an unexpected definition.')
    return errors

def upgrade():
    connection=op.get_bind()
    if errors:=precheck(connection):raise RuntimeError('ASN index precheck: '+' '.join(errors))
    op.execute("CREATE INDEX IF NOT EXISTS ix_asn_open_maintenance ON public.asn_booking_headers (id) WHERE status IN ('New','Approved')")
    op.execute('CREATE INDEX IF NOT EXISTS ix_operations_bookings_header_date ON public.operations_bookings (booking_header_id,delivery_date)')
    if errors:=precheck(connection,applied=True):raise RuntimeError('ASN index verification: '+' '.join(errors))

def downgrade():
    raise RuntimeError('Forward-only maintenance migration; preserve application history.')
