"""Allow Expired or Damaged Transfer Out destination.

Revision ID: 20260912_0039
Revises: 20260911_0038
Create Date: 2026-09-12

Small normalized schema extension only. Existing Transfer Out rows are untouched.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260912_0039"
down_revision: Union[str, Sequence[str], None] = "20260911_0038"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_transfer_outs_destination_type", "transfer_outs", type_="check")
    op.drop_constraint("ck_transfer_outs_destination_name_not_blank", "transfer_outs", type_="check")
    op.alter_column("transfer_outs", "destination_name", existing_type=sa.String(length=255), nullable=True)
    op.create_check_constraint(
        "ck_transfer_outs_destination_type",
        "transfer_outs",
        "destination_type IN ('Customer','Hospital','Branch','Other Warehouse','Other','Expired or Damaged')",
    )
    op.create_check_constraint(
        "ck_transfer_outs_destination_name_not_blank",
        "transfer_outs",
        "destination_type = 'Expired or Damaged' OR (destination_name IS NOT NULL AND btrim(destination_name) <> '')",
    )


def downgrade() -> None:
    # The pre-0039 schema cannot represent the special destination type. Preserve
    # existing rows by mapping it back to the generic Other destination while
    # retaining the user-facing meaning in destination_name before restoring the
    # old NOT NULL/check constraints.
    op.drop_constraint("ck_transfer_outs_destination_name_not_blank", "transfer_outs", type_="check")
    op.drop_constraint("ck_transfer_outs_destination_type", "transfer_outs", type_="check")
    op.execute(
        "UPDATE transfer_outs "
        "SET destination_type = 'Other', destination_name = 'Expired or Damaged' "
        "WHERE destination_type = 'Expired or Damaged'"
    )
    op.execute("UPDATE transfer_outs SET destination_name = destination_type WHERE destination_name IS NULL")
    op.alter_column("transfer_outs", "destination_name", existing_type=sa.String(length=255), nullable=False)
    op.create_check_constraint(
        "ck_transfer_outs_destination_type",
        "transfer_outs",
        "destination_type IN ('Customer','Hospital','Branch','Other Warehouse','Other')",
    )
    op.create_check_constraint(
        "ck_transfer_outs_destination_name_not_blank",
        "transfer_outs",
        "btrim(destination_name) <> ''",
    )
