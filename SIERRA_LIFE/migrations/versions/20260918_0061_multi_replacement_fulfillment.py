"""allow multi-replacement fulfillment on existing normalized rows

Revision ID: 20260918_0061
Revises: 20260916_0060

This migration intentionally reuses the existing Transfer Out replacement rows,
Delivery Request offer/allocation rows, and Operations batch-allocation rows.
No duplicate replacement table is introduced.
"""
from alembic import op
import sqlalchemy as sa

revision = "20260918_0061"
down_revision = "20260916_0060"
branch_labels = None
depends_on = None


def _has_constraint(table_name: str, constraint_name: str, constraint_type: str) -> bool:
    """Return True only when the named PostgreSQL constraint really exists.

    Some long-lived ERP databases were upgraded through earlier patch builds where
    one or more logical constraints were absent even though the Alembic revision
    chain had advanced.  This migration must therefore tolerate that historical
    schema drift instead of failing on DROP CONSTRAINT.
    """
    inspector = sa.inspect(op.get_bind())
    if constraint_type == "check":
        rows = inspector.get_check_constraints(table_name)
    elif constraint_type == "unique":
        rows = inspector.get_unique_constraints(table_name)
    elif constraint_type == "foreignkey":
        rows = inspector.get_foreign_keys(table_name)
    else:
        raise ValueError(f"Unsupported constraint type: {constraint_type}")
    return any(row.get("name") == constraint_name for row in rows)


def _drop_constraint_if_exists(table_name: str, constraint_name: str, constraint_type: str) -> None:
    if _has_constraint(table_name, constraint_name, constraint_type):
        op.drop_constraint(constraint_name, table_name, type_=constraint_type)


def upgrade():
    # One original PO/reference line may now have more than one replacement pair.
    _drop_constraint_if_exists(
        "transfer_out_replacement_original_lines",
        "uq_tro_replacement_original_po_line",
        "unique",
    )

    # A Delivery Request offer line keeps one business quantity row while its
    # existing allocation children may span multiple physical Items. actual_item_id
    # remains a backward-compatible shortcut for single-item fulfillment and is
    # NULL for multi-item fulfillment.
    _drop_constraint_if_exists(
        "delivery_request_offer_lines",
        "ck_dr_offer_lines_disposition_values",
        "check",
    )
    op.create_check_constraint(
        "ck_dr_offer_lines_disposition_values",
        "delivery_request_offer_lines",
        "(disposition = 'STOCK_PROPOSED' AND original_qty_consumed > 0 "
        "AND actual_fulfillment_qty > 0 AND unable_remark IS NULL) OR "
        "(disposition = 'UNABLE_TO_SUPPLY' AND actual_item_id IS NULL "
        "AND proposed_qty = 0 AND original_qty_consumed = 0 "
        "AND actual_fulfillment_qty = 0 AND unable_remark IS NOT NULL "
        "AND length(trim(unable_remark)) > 0)",
    )

    # Reuse OperationsBatchAllocation as the normalized physical fulfillment
    # child. One Booking (business/original quantity) may own several allocation
    # groups, one per actual Item, each with its existing Batch/Location children.
    _drop_constraint_if_exists(
        "operations_batch_allocations",
        "uq_operations_batch_allocations_booking",
        "unique",
    )
    _drop_constraint_if_exists(
        "operations_bookings",
        "ck_operations_bookings_replacement_identity",
        "check",
    )
    op.create_check_constraint(
        "ck_operations_bookings_replacement_identity",
        "operations_bookings",
        "(fulfillment_mode = 'NORMAL' AND replacement_item_id IS NULL) OR "
        "(fulfillment_mode = 'REPLACEMENT')",
    )


def downgrade():
    bind = op.get_bind()

    duplicate_tro = bind.execute(sa.text(
        "SELECT 1 FROM transfer_out_replacement_original_lines "
        "WHERE purchase_order_line_id IS NOT NULL "
        "GROUP BY transfer_out_id, purchase_order_line_id HAVING count(*) > 1 LIMIT 1"
    )).first()
    multi_offer = bind.execute(sa.text(
        "SELECT 1 FROM delivery_request_offer_lines l "
        "WHERE l.disposition = 'STOCK_PROPOSED' AND l.actual_item_id IS NULL LIMIT 1"
    )).first()
    multi_booking = bind.execute(sa.text(
        "SELECT 1 FROM operations_batch_allocations "
        "GROUP BY operations_booking_id HAVING count(*) > 1 LIMIT 1"
    )).first()
    nullable_replacement_identity = bind.execute(sa.text(
        "SELECT 1 FROM operations_bookings "
        "WHERE fulfillment_mode = 'REPLACEMENT' AND replacement_item_id IS NULL LIMIT 1"
    )).first()
    if duplicate_tro or multi_offer or multi_booking or nullable_replacement_identity:
        raise RuntimeError(
            "Cannot downgrade 20260918_0061 after multi-replacement fulfillment history exists."
        )

    _drop_constraint_if_exists(
        "operations_bookings",
        "ck_operations_bookings_replacement_identity",
        "check",
    )
    op.create_check_constraint(
        "ck_operations_bookings_replacement_identity",
        "operations_bookings",
        "(fulfillment_mode = 'NORMAL' AND replacement_item_id IS NULL) OR "
        "(fulfillment_mode = 'REPLACEMENT' AND replacement_item_id IS NOT NULL)",
    )
    op.create_unique_constraint(
        "uq_operations_batch_allocations_booking",
        "operations_batch_allocations",
        ["operations_booking_id"],
    )

    _drop_constraint_if_exists(
        "delivery_request_offer_lines",
        "ck_dr_offer_lines_disposition_values",
        "check",
    )
    op.create_check_constraint(
        "ck_dr_offer_lines_disposition_values",
        "delivery_request_offer_lines",
        "(disposition = 'STOCK_PROPOSED' AND actual_item_id IS NOT NULL "
        "AND original_qty_consumed > 0 AND actual_fulfillment_qty > 0 "
        "AND unable_remark IS NULL) OR "
        "(disposition = 'UNABLE_TO_SUPPLY' AND actual_item_id IS NULL "
        "AND proposed_qty = 0 AND original_qty_consumed = 0 "
        "AND actual_fulfillment_qty = 0 AND unable_remark IS NOT NULL "
        "AND length(trim(unable_remark)) > 0)",
    )
    op.create_unique_constraint(
        "uq_tro_replacement_original_po_line",
        "transfer_out_replacement_original_lines",
        ["transfer_out_id", "purchase_order_line_id"],
    )
