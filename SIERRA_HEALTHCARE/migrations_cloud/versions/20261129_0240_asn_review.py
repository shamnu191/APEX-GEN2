"""Add system-controlled ASN Review; preserve every historical record and release."""
from alembic import op
import sqlalchemy as sa
revision='20261129_0240_asn_review'
down_revision='20261129_0239_po_quantity'
branch_labels=None
depends_on=None

def precheck(connection,*,applied=False):
    inspector=sa.inspect(connection);tables=set(inspector.get_table_names(schema='public'))
    if 'apex_database_identity' not in tables or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1'))!='healthcare' or 'alembic_version_life' in tables:
        return ['ASN Review belongs only to the identified Healthcare database.']
    if 'asn_booking_headers' not in tables:return ['Canonical ASN headers are missing.']
    check=next((c for c in inspector.get_check_constraints('asn_booking_headers',schema='public') if c['name']=='ck_asn_booking_status'),None)
    if not check:return ['Canonical ASN status constraint is missing.']
    if applied and 'Review' not in check['sqltext']:return ['Review status constraint is missing.']
    if not applied and 'Review' in check['sqltext']:return ['Review schema already exists without this migration. Preserve migration history.']
    return []

def upgrade():
    connection=op.get_bind()
    if errors:=precheck(connection):raise RuntimeError('0240 precheck: '+' '.join(errors))
    op.drop_constraint('ck_asn_booking_status','asn_booking_headers',type_='check')
    op.create_check_constraint('ck_asn_booking_status','asn_booking_headers',"status IN ('New','Approved','Review','Cancelled','Rejected','Not Delivered','Delivered','Returned')")
    if errors:=precheck(connection,applied=True):raise RuntimeError('0240 verification: '+' '.join(errors))

def downgrade():
    raise RuntimeError('Forward-only ASN lifecycle migration; preserve Review and audit history.')
