"""Draft snapshots and submission identity, never a second stock/booking ledger."""
from __future__ import annotations
from sqlalchemy import BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Identity, Index, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class AutoAllocationDraft(db.Model):
    __tablename__ = "auto_allocation_drafts"
    __table_args__ = (
        UniqueConstraint("draft_ref", name="uq_auto_allocation_drafts_ref"),
        UniqueConstraint("submission_key", name="uq_auto_allocation_drafts_submission"),
        CheckConstraint("status IN ('DRAFT','BOOKED','DELETED')", name="ck_auto_allocation_draft_status"),
        CheckConstraint("version > 0", name="ck_auto_allocation_draft_version"),
        Index("ix_auto_allocation_drafts_owner_status_updated", "created_by", "status", "updated_at", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    draft_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    submission_key: Mapped[str] = mapped_column(String(36), nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="DRAFT", server_default="DRAFT")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    filter_context: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    submission_digest: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    booked_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    creator = relationship("User", foreign_keys=[created_by])
    lines: Mapped[list["AutoAllocationDraftLine"]] = relationship(
        back_populates="draft", cascade="all, delete-orphan", order_by="AutoAllocationDraftLine.id", lazy="selectin")


class AutoAllocationDraftLine(db.Model):
    __tablename__ = "auto_allocation_draft_lines"
    __table_args__ = (
        UniqueConstraint("draft_id", "operations_entry_id", name="uq_auto_allocation_draft_line"),
        CheckConstraint("proposed_qty >= 0", name="ck_auto_allocation_draft_qty"),
        Index("ix_auto_allocation_draft_lines_draft", "draft_id", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    draft_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("auto_allocation_drafts.id", ondelete="CASCADE"), nullable=False)
    operations_entry_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("operations_order_lines.id", ondelete="RESTRICT"), nullable=False)
    proposed_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    booking_reference: Mapped[str | None] = mapped_column(String(32))
    delivery_date: Mapped[object | None] = mapped_column(Date)
    validation_state: Mapped[str] = mapped_column(String(64), nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    booking_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("operations_bookings.id", ondelete="RESTRICT"))
    draft: Mapped[AutoAllocationDraft] = relationship(back_populates="lines")
    batches: Mapped[list["AutoAllocationDraftBatch"]] = relationship(
        cascade="all, delete-orphan", order_by="AutoAllocationDraftBatch.id", lazy="selectin")


class AutoAllocationDraftBatch(db.Model):
    __tablename__ = "auto_allocation_draft_batches"
    __table_args__ = (
        UniqueConstraint("draft_line_id", "inventory_allocation_id", name="uq_auto_allocation_draft_batch_source"),
        CheckConstraint("proposed_qty > 0", name="ck_auto_allocation_draft_batch_qty"),
        Index("ix_auto_allocation_draft_batches_line", "draft_line_id", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    draft_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("auto_allocation_draft_lines.id", ondelete="CASCADE"), nullable=False)
    inventory_allocation_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_receipt_locations.id", ondelete="RESTRICT"), nullable=False)
    inventory_receipt_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=False)
    proposed_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
