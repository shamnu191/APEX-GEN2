"""Canonical PO Type master and nullable Operations line relationship.

Revision ID: 20261023_0094
Revises: 20261022_0093
No seeds, legacy Type conversion, quantity rewrite or Invoice duplication.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261023_0094"
down_revision = "20261022_0093"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "po_types",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("background_color", sa.String(7), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("updated_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("name = btrim(name) AND length(name) > 0", name="ck_po_types_name_trimmed"),
        sa.CheckConstraint("background_color ~ '^#[0-9A-F]{6}$'", name="ck_po_types_hex_color"),
    )
    op.create_index("uq_po_types_name_ci", "po_types", [sa.text("lower(name)")], unique=True)
    op.create_index("ix_po_types_active_name", "po_types", ["is_active", "name"])
    op.add_column("operations_order_lines", sa.Column("po_type_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_operations_lines_po_type", "operations_order_lines", "po_types", ["po_type_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_operations_lines_po_type", "operations_order_lines", ["po_type_id", "id"])


def downgrade():
    raise RuntimeError("Forward-only data-preserving migration. Automatic removal of PO Type history is not supported.")
