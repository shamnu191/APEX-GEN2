from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.timezone import utcnow
from app.extensions import db
from app.modules.notifications.events import NOTIFICATION_CATEGORIES, NOTIFICATION_PRESENTATION_TYPES

NOTIFICATION_TYPES = (
    "TASK_ASSIGNMENT", "TASK_REPLY", "TASK_STATUS",
    "DELIVERY_REQUEST", "WAREHOUSE_RECEIVING", "PROCUREMENT_ACTION",
    "OPERATIONS_ACTION", "SYSTEM",
)
SOURCE_TYPES = (
    "TASK", "DELIVERY_REQUEST", "SHIPMENT", "PURCHASE_ORDER", "OPERATIONS", "SYSTEM",
    "INVENTORY", "BOOKING", "TRANSFER", "WAREHOUSE_RECEIPT",
)

_NOTIFICATION_TYPES_SQL = ",".join(f"'{value}'" for value in NOTIFICATION_TYPES)
_SOURCE_TYPES_SQL = ",".join(f"'{value}'" for value in SOURCE_TYPES)
_CATEGORY_SQL = ",".join(f"'{value}'" for value in NOTIFICATION_CATEGORIES)
_PRESENTATION_SQL = ",".join(f"'{value}'" for value in NOTIFICATION_PRESENTATION_TYPES)


class Notification(db.Model):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("recipient_user_id", "event_key", name="uq_notifications_recipient_event"),
        CheckConstraint(f"notification_type IN ({_NOTIFICATION_TYPES_SQL})", name="ck_notifications_type"),
        CheckConstraint(f"source_type IN ({_SOURCE_TYPES_SQL})", name="ck_notifications_source_type"),
        CheckConstraint(f"category IN ({_CATEGORY_SQL})", name="ck_notifications_category"),
        CheckConstraint(f"presentation_type IN ({_PRESENTATION_SQL})", name="ck_notifications_presentation_type"),
        Index("ix_notifications_recipient_read_created", "recipient_user_id", "is_read", "created_at", "id"),
        Index("ix_notifications_recipient_created", "recipient_user_id", "created_at", "id"),
        Index("ix_notifications_recipient_category_created", "recipient_user_id", "category", "created_at", "id"),
        Index("ix_notifications_recipient_presentation_created", "recipient_user_id", "presentation_type", "created_at", "id"),
        Index("ix_notifications_source", "source_type", "source_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    recipient_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    notification_type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(40), nullable=False, default="SYSTEM", server_default="SYSTEM")
    presentation_type: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVITY", server_default="ACTIVITY")
    reference: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_type: Mapped[str] = mapped_column(String(40), nullable=False)
    source_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    target_action: Mapped[str] = mapped_column(String(64), nullable=False)
    task_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("tasks.id", ondelete="CASCADE"), nullable=True)
    task_message_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("task_messages.id", ondelete="SET NULL"), nullable=True)
    event_key: Mapped[str] = mapped_column(String(180), nullable=False)
    is_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    read_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    recipient = relationship("User", foreign_keys=[recipient_user_id])
    task = relationship("Task", foreign_keys=[task_id])
    task_message = relationship("TaskMessage", foreign_keys=[task_message_id])
