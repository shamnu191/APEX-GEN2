from __future__ import annotations

from sqlalchemy import BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, Integer, SmallInteger, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from werkzeug.security import check_password_hash, generate_password_hash

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class User(db.Model):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("navigation_mode IN ('SIDEBAR','MODULE_LAUNCHER')", name="ck_users_navigation_mode"),
        CheckConstraint("sidebar_structure_mode IN ('MAIN_ONLY','EXPANDABLE')", name="ck_users_sidebar_structure_mode"),
        CheckConstraint("appearance_theme IN ('LIGHT','DARK')", name="ck_users_appearance_theme"),
        CheckConstraint("quick_module_limit BETWEEN 1 AND 500", name="ck_users_quick_module_limit"),
        Index("ix_users_factory_active", "is_factory_account", "is_active", "access_status", "id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    is_factory_account: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    auth_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    navigation_mode: Mapped[str] = mapped_column(String(24), nullable=False, default="SIDEBAR", server_default="SIDEBAR")
    # Login identity and module permissions are unchanged by optional Sales access.
    staff_access: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    sidebar_collapsed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    sidebar_preference_version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    sidebar_structure_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="MAIN_ONLY", server_default="MAIN_ONLY")
    appearance_theme: Mapped[str] = mapped_column(String(12), nullable=False, default="LIGHT", server_default="LIGHT")
    quick_module_limit: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=5, server_default="5")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    # Progress for the explicit, resumable notification-history reconciliation.
    # Login/page requests never advance this cursor or scan business modules.
    notification_actions_cursor: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    notification_actions_reconciled_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    access_status: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE", server_default="ACTIVE")
    blocked_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    blocked_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    block_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    removed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    removed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    remove_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    audit_events: Mapped[list[AuditEvent]] = relationship(back_populates="actor", passive_deletes=True)
    module_permissions: Mapped[list[UserModulePermission]] = relationship(back_populates="user", cascade="all, delete-orphan", lazy="selectin")
    sales_profile: Mapped["SalesProfile | None"] = relationship("SalesProfile", back_populates="user", uselist=False, foreign_keys="SalesProfile.user_id", cascade="all, delete-orphan", lazy="selectin")
    quick_modules: Mapped[list["UserQuickModule"]] = relationship(
        "UserQuickModule", back_populates="user", cascade="all, delete-orphan", lazy="selectin",
        order_by="UserQuickModule.position",
    )

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_authenticated(self) -> bool:
        return True

    @property
    def is_anonymous(self) -> bool:
        return False

    def get_id(self) -> str:
        return str(self.id)


class SalesProfile(db.Model):
    __tablename__ = "sales_profiles"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_sales_profiles_user"),
        CheckConstraint("sales_role IN ('SUPERVISOR','SALESMAN')", name="ck_sales_profiles_role"),
        CheckConstraint("sales_role = 'SUPERVISOR' OR supervisor_user_id IS NOT NULL", name="ck_sales_profiles_salesman_supervisor"),
        Index("ix_sales_profiles_role_active", "sales_role", "active", "user_id"),
        Index("ix_sales_profiles_supervisor", "supervisor_user_id", "active", "user_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    sales_role: Mapped[str] = mapped_column(String(16), nullable=False)
    supervisor_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    user: Mapped[User] = relationship("User", back_populates="sales_profile", foreign_keys=[user_id])
    supervisor_user: Mapped[User | None] = relationship("User", foreign_keys=[supervisor_user_id])

    @property
    def role_label(self) -> str:
        return "Supervisor" if self.sales_role == "SUPERVISOR" else "Salesman"


class UserModulePermission(db.Model):
    __tablename__ = "user_module_permissions"
    __table_args__ = (
        UniqueConstraint("user_id", "permission_key", name="uq_user_module_permissions_user_key"),
        CheckConstraint("NOT can_edit OR can_view", name="ck_user_module_permissions_edit_implies_view"),
        Index("ix_user_module_permissions_user", "user_id"),
        Index("ix_user_module_permissions_key", "permission_key"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    permission_key: Mapped[str] = mapped_column(String(96), nullable=False)
    can_view: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    can_edit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    user: Mapped[User] = relationship(back_populates="module_permissions")


class UserQuickModule(db.Model):
    """User-owned ordering for the static application module registry.

    ``module_key`` points to code-level navigation metadata only; it is not a
    business entity relationship and never replaces route/permission definitions.
    """

    __tablename__ = "user_quick_modules"
    __table_args__ = (
        UniqueConstraint("user_id", "module_key", name="uq_user_quick_modules_user_key"),
        UniqueConstraint("user_id", "position", name="uq_user_quick_modules_user_position"),
        CheckConstraint("position BETWEEN 1 AND 500", name="ck_user_quick_modules_position"),
        Index("ix_user_quick_modules_user_position", "user_id", "position"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    module_key: Mapped[str] = mapped_column(String(64), nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    user: Mapped[User] = relationship("User", back_populates="quick_modules")


class ReferenceCounter(db.Model):
    __tablename__ = "reference_counters"
    __table_args__ = (
        UniqueConstraint("prefix", "business_date", name="uq_reference_counter_prefix_date"),
        CheckConstraint("last_value >= 0", name="ck_reference_counter_nonnegative"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    business_date: Mapped[object] = mapped_column(Date, nullable=False)
    last_value: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)


class AuditEvent(db.Model):
    from sqlalchemy.ext.hybrid import hybrid_property

    @hybrid_property
    def display_reference(self):
        from SIERRA_HEALTHCARE.app.core.reference_presentation import linked_text
        return linked_text(self, self.reference)

    @display_reference.expression
    def display_reference(cls):
        from SIERRA_HEALTHCARE.app.core.reference_presentation import audit_reference_expression
        return audit_reference_expression(cls)

    @hybrid_property
    def display_summary(self):
        from SIERRA_HEALTHCARE.app.core.reference_presentation import linked_text
        return linked_text(self, self.summary)

    @display_summary.expression
    def display_summary(cls):
        from SIERRA_HEALTHCARE.app.core.reference_presentation import audit_summary_expression
        return audit_summary_expression(cls)

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_created_id", "created_at", "id"),
        Index("ix_audit_events_actor_created", "actor_id", "created_at"),
        Index("ix_audit_events_module_entity", "module", "entity_type"),
        Index("ix_audit_events_entity_order", "entity_type", "entity_id", "id"),
        Index("ix_audit_events_action_created", "action", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    actor_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    module: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    entity_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reference: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    event_metadata: Mapped[dict | None] = mapped_column("metadata", JSONB, nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    remote_addr: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(256), nullable=True)

    actor: Mapped[User | None] = relationship(back_populates="audit_events", lazy="selectin")
