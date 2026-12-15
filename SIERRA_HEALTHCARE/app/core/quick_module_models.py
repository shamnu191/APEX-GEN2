"""Workspace-local, user-owned Quick Modules selections and border position.

Navigation identities reference the application registry; URLs and permissions
are always resolved from that registry at request time, never from stored input.
"""
from __future__ import annotations

from sqlalchemy import BigInteger, CheckConstraint, DateTime, Float, ForeignKey, Identity, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class UserQuickModulesPreference(db.Model):
    __tablename__ = "user_quick_module_preferences"
    __table_args__ = (
        UniqueConstraint("user_id", "workspace_key", name="uq_quick_module_preferences_owner"),
        CheckConstraint("workspace_key = 'healthcare'", name="ck_quick_module_preferences_workspace"),
        CheckConstraint("side IN ('left', 'right')", name="ck_quick_module_preferences_side"),
        CheckConstraint("vertical_position BETWEEN 0 AND 1", name="ck_quick_module_preferences_vertical"),
        CheckConstraint("shortcuts_version >= 0 AND position_version >= 0", name="ck_quick_module_preferences_versions"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    workspace_key: Mapped[str] = mapped_column(String(16), nullable=False, default="healthcare", server_default="healthcare")
    side: Mapped[str] = mapped_column(String(5), nullable=False, default="right", server_default="right")
    vertical_position: Mapped[float] = mapped_column(Float, nullable=False, default=0.5, server_default="0.5")
    # Separate from the two shortcut channels, both in storage and on save.
    launcher_pins: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True, deferred=True)
    shortcuts_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    position_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    shortcuts: Mapped[list["UserQuickModuleShortcut"]] = relationship(
        "UserQuickModuleShortcut", back_populates="preference", cascade="all, delete-orphan",
        passive_deletes=True, lazy="selectin", order_by="UserQuickModuleShortcut.position",
    )


class UserQuickModuleShortcut(db.Model):
    __tablename__ = "user_quick_module_shortcuts"
    __table_args__ = (
        UniqueConstraint("preference_id", "submodule_key", name="uq_quick_module_shortcuts_key"),
        # An atomic reorder retains stable shortcut IDs, even when two saved
        # positions are swapped in one transaction.
        UniqueConstraint("preference_id", "position", name="uq_quick_module_shortcuts_position",
                         deferrable=True, initially="DEFERRED"),
        CheckConstraint("position >= 0", name="ck_quick_module_shortcuts_position"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    preference_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("user_quick_module_preferences.id", ondelete="CASCADE"), nullable=False)
    submodule_key: Mapped[str] = mapped_column(String(180), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    preference: Mapped[UserQuickModulesPreference] = relationship(
        "UserQuickModulesPreference", back_populates="shortcuts",
    )
