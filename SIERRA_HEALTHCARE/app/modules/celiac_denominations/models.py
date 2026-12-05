from __future__ import annotations

from decimal import Decimal
from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.dialects.postgresql import JSONB

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow

BOX_TYPES = {"BIG_BOX": "Big Box", "SMALL_BOX": "Small Box"}
ITEM_CATEGORIES = {"BREAD": "Bread", "MEALS": "Meals"}


class CeliacItemDenomination(db.Model):
    __tablename__ = "celiac_item_denominations"
    __table_args__ = (
        UniqueConstraint("item_id", "box_type", name="uq_celiac_denomination_item_box"),
        CheckConstraint("box_type IN ('BIG_BOX','SMALL_BOX')", name="ck_celiac_denomination_box"),
        CheckConstraint("unit_of_measure = 'PCS'", name="ck_celiac_denomination_uom"),
        CheckConstraint("version > 0", name="ck_celiac_denomination_version"),
        CheckConstraint("denomination IS NULL OR (denomination >= 0 AND denomination <= 9223372036854775807 "
                        "AND denomination = trunc(denomination))", name="ck_celiac_denomination_quantity"),
        CheckConstraint("(is_required AND (denomination IS NULL OR denomination > 0)) OR "
                        "(NOT is_required AND denomination = 0)", name="ck_celiac_denomination_required"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    denomination_ref: Mapped[str] = mapped_column(String(40), nullable=False, unique=True, index=True)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    box_type: Mapped[str] = mapped_column(String(16), nullable=False)
    denomination: Mapped[Decimal | None] = mapped_column(Numeric(25, 6), nullable=True)
    unit_of_measure: Mapped[str] = mapped_column(String(24), nullable=False, default="PCS", server_default="PCS")
    is_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    item = relationship("Item")
    updated_by = relationship("User", foreign_keys=[updated_by_user_id])


class CeliacItemConfiguration(db.Model):
    """One shared category per Item; the existing box lines retain their IDs."""
    __tablename__ = "celiac_item_configurations"
    __table_args__ = (
        UniqueConstraint("item_id", name="uq_celiac_configuration_item"),
        CheckConstraint("category IS NULL OR category IN ('BREAD','MEALS')", name="ck_celiac_configuration_category"),
        CheckConstraint("version > 0", name="ck_celiac_configuration_version"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    configuration_ref: Mapped[str] = mapped_column(String(40), nullable=False, unique=True, index=True)
    item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("items.id", ondelete="RESTRICT"), nullable=False)
    category: Mapped[str | None] = mapped_column(String(16), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    created_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    item = relationship("Item")
    updated_by = relationship("User", foreign_keys=[updated_by_user_id])


class CeliacDenominationRevision(db.Model):
    """Immutable combined values saved by one authorized master edit."""
    __tablename__ = "celiac_denomination_revisions"
    __table_args__ = (
        UniqueConstraint("configuration_id", "version", name="uq_celiac_revision_configuration_version"),
        CheckConstraint("version > 0", name="ck_celiac_revision_version"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    revision_ref: Mapped[str] = mapped_column(String(40), nullable=False, unique=True, index=True)
    configuration_id: Mapped[int] = mapped_column(BigInteger,
        ForeignKey("celiac_item_configurations.id", ondelete="RESTRICT"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_values: Mapped[dict] = mapped_column(JSONB, nullable=False)
    current_values: Mapped[dict] = mapped_column(JSONB, nullable=False)
    actor_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
