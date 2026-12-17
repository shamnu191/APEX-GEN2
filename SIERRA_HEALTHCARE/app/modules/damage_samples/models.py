"""Healthcare-only issues. The original receipt and position stay immutable."""
from sqlalchemy import BigInteger, Column, DateTime, Identity, String, Text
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
