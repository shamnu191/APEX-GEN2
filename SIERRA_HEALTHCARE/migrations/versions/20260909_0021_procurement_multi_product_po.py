"""procurement multi-product PO and line-level supplier review

Revision ID: 20260909_0021
Revises: 20260909_0020
Create Date: 2026-09-09
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260909_0021"
down_revision: Union[str, Sequence[str], None] = "20260909_0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "supplier_response_lines",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("supplier_response_id", sa.BigInteger(), nullable=False),
        sa.Column("purchase_order_line_id", sa.BigInteger(), nullable=False),
        sa.Column("ordered_qty", sa.BigInteger(), nullable=False),
        sa.Column("approved_qty", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("ordered_qty > 0", name="ck_supplier_response_lines_ordered_positive"),
        sa.CheckConstraint("approved_qty >= 0", name="ck_supplier_response_lines_approved_nonnegative"),
        sa.CheckConstraint("approved_qty <= ordered_qty", name="ck_supplier_response_lines_approved_within_ordered"),
        sa.ForeignKeyConstraint(["supplier_response_id"], ["supplier_responses.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["purchase_order_line_id"], ["purchase_order_lines.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("supplier_response_id", "purchase_order_line_id", name="uq_supplier_response_lines_response_po_line"),
    )
    op.create_index("ix_supplier_response_lines_response_id", "supplier_response_lines", ["supplier_response_id"], unique=False)
    op.create_index("ix_supplier_response_lines_po_line_id", "supplier_response_lines", ["purchase_order_line_id"], unique=False)

    op.add_column("purchase_order_cancellation_requests", sa.Column("purchase_order_line_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_po_cancellation_requests_line_id",
        "purchase_order_cancellation_requests",
        "purchase_order_lines",
        ["purchase_order_line_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_index("ix_po_cancellation_requests_line_created", "purchase_order_cancellation_requests", ["purchase_order_line_id", "created_at"], unique=False)

    op.add_column("purchase_order_cancellation_actions", sa.Column("purchase_order_line_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_po_cancellation_actions_line_id",
        "purchase_order_cancellation_actions",
        "purchase_order_lines",
        ["purchase_order_line_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_index("ix_po_cancellation_actions_line_created", "purchase_order_cancellation_actions", ["purchase_order_line_id", "created_at"], unique=False)

    # Existing Supplier Review data is from the single-product era. Preserve it by
    # attaching each response to that PO's first/only line. This is deterministic
    # for all historical records created before multi-product PO creation existed.
    op.execute(
        "INSERT INTO supplier_response_lines "
        "(supplier_response_id, purchase_order_line_id, ordered_qty, approved_qty, created_at, updated_at) "
        "SELECT sr.id, pol.id, sr.ordered_qty, sr.approved_qty, sr.recorded_at, sr.updated_at "
        "FROM supplier_responses sr "
        "JOIN LATERAL (SELECT id FROM purchase_order_lines WHERE purchase_order_id=sr.purchase_order_id ORDER BY id LIMIT 1) pol ON TRUE"
    )

    # Existing PCR/PCA rows also predate multi-line POs. Backfill only where the PO
    # has exactly one line; nullable FKs retain any unusual legacy history safely.
    op.execute(
        "UPDATE purchase_order_cancellation_requests r SET purchase_order_line_id=x.line_id "
        "FROM (SELECT purchase_order_id, MIN(id) AS line_id FROM purchase_order_lines GROUP BY purchase_order_id HAVING COUNT(*)=1) x "
        "WHERE r.purchase_order_id=x.purchase_order_id AND r.purchase_order_line_id IS NULL"
    )
    op.execute(
        "UPDATE purchase_order_cancellation_actions a SET purchase_order_line_id=r.purchase_order_line_id "
        "FROM purchase_order_cancellation_requests r "
        "WHERE a.cancellation_request_id=r.id AND a.purchase_order_line_id IS NULL AND r.purchase_order_line_id IS NOT NULL"
    )
    op.execute(
        "UPDATE purchase_order_cancellation_actions a SET purchase_order_line_id=x.line_id "
        "FROM (SELECT purchase_order_id, MIN(id) AS line_id FROM purchase_order_lines GROUP BY purchase_order_id HAVING COUNT(*)=1) x "
        "WHERE a.purchase_order_id=x.purchase_order_id AND a.purchase_order_line_id IS NULL"
    )


def downgrade() -> None:
    op.drop_index("ix_po_cancellation_actions_line_created", table_name="purchase_order_cancellation_actions")
    op.drop_constraint("fk_po_cancellation_actions_line_id", "purchase_order_cancellation_actions", type_="foreignkey")
    op.drop_column("purchase_order_cancellation_actions", "purchase_order_line_id")

    op.drop_index("ix_po_cancellation_requests_line_created", table_name="purchase_order_cancellation_requests")
    op.drop_constraint("fk_po_cancellation_requests_line_id", "purchase_order_cancellation_requests", type_="foreignkey")
    op.drop_column("purchase_order_cancellation_requests", "purchase_order_line_id")

    op.drop_index("ix_supplier_response_lines_po_line_id", table_name="supplier_response_lines")
    op.drop_index("ix_supplier_response_lines_response_id", table_name="supplier_response_lines")
    op.drop_table("supplier_response_lines")
