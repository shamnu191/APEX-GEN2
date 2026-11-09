from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, Integer, SmallInteger, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class UserDashboardLayout(db.Model):
    __tablename__ = "user_dashboard_layouts"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_user_dashboard_layouts_user"),
        Index("ix_user_dashboard_layouts_user", "user_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    ui_preferences: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    user = relationship("User")
    widgets: Mapped[list["UserDashboardWidget"]] = relationship(
        "UserDashboardWidget", back_populates="layout", cascade="all, delete-orphan",
        order_by="UserDashboardWidget.position",
    )


class UserDashboardWidget(db.Model):
    __tablename__ = "user_dashboard_widgets"
    __table_args__ = (
        UniqueConstraint("layout_id", "position", name="uq_user_dashboard_widgets_layout_position"),
        CheckConstraint("position BETWEEN 1 AND 13", name="ck_user_dashboard_widgets_position"),
        CheckConstraint("size_key IN ('SMALL','MEDIUM','LARGE','FULL')", name="ck_user_dashboard_widgets_size"),
        CheckConstraint("width_span BETWEEN 1 AND 12", name="ck_user_dashboard_widgets_width_span"),
        CheckConstraint("height_span BETWEEN 2 AND 24", name="ck_user_dashboard_widgets_height_span"),
        CheckConstraint("top_n IS NULL OR top_n IN (5,10,15,20)", name="ck_user_dashboard_widgets_top_n"),
        Index("ix_user_dashboard_widgets_layout_position", "layout_id", "position"),
        Index("ix_user_dashboard_widgets_widget_key", "widget_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    layout_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("user_dashboard_layouts.id", ondelete="CASCADE"), nullable=False)
    widget_key: Mapped[str] = mapped_column(String(80), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    size_key: Mapped[str] = mapped_column(String(12), nullable=False, default="MEDIUM", server_default="MEDIUM")  # legacy compatibility only
    width_span: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=4, server_default="4")
    height_span: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=8, server_default="8")
    chart_type: Mapped[str | None] = mapped_column(String(24), nullable=True)
    date_range_key: Mapped[str | None] = mapped_column(String(32), nullable=True)
    top_n: Mapped[int | None] = mapped_column(Integer, nullable=True)
    warehouse_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("warehouses.id", ondelete="SET NULL"), nullable=True)
    supplier_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("suppliers.id", ondelete="SET NULL"), nullable=True)
    item_type_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("item_types.id", ondelete="SET NULL"), nullable=True)
    item_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="SET NULL"), nullable=True)
    sales_rep_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    status_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    config: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    layout: Mapped[UserDashboardLayout] = relationship("UserDashboardLayout", back_populates="widgets")
    warehouse = relationship("Warehouse")
    supplier = relationship("Supplier")
    item_type = relationship("ItemType")
    item = relationship("Item")
    sales_rep = relationship("User", foreign_keys=[sales_rep_user_id])
