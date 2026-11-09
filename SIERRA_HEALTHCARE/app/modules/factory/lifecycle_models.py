"""Normalized review lifecycle for the one canonical Procurement PO.

These records contain Factory decisions and immutable action history, never a
second copy of ordered or confirmed quantities.
"""
from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class FactoryOrderRequest(db.Model):
    __tablename__ = "factory_order_requests"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", name="uq_factory_order_request_po"),
        UniqueConstraint("id", "purchase_order_id", name="uq_factory_request_id_po"),
        CheckConstraint("document_version >= 1", name="ck_factory_order_request_version"),
        CheckConstraint("review_status IN ('NEW','ACCEPTED','REJECTED','EDIT_REQUESTED','RECONFIRMATION')", name="ck_factory_order_request_review"),
        Index("ix_factory_order_request_review_updated", "review_status", "updated_at", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    document_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    review_status: Mapped[str] = mapped_column(String(24), nullable=False, default="NEW", server_default="NEW")
    requires_dispatch: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    purchase_order = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    updater = relationship("User", foreign_keys=[updated_by])


class FactoryOrderAction(db.Model):
    __tablename__ = "factory_order_actions"
    __table_args__ = (
        UniqueConstraint("factory_order_request_id", "request_key", name="uq_factory_order_action_request_key"),
        CheckConstraint("document_version >= 1", name="ck_factory_order_action_version"),
        CheckConstraint("action IN ('ACCEPT','REJECT','SEND_FOR_EDIT','INTERNAL_ISSUE')", name="ck_factory_order_action_kind"),
        CheckConstraint("action NOT IN ('REJECT','SEND_FOR_EDIT') OR LENGTH(BTRIM(COALESCE(remarks,''))) > 0", name="ck_factory_order_action_reason"),
        Index("ix_factory_order_action_request_created", "factory_order_request_id", "created_at", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    factory_order_request_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("factory_order_requests.id", ondelete="RESTRICT"), nullable=False)
    document_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    action: Mapped[str] = mapped_column(String(24), nullable=False)
    previous_status: Mapped[str] = mapped_column(String(24), nullable=False)
    current_status: Mapped[str] = mapped_column(String(24), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    factory_request = relationship("FactoryOrderRequest", foreign_keys=[factory_order_request_id])
    actor = relationship("User", foreign_keys=[actor_id])
