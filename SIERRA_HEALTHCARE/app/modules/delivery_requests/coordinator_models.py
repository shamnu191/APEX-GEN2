"""Permanent per-cycle routing and per-line response evidence, independent of booking ownership."""
from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, String, Text, UniqueConstraint, Index
from ...extensions import db
from ...core.timezone import utcnow


def key(target, nullable=False):
    return db.Column(BigInteger, ForeignKey(target + '.id'), nullable=nullable)


class AsnTask(db.Model):
    __tablename__ = 'delivery_asn_tasks'
    __table_args__ = (UniqueConstraint('request_id','cycle', name='uq_drq_asn_cycle'),
                      Index('ix_drq_asn_pending','answered_at','id'))
    id = db.Column(BigInteger, Identity(), primary_key=True)
    request_id = key('delivery_requests')
    cycle = db.Column(BigInteger, nullable=False)
    source = db.Column(String(16), nullable=False)
    actor_id = key('users')
    created_at = db.Column(DateTime(timezone=True), nullable=False, default=utcnow)
    answered_at = db.Column(DateTime(timezone=True))
    responder_id = key('users', True)


class AsnResult(db.Model):
    __tablename__ = 'delivery_asn_results'
    __table_args__ = (UniqueConstraint('task_id','line_id', name='uq_drq_asn_outcome'),
                      Index('ix_drq_asn_result_booking','booking_id'),
                      Index('ix_drq_asn_result_asn','asn_id'),
                      Index('ix_drq_asn_result_line','line_id'),
                      Index('uq_drq_asn_direct','direct_request_id', unique=True))
    id = db.Column(BigInteger, Identity(), primary_key=True)
    task_id = key('delivery_asn_tasks')
    line_id = key('delivery_request_lines')
    action = db.Column(String(16), nullable=False)
    reason = db.Column(Text)
    requested_qty = db.Column(BigInteger, nullable=False)
    booking_id = key('operations_bookings', True)
    asn_id = key('asn_booking_headers', True)
    booked_qty = db.Column(BigInteger)
    direct_request_id = key('delivery_requests', True)


def current_task(row):
    if row is None or not row.id:
        return None
    return db.session.scalar(db.select(AsnTask).filter_by(request_id=row.id, cycle=row.workflow_cycle))


def pending_scope(user):
    from sqlalchemy import and_
    from .models import DeliveryRequest as D
    from .approval_services import full_request_scope_predicate, warehouse_approved_predicate
    return and_(D.status == 'PENDING_ASN_BOOKING', D.asn_task.has(AsnTask.answered_at.is_(None)),
                warehouse_approved_predicate(), full_request_scope_predicate(user))
