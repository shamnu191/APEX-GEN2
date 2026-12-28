"""Historical closure/reopening facts projected to authorized bookings only."""
from sqlalchemy import select, func, and_, or_
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import AuditEvent,User
from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsOrderLine
from .access import line_visibility_predicate
from .models import UNSUCCESSFUL
from .remarks import recorded_reason


def _visible_ids(asn_id, user):
    stmt = (select(OperationsBooking.id)
            .join(OperationsOrderLine, OperationsOrderLine.id == OperationsBooking.operations_entry_id)
            .where(OperationsBooking.booking_header_id == asn_id))
    scope = line_visibility_predicate(user)
    if scope is not None:
        stmt = stmt.where(scope)
    return {str(identity) for identity in db.session.scalars(stmt)}

def status_history(asn,*,user,after_id=None,limit=None):
    result=[]
    visible_ids = None
    has_reason = False
    reason=func.coalesce(func.nullif(AuditEvent.event_metadata['after']['reason'].astext,''),
        func.nullif(AuditEvent.event_metadata['after']['system_description'].astext,''))
    statement=(select(AuditEvent,User.username).outerjoin(User,User.id==AuditEvent.actor_id)
        .where(AuditEvent.entity_type=='asn_booking',AuditEvent.entity_id==asn.id,
        or_(AuditEvent.action.in_(('asn_status','asn_reopened')),
            and_(AuditEvent.action=='asn_created',
                 AuditEvent.event_metadata['after']['status'].astext.in_(UNSUCCESSFUL))),
        or_(reason.is_not(None),AuditEvent.event_metadata['after']['excel_import'].astext=='true'))
        .order_by(AuditEvent.id))
    # Carry the preceding event across the page boundary for de-duplication.
    if after_id is not None:statement=statement.where(AuditEvent.id>=after_id)
    if limit is not None:statement=statement.limit(limit + int(after_id is not None))
    for e,actor in db.session.execute(statement):
        meta=e.event_metadata or {};before=meta.get('before') or {};after=meta.get('after') or {}
        previous_recorded = has_reason
        has_reason = after.get('status') == 'Cancelled' and bool(recorded_reason(after.get('reason'), asn.asn_number))
        if e.id == after_id:continue
        reason=after.get('reason') or after.get('system_description')
        if not reason and after.get('excel_import'):
            reason='—'
        if not reason:continue
        # Reopening clears the live cancellation field. Older cancellations
        # may survive only in this immutable snapshot. Never expose a sibling
        # booking outside the viewer's current Sales scope.
        if e.action == 'asn_reopened' and before.get('status') == 'Cancelled' and not previous_recorded:
            lines = before.get('lines') or [before]
            if visible_ids is None:
                visible_ids = _visible_ids(asn.id, user)
            prior = dict.fromkeys(recorded_reason(line.get('cancel_reason'), asn.asn_number)
                                  for line in lines if isinstance(line, dict)
                                  and str(line.get('booking_id')) in visible_ids)
            for saved in prior:
                if saved:
                    reason += f'\nPrevious cancellation reason — {saved}'
        # No raw audit payload or hidden quantities cross the Sales boundary.
        result.append({'id':str(e.id),'before':before.get('status','—'),'after':after.get('status','—'),
            'date':after.get('delivery_date'),'reason':reason,'actor':actor or 'System',
            'time':to_business_tz(e.created_at).strftime('%d %b %Y %I:%M %p %Z')})
    return result[:limit]
