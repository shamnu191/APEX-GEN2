from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.timezone import utcnow
from app.extensions import db


class Location(db.Model):
    __tablename__ = "locations"
    __table_args__ = (
        UniqueConstraint("location_ref", name="uq_locations_location_ref"),
        CheckConstraint("btrim(main_location) <> ''", name="ck_locations_main_location_not_blank"),
        CheckConstraint("rack IS NULL OR btrim(rack) <> ''", name="ck_locations_rack_not_blank"),
        CheckConstraint("level IS NULL OR btrim(level) <> ''", name="ck_locations_level_not_blank"),
        Index("ix_locations_created_id", "created_at", "id"),
        Index("ix_locations_main_location", "main_location"),
        Index("ix_locations_warehouse_id", "warehouse_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    location_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=True)
    # Legacy compatibility projection. warehouse_id is authoritative for current operations.
    main_location: Mapped[str] = mapped_column(String(200), nullable=False)
    rack: Mapped[str | None] = mapped_column(String(120), nullable=True)
    level: Mapped[str | None] = mapped_column(String(80), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    warehouse = relationship("Warehouse", back_populates="locations")

    @property
    def warehouse_code(self) -> str:
        return self.warehouse.warehouse_code if self.warehouse is not None else self.main_location

    @property
    def display_name(self) -> str:
        code = self.warehouse_code
        if self.rack and self.level:
            return f"{code} - {self.rack} - {self.level}"
        if self.rack:
            return f"{code} - {self.rack}"
        return code


Index(
    "uq_locations_warehouse_rack_level",
    Location.warehouse_id,
    func.upper(func.btrim(Location.rack)),
    func.upper(func.btrim(Location.level)),
    unique=True,
    postgresql_where=text("warehouse_id IS NOT NULL AND rack IS NOT NULL AND level IS NOT NULL"),
)
Index(
    "uq_locations_rackless_warehouse_root",
    Location.warehouse_id,
    unique=True,
    postgresql_where=text("warehouse_id IS NOT NULL AND rack IS NULL AND level IS NULL"),
)
