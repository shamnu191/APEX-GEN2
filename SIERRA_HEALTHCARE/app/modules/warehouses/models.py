from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class Warehouse(db.Model):
    __tablename__ = "warehouses"
    __table_args__ = (
        UniqueConstraint("warehouse_code", name="uq_warehouses_warehouse_code"),
        CheckConstraint("warehouse_code = upper(btrim(warehouse_code)) AND warehouse_code <> ''", name="ck_warehouses_code_normalized"),
        CheckConstraint("btrim(warehouse_name) <> ''", name="ck_warehouses_name_not_blank"),
        Index("ix_warehouses_active_code", "is_active", "warehouse_code"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    warehouse_code: Mapped[str] = mapped_column(String(32), nullable=False)
    warehouse_name: Mapped[str] = mapped_column(String(160), nullable=False)
    is_rack_based: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    is_3d_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    address: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    locations = relationship("Location", back_populates="warehouse")
    layouts = relationship("WarehouseLayout", back_populates="warehouse")
