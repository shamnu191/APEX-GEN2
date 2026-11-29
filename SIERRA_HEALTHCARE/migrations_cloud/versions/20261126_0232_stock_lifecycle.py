"""Warehouse-backed Delivered/Returned booking state and exact source lineage."""
from alembic import op
import sqlalchemy as sa
revision = '20261126_0232_stock_lifecycle'
down_revision = '20261126_0226_po_corrections'
branch_labels = None
depends_on = None
WORKSPACE = 'healthcare'


def precheck(connection, *, applied=False):
    inspector = sa.inspect(connection)
    tables = set(inspector.get_table_names(schema='public'))
    if 'apex_database_identity' not in tables or connection.scalar(sa.text('SELECT workspace FROM public.apex_database_identity WHERE id=1')) != WORKSPACE:
        return ['Stock lifecycle migration must target the identified ' + WORKSPACE + ' database.']
    required = {'operations_bookings', 'transfer_outs', 'transfer_out_lines', 'delivery_requests'}
    if WORKSPACE == 'healthcare': required.add('asn_booking_headers')
    if not required.issubset(tables): return ['Canonical booking and stock movement tables are required.']
    for table, name in (('transfer_outs','delivery_request_id'), ('transfer_out_lines','operations_booking_id')):
        col = next((c for c in inspector.get_columns(table, schema='public') if c['name'] == name), None)
        if applied and (not col or not isinstance(col['type'], sa.BigInteger) or not col['nullable']):
            return ['Missing nullable BIGINT movement ownership: ' + table + '.' + name]
        if not applied and col: return ['Unexpected ownership column; review the existing migration history.']
    return []


def upgrade():
    connection = op.get_bind()
    if errors := precheck(connection): raise RuntimeError('Stock lifecycle precheck: ' + ' '.join(errors))
    op.drop_constraint('ck_operations_bookings_status','operations_bookings',type_='check')
    op.create_check_constraint('ck_operations_bookings_status','operations_bookings',"status IN ('AWAITING_DELIVERY','DELIVERED','RETURNED','CANCELLED')")
    if WORKSPACE == 'healthcare':
        op.drop_constraint('ck_asn_booking_status','asn_booking_headers',type_='check')
        op.create_check_constraint('ck_asn_booking_status','asn_booking_headers',"status IN ('Approved','Rejected','Not Delivered','Cancelled','Delivered','Returned')")
    op.add_column('transfer_outs',sa.Column('delivery_request_id',sa.BigInteger(),nullable=True))
    op.create_foreign_key('fk_transfer_outs_delivery_request_id_delivery_requests','transfer_outs','delivery_requests',['delivery_request_id'],['id'],ondelete='RESTRICT')
    op.create_index('ix_transfer_outs_delivery_request_id','transfer_outs',['delivery_request_id'])
    op.add_column('transfer_out_lines',sa.Column('operations_booking_id',sa.BigInteger(),nullable=True))
    op.create_foreign_key('fk_transfer_out_lines_operations_booking_id_operations_bookings','transfer_out_lines','operations_bookings',['operations_booking_id'],['id'],ondelete='RESTRICT')
    op.create_index('ix_transfer_out_lines_operations_booking_id','transfer_out_lines',['operations_booking_id'])
    if errors := precheck(connection,applied=True): raise RuntimeError('Stock lifecycle verification: ' + ' '.join(errors))


def downgrade():
    raise RuntimeError('Forward-only migration; preserve booking status and immutable stock movement lineage.')
