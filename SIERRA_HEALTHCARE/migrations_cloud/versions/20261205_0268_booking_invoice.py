"""Retain exact booking invoice coverage for PO and Private/Cash bookings.

All existing booking allocations retain their IDs, values and source links.
New nullable source/revision columns also support an approved private offer
line, without creating a second schedule or modifying physical allocations.
"""
from alembic import op
import sqlalchemy as sa

revision = '20261205_0268_booking_invoice'
down_revision = '20261205_0267_invoice_links'
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout='5s'")
    table = 'customer_booking_invoice_allocations'
    op.add_column(table, sa.Column('delivery_request_offer_line_id', sa.BigInteger(), nullable=True))
    op.add_column(table, sa.Column('revoked_correction_id', sa.BigInteger(), nullable=True))
    op.create_foreign_key('fk_booking_invoice_request_offer_line', table,
        'delivery_request_offer_lines', ['delivery_request_offer_line_id'], ['id'], ondelete='RESTRICT')
    op.create_foreign_key('fk_booking_invoice_revoked_correction', table,
        'customer_delivery_connection_corrections', ['revoked_correction_id'], ['id'], ondelete='RESTRICT')
    op.alter_column(table, 'booking_id', existing_type=sa.BigInteger(), nullable=True)
    op.create_check_constraint('ck_customer_booking_invoice_source', table,
        '(booking_id IS NOT NULL) <> (delivery_request_offer_line_id IS NOT NULL)')
    # A corrected, inactive relationship remains in history. Its exact source
    # may later be connected again; uniqueness still protects every live pair.
    op.create_index('uq_customer_booking_invoice_active', table, ['booking_id', 'invoice_line_id'],
        unique=True, postgresql_where=sa.text('revoked_correction_id IS NULL'))
    op.create_index('uq_customer_request_invoice_active', table, ['delivery_request_offer_line_id', 'invoice_line_id'],
        unique=True, postgresql_where=sa.text('revoked_correction_id IS NULL'))
    op.drop_constraint('uq_customer_booking_invoice_allocation', table, type_='unique')
    op.create_index('ix_customer_booking_invoice_offer_line', table, ['delivery_request_offer_line_id', 'id'])
    op.create_index('ix_customer_booking_invoice_revoked', table, ['revoked_correction_id', 'id'])


def downgrade():
    raise RuntimeError('Booking invoice connections are retained business history. Use a reviewed forward migration.')
