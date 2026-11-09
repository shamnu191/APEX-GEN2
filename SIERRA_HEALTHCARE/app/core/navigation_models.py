"""Navigation presentation overrides, never business/permission/route metadata."""
from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

class NavigationMainOverride(db.Model):
    __tablename__ = "navigation_main_module_overrides"
    __table_args__ = (UniqueConstraint("module_key", name="uq_navigation_main_override_key"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    module_key: Mapped[str] = mapped_column(String(100), nullable=False)
    display_name_override: Mapped[str | None] = mapped_column(String(90))
    sort_order_override: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

class NavigationSubOverride(db.Model):
    __tablename__ = "navigation_submodule_overrides"
    __table_args__ = (UniqueConstraint("submodule_key", name="uq_navigation_sub_override_key"),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    submodule_key: Mapped[str] = mapped_column(String(180), nullable=False)
    display_name_override: Mapped[str | None] = mapped_column(String(90))
    parent_module_key_override: Mapped[str | None] = mapped_column(String(100))
    sort_order_override: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
