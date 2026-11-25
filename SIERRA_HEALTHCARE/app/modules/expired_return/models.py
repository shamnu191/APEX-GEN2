"""Expired return source lineage. Physical stock lives only in Inventory."""
from sqlalchemy import BigInteger, Identity, ForeignKey, String, Text, DateTime, UniqueConstraint, Index
from sqlalchemy.dialects.postgresql import JSONB
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow

class ExpiredReturn(db.Model):
    __tablename__ = "expired_returns"
    __table_args__ = (UniqueConstraint("return_ref", name="uq_expired_returns_ref"),
        Index("ix_expired_returns_received", "received_at", "id"), Index("ix_expired_returns_area", "area_id"))
    id = db.Column(BigInteger, Identity(), primary_key=True)
    return_ref = db.Column(String(32), nullable=False)
    area_id = db.Column(BigInteger, ForeignKey("sales_areas.id", ondelete="RESTRICT"), nullable=False)
    customer_name = db.Column(String(200), nullable=False)
    po_number = db.Column(String(120))
    operations_order_id = db.Column(BigInteger, ForeignKey("operations_orders.id", ondelete="RESTRICT"))
    remarks = db.Column(Text)
    received_by = db.Column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    received_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    area = db.relationship("SalesArea")
    receiver = db.relationship("User")
    lines = db.relationship("ExpiredReturnLine", order_by="ExpiredReturnLine.id", lazy="selectin")

class ExpiredReturnLine(db.Model):
    __tablename__ = "expired_return_lines"
    __table_args__ = (UniqueConstraint("inventory_receipt_id", name="uq_expired_return_receipt"),
        Index("ix_expired_return_lines_parent", "return_id"))
    id = db.Column(BigInteger, Identity(), primary_key=True)
    return_id = db.Column(BigInteger, ForeignKey("expired_returns.id", ondelete="RESTRICT"), nullable=False)
    inventory_receipt_id = db.Column(BigInteger, ForeignKey("inventory_receipts.id", ondelete="RESTRICT"), nullable=False)
    original_allocations = db.Column(JSONB, nullable=False)
    receipt = db.relationship("InventoryReceipt")
