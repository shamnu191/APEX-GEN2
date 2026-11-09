"""responsive dashboard grid spans and flexible quick module preferences

Revision ID: 20261007_0080
Revises: 20261006_0079
Create Date: 2026-10-07

Additive UI-preference migration only. Existing dashboard layouts and quick-module
rows are preserved. No ERP business data or business relationships are changed.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261007_0080"
down_revision = "20261006_0079"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("quick_module_limit", sa.SmallInteger(), nullable=False, server_default="5"),
    )
    op.create_check_constraint(
        "ck_users_quick_module_limit",
        "users",
        "quick_module_limit BETWEEN 1 AND 500",
    )

    op.drop_constraint("ck_user_quick_modules_position", "user_quick_modules", type_="check")
    op.create_check_constraint(
        "ck_user_quick_modules_position",
        "user_quick_modules",
        "position BETWEEN 1 AND 500",
    )

    op.add_column(
        "user_dashboard_widgets",
        sa.Column("width_span", sa.SmallInteger(), nullable=True),
    )
    op.add_column(
        "user_dashboard_widgets",
        sa.Column("height_span", sa.SmallInteger(), nullable=True),
    )

    # Preserve the visual intent of existing SMALL / MEDIUM / LARGE / FULL layouts.
    op.execute(sa.text("""
        UPDATE user_dashboard_widgets
        SET width_span = CASE size_key
            WHEN 'SMALL' THEN 3
            WHEN 'MEDIUM' THEN 4
            WHEN 'LARGE' THEN 8
            WHEN 'FULL' THEN 12
            ELSE 4
        END,
        height_span = CASE size_key
            WHEN 'SMALL' THEN 3
            ELSE 8
        END
        WHERE width_span IS NULL OR height_span IS NULL
    """))

    op.alter_column("user_dashboard_widgets", "width_span", nullable=False, server_default="4")
    op.alter_column("user_dashboard_widgets", "height_span", nullable=False, server_default="8")
    op.create_check_constraint(
        "ck_user_dashboard_widgets_width_span",
        "user_dashboard_widgets",
        "width_span BETWEEN 1 AND 12",
    )
    op.create_check_constraint(
        "ck_user_dashboard_widgets_height_span",
        "user_dashboard_widgets",
        "height_span BETWEEN 2 AND 24",
    )


def downgrade() -> None:
    op.drop_constraint("ck_user_dashboard_widgets_height_span", "user_dashboard_widgets", type_="check")
    op.drop_constraint("ck_user_dashboard_widgets_width_span", "user_dashboard_widgets", type_="check")
    op.drop_column("user_dashboard_widgets", "height_span")
    op.drop_column("user_dashboard_widgets", "width_span")

    op.drop_constraint("ck_user_quick_modules_position", "user_quick_modules", type_="check")
    op.create_check_constraint(
        "ck_user_quick_modules_position",
        "user_quick_modules",
        "position BETWEEN 1 AND 5",
    )

    op.drop_constraint("ck_users_quick_module_limit", "users", type_="check")
    op.drop_column("users", "quick_module_limit")
