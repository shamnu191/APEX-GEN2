from sqlalchemy import BigInteger,ForeignKey,String,CheckConstraint,UniqueConstraint,Index,text
from SIERRA_HEALTHCARE.app.extensions import db
INITIAL_STATUSES=('New','Approved')
UNSUCCESSFUL=('Cancelled','Not Delivered','Rejected')
RELEASED_STATES=UNSUCCESSFUL+('Review',)
CLOSED_MESSAGE='This ASN is closed and read-only. Only the authorized Re-Open ASN action may restore it.'
MANUAL_STATUSES=INITIAL_STATUSES+UNSUCCESSFUL
STATUSES=('New','Approved','Review','Cancelled','Rejected','Not Delivered','Delivered','Returned')
class ASNBooking(db.Model):
    __tablename__='asn_booking_headers'
    __table_args__=(Index('ix_asn_open_maintenance','id',postgresql_where=text("status IN ('New','Approved')")),UniqueConstraint('asn_number',name='uq_asn_booking_number'),CheckConstraint("status IN ('New','Approved','Rejected','Not Delivered','Cancelled','Delivered','Returned','Review')",name='ck_asn_booking_status'))
    id=db.Column(BigInteger,ForeignKey('operations_booking_headers.id',ondelete='RESTRICT'),primary_key=True)
    batch_instructions=db.Column(db.Text,nullable=True)
    asn_number=db.Column(String(120),nullable=False)
    proforma_number=db.Column(String(200),nullable=True)
    status=db.Column(String(20),nullable=False)
    header=db.relationship('OperationsBookingHeader')
