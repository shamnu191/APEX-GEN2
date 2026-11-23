from __future__ import annotations
from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class FacilityType(db.Model):
    __tablename__ = "facility_types"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    __table_args__ = (
        CheckConstraint("name = btrim(name) AND length(name) > 0", name="ck_facility_types_name_trimmed"),
        CheckConstraint("description IS NULL OR length(description) <= 2000", name="ck_facility_types_description_length"),
        Index("uq_facility_types_name_ci", func.lower(name), unique=True),
        Index("ix_facility_types_active_name", "is_active", "name"),
    )
