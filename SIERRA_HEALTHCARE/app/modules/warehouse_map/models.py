from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, Identity, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

LAYOUT_STATUS_DRAFT = "DRAFT"
LAYOUT_STATUS_PUBLISHED = "PUBLISHED"
LAYOUT_STATUS_ARCHIVED = "ARCHIVED"
LAYOUT_OBJECT_TYPES = {"RACK", "WALL", "DOOR", "LOADING_DOOR", "COLUMN", "OFFICE", "ZONE", "LABEL"}


class WarehouseLayout(db.Model):
    __tablename__ = "warehouse_layouts"
    __table_args__ = (
        CheckConstraint("status IN ('DRAFT','PUBLISHED','ARCHIVED')", name="ck_warehouse_layouts_status"),
        CheckConstraint("floor_width > 0 AND floor_depth > 0", name="ck_warehouse_layouts_floor_size"),
        Index("ix_warehouse_layouts_main_status_updated", "main_location", "status", "updated_at"),
        Index("ix_warehouse_layouts_warehouse_status_updated", "warehouse_id", "status", "updated_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("warehouses.id", ondelete="RESTRICT"), nullable=True)
    main_location: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    source_layout_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("warehouse_layouts.id", ondelete="SET NULL"), nullable=True)
    floor_width: Mapped[float] = mapped_column(Float, nullable=False, default=40.0, server_default="40")
    floor_depth: Mapped[float] = mapped_column(Float, nullable=False, default=70.0, server_default="70")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    published_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    published_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    warehouse = relationship("Warehouse", back_populates="layouts")

    objects: Mapped[list["WarehouseLayoutObject"]] = relationship(
        "WarehouseLayoutObject", back_populates="layout", cascade="all, delete-orphan", order_by="WarehouseLayoutObject.display_order, WarehouseLayoutObject.id"
    )


Index(
    "uq_warehouse_layouts_one_draft_per_warehouse",
    WarehouseLayout.warehouse_id,
    unique=True,
    postgresql_where=text("status = 'DRAFT' AND warehouse_id IS NOT NULL"),
)
Index(
    "uq_warehouse_layouts_one_published_per_warehouse",
    WarehouseLayout.warehouse_id,
    unique=True,
    postgresql_where=text("status = 'PUBLISHED' AND warehouse_id IS NOT NULL"),
)


class WarehouseLayoutObject(db.Model):
    __tablename__ = "warehouse_layout_objects"
    __table_args__ = (
        UniqueConstraint("layout_id", "object_key", name="uq_warehouse_layout_objects_layout_key"),
        CheckConstraint(
            "object_type IN ('RACK','WALL','DOOR','LOADING_DOOR','COLUMN','OFFICE','ZONE','LABEL')",
            name="ck_warehouse_layout_objects_type",
        ),
        CheckConstraint("width > 0 AND depth > 0 AND height > 0", name="ck_warehouse_layout_objects_size"),
        Index("ix_warehouse_layout_objects_layout_type", "layout_id", "object_type"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    layout_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("warehouse_layouts.id", ondelete="CASCADE"), nullable=False)
    object_type: Mapped[str] = mapped_column(String(24), nullable=False)
    location_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=True)
    object_key: Mapped[str] = mapped_column(String(180), nullable=False)
    x_position: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0")
    y_position: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0")
    z_position: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0")
    rotation_y: Mapped[float] = mapped_column(Float, nullable=False, default=0.0, server_default="0")
    width: Mapped[float] = mapped_column(Float, nullable=False, default=1.0, server_default="1")
    depth: Mapped[float] = mapped_column(Float, nullable=False, default=1.0, server_default="1")
    height: Mapped[float] = mapped_column(Float, nullable=False, default=1.0, server_default="1")
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    settings: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    display_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    layout: Mapped[WarehouseLayout] = relationship("WarehouseLayout", back_populates="objects")

Index("ix_warehouse_layout_objects_location_id", WarehouseLayoutObject.location_id)
