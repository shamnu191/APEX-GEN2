from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class Supplier(db.Model):
    """Canonical Supplier identity shared by Items and Purchase Orders.

    Name/email are mutable current attributes. ``id`` is the only operational
    identity and remains stable when either attribute changes.
    """

    __tablename__ = "suppliers"
    __table_args__ = (
        UniqueConstraint("identity_key", name="uq_suppliers_identity_key"),
        UniqueConstraint("supplier_ref", name="uq_suppliers_supplier_ref"),
        Index("ix_suppliers_active_name", "is_active", "name"),
        Index("ix_suppliers_email", "email"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    supplier_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    identity_key: Mapped[str] = mapped_column(String(300), nullable=False)
    name: Mapped[str] = mapped_column(String(300), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    rep_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_number: Mapped[str | None] = mapped_column(String(100), nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    is_sierra_factory: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    items = relationship("Item", back_populates="supplier")
    purchase_orders = relationship("PurchaseOrder", back_populates="supplier")
