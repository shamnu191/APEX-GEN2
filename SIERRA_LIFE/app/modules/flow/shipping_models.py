"""Local extensions to the canonical Ready and Dispatch lines.

Loads carry transport and approval details only. Staged quantities are always
read from ReadyToShipLine, shipped quantities from the canonical dispatch and
received quantities from signed Healthcare receipt acknowledgements.
"""
from sqlalchemy import (BigInteger, Boolean, CheckConstraint, Column, Date, DateTime,
                        ForeignKey, Identity, Index, String, Text, UniqueConstraint)
from sqlalchemy.orm import relationship
from ...extensions import db
from ...core.timezone import utcnow


class DispatchConfirmation(db.Model):
    """One reviewed confirmation, with canonical per-PO dispatch identities.

    This is an idempotency/audit boundary, never an inventory balance. The
    existing Ready, Dispatch and stock movement rows remain authoritative.
    """
    __tablename__ = 'flow_dispatch_confirmation'
    id = Column(BigInteger, Identity(), primary_key=True)
    request_key = Column(String(80), nullable=False, unique=True)
    payload_sha256 = Column(String(64), nullable=False)
    actor_id = Column(BigInteger, ForeignKey('users.id'), nullable=False, index=True)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        CheckConstraint('length(request_key) BETWEEN 16 AND 80', name='ck_flow_dispatch_confirmation_key'),
    )


class Load(db.Model):
    __tablename__ = 'flow_load'
    __table_args__ = (
        CheckConstraint("approval IN ('PENDING','APPROVED','REJECTED','CANCELLED')"),
        CheckConstraint("settlement IN ('OPEN','PENDING','REJECTED','ACCEPTED')"),
        CheckConstraint("eta >= planned"),
        CheckConstraint("dispatch_id IS NULL OR approval='APPROVED'"),
        Index('ix_flow_load_stage', 'approval', 'planned', 'id'),
        Index('ix_flow_load_work', 'work_id', 'id'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    # Anchor for attachment ownership. All selected works share one customer PO.
    work_id = Column(BigInteger, ForeignKey('flow_work.id'), nullable=False)
    ready_id = Column(BigInteger, ForeignKey('ready_to_ship.id'), unique=True, nullable=False)
    dispatch_id = Column(BigInteger, ForeignKey('purchase_order_dispatches.id'), unique=True)
    confirmation_id = Column(BigInteger, ForeignKey('flow_dispatch_confirmation.id'), index=True)
    delivery_request_id = Column(BigInteger, ForeignKey('flow_delivery_request.id'), index=True)
    destination_warehouse_id = Column(BigInteger)
    version = Column(BigInteger, nullable=False)
    partial = Column(Boolean, nullable=False)
    approval = Column(String(12), nullable=False)
    response = Column(Text)
    responder = Column(String(128))  # external identity from signed response
    answered_at = Column(DateTime(timezone=True))
    planned = Column(Date, nullable=False)
    eta = Column(Date, nullable=False)
    destination = Column(String(255), nullable=False)
    carrier = Column(String(180))
    driver = Column(String(180))
    vehicle = Column(String(80))
    transit_at = Column(DateTime(timezone=True))
    delivered_at = Column(DateTime(timezone=True))
    settlement = Column(String(12), nullable=False, default='OPEN')
    resolution = Column(Text)
    resolution_response = Column(Text)
    resolved_by = Column(String(128))
    resolved_at = Column(DateTime(timezone=True))
    receipt_digest = Column(String(64))
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    ready = relationship('ReadyToShip')
    dispatch = relationship('PurchaseOrderDispatch')
    lines = relationship('LoadLine', order_by='LoadLine.id')


class LoadLine(db.Model):
    __tablename__ = 'flow_load_line'
    __table_args__ = (
        UniqueConstraint('load_id', 'work_id'),
        CheckConstraint("missing >= 0 AND disputed >= 0 AND rejected >= 0"),
        Index('ix_flow_load_line_work', 'work_id', 'id'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    load_id = Column(BigInteger, ForeignKey('flow_load.id'), nullable=False)
    work_id = Column(BigInteger, ForeignKey('flow_work.id'), nullable=False)
    ready_line_id = Column(BigInteger, ForeignKey('ready_to_ship_lines.id'), unique=True, nullable=False)
    missing = Column(BigInteger, nullable=False, default=0)
    disputed = Column(BigInteger, nullable=False, default=0)
    rejected = Column(BigInteger, nullable=False, default=0)
    issue = Column(Text)
    ready_line = relationship('ReadyToShipLine')
    picks = relationship('LoadPick', order_by='LoadPick.id', lazy='selectin')

    @property
    def current_qty(self):
        """Original staging less explicitly re-attributed prepared quantities."""
        return sum(pick.current_qty for pick in self.picks)


class LoadPick(db.Model):
    __tablename__ = 'flow_load_pick'
    __table_args__ = (
        UniqueConstraint('load_line_id', 'allocation_id'),
        CheckConstraint('qty > 0'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    load_line_id = Column(BigInteger, ForeignKey('flow_load_line.id'), nullable=False)
    allocation_id = Column(BigInteger, ForeignKey('flow_batch_allocation.id'), index=True, nullable=False)
    qty = Column(BigInteger, nullable=False)
    positions = relationship('LoadPickPosition', order_by='LoadPickPosition.id')
    transfers = relationship('PreparedPickTransfer', foreign_keys='PreparedPickTransfer.source_pick_id',
                             lazy='selectin', order_by='PreparedPickTransfer.id')

    @property
    def current_qty(self):
        return self.qty - sum(row.qty for row in self.transfers)


class LoadPickPosition(db.Model):
    """Exact canonical source position reserved by a physical finished-goods pick."""
    __tablename__ = 'flow_load_pick_position'
    id = Column(BigInteger, Identity(), primary_key=True)
    pick_id = Column(BigInteger, ForeignKey('flow_load_pick.id'), nullable=False, index=True)
    position_id = Column(BigInteger, ForeignKey('inventory_receipt_locations.id'), nullable=False, index=True)
    qty = Column(BigInteger, nullable=False)
    position = relationship('InventoryReceiptLocation')
    releases = relationship('PreparedPositionRelease', lazy='selectin', order_by='PreparedPositionRelease.id')
    __table_args__ = (UniqueConstraint('pick_id', 'position_id', name='uq_flow_load_pick_position'),
                     CheckConstraint('qty>0'))

    @property
    def current_qty(self):
        return self.qty - sum(row.qty for row in self.releases)


class PreparedPickTransfer(db.Model):
    """Exact prepared quantity moved to a subsequent confirmed dispatch pick.

    The original pick and source selection are retained. Its canonical Ready
    release records the reduced reservation; the target pick records the actual
    dispatch. Unselected quantities and their identities remain unchanged.
    """
    __tablename__ = 'flow_prepared_pick_transfer'
    id = Column(BigInteger, Identity(), primary_key=True)
    source_pick_id = Column(BigInteger, ForeignKey('flow_load_pick.id'), nullable=False, index=True)
    target_pick_id = Column(BigInteger, ForeignKey('flow_load_pick.id'), nullable=False, index=True)
    ready_release_id = Column(BigInteger, ForeignKey('ready_to_ship_releases.id'), nullable=False, index=True)
    qty = Column(BigInteger, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    __table_args__ = (
        UniqueConstraint('source_pick_id', 'target_pick_id', name='uq_flow_prepared_pick_transfer'),
        CheckConstraint('qty>0 AND source_pick_id<>target_pick_id', name='ck_flow_prepared_pick_transfer'),
    )


class PreparedPositionRelease(db.Model):
    """Permanent release of a selected part of an older position reservation."""
    __tablename__ = 'flow_prepared_position_release'
    id = Column(BigInteger, Identity(), primary_key=True)
    transfer_id = Column(BigInteger, ForeignKey('flow_prepared_pick_transfer.id'), nullable=False, index=True)
    source_position_id = Column(BigInteger, ForeignKey('flow_load_pick_position.id'), nullable=False, index=True)
    qty = Column(BigInteger, nullable=False)
    __table_args__ = (
        UniqueConstraint('transfer_id', 'source_position_id', name='uq_flow_prepared_position_release'),
        CheckConstraint('qty>0', name='ck_flow_prepared_position_release'),
    )
