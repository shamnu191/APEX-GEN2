from __future__ import annotations

from sqlalchemy import Integer, Numeric, BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class Item(db.Model):
    __tablename__ = "items"
    __table_args__ = (
        UniqueConstraint("item_ref", name="uq_items_item_ref"),
        UniqueConstraint("item_code", name="uq_items_item_code"),
        UniqueConstraint("nupco_code", name="uq_items_nupco_code"),
        CheckConstraint("nupco_code ~ '^[0-9]+$'", name="ck_items_nupco_digits"),
        CheckConstraint("factory_order_uom IN ('H87','XCT','XPK','XBX')", name="ck_items_factory_order_uom"),
        Index("ix_items_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    item_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    item_code: Mapped[str] = mapped_column(String(100), nullable=False)
    nupco_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nupco_shared_code = db.Column(String(64))
    pack_size = db.Column(String(100))
    pallet_capacity = db.Column(Numeric(24, 9), nullable=True)
    product_net_weight = db.Column(Numeric(24, 9))
    barcode = db.Column(String(128))
    sfda = db.Column(String(160))
    shelf_life_days = db.Column(Integer)
    item_name: Mapped[str] = mapped_column(String(300), nullable=False)
    stock_uom: Mapped[str | None] = mapped_column(String, nullable=True)
    stock_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    factory_order_uom: Mapped[str] = mapped_column(String(3), nullable=False, default="H87", server_default="H87")
    item_type: Mapped[str] = mapped_column(String(32), nullable=False)
    item_type_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("item_types.id", ondelete="RESTRICT"), nullable=False, index=True)
    manufacturer: Mapped[str] = mapped_column(String(300), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    supplier_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False, index=True)
    product_image_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    supplier = relationship("Supplier", back_populates="items")
    item_type_master = relationship("ItemType", back_populates="items")

    flavours = relationship("ItemFlavour", back_populates="item", order_by="ItemFlavour.id")


class ItemFlavour(db.Model):
    __tablename__ = "item_flavours"
    __table_args__ = (
        UniqueConstraint("item_id", "id", name="uq_flavour_owner"),
        UniqueConstraint("code", name="uq_flavour_code"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id"), nullable=False)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    code: Mapped[str] = mapped_column(String(100), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    item = relationship("Item", back_populates="flavours")

