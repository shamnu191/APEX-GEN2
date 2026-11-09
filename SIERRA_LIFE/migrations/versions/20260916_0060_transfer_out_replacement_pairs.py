"""normalize direct Transfer Out replacement pairs

Revision ID: 20260916_0060
Revises: 20260916_0059
"""
from alembic import op
import sqlalchemy as sa

revision = "20260916_0060"
down_revision = "20260916_0059"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("transfer_out_replacement_original_lines", sa.Column("replacement_item_id", sa.BigInteger(), nullable=True))
    op.add_column("transfer_out_replacement_original_lines", sa.Column("replacement_qty", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_tro_replacement_original_replacement_item", "transfer_out_replacement_original_lines", "items", ["replacement_item_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_tro_replacement_original_replacement_item", "transfer_out_replacement_original_lines", ["replacement_item_id"])
    op.create_check_constraint("ck_tro_replacement_pair_fields", "transfer_out_replacement_original_lines", "(replacement_item_id IS NULL AND replacement_qty IS NULL) OR (replacement_item_id IS NOT NULL AND replacement_qty IS NOT NULL AND replacement_qty > 0)")
    op.add_column("transfer_out_lines", sa.Column("replacement_pair_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_transfer_out_lines_replacement_pair", "transfer_out_lines", "transfer_out_replacement_original_lines", ["replacement_pair_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_transfer_out_lines_replacement_pair_id", "transfer_out_lines", ["replacement_pair_id"])


def downgrade():
    op.drop_index("ix_transfer_out_lines_replacement_pair_id", table_name="transfer_out_lines")
    op.drop_constraint("fk_transfer_out_lines_replacement_pair", "transfer_out_lines", type_="foreignkey")
    op.drop_column("transfer_out_lines", "replacement_pair_id")
    op.drop_constraint("ck_tro_replacement_pair_fields", "transfer_out_replacement_original_lines", type_="check")
    op.drop_index("ix_tro_replacement_original_replacement_item", table_name="transfer_out_replacement_original_lines")
    op.drop_constraint("fk_tro_replacement_original_replacement_item", "transfer_out_replacement_original_lines", type_="foreignkey")
    op.drop_column("transfer_out_replacement_original_lines", "replacement_qty")
    op.drop_column("transfer_out_replacement_original_lines", "replacement_item_id")
