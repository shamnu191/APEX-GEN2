"""Historical closure/reopening facts projected to authorized bookings only."""
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import AuditEvent,User
from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz

def status_history(asn,bookings):
    ids={str(b.id) for b in bookings};result=[]
    events=db.session.scalars(select(AuditEvent).where(AuditEvent.entity_type=='asn_booking',AuditEvent.entity_id==asn.id,
        AuditEvent.action.in_(('asn_status','asn_reopened'))).order_by(AuditEvent.id))
    for e in events:
        meta=e.event_metadata or {};before=meta.get('before',{});after=meta.get('after',{})
        reason=after.get('reason') or after.get('system_description')
        if not reason:continue
        # No raw audit payload or hidden quantities cross the Sales boundary.
        actor=db.session.get(User,e.actor_id) if e.actor_id else None
        result.append({'before':before.get('status','—'),'after':after.get('status','—'),
            'date':after.get('delivery_date'),'reason':reason,'actor':actor.username if actor else 'System',
            'time':to_business_tz(e.created_at).strftime('%d %b %Y %I:%M %p %Z')})
    return result
