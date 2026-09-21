"""move new Delivery Requests to Operations lines and support partial active requests

Revision ID: 20260914_0052
Revises: 20260914_0051
"""
from alembic import op
import sqlalchemy as sa

revision = "20260914_0052"
down_revision = "20260914_0051"
branch_labels = None
depends_on = None


def upgrade():
    # Preserve the earlier Procurement-rooted columns/history, but new requests
    # are rooted in the normalized Operations Order / Operations Line entities.
    op.add_column("delivery_requests", sa.Column("operations_order_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_delivery_requests_operations_order_id_operations_orders",
        "delivery_requests", "operations_orders", ["operations_order_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_index(
        "ix_delivery_requests_operations_order_created",
        "delivery_requests", ["operations_order_id", "created_at", "id"], unique=False,
    )
    op.alter_column("delivery_requests", "source_order_id", existing_type=sa.BigInteger(), nullable=True)
    op.create_check_constraint(
        "ck_delivery_requests_has_source_root",
        "delivery_requests",
        "source_order_id IS NOT NULL OR operations_order_id IS NOT NULL",
    )

    op.add_column("delivery_request_lines", sa.Column("operations_entry_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_drq_lines_ops_entry_ops_lines",
        "delivery_request_lines", "operations_order_lines", ["operations_entry_id"], ["id"], ondelete="RESTRICT",
    )
    op.create_index(
        "ix_delivery_request_lines_operations_entry",
        "delivery_request_lines", ["operations_entry_id", "id"], unique=False,
    )
    op.create_index(
        "ix_delivery_request_lines_operations_entry_status",
        "delivery_request_lines", ["operations_entry_id", "status", "id"], unique=False,
    )
    op.create_unique_constraint(
        "uq_delivery_request_lines_request_operations_entry",
        "delivery_request_lines", ["delivery_request_id", "operations_entry_id"],
    )
    op.alter_column("delivery_request_lines", "source_order_line_id", existing_type=sa.BigInteger(), nullable=True)
    op.create_check_constraint(
        "ck_delivery_request_lines_has_source_line",
        "delivery_request_lines",
        "source_order_line_id IS NOT NULL OR operations_entry_id IS NOT NULL",
    )

    # The previous unique active-source-line index blocked all additional active
    # requests. Partial Delivery Requests require SUM(active requested_qty)
    # protection instead, serialized by Operations-line row locks.
    op.drop_index("uq_delivery_request_lines_active_source_line", table_name="delivery_request_lines")


def downgrade():
    # Downgrade is intentionally conservative. It is only safe to restore NOT
    # NULL legacy columns when no Operations-rooted Delivery Request exists.
    conn = op.get_bind()
    operations_count = conn.execute(sa.text(
        "SELECT COUNT(*) FROM delivery_requests WHERE operations_order_id IS NOT NULL"
    )).scalar_one()
    operations_line_count = conn.execute(sa.text(
        "SELECT COUNT(*) FROM delivery_request_lines WHERE operations_entry_id IS NOT NULL"
    )).scalar_one()
    if operations_count or operations_line_count:
        raise RuntimeError("Cannot downgrade 0052 while Operations-rooted Delivery Requests exist.")

    op.create_index(
        "uq_delivery_request_lines_active_source_line",
        "delivery_request_lines", ["source_order_line_id"], unique=True,
        postgresql_where=sa.text("status NOT IN ('COMPLETED','REJECTED','CANCELLED')"),
    )
    op.drop_constraint("ck_delivery_request_lines_has_source_line", "delivery_request_lines", type_="check")
    op.alter_column("delivery_request_lines", "source_order_line_id", existing_type=sa.BigInteger(), nullable=False)
    op.drop_constraint("uq_delivery_request_lines_request_operations_entry", "delivery_request_lines", type_="unique")
    op.drop_index("ix_delivery_request_lines_operations_entry_status", table_name="delivery_request_lines")
    op.drop_index("ix_delivery_request_lines_operations_entry", table_name="delivery_request_lines")
    op.drop_constraint(
        "fk_drq_lines_ops_entry_ops_lines",
        "delivery_request_lines", type_="foreignkey",
    )
    op.drop_column("delivery_request_lines", "operations_entry_id")

    op.drop_constraint("ck_delivery_requests_has_source_root", "delivery_requests", type_="check")
    op.alter_column("delivery_requests", "source_order_id", existing_type=sa.BigInteger(), nullable=False)
    op.drop_index("ix_delivery_requests_operations_order_created", table_name="delivery_requests")
    op.drop_constraint(
        "fk_delivery_requests_operations_order_id_operations_orders",
        "delivery_requests", type_="foreignkey",
    )
    op.drop_column("delivery_requests", "operations_order_id")
