"""Central ERP mail outbox. Personal OAuth connections remain independent.

All records use the existing application db/session. Secrets are environment
configuration, never columns in these tables. Attachments are immutable bounded
BYTEA snapshots so a failed send can be retried without losing its documents.
"""
from sqlalchemy import (BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey,
                        Identity, Index, Integer, LargeBinary, String, Text,
                        UniqueConstraint, text)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class ERPEmailSender(db.Model):
    __tablename__ = 'erp_email_sender'
    __table_args__ = (
        CheckConstraint('id = 1', name='ck_erp_email_sender_singleton'),
        CheckConstraint("provider IN ('MICROSOFT_APP','SMTP')", name='ck_erp_email_sender_provider'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    sender_email: Mapped[str] = mapped_column(String(320), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False, default='APEX GEN2 ERP')
    updated_by_user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False, index=True)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    verified_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    verification_note: Mapped[str | None] = mapped_column(String(500))
    updated_by = relationship('User', foreign_keys=[updated_by_user_id])


class ERPEmailMessage(db.Model):
    __tablename__ = 'erp_email_messages'
    __table_args__ = (
        UniqueConstraint('idempotency_key', name='uq_erp_email_message_idempotency'),
        UniqueConstraint('notification_delivery_id', name='uq_erp_email_notification_delivery'),
        CheckConstraint("status IN ('PENDING','SENDING','SUBMITTED','FAILED','UNKNOWN')", name='ck_erp_email_message_status'),
        CheckConstraint("purpose IN ('PURCHASE_ORDER','NOTIFICATION','SYSTEM')", name='ck_erp_email_message_purpose'),
        CheckConstraint("(purpose = 'PURCHASE_ORDER' AND purchase_order_id IS NOT NULL AND notification_delivery_id IS NULL) OR (purpose = 'NOTIFICATION' AND notification_delivery_id IS NOT NULL AND purchase_order_id IS NULL) OR (purpose = 'SYSTEM' AND purchase_order_id IS NULL AND notification_delivery_id IS NULL)", name='ck_erp_email_message_source'),
        Index('ix_erp_email_message_status_created', 'status', 'created_at', 'id'),
        Index('uq_erp_email_active_po', 'purchase_order_id', unique=True,
              postgresql_where=text("purchase_order_id IS NOT NULL AND status IN ('PENDING','SENDING','UNKNOWN')")),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    idempotency_key: Mapped[str] = mapped_column(String(180), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    purpose: Mapped[str] = mapped_column(String(24), nullable=False)
    initiated_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='SET NULL'), index=True)
    purchase_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('purchase_orders.id', ondelete='RESTRICT'), index=True)
    notification_delivery_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('notification_email_deliveries.id', ondelete='RESTRICT'), index=True)
    source_state_token: Mapped[str | None] = mapped_column(String(128))
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    text_body: Mapped[str] = mapped_column(Text, nullable=False)
    html_body: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='PENDING', server_default='PENDING')
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    last_error: Mapped[str | None] = mapped_column(String(1000))
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_attempt_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    sender_config_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('erp_email_sender.id', ondelete='RESTRICT'), index=True)
    sender_email: Mapped[str | None] = mapped_column(String(320))
    sender_name: Mapped[str | None] = mapped_column(String(120))
    initiator = relationship('User', foreign_keys=[initiated_by_user_id])
    recipients = relationship('ERPEmailRecipient', lazy='selectin', order_by='ERPEmailRecipient.id', cascade='all, delete-orphan')
    attachments = relationship('ERPEmailAttachmentRecord', order_by='ERPEmailAttachmentRecord.id', cascade='all, delete-orphan')
    attempts = relationship('ERPEmailSubmission', order_by='ERPEmailSubmission.id')


class ERPEmailRecipient(db.Model):
    __tablename__ = 'erp_email_recipients'
    __table_args__ = (
        UniqueConstraint('message_id', 'email', name='uq_erp_email_recipient'),
        CheckConstraint("recipient_type IN ('TO','CC')", name='ck_erp_email_recipient_type'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    message_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('erp_email_messages.id', ondelete='CASCADE'), nullable=False, index=True)
    recipient_type: Mapped[str] = mapped_column(String(2), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)


class ERPEmailAttachmentRecord(db.Model):
    __tablename__ = 'erp_email_attachments'
    __table_args__ = (CheckConstraint('byte_count > 0 AND byte_count <= 10485760', name='ck_erp_email_attachment_size'),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    message_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('erp_email_messages.id', ondelete='CASCADE'), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mimetype: Mapped[str] = mapped_column(String(120), nullable=False)
    byte_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)


class ERPEmailSubmission(db.Model):
    """One durable attempt; UNKNOWN is never retried automatically."""
    __tablename__ = 'erp_email_submissions'
    __table_args__ = (
        UniqueConstraint('message_id', 'attempt_number', name='uq_erp_email_submission_number'),
        CheckConstraint("status IN ('SENDING','SUBMITTED','FAILED','UNKNOWN')", name='ck_erp_email_submission_status'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    message_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('erp_email_messages.id', ondelete='RESTRICT'), nullable=False, index=True)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    sender_config_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('erp_email_sender.id', ondelete='RESTRICT'), index=True)
    sender_email: Mapped[str | None] = mapped_column(String(320))
    sender_name: Mapped[str | None] = mapped_column(String(120))
    provider: Mapped[str | None] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    error_summary: Mapped[str | None] = mapped_column(String(1000))
    started_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    completed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
