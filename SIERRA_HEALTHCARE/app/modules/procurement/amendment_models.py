"""Additive, normalized amendment history attached to the canonical PO."""
from __future__ import annotations

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class PurchaseOrderAmendment(db.Model):
    __tablename__ = "purchase_order_amendments"
    __table_args__ = (
        UniqueConstraint("amendment_ref", name="uq_po_amendment_ref"),
        UniqueConstraint("purchase_order_id", "document_version", name="uq_po_amendment_version"),
        UniqueConstraint("purchase_order_id", "request_key", name="uq_po_amendment_request"),
        CheckConstraint("document_version >= 2", name="ck_po_amendment_version"),
        CheckConstraint("status IN ('PREPARED','ISSUED')", name="ck_po_amendment_status"),
        Index("ix_po_amendment_po_created", "purchase_order_id", "created_at", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    amendment_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    document_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PREPARED", server_default="PREPARED")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    issued_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    issued_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    purchase_order = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    creator = relationship("User", foreign_keys=[created_by])
    lines = relationship("PurchaseOrderAmendmentLine", back_populates="amendment", order_by="PurchaseOrderAmendmentLine.id")


class PurchaseOrderAmendmentLine(db.Model):
    __tablename__ = "purchase_order_amendment_lines"
    __table_args__ = (
        UniqueConstraint("purchase_order_line_id", name="uq_po_amendment_added_line"),
        CheckConstraint("ordered_qty > 0", name="ck_po_amendment_line_qty"),
        Index("ix_po_amendment_line_amendment", "amendment_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    amendment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_amendments.id", ondelete="RESTRICT"), nullable=False)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False, index=True)
    ordered_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    amendment = relationship("PurchaseOrderAmendment", back_populates="lines")
    purchase_order_line = relationship("PurchaseOrderLine", foreign_keys=[purchase_order_line_id])
    item = relationship("Item", foreign_keys=[item_id])
