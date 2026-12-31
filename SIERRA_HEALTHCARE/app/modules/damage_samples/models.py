"""Healthcare-only issues. The original receipt and position stay immutable."""
from sqlalchemy import BigInteger, Column, DateTime, Identity, Index, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship

from ...extensions import db
from ...core.timezone import utcnow
from ..stock_adjustment.models import key


class DamageSample(db.Model):
    __tablename__ = 'damage_sample_requests'
    id = Column(BigInteger, Identity(), primary_key=True)
    reference = Column(String(40), nullable=False, unique=True)
    kind = Column(String(10), nullable=False)
    item_id = key('items')
    uom = Column(String(128), nullable=False)
    qty = Column(BigInteger, nullable=False)
    remarks = Column(Text)
    serial_number = Column(Text)
    approver_id = key('users', optional=True)
    requested_by = key('users')
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    request_token = Column(String(36), nullable=False)
    digest = Column(String(64), nullable=False)
    status = Column(String(12), nullable=False)
    decided_by = key('users', optional=True)
    decided_at = Column(DateTime(timezone=True))
    lines = relationship('DamageSampleLine', order_by='DamageSampleLine.id')


class DamageSampleLine(db.Model):
    __tablename__ = 'damage_sample_lines'
    id = Column(BigInteger, Identity(), primary_key=True)
    request_id = key('damage_sample_requests')
    receipt_id = key('inventory_receipts')
    batch = Column(String(128), nullable=False)
    position_id = key('inventory_receipt_locations')
    warehouse_id = key('warehouses')
    location_id = key('locations')
    before_qty = Column(BigInteger, nullable=False)
    available_qty = Column(BigInteger, nullable=False)
    change_qty = Column(BigInteger, nullable=False)
    snapshot = Column(String(64), nullable=False)
    stock_activity_id = key('stock_activities', optional=True)



class ShelfRecord(db.Model):
    __tablename__ = 'damage_shelf_records'
    __table_args__ = (
        UniqueConstraint('reference', name='uq_damage_shelf_records_reference'),
        Index('ix_damage_shelf_records_item_id_id', 'item_id', 'id'),
        Index('ix_damage_shelf_records_requested_by_id', 'requested_by', 'id'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    reference = Column(String(40), nullable=False)
    kind = Column(String(10), nullable=False)
    status = Column(String(24), nullable=False)
    version = Column(BigInteger(), nullable=False)
    item_id = key('items')
    receipt_id = key('inventory_receipts')
    batch = Column(String(128), nullable=False)
    uom = Column(String(128), nullable=False)
    qty = Column(BigInteger(), nullable=False)
    remaining_qty = Column(BigInteger(), nullable=False)
    remarks = Column(Text(), nullable=True)
    serial_number = Column(Text(), nullable=True)
    requested_by = key('users')
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class ShelfPosition(db.Model):
    __tablename__ = 'damage_shelf_positions'
    __table_args__ = (
        UniqueConstraint('record_id', 'position_id', name='uq_damage_shelf_positions_record_id_position_id'),
        Index('ix_damage_shelf_positions_position_id_remaining_qty', 'position_id', 'remaining_qty'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    record_id = key('damage_shelf_records')
    kind = Column(String(10), nullable=False)
    position_id = key('inventory_receipt_locations')
    warehouse_id = key('warehouses')
    location_id = key('locations')
    qty = Column(BigInteger(), nullable=False)
    remaining_qty = Column(BigInteger(), nullable=False)
    delivered_qty = Column(BigInteger(), nullable=False)
    released_qty = Column(BigInteger(), nullable=False)
    cleared_qty = Column(BigInteger(), nullable=False)


class ShelfEvent(db.Model):
    __tablename__ = 'damage_shelf_events'
    __table_args__ = (
        UniqueConstraint('record_id', 'version', name='uq_damage_shelf_events_record_id_version'),
        UniqueConstraint('reference', name='uq_damage_shelf_events_reference'),
        UniqueConstraint('token', name='uq_damage_shelf_events_token'),
        UniqueConstraint('reverses_id', name='uq_damage_shelf_events_reverses_id'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    record_id = key('damage_shelf_records')
    version = Column(BigInteger(), nullable=False)
    action = Column(String(12), nullable=False)
    reference = Column(String(40), nullable=False)
    token = Column(String(36), nullable=False)
    digest = Column(String(64), nullable=False)
    qty = Column(BigInteger(), nullable=False)
    actor_id = key('users')
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    requester_id = key('users', optional=True)
    customer_id = key('hospitals', optional=True)
    customer = Column(String(300), nullable=True)
    reverses_id = key('damage_shelf_events', optional=True)


class ShelfEventLine(db.Model):
    __tablename__ = 'damage_shelf_event_lines'
    __table_args__ = (
        UniqueConstraint('event_id', 'shelf_position_id', name='uq_damage_shelf_event_lines_event_id_shelf_position_id'),
        UniqueConstraint('stock_activity_id', name='uq_damage_shelf_event_lines_stock_activity_id'),
    )
    id = Column(BigInteger, Identity(), primary_key=True)
    event_id = key('damage_shelf_events')
    shelf_position_id = key('damage_shelf_positions')
    qty = Column(BigInteger(), nullable=False)
    physical_before = Column(BigInteger(), nullable=False)
    remaining_before = Column(BigInteger(), nullable=False)
    remaining_after = Column(BigInteger(), nullable=False)
    stock_activity_id = key('stock_activities', optional=True)
