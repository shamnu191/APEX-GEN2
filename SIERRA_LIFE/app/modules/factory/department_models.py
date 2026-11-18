"""Life-owned department routing and grants over canonical Factory PO lines.

These records never contain quantities or a second order status. The existing
confirmation/proposal ledger remains authoritative for every department.
"""
from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db

_DEPARTMENTS = "department_code IN ('BAKERY','LIQUID_FORMULA','POWDER')"


class FactoryItemDepartment(db.Model):
    __tablename__ = "factory_item_departments"
    __table_args__ = (
        UniqueConstraint("item_id", name="uq_factory_item_department_item"),
        CheckConstraint(_DEPARTMENTS, name="ck_factory_item_department_code"),
        CheckConstraint("version > 0", name="ck_factory_item_department_version"),
        Index("ix_factory_item_department_code", "department_code", "item_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    department_code: Mapped[str] = mapped_column(String(24), nullable=False)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class FactoryLineDepartment(db.Model):
    __tablename__ = "factory_line_departments"
    __table_args__ = (
        UniqueConstraint("purchase_order_line_id", name="uq_factory_line_department_line"),
        CheckConstraint(_DEPARTMENTS, name="ck_factory_line_department_code"),
        CheckConstraint("version > 0", name="ck_factory_line_department_version"),
        Index("ix_factory_line_department_code", "department_code", "purchase_order_line_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    purchase_order_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_order_lines.id", ondelete="RESTRICT"), nullable=False)
    department_code: Mapped[str] = mapped_column(String(24), nullable=False)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class FactoryDepartmentAccess(db.Model):
    __tablename__ = "factory_department_access"
    __table_args__ = (
        UniqueConstraint("user_id", "department_code", name="uq_factory_department_access_user_code"),
        CheckConstraint(_DEPARTMENTS, name="ck_factory_department_access_code"),
        CheckConstraint("version > 0", name="ck_factory_department_access_version"),
        Index("ix_factory_department_access_active", "department_code", "is_active", "user_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    department_code: Mapped[str] = mapped_column(String(24), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    created_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
