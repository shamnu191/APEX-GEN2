"""Factory authorization and non-authoritative response drafts.

The canonical PO, PO lines and supplier response lines remain in Procurement.
These tables contain only per-supplier access and a user's unsubmitted form.
"""
from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class FactorySupplierAccess(db.Model):
    __tablename__ = "factory_supplier_access"
    __table_args__ = (
        UniqueConstraint("user_id", "supplier_id", name="uq_factory_supplier_access_user_supplier"),
        Index("ix_factory_supplier_access_supplier_active", "supplier_id", "is_active", "user_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    supplier_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    user = relationship("User", foreign_keys=[user_id])
    supplier = relationship("Supplier", foreign_keys=[supplier_id])


class FactoryResponseDraftLine(db.Model):
    __tablename__ = "factory_response_draft_lines"
    __table_args__ = (
        UniqueConstraint("user_id", "purchase_order_line_id", name="uq_factory_draft_user_po_line"),
        CheckConstraint("draft_qty IS NULL OR draft_qty >= 0", name="ck_factory_draft_qty_nonnegative"),
        CheckConstraint("expected_ordered_qty >= 0 AND expected_confirmed_qty >= 0", name="ck_factory_draft_expected_nonnegative"),
        Index("ix_factory_draft_line_user", "purchase_order_line_id", "user_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False)
    draft_qty: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    eta: Mapped[object | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    expected_ordered_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expected_confirmed_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expected_response_recorded: Mapped[bool] = mapped_column(Boolean, nullable=False)
    expected_response_updated_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    user = relationship("User", foreign_keys=[user_id])
    purchase_order_line = relationship("PurchaseOrderLine", foreign_keys=[purchase_order_line_id])


class LocalFactoryReceiptSubmission(db.Model):
    """Idempotency envelope for a canonical local Warehouse/Inbound receipt."""
    __tablename__ = "local_factory_receipt_submissions"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "request_key", name="uq_local_receipt_po_request"),
        UniqueConstraint("inbound_receipt_id", name="uq_local_receipt_inbound"),
        Index("ix_local_receipt_po_created", "purchase_order_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    inbound_receipt_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inbound_receipts.id", ondelete="RESTRICT"), nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    purchase_order = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    inbound_receipt = relationship("InboundReceipt", foreign_keys=[inbound_receipt_id])
