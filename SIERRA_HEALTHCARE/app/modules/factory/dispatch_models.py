"""Local Factory dispatch idempotency; quantities stay on canonical Dispatch lines."""
from __future__ import annotations

from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class FactoryDispatchSubmission(db.Model):
    __tablename__ = "factory_dispatch_submissions"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "request_key", name="uq_factory_dispatch_po_request"),
        UniqueConstraint("dispatch_id", name="uq_factory_dispatch_canonical_dispatch"),
        CheckConstraint("length(request_key) >= 16 AND length(request_key) <= 80", name="ck_factory_dispatch_request_key"),
        Index("ix_factory_dispatch_po_created", "purchase_order_id", "created_at", "id"),
        Index("ix_factory_dispatch_actor", "actor_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_orders.id", ondelete="RESTRICT"), nullable=False)
    dispatch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_dispatches.id", ondelete="RESTRICT"), nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    remarks: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    purchase_order = relationship("PurchaseOrder", foreign_keys=[purchase_order_id])
    dispatch = relationship("PurchaseOrderDispatch", foreign_keys=[dispatch_id])
    actor = relationship("User", foreign_keys=[actor_id])


class FactoryDispatchLineBatch(db.Model):
    """Actual batch breakdown of a LOCAL canonical Dispatch Line.

    International lots remain in the existing ShipmentLineBatch table. Local
    goods do not need a fictitious Shipment merely to preserve their batch data.
    A Ready allocation is optional for direct Factory dispatches and exact for
    every batch dispatched from Ready to Ship.
    """
    __tablename__ = "factory_dispatch_line_batches"
    __table_args__ = (
        CheckConstraint("qty > 0", name="ck_factory_dispatch_batches_qty_positive"),
        CheckConstraint("exp_date > mfg_date", name="ck_factory_dispatch_batches_dates"),
        CheckConstraint("length(btrim(batch_number)) > 0", name="ck_factory_dispatch_batches_number"),
        Index("ix_factory_dispatch_batches_line", "dispatch_line_id", "id"),
        Index("ix_factory_dispatch_batches_ready", "ready_dispatch_allocation_id", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    dispatch_line_id: Mapped[int] = mapped_column(BigInteger,
        ForeignKey("purchase_order_dispatch_lines.id", ondelete="RESTRICT"), nullable=False)
    ready_dispatch_allocation_id: Mapped[int | None] = mapped_column(BigInteger,
        ForeignKey("ready_dispatch_allocations.id", ondelete="RESTRICT"), nullable=True)
    batch_number: Mapped[str] = mapped_column(String(128), nullable=False)
    mfg_date: Mapped[object] = mapped_column(Date, nullable=False)
    exp_date: Mapped[object] = mapped_column(Date, nullable=False)
    qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    dispatch_line = relationship("PurchaseOrderDispatchLine", foreign_keys=[dispatch_line_id])
    ready_dispatch_allocation = relationship("ReadyDispatchAllocation", foreign_keys=[ready_dispatch_allocation_id])
