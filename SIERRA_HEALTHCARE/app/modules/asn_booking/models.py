from sqlalchemy import BigInteger,ForeignKey,String,CheckConstraint,UniqueConstraint
from SIERRA_HEALTHCARE.app.extensions import db
STATUSES=('Approved','Rejected','Not Delivered','Cancelled','Delivered')
class ASNBooking(db.Model):
    __tablename__='asn_booking_headers'
    __table_args__=(UniqueConstraint('asn_number',name='uq_asn_booking_number'),CheckConstraint("status IN ('Approved','Rejected','Not Delivered','Cancelled','Delivered')",name='ck_asn_booking_status'))
    id=db.Column(BigInteger,ForeignKey('operations_booking_headers.id',ondelete='RESTRICT'),primary_key=True)
    asn_number=db.Column(String(120),nullable=False)
    status=db.Column(String(20),nullable=False)
    header=db.relationship('OperationsBookingHeader')
