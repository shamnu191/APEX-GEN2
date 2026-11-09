"""Private/Cash requests no longer persist a sales-side fulfillment mode.

Revision ID: 20261015_0084
Revises: 20261013_0083
Create Date: 2026-10-15

Additive compatibility change only: PO Delivery retains ORIGINAL_ONLY /
REPLACEMENT_ALLOWED exactly as before. Existing PRIVATE rows are normalized to
NULL request_mode so the request type itself is authoritative.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261015_0084"
down_revision = "20261013_0083"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_delivery_requests_request_mode", "delivery_requests", type_="check")
    op.alter_column(
        "delivery_requests",
        "request_mode",
        existing_type=sa.String(length=32),
        nullable=True,
        server_default=None,
    )
    op.execute(sa.text("UPDATE delivery_requests SET request_mode = NULL WHERE request_type = 'PRIVATE'"))
    op.create_check_constraint(
        "ck_delivery_requests_request_mode",
        "delivery_requests",
        "(request_type = 'PRIVATE' AND request_mode IS NULL) OR "
        "(request_type <> 'PRIVATE' AND request_mode IN ('ORIGINAL_ONLY','REPLACEMENT_ALLOWED'))",
    )


def downgrade() -> None:
    op.drop_constraint("ck_delivery_requests_request_mode", "delivery_requests", type_="check")
    op.execute(sa.text(
        "UPDATE delivery_requests SET request_mode = 'ORIGINAL_ONLY' WHERE request_mode IS NULL"
    ))
    op.alter_column(
        "delivery_requests",
        "request_mode",
        existing_type=sa.String(length=32),
        nullable=False,
        server_default=sa.text("'ORIGINAL_ONLY'"),
    )
    op.create_check_constraint(
        "ck_delivery_requests_request_mode",
        "delivery_requests",
        "request_mode IN ('ORIGINAL_ONLY','REPLACEMENT_ALLOWED')",
    )
