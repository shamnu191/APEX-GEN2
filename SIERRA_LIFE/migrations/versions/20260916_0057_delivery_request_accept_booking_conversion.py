"""Delivery Request cancellation and atomic Warehouse hold to Booking conversion.

Revision ID: 20260916_0057
Revises: 20260916_0056
"""
from alembic import op
import sqlalchemy as sa

revision = "20260916_0057"
down_revision = "20260916_0056"
branch_labels = None
depends_on = None


def upgrade():
    # Requester cancellation metadata. Delivery Request status already uses a
    # flexible String column; no destructive status rewrite is required.
    op.add_column("delivery_requests", sa.Column("cancelled_by_user_id", sa.BigInteger(), nullable=True))
    op.add_column("delivery_requests", sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("delivery_requests", sa.Column("cancellation_reason", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_delivery_requests_cancelled_by_user",
        "delivery_requests", "users", ["cancelled_by_user_id"], ["id"], ondelete="SET NULL",
    )

    # Exact one-DRQ -> one Booking Header linkage and exact DRQ line -> Booking
    # line linkage. Human DRQ/BK references remain display-only identifiers.
    op.add_column("operations_booking_headers", sa.Column("source_delivery_request_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_ops_booking_headers_source_delivery_request",
        "operations_booking_headers", "delivery_requests", ["source_delivery_request_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_operations_booking_headers_source_delivery_request",
        "operations_booking_headers", ["source_delivery_request_id"],
    )
    op.create_index(
        "ix_operations_booking_headers_source_delivery_request",
        "operations_booking_headers", ["source_delivery_request_id", "id"], unique=False,
    )

    op.add_column("operations_bookings", sa.Column("source_delivery_request_line_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_operations_bookings_source_delivery_request_line",
        "operations_bookings", "delivery_request_lines", ["source_delivery_request_line_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_unique_constraint(
        "uq_operations_bookings_source_delivery_request_line",
        "operations_bookings", ["source_delivery_request_line_id"],
    )
    op.create_index(
        "ix_operations_bookings_source_delivery_request_line",
        "operations_bookings", ["source_delivery_request_line_id", "id"], unique=False,
    )

    # Accepted offers converted into canonical Booking allocations must stop
    # contributing a second Inventory hold. Historical ACCEPTED offers remain a
    # valid state so pre-upgrade data is preserved; new conversions use the
    # explicit CONVERTED_TO_BOOKING state. CANCELLED records permanent requester
    # cancellation history without inventing a Transfer Return.
    op.drop_constraint("ck_delivery_request_offers_status", "delivery_request_offers", type_="check")
    op.create_check_constraint(
        "ck_delivery_request_offers_status",
        "delivery_request_offers",
        "status IN ('AWAITING_RESPONSE','ACCEPTED','REJECTED','EXPIRED','CANCELLED','CONVERTED_TO_BOOKING')",
    )


def downgrade():
    # Refuse to erase meaning if the new workflow has already produced records
    # that the previous schema cannot represent safely.
    bind = op.get_bind()
    converted = bind.execute(sa.text(
        "SELECT 1 FROM delivery_request_offers WHERE status IN ('CANCELLED','CONVERTED_TO_BOOKING') LIMIT 1"
    )).first()
    linked = bind.execute(sa.text(
        "SELECT 1 FROM operations_booking_headers WHERE source_delivery_request_id IS NOT NULL LIMIT 1"
    )).first()
    cancelled = bind.execute(sa.text(
        "SELECT 1 FROM delivery_requests WHERE cancellation_reason IS NOT NULL OR cancelled_at IS NOT NULL LIMIT 1"
    )).first()
    if converted or linked or cancelled:
        raise RuntimeError(
            "Cannot downgrade 20260916_0057 after Delivery Request cancellation/Booking conversion history exists."
        )

    op.drop_constraint("ck_delivery_request_offers_status", "delivery_request_offers", type_="check")
    op.create_check_constraint(
        "ck_delivery_request_offers_status",
        "delivery_request_offers",
        "status IN ('AWAITING_RESPONSE','ACCEPTED','REJECTED','EXPIRED')",
    )

    op.drop_index("ix_operations_bookings_source_delivery_request_line", table_name="operations_bookings")
    op.drop_constraint("uq_operations_bookings_source_delivery_request_line", "operations_bookings", type_="unique")
    op.drop_constraint("fk_operations_bookings_source_delivery_request_line", "operations_bookings", type_="foreignkey")
    op.drop_column("operations_bookings", "source_delivery_request_line_id")

    op.drop_index("ix_operations_booking_headers_source_delivery_request", table_name="operations_booking_headers")
    op.drop_constraint("uq_operations_booking_headers_source_delivery_request", "operations_booking_headers", type_="unique")
    op.drop_constraint("fk_ops_booking_headers_source_delivery_request", "operations_booking_headers", type_="foreignkey")
    op.drop_column("operations_booking_headers", "source_delivery_request_id")

    op.drop_constraint("fk_delivery_requests_cancelled_by_user", "delivery_requests", type_="foreignkey")
    op.drop_column("delivery_requests", "cancellation_reason")
    op.drop_column("delivery_requests", "cancelled_at")
    op.drop_column("delivery_requests", "cancelled_by_user_id")
