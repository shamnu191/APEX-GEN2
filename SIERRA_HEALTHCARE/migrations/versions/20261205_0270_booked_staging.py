"""Booked stock staging, partial issue progress and scheduled delivery review.

All additions preserve existing booking, allocation and physical movement IDs.
The existing business database and independent migration lineage are retained.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261205_0270_booked_staging'
down_revision = '20261205_0268_booking_invoice'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    for table, limit, name in (
        ('operations_bookings', 'booked_qty', 'ck_operations_bookings_delivery_progress'),
        ('delivery_request_offer_lines', 'original_qty_consumed', 'ck_dr_offer_lines_delivery_progress')):
        op.add_column(table, sa.Column('delivered_coverage_qty', sa.BigInteger(), nullable=False, server_default='0'))
        op.create_check_constraint(name, table, f'delivered_coverage_qty >= 0 AND delivered_coverage_qty <= {limit}')
    for table, old_check, issued_check in (
        ('operations_batch_allocation_lines', 'ck_operations_batch_allocation_lines_qty_positive', 'ck_operations_batch_allocation_lines_issued'),
        ('delivery_request_offer_allocation_lines', 'ck_dr_offer_alloc_lines_qty_positive', 'ck_dr_offer_alloc_lines_issued')):
        op.add_column(table, sa.Column('issued_qty', sa.BigInteger(), nullable=False, server_default='0'))
        op.drop_constraint(old_check, table, type_='check')
        op.create_check_constraint(old_check, table, 'allocated_qty >= 0')
        op.create_check_constraint(issued_check, table, 'issued_qty >= 0 AND issued_qty <= allocated_qty')
    op.add_column('operations_bookings', sa.Column('source_workflow_cycle', sa.BigInteger(), nullable=False, server_default='1'))
    op.execute('''UPDATE operations_bookings b SET source_workflow_cycle = r.workflow_cycle
        FROM delivery_request_lines l JOIN delivery_requests r ON r.id=l.delivery_request_id
        WHERE b.source_delivery_request_line_id=l.id''')
    op.execute('''UPDATE operations_bookings b SET source_workflow_cycle = r.workflow_cycle
        FROM operations_booking_headers h JOIN delivery_requests r ON r.id=h.source_delivery_request_id
        WHERE b.booking_header_id=h.id AND b.source_delivery_request_line_id IS NULL''')
    op.create_check_constraint('ck_operations_bookings_source_cycle', 'operations_bookings', 'source_workflow_cycle >= 1')
    op.drop_constraint('uq_operations_bookings_source_delivery_request_line', 'operations_bookings', type_='unique')
    op.create_unique_constraint('uq_operations_bookings_source_delivery_cycle', 'operations_bookings',
        ['source_delivery_request_line_id', 'source_workflow_cycle'])
    op.create_index('ix_drq_offers_confirmed_end', 'delivery_request_offers', ['status', 'confirmed_delivery_to', 'id'])
    op.drop_constraint('ck_drq_reopening_previous_status', 'delivery_request_reopenings', type_='check')
    op.create_check_constraint('ck_drq_reopening_previous_status', 'delivery_request_reopenings',
        "previous_status IN ('REJECTED','REJECTED_BY_WAREHOUSE','REVIEW','NOT_DELIVERED')")
    op.add_column('customer_delivery_shipments', sa.Column('delivery_request_offer_line_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key('fk_customer_shipment_offer_line', 'customer_delivery_shipments', 'delivery_request_offer_lines',
        ['delivery_request_offer_line_id'], ['id'], ondelete='RESTRICT')
    op.create_index('ix_customer_delivery_offer_line', 'customer_delivery_shipments', ['delivery_request_offer_line_id', 'id'])
    op.drop_constraint('ck_whh_reservation_mode', 'warehouse_stock_holdings', type_='check')
    op.create_check_constraint('ck_whh_reservation_mode', 'warehouse_stock_holdings', "reservation_mode IN ('PHYSICAL','IN_PLACE','BOOKED')")
    table = 'warehouse_stock_holding_lines'
    for column, parent in (('operations_booking_id', 'operations_bookings'),
                           ('delivery_request_offer_line_id', 'delivery_request_offer_lines')):
        op.add_column(table, sa.Column(column, sa.BigInteger(), nullable=True))
        op.create_foreign_key('fk_whhl_' + ('booking' if column == 'operations_booking_id' else 'offer_line'),
            table, parent, [column], ['id'], ondelete='RESTRICT')
    op.create_check_constraint('ck_whhl_booking_owner', table,
        'operations_booking_id IS NULL OR delivery_request_offer_line_id IS NULL')
    op.create_index('uq_whhl_legacy_position', table, ['holding_id', 'original_allocation_id'], unique=True,
        postgresql_where=sa.text('operations_booking_id IS NULL AND delivery_request_offer_line_id IS NULL'))
    op.create_index('uq_whhl_booking_position', table, ['holding_id', 'original_allocation_id', 'operations_booking_id'], unique=True,
        postgresql_where=sa.text('operations_booking_id IS NOT NULL'))
    op.create_index('uq_whhl_offer_position', table, ['holding_id', 'original_allocation_id', 'delivery_request_offer_line_id'], unique=True,
        postgresql_where=sa.text('delivery_request_offer_line_id IS NOT NULL'))
    op.drop_constraint('uq_whhl_original_position', table, type_='unique')
    op.create_index('ix_whhl_booking', table, ['operations_booking_id', 'id'])
    op.create_index('ix_whhl_offer_line', table, ['delivery_request_offer_line_id', 'id'])
    op.create_table('warehouse_booking_staging_origins',
        sa.Column('holding_id', sa.BigInteger(), sa.ForeignKey('warehouse_stock_holdings.id', ondelete='RESTRICT'), primary_key=True),
        sa.Column('source_kind', sa.String(12), nullable=False),
        sa.Column('booking_header_id', sa.BigInteger(), sa.ForeignKey('operations_booking_headers.id', ondelete='RESTRICT')),
        sa.Column('delivery_request_id', sa.BigInteger(), sa.ForeignKey('delivery_requests.id', ondelete='RESTRICT')),
        sa.CheckConstraint("(source_kind = 'BOOKING' AND booking_header_id IS NOT NULL AND delivery_request_id IS NULL) OR "
            "(source_kind = 'REQUEST' AND delivery_request_id IS NOT NULL AND booking_header_id IS NULL)", name='ck_wbso_source'))
    op.create_index('ix_wbso_booking', 'warehouse_booking_staging_origins', ['booking_header_id', 'holding_id'])
    op.create_index('ix_wbso_request', 'warehouse_booking_staging_origins', ['delivery_request_id', 'holding_id'])
    op.add_column('locations', sa.Column('holding_name', sa.String(120), nullable=True))
    op.create_check_constraint('ck_locations_holding_name', 'locations',
        "holding_name IS NULL OR (location_kind = 'WAREHOUSE_HOLDING' AND btrim(holding_name) <> '')")
    op.drop_index('uq_locations_holding_per_warehouse', table_name='locations')
    op.create_index('uq_locations_holding_name_per_warehouse', 'locations',
        ['warehouse_id', sa.text('lower(btrim(holding_name))')], unique=True,
        postgresql_where=sa.text("location_kind = 'WAREHOUSE_HOLDING' AND holding_name IS NOT NULL"))


def downgrade():
    raise RuntimeError('Delivery and staging history must be retained. Use a reviewed forward migration.')
