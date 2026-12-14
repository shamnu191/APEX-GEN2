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
    picks = relationship('LoadPick', order_by='LoadPick.id')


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


class LoadPickPosition(db.Model):
    """Exact canonical source position reserved by a physical finished-goods pick."""
    __tablename__ = 'flow_load_pick_position'
    id = Column(BigInteger, Identity(), primary_key=True)
    pick_id = Column(BigInteger, ForeignKey('flow_load_pick.id'), nullable=False, index=True)
    position_id = Column(BigInteger, ForeignKey('inventory_receipt_locations.id'), nullable=False, index=True)
    qty = Column(BigInteger, nullable=False)
    position = relationship('InventoryReceiptLocation')
    __table_args__ = (UniqueConstraint('pick_id', 'position_id', name='uq_flow_load_pick_position'),
                     CheckConstraint('qty>0'))
