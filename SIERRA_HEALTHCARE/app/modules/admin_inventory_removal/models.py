"""Permanent evidence for an item-scoped Healthcare stock removal.

This is operation metadata, not an inventory balance or a second stock ledger.
Canonical removals, movements and commitment releases remain in their existing
business tables and are referenced by the immutable result snapshot.
"""
from __future__ import annotations

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class AdminInventoryRemovalRun(db.Model):
    __tablename__ = "admin_inventory_removal_runs"
    __table_args__ = (
        UniqueConstraint("removal_ref", name="uq_admin_item_removal_ref"),
        UniqueConstraint("request_key", name="uq_admin_item_removal_request"),
        CheckConstraint("workspace = 'healthcare'", name="ck_admin_item_removal_workspace"),
        CheckConstraint("status IN ('RUNNING','COMPLETED')", name="ck_admin_item_removal_status"),
        CheckConstraint("length(btrim(remarks)) > 0", name="ck_admin_item_removal_remarks"),
        Index("ix_admin_item_removal_created", "created_at", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    removal_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    request_key: Mapped[str] = mapped_column(String(36), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    workspace: Mapped[str] = mapped_column(String(16), nullable=False, default="healthcare")
    database_name: Mapped[str] = mapped_column(String(128), nullable=False)
    database_instance_id: Mapped[str] = mapped_column(String(36), nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    actor_username: Mapped[str] = mapped_column(String(160), nullable=False)
    remarks: Mapped[str] = mapped_column(Text, nullable=False)
    snapshot_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    before_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    result: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    completed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
