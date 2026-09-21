"""Add Level support to the existing Location Master.

Revision ID: 20260911_0033
Revises: 20260911_0032

Legacy locations remain unchanged with level = NULL. New application-created
locations require a Level and are unique by Main Location + Rack + Level.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260911_0033"
down_revision: Union[str, Sequence[str], None] = "20260911_0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("locations", sa.Column("level", sa.String(length=80), nullable=True))
    op.drop_constraint("uq_locations_rack", "locations", type_="unique")
    op.create_check_constraint(
        "ck_locations_level_not_blank",
        "locations",
        "level IS NULL OR btrim(level) <> ''",
    )
    # Enforce the normalized operational identity in PostgreSQL itself while
    # deliberately excluding legacy NULL-level rows.
    op.execute(
        """
        CREATE UNIQUE INDEX uq_locations_main_rack_level
        ON locations (btrim(main_location), upper(btrim(rack)), upper(btrim(level)))
        WHERE level IS NOT NULL
        """
    )


def downgrade() -> None:
    op.drop_index("uq_locations_main_rack_level", table_name="locations")
    op.drop_constraint("ck_locations_level_not_blank", "locations", type_="check")
    op.drop_column("locations", "level")
    # This succeeds only when no post-upgrade duplicate Rack rows exist. Alembic
    # will abort transactionally rather than deleting or merging operational data.
    op.create_unique_constraint("uq_locations_rack", "locations", ["rack"])
