"""Add normalized Hospital Master and Hospital Item Codes. No existing business data changed.
Revision ID: 20261020_0089
Revises: 20261019_0088
"""
from alembic import op
import sqlalchemy as sa
revision = "20261020_0089"
down_revision = "20261019_0088"
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("hospitals",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("name", sa.String(300), nullable=False),
        sa.Column("name_key", sa.String(300), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("updated_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("name_key", name="uq_hospitals_name_key"))
    op.create_index("ix_hospitals_active_name", "hospitals", ["is_active", "name"])
    op.create_table("hospital_item_codes",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("hospital_id", sa.BigInteger(), sa.ForeignKey("hospitals.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("item_id", sa.BigInteger(), sa.ForeignKey("items.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("hospital_code", sa.String(255), nullable=False),
        sa.Column("created_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("updated_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("hospital_id", "item_id", name="uq_hospital_item_code_pair"))
    op.create_index("ix_hospital_item_codes_hospital_id", "hospital_item_codes", ["hospital_id"])
    op.create_index("ix_hospital_item_codes_item", "hospital_item_codes", ["item_id"])
    op.create_index("ix_hospital_item_codes_code", "hospital_item_codes", ["hospital_code"])

def downgrade():
    op.drop_index("ix_hospital_item_codes_code", table_name="hospital_item_codes")
    op.drop_index("ix_hospital_item_codes_item", table_name="hospital_item_codes")
    op.drop_index("ix_hospital_item_codes_hospital_id", table_name="hospital_item_codes")
    op.drop_table("hospital_item_codes")
    op.drop_index("ix_hospitals_active_name", table_name="hospitals")
    op.drop_table("hospitals")
