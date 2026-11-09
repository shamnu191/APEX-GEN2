"""Normalized PostgreSQL lineage. JSON is limited to staged input/error snapshots.

No invoice headers/lines are fabricated. Opening quantities have BIGINT columns
and exact FK lineage; every applied import retains its source batch and actor.
"""
from __future__ import annotations
from sqlalchemy import (BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey,
                        Identity, Index, Integer, String, Text, UniqueConstraint, LargeBinary, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class OpeningImportBatch(db.Model):
    __tablename__ = 'operations_opening_import_batches'
    __table_args__ = (
        UniqueConstraint('reference', name='uq_ops_opening_import_ref'),
        CheckConstraint("state IN ('DRAFT','QUEUED','VALIDATING','REVALIDATING','VALID','INVALID','COMMIT_QUEUED','COMMITTING','COMMITTED','FAILED')", name='ck_ops_opening_import_state'),
        UniqueConstraint('created_by', 'request_key', name='uq_ops_import_request_key'),
        CheckConstraint("job_operation IS NULL OR job_operation IN ('VALIDATE','REVALIDATE','COMMIT')", name='ck_ops_import_operation'),
        Index('ix_ops_import_queue', 'state', 'lease_until', 'id'),
        Index('uq_ops_import_single_attempt', 'created_by', unique=True,
              postgresql_where=text("single_attempt AND dismissed_at IS NULL AND source_kind = 'XLSX' AND state IN ('QUEUED','VALIDATING','REVALIDATING','VALID','COMMIT_QUEUED','COMMITTING')")),
        Index('ix_ops_import_current_attempt', 'created_by', 'id',
              postgresql_where=text("dismissed_at IS NULL AND source_kind = 'XLSX' AND state IN ('QUEUED','VALIDATING','REVALIDATING','VALID','COMMIT_QUEUED','COMMITTING')")),
        CheckConstraint("existing_invoice_mode IN ('UNCLASSIFIED','ALL_INCLUDED','ALL_ADDITIONAL')", name='ck_ops_opening_import_mode'),
        Index('ix_ops_opening_import_actor_created', 'created_by', 'created_at', 'id'),
        Index('ix_ops_opening_import_hash', 'file_sha256'),
        Index('ix_ops_request_owner', 'created_by', 'id',
              postgresql_where=text("source_kind = 'REQUEST_XLSX'")),
        Index('ix_ops_request_expiry', 'expires_at', 'id',
              postgresql_where=text("cleaned_at IS NULL AND expires_at IS NOT NULL")),
        CheckConstraint("validation_cursor >= 0", name='ck_ops_request_cursor'),
        CheckConstraint("source_kind <> 'REQUEST_XLSX' OR (NOT single_attempt AND job_operation IS NULL AND lease_token IS NULL AND lease_until IS NULL)", name='ck_ops_request_no_executor'),
        CheckConstraint('comparison_version IN (0, 1)', name='ck_ops_import_comparison_version'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    reference: Mapped[str] = mapped_column(String(40), nullable=False)
    file_name: Mapped[str] = mapped_column(String(240), nullable=False)
    file_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default='DRAFT')
    existing_invoice_mode: Mapped[str] = mapped_column(String(24), nullable=False, default='UNCLASSIFIED')
    acknowledge_commitments: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reconciliation_reason: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    committed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    committed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    summary: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    # Legacy executor columns/indexes remain for audit and migration compatibility.
    # The 0101 database protocol fence forbids resuming old XLSX execution.
    single_attempt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')
    dismissed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    dismissed_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    request_key: Mapped[str | None] = mapped_column(String(64))
    source_kind: Mapped[str] = mapped_column(String(16), nullable=False, default='XLSX', server_default='XLSX')
    input_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default='0')
    job_operation: Mapped[str | None] = mapped_column(String(16))
    job_actor_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    queued_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[str | None] = mapped_column(String(64))
    lease_until: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    processed_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    total_rows: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(48))
    error_summary: Mapped[str | None] = mapped_column(Text)
    timings: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default='{}')
    # Request-driven temporary staging. No queue consumer or lease is involved.
    expires_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    cleaned_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    validation_cursor: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    source_digest: Mapped[str | None] = mapped_column(String(64))
    validated_digest: Mapped[str | None] = mapped_column(String(64))
    # Version zero retains the existing historical-opening import protocol.
    comparison_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default='0')
    compared_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))


class OpeningImportRow(db.Model):
    """Non-authoritative preview staging, not a second Sales Orders table."""
    __tablename__ = 'operations_opening_import_rows'
    __table_args__ = (
        UniqueConstraint('batch_id', 'excel_row', name='uq_ops_opening_stage_row'),
        Index('ix_ops_opening_stage_page', 'batch_id', 'excel_row'),
        Index('ix_ops_opening_stage_status', 'batch_id', 'status', 'excel_row'),
        Index('ix_ops_opening_stage_identity', 'batch_id', 'po_number', 'line_number'),
        Index('ix_ops_opening_stage_line', 'operations_line_id'),
        Index('ix_ops_opening_stage_source', 'po_number', 'line_number'),
        Index('ix_ops_opening_stage_item', 'item_id'),
        Index('ix_ops_import_stage_order', 'operations_order_id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    batch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_opening_import_batches.id', ondelete='RESTRICT'), nullable=False)
    excel_row: Mapped[int] = mapped_column(Integer, nullable=False)
    po_number: Mapped[str | None] = mapped_column(String(120))
    line_number: Mapped[str | None] = mapped_column(String(80))
    nupco_code: Mapped[str | None] = mapped_column(String(160))
    item_name: Mapped[str | None] = mapped_column(String(500))
    item_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('items.id', ondelete='RESTRICT'))
    po_type_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('po_types.id', ondelete='RESTRICT'))
    supervisor_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    salesman_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    operations_line_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('operations_order_lines.id', ondelete='RESTRICT'))
    operations_order_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('operations_orders.id', name='fk_ops_import_stage_order', ondelete='RESTRICT'))
    expected_record_hash: Mapped[str | None] = mapped_column(String(64))
    proposal_hash: Mapped[str | None] = mapped_column(String(64))
    po_qty: Mapped[int | None] = mapped_column(BigInteger)
    imported_remaining_qty: Mapped[int | None] = mapped_column(BigInteger)
    historical_invoiced_qty: Mapped[int | None] = mapped_column(BigInteger)
    existing_effective_qty: Mapped[int | None] = mapped_column(BigInteger)
    projected_effective_qty: Mapped[int | None] = mapped_column(BigInteger)
    current_remaining_qty: Mapped[int | None] = mapped_column(BigInteger)
    projected_remaining_qty: Mapped[int | None] = mapped_column(BigInteger)
    booked_qty: Mapped[int | None] = mapped_column(BigInteger)
    on_hold_qty: Mapped[int | None] = mapped_column(BigInteger)
    existing_invoice_mode: Mapped[str | None] = mapped_column(String(24))
    acknowledge_commitments: Mapped[bool | None] = mapped_column(Boolean)
    reconciliation_reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default='VALID')
    action: Mapped[str] = mapped_column(String(24), nullable=False, default='NEW_LINE')
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False)  # resolved preview, not FK authority
    input_snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))  # immutable normalized workbook input, temporary
    errors: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)


class SalesPOImportChange(db.Model):
    """Retained comparison/audit metadata linked to the canonical Sales PO line.

    Canonical business values remain in OperationsOrderLine's typed columns;
    these rows record one reviewed field difference for preview and audit.
    """
    __tablename__ = 'operations_po_import_changes'
    __table_args__ = (
        UniqueConstraint('stage_row_id', 'field_name', name='uq_ops_po_import_change_field'),
        CheckConstraint("value_type IN ('text','integer','decimal','date','reference')", name='ck_ops_po_import_change_value_type'),
        Index('ix_ops_po_import_change_batch', 'batch_id', 'id'),
        Index('ix_ops_po_import_change_line', 'operations_line_id', 'applied_at', 'id'),
        Index('ix_ops_po_import_change_stage', 'stage_row_id'),
        Index('ix_ops_po_import_change_actor', 'applied_by', 'applied_at', 'id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    batch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_opening_import_batches.id', ondelete='RESTRICT'), nullable=False)
    stage_row_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_opening_import_rows.id', ondelete='RESTRICT'), nullable=False)
    operations_order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_orders.id', ondelete='RESTRICT'), nullable=False)
    operations_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_order_lines.id', ondelete='RESTRICT'), nullable=False)
    field_name: Mapped[str] = mapped_column(String(64), nullable=False)
    column_label: Mapped[str] = mapped_column(String(120), nullable=False)
    value_type: Mapped[str] = mapped_column(String(16), nullable=False)
    change_type: Mapped[str] = mapped_column(String(24), nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, server_default=text('now()'))
    applied_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    applied_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))


class HistoricalOpening(db.Model):
    __tablename__ = 'operations_historical_openings'
    __table_args__ = (
        UniqueConstraint('operations_line_id', name='uq_ops_historical_opening_line'),
        UniqueConstraint('import_row_id', name='uq_ops_historical_opening_import_row'),
        CheckConstraint('original_po_qty >= 0 AND original_po_qty <= 2147483647', name='ck_ops_opening_po_qty'),
        CheckConstraint('imported_remaining_qty >= -2147483647 AND imported_remaining_qty <= original_po_qty', name='ck_ops_opening_remaining'),
        CheckConstraint('historical_invoiced_qty = original_po_qty - imported_remaining_qty', name='ck_ops_opening_derived'),
        CheckConstraint('version > 0', name='ck_ops_opening_version'),
        Index('ix_ops_opening_batch', 'import_batch_id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    operations_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_order_lines.id', ondelete='RESTRICT'), nullable=False)
    original_po_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    imported_remaining_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    historical_invoiced_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    import_batch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_opening_import_batches.id', ondelete='RESTRICT'), nullable=False)
    import_row_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_opening_import_rows.id', ondelete='RESTRICT'), nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    updated_at: Mapped[object | None] = mapped_column(DateTime(timezone=True))
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class OpeningInvoiceMatch(db.Model):
    __tablename__ = 'operations_opening_invoice_matches'
    __table_args__ = (
        UniqueConstraint('invoice_line_id', name='uq_ops_opening_match_invoice_line'),
        CheckConstraint('matched_qty > 0', name='ck_ops_opening_match_qty'),
        Index('ix_ops_opening_match_opening', 'opening_id', 'invoice_line_id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    opening_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_historical_openings.id', ondelete='RESTRICT'), nullable=False)
    invoice_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('invoice_lines.id', ondelete='RESTRICT'), nullable=False)
    matched_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    import_batch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('operations_opening_import_batches.id', ondelete='RESTRICT'))


class OpeningCorrection(db.Model):
    __tablename__ = 'operations_opening_corrections'
    __table_args__ = (
        UniqueConstraint('opening_id', 'version', name='uq_ops_opening_correction_version'),
        Index('ix_ops_opening_correction_actor', 'created_by', 'created_at'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    opening_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_historical_openings.id', ondelete='RESTRICT'), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    old_remaining_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    new_remaining_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    old_historical_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    new_historical_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class OpeningImportInvoiceSelection(db.Model):
    """Explicit preview evidence for mixed pre-existing invoices on one PO Line."""
    __tablename__ = 'operations_opening_import_invoice_selections'
    __table_args__ = (
        UniqueConstraint('stage_row_id', 'invoice_line_id', name='uq_ops_opening_stage_invoice'),
        CheckConstraint('matched_qty > 0', name='ck_ops_opening_stage_match_qty'),
        Index('ix_ops_opening_stage_match_invoice', 'invoice_line_id'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    stage_row_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_opening_import_rows.id', ondelete='RESTRICT'), nullable=False)
    invoice_line_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('invoice_lines.id', ondelete='RESTRICT'), nullable=False)
    matched_qty: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    reason: Mapped[str] = mapped_column(Text, nullable=False)


class OpeningImportFileChunk(db.Model):
    """Bounded durable XLSX source chunks in the SAME PostgreSQL database."""
    __tablename__ = 'operations_import_file_chunks'
    __table_args__ = (
        UniqueConstraint('batch_id', 'ordinal', name='uq_ops_import_file_chunk'),
        CheckConstraint('ordinal >= 0 AND octet_length(content) BETWEEN 1 AND 262144', name='ck_ops_import_file_chunk_size'),
    )
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    batch_id: Mapped[int] = mapped_column(BigInteger, ForeignKey('operations_opening_import_batches.id', ondelete='RESTRICT'), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    content: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class OpeningImportWorker(db.Model):
    """Heartbeat/progress is separate from the business transaction's batch lock.

    No business balances live here. current_batch_id is an actual BIGINT FK.
    """
    __tablename__ = 'operations_import_workers'
    __table_args__ = (UniqueConstraint('instance', name='uq_ops_import_worker_instance'),
        Index('ix_ops_import_worker_seen', 'last_seen_at'),)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    instance: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_seen_at: Mapped[object] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    current_batch_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey('operations_opening_import_batches.id', ondelete='SET NULL'))
    lease_token: Mapped[str | None] = mapped_column(String(64))
    phase: Mapped[str | None] = mapped_column(String(48))
    processed_rows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    total_rows: Mapped[int | None] = mapped_column(Integer)
    code_revision: Mapped[str] = mapped_column(String(32), nullable=False, default='20261026_0100')
