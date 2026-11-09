"""central business-event email outbox and notification sender flag

Revision ID: 20261007_0081
Revises: 20261007_0080
Create Date: 2026-10-07

Additive communication metadata only. Existing Notifications, OAuth connections,
Users and business-module rows remain intact.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261007_0081"
down_revision = "20261007_0080"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "user_email_connections",
        sa.Column("is_notification_sender", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index(
        "uq_user_email_connections_notification_sender",
        "user_email_connections",
        ["is_notification_sender"],
        unique=True,
        postgresql_where=sa.text("is_notification_sender = true"),
    )

    op.create_table(
        "notification_email_deliveries",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("notification_id", sa.BigInteger(), sa.ForeignKey("notifications.id", ondelete="CASCADE"), nullable=False),
        sa.Column("recipient_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("actor_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("sender_connection_id", sa.BigInteger(), sa.ForeignKey("user_email_connections.id", ondelete="SET NULL"), nullable=True),
        sa.Column("event_code", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("text_body", sa.Text(), nullable=False),
        sa.Column("html_body", sa.Text(), nullable=False),
        sa.Column("deep_link_url", sa.String(length=1000), nullable=True),
        sa.Column("last_error_code", sa.String(length=80), nullable=True),
        sa.Column("last_error_summary", sa.String(length=1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.UniqueConstraint("notification_id", name="uq_notification_email_deliveries_notification"),
        sa.CheckConstraint(
            "status IN ('PENDING','SENDING','SENT','FAILED_RETRYABLE','FAILED_PERMANENT','NO_EMAIL')",
            name="ck_notification_email_deliveries_status",
        ),
    )
    op.create_index("ix_notification_email_deliveries_status_due", "notification_email_deliveries", ["status", "next_attempt_at", "id"])
    op.create_index("ix_notification_email_deliveries_recipient_created", "notification_email_deliveries", ["recipient_user_id", "created_at", "id"])
    op.create_index("ix_notification_email_deliveries_event_created", "notification_email_deliveries", ["event_code", "created_at", "id"])


def downgrade() -> None:
    op.drop_index("ix_notification_email_deliveries_event_created", table_name="notification_email_deliveries")
    op.drop_index("ix_notification_email_deliveries_recipient_created", table_name="notification_email_deliveries")
    op.drop_index("ix_notification_email_deliveries_status_due", table_name="notification_email_deliveries")
    op.drop_table("notification_email_deliveries")
    op.drop_index("uq_user_email_connections_notification_sender", table_name="user_email_connections")
    op.drop_column("user_email_connections", "is_notification_sender")
