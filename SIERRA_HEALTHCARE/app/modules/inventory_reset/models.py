"""Permanent administration evidence, outside the operational deletion graph.

Source IDs in snapshots and retirement records are deliberately external
identifiers, not foreign keys to disposable operational records. Master/user
references and the administrator audit remain in the Healthcare database.
"""
from __future__ import annotations

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db


class InventoryResetBackup(db.Model):
    __tablename__ = "inventory_reset_backups"
    __table_args__ = (
        UniqueConstraint("reference", name="uq_inventory_reset_backups_reference"),
        CheckConstraint("workspace = 'healthcare'", name="ck_inventory_reset_backup_workspace"),
        CheckConstraint("mode IN ('INVENTORY_ONLY','COMPLETE_OPERATIONS')", name="ck_inventory_reset_backup_mode"),
        CheckConstraint("status = 'VERIFIED'", name="ck_inventory_reset_backup_status"),
        CheckConstraint("artifact_size > 0", name="ck_inventory_reset_backup_size"),
        Index("ix_inventory_reset_backups_verified", "verified_at"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    reference: Mapped[str] = mapped_column(String(64), nullable=False)
    workspace: Mapped[str] = mapped_column(String(16), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    scope_version: Mapped[str] = mapped_column(String(32), nullable=False)
    database_name: Mapped[str] = mapped_column(String(128), nullable=False)
    database_instance_id: Mapped[str] = mapped_column(String(36), nullable=False)
    preflight_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    operator_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    operator_auth_version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    verified_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False)
    artifact_path: Mapped[str] = mapped_column(Text, nullable=False)
    artifact_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    artifact_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    verification_method: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    proof: Mapped[dict] = mapped_column(JSONB, nullable=False)
    proof_hmac: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)


class InventoryResetRun(db.Model):
    __tablename__ = "inventory_reset_runs"
    __table_args__ = (
        UniqueConstraint("reset_ref", name="uq_inventory_reset_runs_ref"),
        UniqueConstraint("request_key", name="uq_inventory_reset_runs_request_key"),
        CheckConstraint("workspace = 'healthcare'", name="ck_inventory_reset_run_workspace"),
        CheckConstraint("mode IN ('INVENTORY_ONLY','COMPLETE_OPERATIONS')", name="ck_inventory_reset_run_mode"),
        CheckConstraint("status IN ('RUNNING','COMPLETED','FAILED')", name="ck_inventory_reset_run_status"),
        CheckConstraint("length(trim(reason)) >= 10", name="ck_inventory_reset_run_reason"),
        Index("ix_inventory_reset_runs_created", "created_at", "id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    reset_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    request_key: Mapped[str] = mapped_column(String(36), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    workspace: Mapped[str] = mapped_column(String(16), nullable=False)
    database_name: Mapped[str] = mapped_column(String(128), nullable=False)
    database_instance_id: Mapped[str] = mapped_column(String(36), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    scope_version: Mapped[str] = mapped_column(String(32), nullable=False)
    scope: Mapped[str] = mapped_column(String(160), nullable=False)
    actor_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    actor_username: Mapped[str] = mapped_column(String(160), nullable=False)
    actor_auth_version: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    backup_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("inventory_reset_backups.id", ondelete="RESTRICT"), nullable=True)
    preflight_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    completed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    before_snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    verification: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class InventoryResetRetiredSource(db.Model):
    """Permanent source tombstones prevent stale imports/events recreating data."""
    __tablename__ = "inventory_reset_retired_sources"
    __table_args__ = (
        UniqueConstraint("source_table", "source_id", name="uq_inventory_reset_retired_source_id"),
        UniqueConstraint("source_table", "source_key", name="uq_inventory_reset_retired_source_key"),
        CheckConstraint("source_id IS NOT NULL OR source_key IS NOT NULL", name="ck_inventory_reset_retired_source_identity"),
        Index("ix_inventory_reset_retired_sources_run", "run_id"),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    run_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("inventory_reset_runs.id", ondelete="RESTRICT"), nullable=False)
    source_table: Mapped[str] = mapped_column(String(96), nullable=False)
    source_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source_key: Mapped[str | None] = mapped_column(String(240), nullable=True)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
