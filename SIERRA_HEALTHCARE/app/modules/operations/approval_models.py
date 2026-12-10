"""Proposed Sales Orders have no effective quantity until canonical approval."""
from sqlalchemy import BigInteger,Identity,ForeignKey,String,Text,Date,DateTime,Integer,Numeric,CheckConstraint,UniqueConstraint,Boolean
from sqlalchemy.dialects.postgresql import JSONB
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow

class SalesOrderApproval(db.Model):
    __tablename__ = 'sales_order_approvals'
    __table_args__ = (UniqueConstraint('requester_id','submission_token',name='uq_sales_approval_submit'),UniqueConstraint('request_ref',name='uq_sales_approval_ref'),CheckConstraint("status IN ('PENDING','APPROVED','REJECTED')",name='ck_sales_approval_status'))
    id = db.Column(BigInteger,Identity(),primary_key=True)
    request_ref = db.Column(String(32),nullable=False)
    requester_id = db.Column(BigInteger,ForeignKey('users.id',ondelete='RESTRICT'),nullable=False,index=True)
    submission_token = db.Column(String(64),nullable=False)
    payload_digest = db.Column(String(64),nullable=False)
    po_number = db.Column(String(120),nullable=False,index=True)
    po_date = db.Column(Date)
    status = db.Column(String(16),nullable=False,default='PENDING',index=True)
    version = db.Column(Integer,nullable=False,default=1)
    operations_order_id = db.Column(BigInteger,ForeignKey('operations_orders.id',ondelete='RESTRICT'),index=True)
    po_type_id = db.Column(BigInteger,ForeignKey('po_types.id',ondelete='RESTRICT'),index=True)
    po_type_mode = db.Column(String(16),nullable=False,default='single',server_default='single')
    marketplace_asn_po = db.Column(Boolean,nullable=False,default=False,server_default='false')
    supervisor_user_id = db.Column(BigInteger,ForeignKey('users.id',ondelete='RESTRICT'),index=True)
    salesman_user_id = db.Column(BigInteger,ForeignKey('users.id',ondelete='RESTRICT'),nullable=False,index=True)
    area = db.Column(String(180))
    hospital = db.Column(String(300))
    delivery_location = db.Column(String(300))
    hospital_internal_po = db.Column(String(180))
    tender = db.Column(String(180))
    moh_code = db.Column(String(160))
    hospital_code = db.Column(String(160))
    remarks = db.Column(Text)
    reviewed_by_user_id = db.Column(BigInteger,ForeignKey('users.id',ondelete='RESTRICT'),index=True)
    reviewed_at = db.Column(DateTime(timezone=True))
    review_remarks = db.Column(Text)
    created_at = db.Column(DateTime(timezone=True),nullable=False,default=utcnow)
    requester = db.relationship('User',foreign_keys=[requester_id])
    reviewer = db.relationship('User',foreign_keys=[reviewed_by_user_id])
    salesman = db.relationship('User',foreign_keys=[salesman_user_id])
    lines = db.relationship('SalesOrderApprovalLine',back_populates='request',lazy='selectin',order_by='SalesOrderApprovalLine.position')

class SalesOrderApprovalLine(db.Model):
    __tablename__ = 'sales_order_approval_lines'
    __table_args__ = (UniqueConstraint('approval_id','position',name='uq_sales_approval_line_position'),CheckConstraint('quantity > 0',name='ck_sales_approval_line_qty'))
    id = db.Column(BigInteger,Identity(),primary_key=True)
    approval_id = db.Column(BigInteger,ForeignKey('sales_order_approvals.id',ondelete='RESTRICT'),nullable=False,index=True)
    position = db.Column(Integer,nullable=False)
    requested_line_number = db.Column(String(80))
    area = db.Column(String(180))
    po_type_id = db.Column(BigInteger,ForeignKey('po_types.id',name='fk_sales_approval_lines_po_type',ondelete='RESTRICT'))
    po_type = db.relationship('POType')
    delivery_mode = db.Column(String(32))
    facility_name = db.Column(String(200))
    facility_type_id = db.Column(BigInteger,ForeignKey("facility_types.id",name="fk_sales_approval_lines_facility_type",ondelete="RESTRICT"))
    facility_type = db.relationship("FacilityType")
    item_id = db.Column(BigInteger,ForeignKey('items.id',ondelete='RESTRICT'),nullable=False,index=True)
    quantity = db.Column(BigInteger,nullable=False)
    schedule_date = db.Column(Date)
    price_wo_vat = db.Column(Numeric(18,3))
    vat_rate = db.Column(Integer)
    operations_order_line_id = db.Column(BigInteger,ForeignKey('operations_order_lines.id',ondelete='RESTRICT'),unique=True,index=True)
    request = db.relationship('SalesOrderApproval',back_populates='lines')
    item = db.relationship('Item')


class SalesOrderLineChange(db.Model):
    """A proposed edit of one canonical line; never a second Sales Order."""
    __tablename__ = 'sales_order_line_changes'
    __table_args__ = (
        UniqueConstraint('requester_id', 'submission_token', name='uq_sales_line_change_submit'),
        CheckConstraint("status IN ('PENDING','APPROVED','REJECTED','RETURNED')", name='ck_sales_line_change_status'),
        CheckConstraint('version > 0', name='ck_sales_line_change_version'),
    )
    id = db.Column(BigInteger, Identity(), primary_key=True)
    operations_order_line_id = db.Column(BigInteger, ForeignKey('operations_order_lines.id', ondelete='RESTRICT'), nullable=False, index=True)
    requester_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), nullable=False, index=True)
    submission_token = db.Column(String(64), nullable=False)
    payload_digest = db.Column(String(64), nullable=False)
    source_version = db.Column(String(64), nullable=False)
    changes = db.Column(JSONB, nullable=False)
    reason = db.Column(Text, nullable=False)
    status = db.Column(String(16), nullable=False, default='PENDING', index=True)
    version = db.Column(Integer, nullable=False, default=1)
    reviewed_by_user_id = db.Column(BigInteger, ForeignKey('users.id', ondelete='RESTRICT'), index=True)
    reviewed_at = db.Column(DateTime(timezone=True))
    review_remarks = db.Column(Text)
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    requester = db.relationship('User', foreign_keys=[requester_id])
    reviewer = db.relationship('User', foreign_keys=[reviewed_by_user_id])
