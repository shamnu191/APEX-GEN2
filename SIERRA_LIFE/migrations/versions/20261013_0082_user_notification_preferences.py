"""per-user notification channels and independent email delivery

Revision ID: 20261013_0082
Revises: 20261007_0081
Create Date: 2026-10-13

Additive communication-preference metadata only. Existing Notifications,
email deliveries, OAuth connections and business rows remain preserved.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261013_0082"
down_revision = "20261007_0081"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_notification_preferences",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("module_key", sa.String(length=40), nullable=False),
        sa.Column("system_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("email_enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("user_id", "module_key", name="uq_user_notification_preferences_user_module"),
    )

    op.add_column("notification_email_deliveries", sa.Column("event_key", sa.String(length=180), nullable=True))
    op.execute(sa.text("""
        UPDATE notification_email_deliveries AS d
        SET event_key = n.event_key
        FROM notifications AS n
        WHERE n.id = d.notification_id AND d.event_key IS NULL
    """))
    op.alter_column("notification_email_deliveries", "event_key", nullable=False)
    op.alter_column("notification_email_deliveries", "notification_id", existing_type=sa.BigInteger(), nullable=True)
    op.create_unique_constraint(
        "uq_notification_email_deliveries_recipient_event",
        "notification_email_deliveries",
        ["recipient_user_id", "event_key"],
    )


def downgrade() -> None:
    # Email-only rows have no Notification parent and cannot exist under the old
    # 0081 schema. Refuse silent data loss if such rows are present.
    bind = op.get_bind()
    email_only = bind.execute(sa.text(
        "SELECT COUNT(*) FROM notification_email_deliveries WHERE notification_id IS NULL"
    )).scalar_one()
    if int(email_only or 0) > 0:
        raise RuntimeError("Cannot downgrade 0082 while email-only delivery rows exist.")
    op.drop_constraint(
        "uq_notification_email_deliveries_recipient_event",
        "notification_email_deliveries",
        type_="unique",
    )
    op.alter_column("notification_email_deliveries", "notification_id", existing_type=sa.BigInteger(), nullable=False)
    op.drop_column("notification_email_deliveries", "event_key")
    op.drop_table("user_notification_preferences")
