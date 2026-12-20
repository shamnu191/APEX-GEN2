"""Production lineage and QA decisions. Stock lives in the Sierra Life inventory ledger."""
from sqlalchemy import (BigInteger, Boolean, CheckConstraint, Column, Date, DateTime,
                        ForeignKey, Identity, Index, Integer, String, Text, UniqueConstraint,
                        text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import relationship, query_expression

from ...core.timezone import utcnow
from ...extensions import db


class Batch(db.Model):
    __tablename__ = 'flow_batch'
    __table_args__ = (
        UniqueConstraint('item_id', 'batch_number', name='uq_flow_batch_number'),
        CheckConstraint("status in ('RUNNING','PAUSED','COMPLETED')"),
        CheckConstraint("length(trim(batch_number)) > 0"),
        CheckConstraint("planned_qty > 0 AND produced_qty >= 0 AND loss_qty >= 0 AND "
                        "produced_qty + loss_qty <= planned_qty AND released_qty >= 0 AND "
                        "rejected_qty >= 0 AND rejected_qty + released_qty <= produced_qty"),
        CheckConstraint("status <> 'COMPLETED' OR (completed_at IS NOT NULL AND "
                        "(produced_qty = 0 OR (mfg_date IS NOT NULL AND exp_date > mfg_date AND "
                        "exp_date IS NOT NULL AND location_id IS NOT NULL AND quarantine_at IS NOT NULL)))"),
        Index('ix_flow_batch_line_status', 'line_id', 'status', 'id'),
        Index('ix_flow_batch_qa', 'status', 'held', 'quarantine_at'),
        CheckConstraint("released_position_id IS NULL OR managed_quarantine",
                        name='ck_flow_batch_managed_release_0313'),
        CheckConstraint("released_position_id IS NULL OR released_position_id <> inventory_position_id",
                        name='ck_flow_batch_separate_positions_0313'),
        CheckConstraint("NOT managed_quarantine OR released_qty = 0 OR released_position_id IS NOT NULL",
                        name='ck_flow_batch_released_destination_0313'),
        Index('uq_flow_active_line', 'line_id', unique=True,
              postgresql_where=text("status IN ('RUNNING','PAUSED')")),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    production_order_id = Column(BigInteger, ForeignKey('flow_production_order.id'), index=True)
    completion_id = Column(BigInteger, ForeignKey('flow_production_completion.id'))
    is_run = Column(Boolean, nullable=False, default=False, server_default='false')
    slot_id = Column(BigInteger, ForeignKey('flow_slot.id'), unique=True)  # null for opening stock
    line_id = Column(BigInteger, ForeignKey('flow_line.id'), nullable=False)
    item_id = Column(BigInteger, ForeignKey('items.id'), nullable=False)
    batch_number = Column(String(128), nullable=False, index=True)
    planned_qty = Column(BigInteger, nullable=False)
    produced_qty = Column(BigInteger, nullable=False, default=0)
    loss_qty = Column(BigInteger, nullable=False, default=0)
    released_qty = Column(BigInteger, nullable=False, default=0)
    rejected_qty = Column(BigInteger, nullable=False, default=0)
    status = Column(String(12), nullable=False)
    revision = Column(Integer, nullable=False, default=1)
    held = Column(Boolean, nullable=False, default=False)
    operator_id = Column(BigInteger, ForeignKey('users.id'), nullable=False)
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    quarantine_at = Column(DateTime(timezone=True))
    mfg_date = Column(Date)
    exp_date = Column(Date, index=True)
    expected_release_date = Column(Date)
    location_id = Column(BigInteger, ForeignKey('locations.id'), index=True)
    inventory_position_id = Column(BigInteger, ForeignKey('inventory_receipt_locations.id'), unique=True)
    # New production enters the protected Quarantine position. A Quality
    # release moves only released units into canonical Pending Allocation
    # on that same receipt. Earlier Unallocated positions remain addressable by
    # Pending Allocation; historical stock moves only on an explicit QA release.
    managed_quarantine = Column(Boolean, nullable=False, default=False, server_default='false')
    released_position_id = Column(BigInteger, ForeignKey('inventory_receipt_locations.id'), unique=True)
    remarks = Column(Text)
    item = relationship('Item')
    line = relationship('ProductionLine')
    operator = relationship('User')
    location = relationship('Location')
    inventory_position = relationship('InventoryReceiptLocation', foreign_keys=[inventory_position_id])
    released_position = relationship('InventoryReceiptLocation', foreign_keys=[released_position_id])
    direct_output = relationship('DirectOutput', back_populates='batch', uselist=False)
    allocations = relationship('BatchAllocation', order_by='BatchAllocation.id')
    checks = relationship('QualityCheck', order_by='QualityCheck.id')

    @property
    def holding_days(self):
        if not self.quarantine_at:return 0
        from .production import today, zone
        return max(0,(today()-self.quarantine_at.astimezone(zone()).date()).days)

    @property
    def quarantine_qty(self):
        return self.produced_qty - self.released_qty - self.rejected_qty

    @property
    def ready_qty(self):
        return sum(a.ready_qty for a in self.allocations)

    @property
    def dispatched_qty(self):
        return sum(a.dispatched_qty for a in self.allocations)

    @property
    def stock_location(self):
        """Actual storage destination of released stock; Quarantine otherwise."""
        if self.managed_quarantine and self.inventory_position:
            physical = [p for p in self.inventory_position.receipt.allocations
                        if p.id != self.inventory_position_id and p.quantity > 0 and
                        p.location.location_kind in ('PHYSICAL', 'AISLE')]
            if physical:
                return physical[0].location
            if self.released_position:
                return self.released_position.location
        return self.location


class BatchAllocation(db.Model):
    """Physical provenance by work item. Ready and dispatch are subsets of release."""
    __tablename__ = 'flow_batch_allocation'
    __table_args__ = (
        UniqueConstraint('batch_id', 'work_id', name='uq_flow_batch_work'),
        CheckConstraint('planned_qty > 0 AND produced_qty BETWEEN 0 AND planned_qty AND '
                        'released_qty >= 0 AND rejected_qty >= 0 AND ready_qty >= 0 AND dispatched_qty >= 0 '
                        'AND ready_qty + dispatched_qty <= released_qty '
                        'AND released_qty + rejected_qty <= produced_qty'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    batch_id = Column(BigInteger, ForeignKey('flow_batch.id'), nullable=False)
    work_id = Column(BigInteger, ForeignKey('flow_work.id'), nullable=False, index=True)
    bom_id = Column(BigInteger, ForeignKey('flow_bom.id'), nullable=True, index=True)
    schedule_id = Column(BigInteger, ForeignKey('flow_schedule.id'), index=True)
    planned_qty = Column(BigInteger, nullable=False)
    produced_qty = Column(BigInteger, nullable=False, default=0)
    released_qty = Column(BigInteger, nullable=False, default=0)
    rejected_qty = Column(BigInteger, nullable=False, default=0)
    ready_qty = Column(BigInteger, nullable=False, default=0)
    dispatched_qty = Column(BigInteger, nullable=False, default=0)
    work = relationship('Work')
    placeable_qty = query_expression()


class ProductionEvent(db.Model):
    __tablename__ = 'flow_production_event'
    __table_args__ = (
        Index('ix_flow_event_batch_time', 'batch_id', 'id'),
        CheckConstraint('downtime_minutes >= 0'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    batch_id = Column(BigInteger, ForeignKey('flow_batch.id'), nullable=False)
    action = Column(String(60), nullable=False, index=True)
    remarks = Column(Text, nullable=False)
    downtime_minutes = Column(Integer, nullable=False, default=0)
    actor_id = Column(BigInteger, ForeignKey('users.id'), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    actor = relationship('User')


class CheckDefinition(db.Model):
    """Optional product-specific checks. Changes affect future batches only."""
    __tablename__ = 'flow_check_definition'
    __table_args__ = (UniqueConstraint('item_id', 'name', name='uq_flow_item_check'),)
    id = Column(BigInteger, Identity(), primary_key=True)
    item_id = Column(BigInteger, ForeignKey('items.id'), nullable=False)
    name = Column(String(180), nullable=False)
    evidence_required = Column(Boolean, nullable=False)
    active = Column(Boolean, nullable=False, default=True)


class QualityCheck(db.Model):
    """Current test state; every result/retest persists in the action history."""
    __tablename__ = 'flow_quality_check'
    __table_args__ = (
        UniqueConstraint('batch_id', 'name', name='uq_flow_batch_check'),
        CheckConstraint("status IN ('PENDING','PASSED','FAILED')"),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    batch_id = Column(BigInteger, ForeignKey('flow_batch.id'), nullable=False)
    definition_id = Column(BigInteger, ForeignKey('flow_check_definition.id'), index=True)
    name = Column(String(180), nullable=False)
    status = Column(String(10), nullable=False, default='PENDING', index=True)
    evidence_required = Column(Boolean, nullable=False, default=False)
    document_id = Column(BigInteger, ForeignKey('flow_document.id'), index=True)
    inspection_hold = Column(Boolean)
    result = Column(Text)
    checked_by = Column(BigInteger, ForeignKey('users.id'))
    checked_at = Column(DateTime(timezone=True))


class QualityDecision(db.Model):
    __tablename__ = 'flow_quality_decision'
    __table_args__ = (
        CheckConstraint('released_qty >= 0 AND rejected_qty >= 0 AND remaining_qty >= 0 '
                        'AND released_qty + rejected_qty > 0 AND (released_qty = 0 OR verified)'),
        Index('ix_flow_decision_batch_time', 'batch_id', 'created_at'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    batch_id = Column(BigInteger, ForeignKey('flow_batch.id'), nullable=False)
    request_key = Column(String(128), unique=True)  # NULL only on historical decisions
    payload_sha256 = Column(String(64))
    released_qty = Column(BigInteger, nullable=False)
    rejected_qty = Column(BigInteger, nullable=False)
    remaining_qty = Column(BigInteger, nullable=False)
    verified = Column(Boolean, nullable=False)
    remarks = Column(Text, nullable=False)
    approver_id = Column(BigInteger, ForeignKey('users.id'), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    evidence = Column(JSONB, nullable=False)
    breakdown = Column(JSONB, nullable=False)
    approver = relationship('User')
