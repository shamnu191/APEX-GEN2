"""Historical closure/reopening facts projected to authorized bookings only."""
from sqlalchemy import select, func
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import AuditEvent,User
from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz

def status_history(asn,bookings=(),*,after_id=None,limit=None):
    result=[]
    reason=func.coalesce(func.nullif(AuditEvent.event_metadata['after']['reason'].astext,''),
        func.nullif(AuditEvent.event_metadata['after']['system_description'].astext,''))
    statement=(select(AuditEvent,User.username).outerjoin(User,User.id==AuditEvent.actor_id)
        .where(AuditEvent.entity_type=='asn_booking',AuditEvent.entity_id==asn.id,
        AuditEvent.action.in_(('asn_status','asn_reopened')),reason.is_not(None)).order_by(AuditEvent.id))
    if after_id is not None:statement=statement.where(AuditEvent.id>after_id)
    if limit is not None:statement=statement.limit(limit)
    for e,actor in db.session.execute(statement):
        meta=e.event_metadata or {};before=meta.get('before',{});after=meta.get('after',{})
        reason=after.get('reason') or after.get('system_description')
        if not reason:continue
        # No raw audit payload or hidden quantities cross the Sales boundary.
        result.append({'id':str(e.id),'before':before.get('status','—'),'after':after.get('status','—'),
            'date':after.get('delivery_date'),'reason':reason,'actor':actor or 'System',
            'time':to_business_tz(e.created_at).strftime('%d %b %Y %I:%M %p %Z')})
    return result
