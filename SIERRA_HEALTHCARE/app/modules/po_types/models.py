from __future__ import annotations
from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db

class POType(db.Model):
    __tablename__ = "po_types"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    # Stable Healthcare workflow binding. Display names remain editable; saved
    # Sales PO relationships keep their original PO Type IDs, including aliases.
    workflow_key: Mapped[str | None] = mapped_column(String(32), nullable=True)
    canonical_type_id: Mapped[int | None] = mapped_column(BigInteger,
        ForeignKey("po_types.id", ondelete="RESTRICT"), nullable=True)
    canonical_type = relationship("POType", remote_side=[id], foreign_keys=[canonical_type_id])
    background_color: Mapped[str] = mapped_column(String(7), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    created_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    updated_by_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    __table_args__ = (
        CheckConstraint("name = btrim(name) AND length(name) > 0", name="ck_po_types_name_trimmed"),
        CheckConstraint("background_color ~ '^#[0-9A-F]{6}$'", name="ck_po_types_hex_color"),
        Index("uq_po_types_name_ci", func.lower(name), unique=True),
        Index("ix_po_types_active_name", "is_active", "name"),
        Index("uq_po_types_workflow_key", "workflow_key", unique=True),
        Index("ix_po_types_canonical_type", "canonical_type_id"),
        CheckConstraint("workflow_key IS NULL OR workflow_key = 'CELIAC_TENDER'", name="ck_po_types_workflow_key"),
        CheckConstraint("canonical_type_id IS NULL OR (canonical_type_id <> id AND workflow_key IS NULL)",
                        name="ck_po_types_canonical_binding"),
    )
