from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.notifications.events import NOTIFICATION_CATEGORIES, NOTIFICATION_PRESENTATION_TYPES

NOTIFICATION_TYPES = (
    "TASK_ASSIGNMENT", "TASK_REPLY", "TASK_STATUS",
    "DELIVERY_REQUEST", "WAREHOUSE_RECEIVING", "PROCUREMENT_ACTION",
    "OPERATIONS_ACTION", "SYSTEM",
)
SOURCE_TYPES = (
    "FACTORY_QUANTITY_PROPOSAL",
    "TASK", "DELIVERY_REQUEST", "SHIPMENT", "PURCHASE_ORDER", "OPERATIONS", "SYSTEM",
    "INVENTORY", "BOOKING", "TRANSFER", "WAREHOUSE_RECEIPT", "SALES_ORDER_REQUEST",
)

_NOTIFICATION_TYPES_SQL = ",".join(f"'{value}'" for value in NOTIFICATION_TYPES)
_SOURCE_TYPES_SQL = ",".join(f"'{value}'" for value in SOURCE_TYPES)
_CATEGORY_SQL = ",".join(f"'{value}'" for value in NOTIFICATION_CATEGORIES)
_PRESENTATION_SQL = ",".join(f"'{value}'" for value in NOTIFICATION_PRESENTATION_TYPES)


class Notification(db.Model):
    @property
    def display_reference(self):
        from SIERRA_HEALTHCARE.app.core.reference_presentation import linked_text
        return linked_text(self, self.reference)

    @property
    def display_title(self):
        from SIERRA_HEALTHCARE.app.core.reference_presentation import linked_text
        return linked_text(self, self.title)

    @property
    def display_message(self):
        from SIERRA_HEALTHCARE.app.core.reference_presentation import linked_text
        return linked_text(self, self.message)

    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("recipient_user_id", "event_key", name="uq_notifications_recipient_event"),
        CheckConstraint(f"notification_type IN ({_NOTIFICATION_TYPES_SQL})", name="ck_notifications_type"),
        CheckConstraint(f"source_type IN ({_SOURCE_TYPES_SQL})", name="ck_notifications_source_type"),
        CheckConstraint(f"category IN ({_CATEGORY_SQL})", name="ck_notifications_category"),
        CheckConstraint(f"presentation_type IN ({_PRESENTATION_SQL})", name="ck_notifications_presentation_type"),
        Index("uq_notifications_action_identity", "recipient_user_id", "action_identity", unique=True, postgresql_where=text("action_identity IS NOT NULL")),
        Index("ix_notifications_pending_recipient", "recipient_user_id", "action_provider", "id", postgresql_where=text("action_pending = true")),
        Index("ix_notifications_pending_source", "action_provider", "action_parent_id", postgresql_where=text("action_pending = true")),
        Index("ix_notifications_recipient_read_created", "recipient_user_id", "is_read", "created_at", "id"),
        Index("ix_notifications_recipient_created", "recipient_user_id", "created_at", "id"),
        Index("ix_notifications_recipient_category_created", "recipient_user_id", "category", "created_at", "id"),
        Index("ix_notifications_recipient_presentation_created", "recipient_user_id", "presentation_type", "created_at", "id"),
        Index("ix_notifications_source", "source_type", "source_id", "created_at", "id"),
        CheckConstraint("target_action <> 'SALES_PO_NEW' OR (source_type = 'OPERATIONS' AND operations_order_id IS NOT NULL AND source_id = operations_order_id AND expires_at IS NOT NULL)", name="ck_notifications_sales_po_reference"),
        Index("ix_notifications_new_po_active", "recipient_user_id", "expires_at", "created_at", "id", postgresql_where=text("target_action = 'SALES_PO_NEW' AND is_read = false")),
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
    # Notification lifecycle is independent of the acknowledgement/read flag.
    # These references contain no copied business quantities or transactions.
    action_identity: Mapped[str | None] = mapped_column(String(180), nullable=True)
    action_provider: Mapped[str | None] = mapped_column(String(100), nullable=True)
    action_unit_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    action_parent_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    action_pending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    action_updated_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    action_resolved_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    operations_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("operations_orders.id", name="fk_notifications_operations_order", ondelete="CASCADE"), nullable=True)
    expires_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)

    recipient = relationship("User", foreign_keys=[recipient_user_id])
    task = relationship("Task", foreign_keys=[task_id])
    task_message = relationship("TaskMessage", foreign_keys=[task_message_id])
    operations_order = relationship("OperationsOrder", foreign_keys=[operations_order_id])


class NotificationSalesPOEvent(db.Model):
    """Durable creation event, with no copied Sales PO business content.

    Captured in the creating PO transaction. A separate committed-data reader
    materializes the existing per-user Notification records after commit.
    """
    __tablename__ = "notification_sales_po_events"
    __table_args__ = (
        UniqueConstraint("operations_order_id", name="uq_notification_sales_po_events_order"),
        CheckConstraint("expires_at > created_at", name="ck_notification_sales_po_events_expiry"),
        Index("ix_notification_sales_po_events_pending", "created_at", "id", postgresql_where=text("delivered_at IS NULL")),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    operations_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_orders.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    expires_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    delivered_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    order = relationship("OperationsOrder", foreign_keys=[operations_order_id])


class UserNotificationPreference(db.Model):
    """Explicit per-user channel overrides for one canonical event category.

    Absence of a row means both channels use the backward-compatible default
    enabled behavior. Business recipient eligibility remains separate.
    """

    __tablename__ = "user_notification_preferences"
    __table_args__ = (
        UniqueConstraint("user_id", "module_key", name="uq_user_notification_preferences_user_module"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    module_key: Mapped[str] = mapped_column(String(40), nullable=False)
    system_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    email_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    user = relationship("User", foreign_keys=[user_id])


EMAIL_DELIVERY_STATUSES = (
    "PENDING", "SENDING", "SENT", "FAILED_RETRYABLE", "FAILED_PERMANENT", "NO_EMAIL",
)
_EMAIL_DELIVERY_STATUS_SQL = ",".join(f"'{value}'" for value in EMAIL_DELIVERY_STATUSES)


class NotificationEmailDelivery(db.Model):
    """Reliable per-recipient email channel delivery for one business event.

    ``notification_id`` is optional because Email-only user preferences must not
    manufacture a hidden in-app Notification. Business data remains in its
    owning module; this table stores only communication snapshot and delivery
    metadata. OAuth secrets remain in user_email_connections.
    """

    __tablename__ = "notification_email_deliveries"
    __table_args__ = (
        UniqueConstraint("notification_id", name="uq_notification_email_deliveries_notification"),
        UniqueConstraint("recipient_user_id", "event_key", name="uq_notification_email_deliveries_recipient_event"),
        CheckConstraint(f"status IN ({_EMAIL_DELIVERY_STATUS_SQL})", name="ck_notification_email_deliveries_status"),
        Index("ix_notification_email_deliveries_status_due", "status", "next_attempt_at", "id"),
        Index("ix_notification_email_deliveries_recipient_created", "recipient_user_id", "created_at", "id"),
        Index("ix_notification_email_deliveries_event_created", "event_code", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    notification_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("notifications.id", ondelete="CASCADE"), nullable=True)
    recipient_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    sender_connection_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("user_email_connections.id", ondelete="SET NULL"), nullable=True)
    event_code: Mapped[str] = mapped_column(String(64), nullable=False)
    event_key: Mapped[str] = mapped_column(String(180), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING", server_default="PENDING")
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    next_attempt_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_attempt_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    text_body: Mapped[str] = mapped_column(Text, nullable=False)
    html_body: Mapped[str] = mapped_column(Text, nullable=False)
    deep_link_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)
    last_error_summary: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    notification = relationship("Notification", foreign_keys=[notification_id])
    recipient = relationship("User", foreign_keys=[recipient_user_id])
    actor = relationship("User", foreign_keys=[actor_user_id])
    sender_connection = relationship("UserEmailConnection", foreign_keys=[sender_connection_id])
