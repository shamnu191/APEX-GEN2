from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db


class MeasurementUnit(db.Model):
    """Workspace-local reference data, managed only through the Item editor."""
    __tablename__ = "item_measurement_units"
    __table_args__ = (
        UniqueConstraint("code", name="uq_item_measurement_units_code"),
        UniqueConstraint("custom_identity_key", name="uq_item_measurement_units_custom_identity"),
        CheckConstraint("kind IN ('STANDARD', 'CUSTOM')", name="ck_item_measurement_units_kind"),
        Index("ix_item_measurement_units_active_priority", "is_active", "priority", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    symbol: Mapped[str | None] = mapped_column(String(160), nullable=True)
    display_label: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    source_standard: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_revision: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    custom_identity_key: Mapped[str | None] = mapped_column(String(240), nullable=True)
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=1000, server_default="1000")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    @property
    def display(self) -> str:
        return self.display_label or self.name


class MeasurementUnitAlias(db.Model):
    __tablename__ = "item_measurement_unit_aliases"
    __table_args__ = (
        UniqueConstraint("uom_id", "value", "case_sensitive", name="uq_item_measurement_unit_alias_value"),
        Index("ix_item_measurement_unit_alias_key", "lookup_key", "uom_id"),
        Index("ix_item_measurement_unit_alias_exact", "value", "uom_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    uom_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("item_measurement_units.id", ondelete="RESTRICT"), nullable=False, index=True)
    value: Mapped[str] = mapped_column(String(600), nullable=False)
    lookup_key: Mapped[str] = mapped_column(String(600), nullable=False)
    case_sensitive: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")


class Item(db.Model):
    __tablename__ = "items"
    __table_args__ = (
        UniqueConstraint("item_ref", name="uq_items_item_ref"),
        UniqueConstraint("item_code", name="uq_items_item_code"),
        UniqueConstraint("nupco_code", name="uq_items_nupco_code"),
        CheckConstraint("nupco_code ~ '^[0-9]+$'", name="ck_items_nupco_digits"),
        Index("ix_items_created_id", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    item_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    item_code: Mapped[str] = mapped_column(String(100), nullable=False)
    nupco_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    item_name: Mapped[str] = mapped_column(String(300), nullable=False)
    item_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    item_type_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("item_types.id", ondelete="RESTRICT"), nullable=True, index=True)
    manufacturer: Mapped[str] = mapped_column(String(300), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    supplier_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("suppliers.id", ondelete="RESTRICT"), nullable=False, index=True)
    product_image_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    uom_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("item_measurement_units.id", ondelete="RESTRICT"), nullable=True, index=True)
    uom_legacy_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    uom_correction_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    supplier = relationship("Supplier", back_populates="items")
    item_type_master = relationship("ItemType", back_populates="items")
    uom = relationship("MeasurementUnit", foreign_keys=[uom_id])

    @property
    def uom_display(self) -> str:
        return self.uom.display if self.uom is not None else (self.uom_legacy_value or "")

    @property
    def unit_of_measurement(self) -> str:
        """Read-only projection for existing procurement/factory integrations."""
        return self.uom_display

    @property
    def uom_export_value(self) -> str:
        # Several international units share a printed symbol. Official codes
        # make four-column Excel roundtrips preserve the exact canonical unit.
        if self.uom is None:
            return self.uom_legacy_value or ""
        return f"{self.uom.name} [{self.uom.code}]" if self.uom.kind == "STANDARD" else self.uom.name
