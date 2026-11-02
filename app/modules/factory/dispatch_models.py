"""Local Factory dispatch idempotency; quantities stay on canonical Dispatch lines."""
from __future__ import annotations

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.timezone import utcnow
from app.extensions import db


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
