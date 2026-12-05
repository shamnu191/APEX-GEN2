"""Saved direct availability plans and retained historical reservation lineage.

New PROPOSED plans store informational batch snapshots only. Historical ACTIVE
positions remain authoritative until a proven, audited release corrects them.
"""
from sqlalchemy import BigInteger, Identity, String, ForeignKey, CheckConstraint, UniqueConstraint, Index
from sqlalchemy.dialects.postgresql import JSONB
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow


class DirectAllocation(db.Model):
    __tablename__ = 'direct_excel_allocations'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    reference = db.Column(String(40), nullable=False, unique=True)
    mode = db.Column(String(24), nullable=False, default='DIRECT_ENTRY')
    submission_key = db.Column(String(80), nullable=False, unique=True)
    request_digest = db.Column(String(64), nullable=False)
    status = db.Column(String(24), nullable=False, default='PROPOSED')
    link_status = db.Column(String(24), nullable=False, default='NOT_REQUIRED')
    created_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, default=utcnow)
    closed_by = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'))
    closed_at = db.Column(db.DateTime(timezone=True))
    close_reason = db.Column(db.Text)
    lines = db.relationship('DirectAllocationLine', lazy='selectin', order_by='DirectAllocationLine.excel_row')
    __table_args__ = (
        CheckConstraint("mode = 'DIRECT_ENTRY'", name='ck_direct_excel_mode'),
        CheckConstraint("status IN ('ACTIVE','UNALLOCATED','RELEASED','CANCELLED','PROPOSED')", name='ck_direct_excel_status'),
        CheckConstraint("link_status IN ('PENDING_PO_LINK','NOT_REQUIRED')", name='ck_direct_excel_link_status'),
        Index('ix_direct_excel_created', 'created_at', 'id'),
    )


class DirectAllocationLine(db.Model):
    __tablename__ = 'direct_excel_allocation_lines'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    allocation_id = db.Column(BigInteger, ForeignKey('direct_excel_allocations.id', ondelete='RESTRICT'), nullable=False)
    excel_row = db.Column(db.Integer, nullable=False)
    po_number = db.Column(String(120))
    line_number = db.Column(String(80))
    item_id = db.Column(BigInteger, ForeignKey('items.id', ondelete='RESTRICT'), nullable=False)
    requested_qty = db.Column(BigInteger, nullable=False)
    reserved_qty = db.Column(BigInteger, nullable=False)
    snapshot = db.Column(JSONB, nullable=False)
    positions = db.relationship('DirectAllocationPosition', lazy='selectin', order_by='DirectAllocationPosition.id')
    __table_args__ = (
        UniqueConstraint('allocation_id', 'excel_row', name='uq_direct_excel_requirement'),
        CheckConstraint('requested_qty > 0 AND reserved_qty >= 0 AND reserved_qty <= requested_qty', name='ck_direct_excel_line_qty'),
        Index('ix_direct_excel_lines_item', 'item_id'),
    )


class DirectAllocationPosition(db.Model):
    __tablename__ = 'direct_excel_allocation_positions'
    id = db.Column(BigInteger, Identity(), primary_key=True)
    line_id = db.Column(BigInteger, ForeignKey('direct_excel_allocation_lines.id', ondelete='RESTRICT'), nullable=False)
    inventory_receipt_id = db.Column(BigInteger, ForeignKey('inventory_receipts.id', ondelete='RESTRICT'), nullable=False)
    inventory_allocation_id = db.Column(BigInteger, ForeignKey('inventory_receipt_locations.id', ondelete='RESTRICT'), nullable=False)
    location_id = db.Column(BigInteger, ForeignKey('locations.id', ondelete='RESTRICT'), nullable=False)
    allocated_qty = db.Column(BigInteger, nullable=False)
    __table_args__ = (
        UniqueConstraint('line_id', 'inventory_allocation_id', name='uq_direct_excel_line_source'),
        CheckConstraint('allocated_qty >= 0', name='ck_direct_excel_position_qty'),
        Index('ix_direct_excel_source', 'inventory_allocation_id'),
        Index('ix_direct_excel_receipt', 'inventory_receipt_id'),
    )


def active_positions_statement():
    from sqlalchemy import select
    return (select(DirectAllocationPosition).join(DirectAllocationLine, DirectAllocationLine.id == DirectAllocationPosition.line_id)
            .join(DirectAllocation, DirectAllocation.id == DirectAllocationLine.allocation_id)
            .where(DirectAllocation.status == 'ACTIVE', DirectAllocationPosition.allocated_qty > 0))


def locked_positions(ids):
    return list(db.session.scalars(active_positions_statement()
        .where(DirectAllocationPosition.inventory_allocation_id.in_(sorted(set(ids))))
        .order_by(DirectAllocationPosition.inventory_allocation_id, DirectAllocationPosition.id)
        .with_for_update(of=DirectAllocationPosition).execution_options(populate_existing=True))) if ids else []
