"""Add normalized Operations Booking headers for one BK reference per submission.

Revision ID: 20260914_0049
Revises: 20260914_0048
Create Date: 2026-09-14
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260914_0049"
down_revision: Union[str, Sequence[str], None] = "20260914_0048"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "operations_booking_headers",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("booking_ref", sa.String(length=32), nullable=False),
        sa.Column("operations_order_id", sa.BigInteger(), sa.ForeignKey("operations_orders.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("remarks", sa.Text(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("booking_ref", name="uq_operations_booking_headers_ref"),
    )
    op.create_index(
        "ix_operations_booking_headers_order_created",
        "operations_booking_headers",
        ["operations_order_id", "created_at", "id"],
    )
    op.create_index(
        "ix_operations_booking_headers_created_id",
        "operations_booking_headers",
        ["created_at", "id"],
    )

    op.add_column("operations_bookings", sa.Column("booking_header_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_operations_bookings_header",
        "operations_bookings",
        "operations_booking_headers",
        ["booking_header_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index("ix_operations_bookings_header", "operations_bookings", ["booking_header_id"])

    # Existing bookings were one line per human Booking Ref. Create one header
    # for each existing line and preserve its exact BK reference/history.
    op.execute(
        """
        INSERT INTO operations_booking_headers(
            booking_ref, operations_order_id, remarks, created_by, created_at, updated_at
        )
        SELECT
            b.booking_ref,
            l.operations_order_id,
            b.remarks,
            b.created_by,
            b.created_at,
            b.updated_at
        FROM operations_bookings AS b
        JOIN operations_order_lines AS l ON l.id = b.operations_entry_id
        ORDER BY b.id
        """
    )
    op.execute(
        """
        UPDATE operations_bookings AS b
        SET booking_header_id = h.id
        FROM operations_booking_headers AS h
        WHERE h.booking_ref = b.booking_ref
        """
    )
    op.alter_column("operations_bookings", "booking_header_id", existing_type=sa.BigInteger(), nullable=False)

    # The shared human reference is now unique on the header, not on each line.
    # Keeping a cached copy on each line preserves all existing workflow code and
    # audit/report behavior while multiple line IDs can display the same BK ref.
    op.drop_constraint("uq_operations_bookings_ref", "operations_bookings", type_="unique")
    op.create_index("ix_operations_bookings_ref", "operations_bookings", ["booking_ref"])


def downgrade() -> None:
    # A post-upgrade multi-line Booking can legitimately contain duplicate BK refs
    # across line rows, which cannot fit the old unique-per-line architecture.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (
                SELECT booking_ref
                FROM operations_bookings
                GROUP BY booking_ref
                HAVING COUNT(*) > 1
            ) THEN
                RAISE EXCEPTION 'Cannot downgrade Booking Headers while multi-line Bookings share one BK reference.';
            END IF;
        END $$;
        """
    )
    op.drop_index("ix_operations_bookings_ref", table_name="operations_bookings")
    op.create_unique_constraint("uq_operations_bookings_ref", "operations_bookings", ["booking_ref"])
    op.drop_index("ix_operations_bookings_header", table_name="operations_bookings")
    op.drop_constraint("fk_operations_bookings_header", "operations_bookings", type_="foreignkey")
    op.drop_column("operations_bookings", "booking_header_id")
    op.drop_index("ix_operations_booking_headers_created_id", table_name="operations_booking_headers")
    op.drop_index("ix_operations_booking_headers_order_created", table_name="operations_booking_headers")
    op.drop_table("operations_booking_headers")
