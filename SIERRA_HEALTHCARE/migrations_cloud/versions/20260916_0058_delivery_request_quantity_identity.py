"""Delivery Request unable response and replacement quantity identities.

Revision ID: 20260916_0058
Revises: 20260916_0057
"""
from alembic import op
import sqlalchemy as sa

revision = "20260916_0058"
down_revision = "20260916_0057"
branch_labels = None
depends_on = None


def upgrade():
    # Pure Unable-to-Supply responses do not have a timed stock hold.
    op.alter_column("delivery_request_offers", "expires_at", existing_type=sa.DateTime(timezone=True), nullable=True)
    op.drop_constraint("ck_delivery_request_offers_status", "delivery_request_offers", type_="check")
    op.create_check_constraint(
        "ck_delivery_request_offers_status",
        "delivery_request_offers",
        "status IN ('AWAITING_RESPONSE','ACCEPTED','REJECTED','EXPIRED','CANCELLED','CONVERTED_TO_BOOKING','UNABLE_TO_SUPPLY')",
    )

    # Persist both quantity identities and the Unable-to-Supply decision as typed
    # normalized fields. proposed_qty remains the historical/reporting alias for
    # original_qty_consumed so existing quantity reports keep a single business
    # quantity truth.
    op.add_column(
        "delivery_request_offer_lines",
        sa.Column("disposition", sa.String(length=24), nullable=False, server_default="STOCK_PROPOSED"),
    )
    op.add_column(
        "delivery_request_offer_lines",
        sa.Column("original_qty_consumed", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column(
        "delivery_request_offer_lines",
        sa.Column("actual_fulfillment_qty", sa.BigInteger(), nullable=False, server_default="0"),
    )
    op.add_column("delivery_request_offer_lines", sa.Column("unable_remark", sa.Text(), nullable=True))
    op.execute(sa.text(
        "UPDATE delivery_request_offer_lines "
        "SET original_qty_consumed = proposed_qty, actual_fulfillment_qty = proposed_qty "
        "WHERE disposition = 'STOCK_PROPOSED'"
    ))
    op.alter_column(
        "delivery_request_offer_lines",
        "actual_item_id",
        existing_type=sa.BigInteger(),
        nullable=True,
    )
    op.drop_constraint("ck_dr_offer_lines_qty_positive", "delivery_request_offer_lines", type_="check")
    op.create_check_constraint("ck_dr_offer_lines_qty_nonnegative", "delivery_request_offer_lines", "proposed_qty >= 0")
    op.create_check_constraint("ck_dr_offer_lines_original_qty_nonnegative", "delivery_request_offer_lines", "original_qty_consumed >= 0")
    op.create_check_constraint("ck_dr_offer_lines_actual_qty_nonnegative", "delivery_request_offer_lines", "actual_fulfillment_qty >= 0")
    op.create_check_constraint("ck_dr_offer_lines_qty_identity", "delivery_request_offer_lines", "proposed_qty = original_qty_consumed")
    op.create_check_constraint(
        "ck_dr_offer_lines_disposition",
        "delivery_request_offer_lines",
        "disposition IN ('STOCK_PROPOSED','UNABLE_TO_SUPPLY')",
    )
    op.create_check_constraint(
        "ck_dr_offer_lines_disposition_values",
        "delivery_request_offer_lines",
        "(disposition = 'STOCK_PROPOSED' AND actual_item_id IS NOT NULL AND original_qty_consumed > 0 "
        "AND actual_fulfillment_qty > 0 AND unable_remark IS NULL) OR "
        "(disposition = 'UNABLE_TO_SUPPLY' AND actual_item_id IS NULL AND proposed_qty = 0 "
        "AND original_qty_consumed = 0 AND actual_fulfillment_qty = 0 "
        "AND unable_remark IS NOT NULL AND length(trim(unable_remark)) > 0)",
    )
    op.create_index("ix_dr_offer_lines_disposition", "delivery_request_offer_lines", ["disposition", "id"], unique=False)

    # Booking business quantity remains booked_qty. Physical actual-item quantity
    # is separately persisted so replacement stock may be lower or higher.
    op.add_column("operations_bookings", sa.Column("actual_fulfillment_qty", sa.BigInteger(), nullable=True))
    op.execute(sa.text("UPDATE operations_bookings SET actual_fulfillment_qty = booked_qty WHERE actual_fulfillment_qty IS NULL"))
    op.alter_column("operations_bookings", "actual_fulfillment_qty", existing_type=sa.BigInteger(), nullable=False)
    op.create_check_constraint(
        "ck_operations_bookings_actual_fulfillment_qty_positive",
        "operations_bookings",
        "actual_fulfillment_qty > 0",
    )


def downgrade():
    bind = op.get_bind()
    incompatible = bind.execute(sa.text(
        "SELECT 1 FROM delivery_request_offer_lines "
        "WHERE disposition = 'UNABLE_TO_SUPPLY' OR actual_fulfillment_qty <> original_qty_consumed LIMIT 1"
    )).first()
    booking_split = bind.execute(sa.text(
        "SELECT 1 FROM operations_bookings WHERE actual_fulfillment_qty <> booked_qty LIMIT 1"
    )).first()
    pure_unavailable = bind.execute(sa.text(
        "SELECT 1 FROM delivery_request_offers WHERE status = 'UNABLE_TO_SUPPLY' OR expires_at IS NULL LIMIT 1"
    )).first()
    if incompatible or booking_split or pure_unavailable:
        raise RuntimeError(
            "Cannot downgrade 20260916_0058 after Unable-to-Supply or split replacement quantity history exists."
        )

    op.drop_constraint("ck_operations_bookings_actual_fulfillment_qty_positive", "operations_bookings", type_="check")
    op.drop_column("operations_bookings", "actual_fulfillment_qty")

    op.drop_index("ix_dr_offer_lines_disposition", table_name="delivery_request_offer_lines")
    op.drop_constraint("ck_dr_offer_lines_disposition_values", "delivery_request_offer_lines", type_="check")
    op.drop_constraint("ck_dr_offer_lines_disposition", "delivery_request_offer_lines", type_="check")
    op.drop_constraint("ck_dr_offer_lines_qty_identity", "delivery_request_offer_lines", type_="check")
    op.drop_constraint("ck_dr_offer_lines_actual_qty_nonnegative", "delivery_request_offer_lines", type_="check")
    op.drop_constraint("ck_dr_offer_lines_original_qty_nonnegative", "delivery_request_offer_lines", type_="check")
    op.drop_constraint("ck_dr_offer_lines_qty_nonnegative", "delivery_request_offer_lines", type_="check")
    op.create_check_constraint("ck_dr_offer_lines_qty_positive", "delivery_request_offer_lines", "proposed_qty > 0")
    op.alter_column(
        "delivery_request_offer_lines",
        "actual_item_id",
        existing_type=sa.BigInteger(),
        nullable=False,
    )
    op.drop_column("delivery_request_offer_lines", "unable_remark")
    op.drop_column("delivery_request_offer_lines", "actual_fulfillment_qty")
    op.drop_column("delivery_request_offer_lines", "original_qty_consumed")
    op.drop_column("delivery_request_offer_lines", "disposition")

    op.drop_constraint("ck_delivery_request_offers_status", "delivery_request_offers", type_="check")
    op.create_check_constraint(
        "ck_delivery_request_offers_status",
        "delivery_request_offers",
        "status IN ('AWAITING_RESPONSE','ACCEPTED','REJECTED','EXPIRED','CANCELLED','CONVERTED_TO_BOOKING')",
    )
    op.alter_column("delivery_request_offers", "expires_at", existing_type=sa.DateTime(timezone=True), nullable=False)
