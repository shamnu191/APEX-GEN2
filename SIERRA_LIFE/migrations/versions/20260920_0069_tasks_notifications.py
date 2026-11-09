"""add centralized tasks, task messages, and per-recipient notifications

Revision ID: 20260920_0069
Revises: 20260919_0068
Create Date: 2026-09-20

Additive collaboration migration. Existing ERP workflow entities are not copied or
replaced; notifications point to canonical BIGINT business records.
"""
from alembic import op
import sqlalchemy as sa

revision = "20260920_0069"
down_revision = "20260919_0068"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tasks",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("task_ref", sa.String(length=32), nullable=False),
        sa.Column("creation_token", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("priority", sa.String(length=16), server_default="NORMAL", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="OPEN", nullable=False),
        sa.Column("created_by_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("assigned_to_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("task_ref", name="uq_tasks_ref"),
        sa.UniqueConstraint("creation_token", name="uq_tasks_creation_token"),
        sa.CheckConstraint("priority IN ('LOW','NORMAL','HIGH','URGENT')", name="ck_tasks_priority"),
        sa.CheckConstraint("status IN ('OPEN','IN_PROGRESS','RESOLVED','CLOSED','CANCELLED')", name="ck_tasks_status"),
    )
    op.create_index("ix_tasks_assignee_status_activity", "tasks", ["assigned_to_user_id", "status", "updated_at", "id"])
    op.create_index("ix_tasks_creator_status_activity", "tasks", ["created_by_user_id", "status", "updated_at", "id"])
    op.create_index("ix_tasks_status_activity", "tasks", ["status", "updated_at", "id"])
    op.create_index("ix_tasks_priority_activity", "tasks", ["priority", "updated_at", "id"])

    op.create_table(
        "task_messages",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("task_id", sa.BigInteger(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sender_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("client_token", sa.String(length=64), nullable=False),
        sa.Column("message_text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("client_token", name="uq_task_messages_client_token"),
    )
    op.create_index("ix_task_messages_task_created_id", "task_messages", ["task_id", "created_at", "id"])
    op.create_index("ix_task_messages_sender_created", "task_messages", ["sender_user_id", "created_at", "id"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("recipient_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("notification_type", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("source_type", sa.String(length=40), nullable=False),
        sa.Column("source_id", sa.BigInteger(), nullable=True),
        sa.Column("target_action", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.BigInteger(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True),
        sa.Column("task_message_id", sa.BigInteger(), sa.ForeignKey("task_messages.id", ondelete="SET NULL"), nullable=True),
        sa.Column("event_key", sa.String(length=180), nullable=False),
        sa.Column("is_read", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("recipient_user_id", "event_key", name="uq_notifications_recipient_event"),
        sa.CheckConstraint("notification_type IN ('TASK_ASSIGNMENT','TASK_REPLY','TASK_STATUS','DELIVERY_REQUEST','WAREHOUSE_RECEIVING','PROCUREMENT_ACTION','OPERATIONS_ACTION','SYSTEM')", name="ck_notifications_type"),
        sa.CheckConstraint("source_type IN ('TASK','DELIVERY_REQUEST','SHIPMENT','PURCHASE_ORDER','OPERATIONS','SYSTEM')", name="ck_notifications_source_type"),
    )
    op.create_index("ix_notifications_recipient_read_created", "notifications", ["recipient_user_id", "is_read", "created_at", "id"])
    op.create_index("ix_notifications_recipient_created", "notifications", ["recipient_user_id", "created_at", "id"])
    op.create_index("ix_notifications_source", "notifications", ["source_type", "source_id", "created_at", "id"])


def downgrade() -> None:
    op.drop_index("ix_notifications_source", table_name="notifications")
    op.drop_index("ix_notifications_recipient_created", table_name="notifications")
    op.drop_index("ix_notifications_recipient_read_created", table_name="notifications")
    op.drop_table("notifications")
    op.drop_index("ix_task_messages_sender_created", table_name="task_messages")
    op.drop_index("ix_task_messages_task_created_id", table_name="task_messages")
    op.drop_table("task_messages")
    op.drop_index("ix_tasks_priority_activity", table_name="tasks")
    op.drop_index("ix_tasks_status_activity", table_name="tasks")
    op.drop_index("ix_tasks_creator_status_activity", table_name="tasks")
    op.drop_index("ix_tasks_assignee_status_activity", table_name="tasks")
    op.drop_table("tasks")
