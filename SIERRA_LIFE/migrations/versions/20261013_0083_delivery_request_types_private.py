"""delivery request type and private no-PO lineage

Revision ID: 20261013_0083
Revises: 20261013_0082
Create Date: 2026-10-13

Additive Delivery Request metadata only. Existing DRQ rows are preserved and
backfilled as PO_DELIVERY. Private requests reuse the canonical Delivery Request
header/line tables and may legitimately have no PO/Operations source line.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261013_0083"
down_revision = "20261013_0082"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "delivery_requests",
        sa.Column("request_type", sa.String(length=24), nullable=False, server_default="PO_DELIVERY"),
    )
    op.create_check_constraint(
        "ck_delivery_requests_request_type",
        "delivery_requests",
        "request_type IN ('PO_DELIVERY','PRIVATE','CELIAC')",
    )
    op.create_check_constraint(
        "ck_delivery_requests_private_no_order_root",
        "delivery_requests",
        "request_type <> 'PRIVATE' OR (source_order_id IS NULL AND operations_order_id IS NULL)",
    )
    op.create_index(
        "ix_delivery_requests_type_created",
        "delivery_requests",
        ["request_type", "created_at", "id"],
    )
    # The old line constraint required PO/Operations lineage on every line.
    # PRIVATE lines intentionally use only canonical item_id + requested_qty.
    op.drop_constraint(
        "ck_delivery_request_lines_has_source_line",
        "delivery_request_lines",
        type_="check",
    )


def downgrade() -> None:
    bind = op.get_bind()
    private_count = bind.execute(sa.text(
        "SELECT COUNT(*) FROM delivery_requests WHERE request_type <> 'PO_DELIVERY'"
    )).scalar_one()
    if int(private_count or 0) > 0:
        raise RuntimeError("Cannot downgrade 0083 while non-PO Delivery Requests exist.")
    orphan_count = bind.execute(sa.text(
        "SELECT COUNT(*) FROM delivery_request_lines WHERE source_order_line_id IS NULL AND operations_entry_id IS NULL"
    )).scalar_one()
    if int(orphan_count or 0) > 0:
        raise RuntimeError("Cannot downgrade 0083 while no-source Delivery Request lines exist.")
    op.create_check_constraint(
        "ck_delivery_request_lines_has_source_line",
        "delivery_request_lines",
        "source_order_line_id IS NOT NULL OR operations_entry_id IS NOT NULL",
    )
    op.drop_index("ix_delivery_requests_type_created", table_name="delivery_requests")
    op.drop_constraint("ck_delivery_requests_private_no_order_root", "delivery_requests", type_="check")
    op.drop_constraint("ck_delivery_requests_request_type", "delivery_requests", type_="check")
    op.drop_column("delivery_requests", "request_type")
