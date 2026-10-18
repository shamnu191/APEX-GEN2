"""Shipment comments with soft deletion and canonical BIGINT lineage.

Revision ID: 20261018_0087
Revises: 20261016_0086
"""
from alembic import op
import sqlalchemy as sa

revision = "20261018_0087"
down_revision = "20261016_0086"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table(
        "shipment_comments",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("shipment_id", sa.BigInteger(), sa.ForeignKey("shipments.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("comment_text", sa.Text(), nullable=False),
        sa.Column("created_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_deleted", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("deleted_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delete_reason", sa.Text(), nullable=True),
        sa.CheckConstraint("length(btrim(comment_text)) > 0", name="ck_shipment_comments_nonempty"),
    )
    op.create_index("ix_shipment_comments_shipment_created", "shipment_comments", ["shipment_id", "created_at", "id"])

def downgrade():
    op.drop_index("ix_shipment_comments_shipment_created", table_name="shipment_comments")
    op.drop_table("shipment_comments")
