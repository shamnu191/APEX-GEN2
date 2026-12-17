"""Workspace-local immutable proposals and the decision's ledger links."""
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Identity, Numeric, String
from sqlalchemy.orm import relationship

from ...extensions import db
from ...core.timezone import utcnow

LIFE = __package__.startswith('SIERRA_LIFE.')
WORKSPACE = 'life' if LIFE else 'healthcare'
QUANTITY = Numeric(29, 9) if LIFE else BigInteger


def key(target, *, optional=False):
    return Column(BigInteger, ForeignKey(target + '.id', ondelete='RESTRICT'), nullable=optional)


class Adjustment(db.Model):
    __tablename__ = 'stock_adjustment_requests'
    id = Column(BigInteger, Identity(), primary_key=True)
    reference = Column(String(40), nullable=False, unique=True)
    workspace = Column(String(16), nullable=False, default=WORKSPACE)
    item_id = key('items')
    receipt_id = key('inventory_receipts')
    batch = Column(String(128), nullable=False)
    uom = Column(String(128), nullable=False)
    remarks = Column(String)
    requested_by = key('users')
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    request_token = Column(String(36), nullable=False)
    digest = Column(String(64), nullable=False)
    status = Column(String(12), nullable=False, default='PENDING')
    decided_by = key('users', optional=True)
    decided_at = Column(DateTime(timezone=True))
    lines = relationship('AdjustmentLine', order_by='AdjustmentLine.position_id')


class AdjustmentLine(db.Model):
    __tablename__ = 'stock_adjustment_lines'
    id = Column(BigInteger, Identity(), primary_key=True)
    adjustment_id = key('stock_adjustment_requests')
    position_id = key('inventory_receipt_locations')
    warehouse_id = key('warehouses')
    location_id = key('locations')
    before_qty = Column(QUANTITY, nullable=False)
    available_qty = Column(QUANTITY, nullable=False)
    direction = Column(String(10), nullable=False)
    change_qty = Column(QUANTITY, nullable=False)
    after_qty = Column(QUANTITY, nullable=False)
    snapshot = Column(String(64), nullable=False)
    stock_activity_id = key('stock_activities', optional=True)
