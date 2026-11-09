"""Audited corrections of the same returned Purchase Order.

These are relational history/idempotency records, not copies of operational POs.
The canonical PO and its active line collection remain authoritative.
"""
from __future__ import annotations

from sqlalchemy import (BigInteger, CheckConstraint, Date, DateTime, ForeignKey,
    ForeignKeyConstraint, Identity, Index, String, Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class PurchaseOrderCorrection(db.Model):
    __tablename__ = "purchase_order_corrections"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "request_key", name="uq_po_correction_key"),
        UniqueConstraint("id", "purchase_order_id", name="uq_po_correction_id_po"),
        ForeignKeyConstraint(["factory_order_request_id", "purchase_order_id"],
            ["factory_order_requests.id", "factory_order_requests.purchase_order_id"],
            name="fk_po_correction_factory_request_po", ondelete="RESTRICT"),
        CheckConstraint("action IN ('DRAFT','RESUBMIT')", name="ck_po_correction_action"),
        CheckConstraint("previous_document_version >= 1 AND document_version >= previous_document_version",
            name="ck_po_correction_version"),
        CheckConstraint("btrim(correction_reason) <> ''", name="ck_po_correction_reason"),
        Index("ix_po_corrections_po_created", "purchase_order_id", "created_at"),
        Index("ix_po_corrections_request_created", "factory_order_request_id", "created_at"),
        Index("ix_po_corrections_actor", "actor_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    factory_order_request_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(12), nullable=False)
    previous_document_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    document_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    previous_planned_etd: Mapped[object | None] = mapped_column(Date, nullable=True)
    planned_etd: Mapped[object | None] = mapped_column(Date, nullable=True)
    previous_remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    correction_reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class PurchaseOrderCorrectionLine(db.Model):
    __tablename__ = "purchase_order_correction_lines"
    __table_args__ = (
        UniqueConstraint("correction_id", "purchase_order_line_id", name="uq_po_correction_line"),
        ForeignKeyConstraint(["correction_id", "purchase_order_id"],
            ["purchase_order_corrections.id", "purchase_order_corrections.purchase_order_id"],
            name="fk_po_correction_line_parent_po", ondelete="RESTRICT"),
        ForeignKeyConstraint(["purchase_order_line_id", "purchase_order_id"],
            ["purchase_order_lines.id", "purchase_order_lines.purchase_order_id"],
            name="fk_po_correction_line_canonical_po", ondelete="RESTRICT"),
        CheckConstraint("action IN ('ADD','UPDATE','REMOVE')", name="ck_po_correction_line_action"),
        CheckConstraint("previous_active_qty >= 0 AND active_qty >= 0", name="ck_po_correction_line_qty"),
        CheckConstraint("(action = 'ADD' AND previous_active_qty = 0 AND active_qty > 0 AND cancellation_action_id IS NULL) OR "
            "(action = 'UPDATE' AND previous_active_qty > 0 AND active_qty > 0 AND cancellation_action_id IS NULL) OR "
            "(action = 'REMOVE' AND previous_active_qty > 0 AND active_qty = 0 AND cancellation_action_id IS NOT NULL)",
            name="ck_po_correction_line_change"),
        Index("ix_po_correction_lines_line_created", "purchase_order_line_id", "correction_id"),
        Index("ix_po_correction_lines_item", "item_id"),
        Index("ix_po_correction_lines_cancellation", "cancellation_action_id"),
        Index("ix_po_correction_lines_po", "purchase_order_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    correction_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    action: Mapped[str] = mapped_column(String(12), nullable=False)
    previous_active_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    active_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cancellation_action_id: Mapped[int | None] = mapped_column(BigInteger,
        ForeignKey("purchase_order_cancellation_actions.id", ondelete="RESTRICT"), nullable=True)
