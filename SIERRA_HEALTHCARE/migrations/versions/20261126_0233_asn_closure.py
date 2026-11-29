"""Allow New ASN creation; preserve every historical state and status audit."""
from alembic import op
import sqlalchemy as sa
revision = '20261126_0233_asn_closure'
down_revision = '20261126_0232_stock_lifecycle'
branch_labels = None
depends_on = None


def precheck(connection, *, applied=False):
    inspector=sa.inspect(connection)
    tables=set(inspector.get_table_names(schema='public'))
    if 'apex_database_identity' not in tables or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1'))!='healthcare':
        return ['ASN closure migration must target the identified Healthcare database.']
    if 'asn_booking_headers' not in tables:return ['Canonical ASN headers are required.']
    constraint=next((c for c in inspector.get_check_constraints('asn_booking_headers',schema='public') if c['name']=='ck_asn_booking_status'),None)
    if constraint is None:return ['Canonical ASN status constraint is missing.']
    if applied and 'New' not in constraint['sqltext']:return ['New ASN status constraint is missing.']
    if not applied and 'New' in constraint['sqltext']:return ['ASN status constraint is already expanded; review migration history.']
    return []


def upgrade():
    connection=op.get_bind()
    if errors:=precheck(connection):raise RuntimeError('ASN closure precheck: '+' '.join(errors))
    op.drop_constraint('ck_asn_booking_status','asn_booking_headers',type_='check')
    op.create_check_constraint('ck_asn_booking_status','asn_booking_headers',"status IN ('New','Approved','Rejected','Not Delivered','Cancelled','Delivered','Returned')")
    if errors:=precheck(connection,applied=True):raise RuntimeError('ASN closure verification: '+' '.join(errors))


def downgrade():
    raise RuntimeError('Forward-only migration; preserve New ASNs and permanent closure history.')
