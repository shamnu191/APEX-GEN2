from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


EMAIL_PROVIDER_GOOGLE = "GOOGLE"
EMAIL_PROVIDER_MICROSOFT = "MICROSOFT"
EMAIL_CONNECTION_CONNECTED = "CONNECTED"
EMAIL_CONNECTION_NEEDS_RECONNECT = "NEEDS_RECONNECT"


class UserEmailConnection(db.Model):
    __tablename__ = "user_email_connections"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_user_email_connections_user"),
        UniqueConstraint("provider", "provider_account_id", name="uq_user_email_connections_provider_account"),
        CheckConstraint("provider IN ('GOOGLE','MICROSOFT')", name="ck_user_email_connections_provider"),
        CheckConstraint("connection_status IN ('CONNECTED','NEEDS_RECONNECT')", name="ck_user_email_connections_status"),
        Index("ix_user_email_connections_status", "connection_status", "updated_at"),
        Index("uq_user_email_connections_notification_sender", "is_notification_sender", unique=True, postgresql_where=text("is_notification_sender = true")),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    provider_account_id: Mapped[str] = mapped_column(String(255), nullable=False)
    connected_email: Mapped[str] = mapped_column(String(255), nullable=False)
    encrypted_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    connection_status: Mapped[str] = mapped_column(String(24), nullable=False, default=EMAIL_CONNECTION_CONNECTED, server_default=EMAIL_CONNECTION_CONNECTED)
    connected_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    revoked_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_notification_sender: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")

    user = relationship("User", foreign_keys=[user_id])


class PasswordResetRequest(db.Model):
    __tablename__ = "password_reset_requests"
    __table_args__ = (
        CheckConstraint("status IN ('PENDING','COMPLETED','CANCELLED','EXPIRED')", name="ck_password_reset_requests_status"),
        Index("ix_password_reset_requests_user_status", "user_id", "status", "requested_at"),
        Index("ix_password_reset_requests_status_requested", "status", "requested_at"),
        Index(
            "uq_password_reset_requests_pending_user",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'PENDING'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING", server_default="PENDING")
    requested_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    completed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)

    user = relationship("User", foreign_keys=[user_id])
    completed_by = relationship("User", foreign_keys=[completed_by_user_id])
