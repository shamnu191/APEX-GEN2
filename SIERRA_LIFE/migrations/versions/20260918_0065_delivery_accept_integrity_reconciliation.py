"""reconcile legacy multi-replacement acceptance constraints by semantics

Revision ID: 20260918_0065
Revises: 20260918_0064
Create Date: 2026-09-18

This migration is intentionally narrow. It creates no table and no business
column. It reconciles schema drift left by older one-replacement builds where:

* a UNIQUE constraint/index still enforced one operations_batch_allocations row
  per operations_booking_id; or
* an old replacement identity CHECK still required a parent replacement_item_id
  for every REPLACEMENT booking; or
* replacement_item_id remained NOT NULL despite the normalized multi-item model.

The current approved model stores one original/business Booking row and one or
more physical allocation children, so those legacy rules are obsolete. All
other FK/UNIQUE/CHECK/NOT NULL protections remain untouched.
"""
from alembic import op
import sqlalchemy as sa

revision = "20260918_0065"
down_revision = "20260918_0064"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _drop_obsolete_one_allocation_uniques() -> list[str]:
    inspector = _inspector()
    dropped: list[str] = []

    # Drop UNIQUE constraints by their actual live names, but only when their
    # exact protected column set is operations_booking_id alone. That semantic
    # rule is incompatible with the approved one-business-booking -> many
    # physical fulfillment groups architecture.
    for row in inspector.get_unique_constraints("operations_batch_allocations"):
        columns = list(row.get("column_names") or [])
        name = row.get("name")
        if name and columns == ["operations_booking_id"]:
            op.drop_constraint(name, "operations_batch_allocations", type_="unique")
            dropped.append(name)

    # Some patch-era schemas may contain an independent UNIQUE index rather
    # than a pg_constraint. Drop only an exact single-column unique index and
    # never an index that duplicates a still-managed constraint.
    inspector = _inspector()
    for row in inspector.get_indexes("operations_batch_allocations"):
        name = row.get("name")
        columns = list(row.get("column_names") or [])
        duplicates_constraint = row.get("duplicates_constraint")
        if name and bool(row.get("unique")) and columns == ["operations_booking_id"] and not duplicates_constraint:
            op.drop_index(name, table_name="operations_batch_allocations")
            dropped.append(name)
    return dropped


def _reconcile_replacement_identity_check() -> list[str]:
    inspector = _inspector()
    dropped: list[str] = []
    for row in inspector.get_check_constraints("operations_bookings"):
        name = row.get("name")
        sqltext = str(row.get("sqltext") or "").lower()
        if name and "fulfillment_mode" in sqltext and "replacement_item_id" in sqltext:
            op.drop_constraint(name, "operations_bookings", type_="check")
            dropped.append(name)

    op.create_check_constraint(
        "ck_operations_bookings_replacement_identity",
        "operations_bookings",
        "(fulfillment_mode = 'NORMAL' AND replacement_item_id IS NULL) OR "
        "(fulfillment_mode = 'REPLACEMENT')",
    )
    return dropped


def _ensure_replacement_parent_nullable() -> bool:
    inspector = _inspector()
    columns = {row["name"]: row for row in inspector.get_columns("operations_bookings")}
    replacement = columns.get("replacement_item_id")
    if replacement is None:
        raise RuntimeError("operations_bookings.replacement_item_id is missing; migration chain is incomplete.")
    if not bool(replacement.get("nullable", True)):
        op.alter_column(
            "operations_bookings",
            "replacement_item_id",
            existing_type=sa.BigInteger(),
            nullable=True,
        )
        return True
    return False


def upgrade():
    dropped_unique = _drop_obsolete_one_allocation_uniques()
    dropped_checks = _reconcile_replacement_identity_check()
    nullable_changed = _ensure_replacement_parent_nullable()

    # Alembic console diagnostics intentionally expose the *actual live names*
    # discovered by PostgreSQL inspection. This makes schema drift auditable
    # without guessing names in application code.
    print(
        "[0065] Delivery Accept integrity reconciliation: "
        f"obsolete_one_allocation_unique={dropped_unique or 'none'}; "
        f"replacement_identity_checks_replaced={dropped_checks or 'none'}; "
        f"replacement_item_id_nullable_changed={nullable_changed}"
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
            "Cannot downgrade 20260918_0065 after multi-replacement Booking history exists."
        )

    inspector = _inspector()
    for row in inspector.get_check_constraints("operations_bookings"):
        name = row.get("name")
        sqltext = str(row.get("sqltext") or "").lower()
        if name and "fulfillment_mode" in sqltext and "replacement_item_id" in sqltext:
            op.drop_constraint(name, "operations_bookings", type_="check")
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
