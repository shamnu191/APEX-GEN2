from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display

LOCATION_KIND_PHYSICAL = "PHYSICAL"
LOCATION_KIND_UNALLOCATED = "UNALLOCATED"
LOCATION_KIND_AISLE = "AISLE"
LOCATION_KIND_HOLDING = "WAREHOUSE_HOLDING"


class Location(db.Model):
    __tablename__ = "locations"
    __table_args__ = (
        UniqueConstraint("location_ref", name="uq_locations_location_ref"),
        CheckConstraint("btrim(main_location) <> ''", name="ck_locations_main_location_not_blank"),
        CheckConstraint("rack IS NULL OR btrim(rack) <> ''", name="ck_locations_rack_not_blank"),
        CheckConstraint("level IS NULL OR btrim(level) <> ''", name="ck_locations_level_not_blank"),
        CheckConstraint("location_kind IN ('PHYSICAL','UNALLOCATED','AISLE','WAREHOUSE_HOLDING')", name="ck_locations_location_kind"),
        CheckConstraint("location_kind <> 'UNALLOCATED' OR (rack IS NULL AND level IS NULL AND is_system IS TRUE)", name="ck_locations_unallocated_shape"),
        CheckConstraint("location_kind <> 'AISLE' OR (warehouse_id IS NOT NULL AND rack IS NULL AND level IS NULL AND aisle_name IS NOT NULL AND aisle_key IS NOT NULL AND is_system IS TRUE)", name="ck_locations_aisle_shape"),
        CheckConstraint("location_kind <> 'AISLE' OR (NOT allocation_eligible OR is_active)", name="ck_locations_aisle_eligibility"),
        CheckConstraint("location_kind <> 'WAREHOUSE_HOLDING' OR (warehouse_id IS NOT NULL AND rack IS NULL AND level IS NULL AND aisle_name IS NULL AND aisle_key IS NULL AND is_system IS TRUE AND allocation_eligible IS FALSE)", name="ck_locations_holding_shape"),
        CheckConstraint("holding_name IS NULL OR (location_kind = 'WAREHOUSE_HOLDING' AND btrim(holding_name) <> '')", name="ck_locations_holding_name"),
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
    location_kind: Mapped[str] = mapped_column(String(20), nullable=False, default=LOCATION_KIND_PHYSICAL, server_default=LOCATION_KIND_PHYSICAL)
    aisle_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    aisle_key: Mapped[str | None] = mapped_column(String(180), nullable=True)
    aisle_purpose: Mapped[str | None] = mapped_column(String(48), nullable=True)
    holding_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    allocation_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    is_system: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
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
        return format_location_display(self.warehouse_code, self.rack, self.level, location_kind=self.location_kind, aisle_name=self.aisle_name, holding_name=self.holding_name)

    @property
    def is_unallocated(self) -> bool:
        return self.location_kind == LOCATION_KIND_UNALLOCATED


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
    postgresql_where=text("warehouse_id IS NOT NULL AND rack IS NULL AND level IS NULL AND location_kind='PHYSICAL'"),
)

Index(
    "uq_locations_unallocated_per_warehouse",
    Location.warehouse_id,
    unique=True,
    postgresql_where=text("warehouse_id IS NOT NULL AND location_kind='UNALLOCATED'"),
)
Index("ix_locations_kind_warehouse", Location.location_kind, Location.warehouse_id, Location.id)

Index("uq_locations_aisle_key_per_warehouse", Location.warehouse_id, Location.aisle_key, unique=True, postgresql_where=text("location_kind = 'AISLE'"))
Index("uq_locations_aisle_name_per_warehouse", Location.warehouse_id, func.lower(func.btrim(Location.aisle_name)), unique=True, postgresql_where=text("location_kind = 'AISLE'"))

Index("uq_locations_holding_name_per_warehouse", Location.warehouse_id, func.lower(func.btrim(Location.holding_name)), unique=True,
      postgresql_where=text("location_kind = 'WAREHOUSE_HOLDING' AND holding_name IS NOT NULL"))
