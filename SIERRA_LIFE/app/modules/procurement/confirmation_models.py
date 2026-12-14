"""Append-only supplier confirmation increments on canonical Procurement IDs."""
from __future__ import annotations
from SIERRA_LIFE.app.core.measures import Measure
from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db

class SupplierConfirmationEvent(db.Model):
    __tablename__ = "supplier_confirmation_events"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "request_key", name="uq_supplier_confirmation_po_key"),
        CheckConstraint("status IN ('CONFIRMED','PARTIALLY_CONFIRMED','SHORTFALL')", name="ck_supplier_confirmation_status"),
        CheckConstraint("response_mode IN ('INCREMENTAL_LEGACY','LINE_RESPONSE','FACTORY_RESPONSE','FACTORY_REVISION')", name="ck_supplier_confirmation_response_mode"),
        Index("ix_supplier_confirmation_po_created", "purchase_order_id", "created_at", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    supplier_response_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("supplier_responses.id", ondelete="RESTRICT"), nullable=False, index=True)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    supplier_reference: Mapped[str] = mapped_column(String(255), nullable=False)
    etd: Mapped[object | None] = mapped_column(Date, nullable=True)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    # Preserve historical incremental events without relabeling their meaning.
    response_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="LINE_RESPONSE", server_default="LINE_RESPONSE")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    actor = relationship("User", foreign_keys=[actor_id])
    lines: Mapped[list["SupplierConfirmationEventLine"]] = relationship("SupplierConfirmationEventLine", back_populates="event", order_by="SupplierConfirmationEventLine.purchase_order_line_id", cascade="save-update, merge")

class SupplierConfirmationEventLine(db.Model):
    __tablename__ = "supplier_confirmation_event_lines"
    __table_args__ = (
        UniqueConstraint("event_id", "purchase_order_line_id", name="uq_supplier_confirmation_event_line"),
        CheckConstraint("previous_qty >= 0 AND current_qty >= 0 AND current_qty = previous_qty + added_qty", name="ck_supplier_confirmation_increment"),
        CheckConstraint("ordered_qty >= 0 AND waiting_qty >= 0 AND shortfall_qty >= 0 AND waiting_qty + shortfall_qty = GREATEST(ordered_qty - current_qty, 0)", name="ck_supplier_confirmation_waiting"),
        Index("ix_supplier_confirmation_line_event", "purchase_order_line_id", "event_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    event_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("supplier_confirmation_events.id", ondelete="RESTRICT"), nullable=False, index=True)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False)
    ordered_qty: Mapped[int] = mapped_column(Measure(), nullable=False)
    previous_qty: Mapped[int] = mapped_column(Measure(), nullable=False)
    added_qty: Mapped[int] = mapped_column(Measure(), nullable=False)
    current_qty: Mapped[int] = mapped_column(Measure(), nullable=False)
    waiting_qty: Mapped[int] = mapped_column(Measure(), nullable=False)
    shortfall_qty: Mapped[int] = mapped_column(Measure(), nullable=False, default=0, server_default="0")
    previous_eta: Mapped[object | None] = mapped_column(Date, nullable=True)
    current_eta: Mapped[object | None] = mapped_column(Date, nullable=True)
    previous_remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    current_remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    event: Mapped[SupplierConfirmationEvent] = relationship("SupplierConfirmationEvent", back_populates="lines")
    purchase_order_line = relationship("PurchaseOrderLine")
