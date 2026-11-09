"""reconcile Phase 1 multi-replacement acceptance constraints

Revision ID: 20260918_0064
Revises: 20260918_0063

Some long-lived databases passed through earlier Phase 1 patch builds where the
Alembic revision chain and the Operations acceptance constraints could drift.
Multi-replacement acceptance requires:

* a REPLACEMENT booking may have a NULL ``replacement_item_id`` when the actual
  fulfillment is represented by more than one normalized allocation child; and
* one business booking may own multiple ``operations_batch_allocations`` rows,
  one per physical fulfillment Item.

This migration creates no table/column and changes no data.  It only reconciles
those two legacy constraints to the already-authoritative Phase 1 model.
"""
from alembic import op
import sqlalchemy as sa

revision = "20260918_0064"
down_revision = "20260918_0063"
branch_labels = None
depends_on = None


def upgrade():
    # PostgreSQL-only project.  IF EXISTS makes this safe on databases where the
    # corrected 0061 migration already removed the legacy single-allocation rule.
    op.execute(sa.text(
        "ALTER TABLE operations_batch_allocations "
        "DROP CONSTRAINT IF EXISTS uq_operations_batch_allocations_booking"
    ))

    # Recreate the fulfillment-identity check in its Phase 1 multi-replacement
    # form.  A single-item replacement may still store replacement_item_id; a
    # multi-item replacement deliberately stores NULL and uses normalized child
    # allocation rows as the actual physical identities.
    op.execute(sa.text(
        "ALTER TABLE operations_bookings "
        "DROP CONSTRAINT IF EXISTS ck_operations_bookings_replacement_identity"
    ))
    op.create_check_constraint(
        "ck_operations_bookings_replacement_identity",
        "operations_bookings",
        "(fulfillment_mode = 'NORMAL' AND replacement_item_id IS NULL) OR "
        "(fulfillment_mode = 'REPLACEMENT')",
    )


def downgrade():
    bind = op.get_bind()
    multi_booking = bind.execute(sa.text(
        "SELECT 1 FROM operations_batch_allocations "
        "GROUP BY operations_booking_id HAVING count(*) > 1 LIMIT 1"
    )).first()
    nullable_multi_identity = bind.execute(sa.text(
        "SELECT 1 FROM operations_bookings "
        "WHERE fulfillment_mode = 'REPLACEMENT' AND replacement_item_id IS NULL LIMIT 1"
    )).first()
    if multi_booking or nullable_multi_identity:
        raise RuntimeError(
            "Cannot downgrade 20260918_0064 after multi-replacement Booking history exists."
        )

    op.execute(sa.text(
        "ALTER TABLE operations_bookings "
        "DROP CONSTRAINT IF EXISTS ck_operations_bookings_replacement_identity"
    ))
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
