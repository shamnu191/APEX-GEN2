"""Immutable internal PO documents linked to the one canonical Factory request.

The PDF is an issued document, never an authoritative order or quantity ledger.
All fields and relationships use the application's central SQLAlchemy session.
"""
from __future__ import annotations

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Identity, Index, LargeBinary, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class FactoryPurchaseOrderDocument(db.Model):
    __tablename__ = "factory_purchase_order_documents"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "document_version", name="uq_factory_po_document_version"),
        UniqueConstraint("id", "purchase_order_id", name="uq_factory_document_id_po"),
        ForeignKeyConstraint(
            ["request_id", "purchase_order_id"],
            ["factory_order_requests.id", "factory_order_requests.purchase_order_id"],
            name="fk_factory_document_request_po", ondelete="RESTRICT",
        ),
        CheckConstraint("document_version >= 1", name="ck_factory_document_version_positive"),
        CheckConstraint("octet_length(pdf_content) > 0", name="ck_factory_document_content_present"),
        Index("ix_factory_po_documents_request_version", "request_id", "document_version"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    request_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    document_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    pdf_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    pdf_content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)
    generation_reason: Mapped[str] = mapped_column(String(40), nullable=False)
    generated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    generated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    purchase_order = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    factory_request = relationship("FactoryOrderRequest", foreign_keys=[request_id, purchase_order_id], viewonly=True)
    generator = relationship("User", foreign_keys=[generated_by])


class FactoryInternalSend(db.Model):
    """Idempotency envelope for an explicit corrected-order internal resend."""
    __tablename__ = "factory_internal_sends"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "request_key", name="uq_factory_internal_send_key"),
        ForeignKeyConstraint(
            ["document_id", "purchase_order_id"],
            ["factory_purchase_order_documents.id", "factory_purchase_order_documents.purchase_order_id"],
            name="fk_factory_send_document_po", ondelete="RESTRICT",
        ),
        Index("ix_factory_internal_send_po_created", "purchase_order_id", "created_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    document_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    document = relationship("FactoryPurchaseOrderDocument", foreign_keys=[document_id, purchase_order_id], viewonly=True)
