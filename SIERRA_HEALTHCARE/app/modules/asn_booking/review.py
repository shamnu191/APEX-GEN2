"""Human non-delivery review, separate from automatic reservation release."""
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import AuditEvent, User
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.workflow_actions import begin_action
from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz, utcnow
from .access import require_action
from .services import get_header
from .lifecycle import locked_bookings, reason_value, transition
from .editor import assert_snapshot


def review_information(asn, bookings):
    events=list(db.session.scalars(select(AuditEvent).where(
        AuditEvent.entity_type=='asn_booking',AuditEvent.entity_id==asn.id,
        AuditEvent.action.in_(('asn_status','asn_reconciled','asn_reopened'))).order_by(AuditEvent.id)))
    origin=next((e for e in reversed(events) if (e.event_metadata or {}).get('after',{}).get('status')=='Review'
        and (e.event_metadata or {}).get('before',{}).get('status')!='Review'),None)
    if origin is None:return None
    cycle=[e for e in events if e.id>=origin.id]
    end=next((e.id for e in cycle if e.action=='asn_reopened'),None)
    if end:cycle=[e for e in cycle if e.id<end]
    confirm=next((e for e in cycle if (e.event_metadata or {}).get('before',{}).get('status')=='Review'
        and (e.event_metadata or {}).get('after',{}).get('status')=='Not Delivered'),None)
    ids={str(b.id) for b in bookings};physical=commitment=0
    for event in cycle:
        for row in (event.event_metadata or {}).get('after',{}).get('release_lines',[]):
            if str(row['booking_id']) in ids:
                physical+=int(row['physical_qty']);commitment+=int(row['commitment_qty'])
    after=(origin.event_metadata or {})['after']
    actor=db.session.get(User,confirm.actor_id) if confirm and confirm.actor_id else None
    return dict(original_date=after.get('delivery_date'),is_current=end is None,
        automatic_at=to_business_tz(origin.created_at).strftime('%d-%m-%Y %I:%M %p %Z'),
        explanation=after.get('system_description') or after.get('reason') or '',
        physical_qty=physical,commitment_qty=commitment,
        reviewed_by=actor.username if actor else None,
        reviewed_at=to_business_tz(confirm.created_at).strftime('%d-%m-%Y %I:%M %p %Z') if confirm else None,
        reason=(confirm.event_metadata or {}).get('after',{}).get('reason') if confirm else None,
        release_complete=all(b.status!='AWAITING_DELIVERY' and not any(a.status=='ACTIVE' for a in b.batch_allocations) for b in bookings))


def confirm_review(user, asn_id, data):
    require_action(user,'status')
    action,replay=begin_action(user,'asn_review',{'asn_id':str(asn_id),**data})
    asn=get_header(user,asn_id,manage=True,lock=True)
    if replay:return action.result
    if asn.status!='Review':raise ValueError('Only an ASN currently in Review can be confirmed as Not Delivered.')
    bookings=locked_bookings(asn.id)
    assert_snapshot(asn,bookings,data)
    reason=reason_value(data.get('reason'))
    if data.get('confirmed') is not True:raise ValueError('Confirm the actual non-delivery reason before continuing.')
    info=review_information(asn,bookings)
    if info is None:raise ValueError('The automatic Review audit is missing. Reconcile this ASN before confirming.')
    # Usually zero writes. Only proven outstanding quantities in an inconsistent
    # historical record may be reconciled; previously released rows stay untouched.
    if not info['release_complete']:
        transition(asn,bookings,'Review',actor=None,description='Outstanding Review commitments reconciled before human confirmation.',system_generated=True,repair=True)
        db.session.flush()
        if any(b.status=='AWAITING_DELIVERY' or any(a.status=='ACTIVE' for a in b.batch_allocations) for b in bookings):
            raise ValueError('Outstanding reservations require reconciliation before review.')
    asn.status='Not Delivered'
    for booking in bookings:booking.updated_at=utcnow()
    add_audit_event(module='asn_booking',action='asn_status',entity_type='asn_booking',entity_id=asn.id,
        reference=asn.asn_number,actor_id=user.id,summary=f'ASN {asn.asn_number}: Review → Not Delivered; actual reason recorded.',
        metadata={'before':{'status':'Review','delivery_date':bookings[0].delivery_date.isoformat() if bookings[0].delivery_date else None},
            'after':{'status':'Not Delivered','reason':reason,'system_generated':False,'schedule_status':'Inactive',
                'review_confirmed':True,'released_physical_qty':0,'released_commitment_qty':0,
                'delivery_date':bookings[0].delivery_date.isoformat() if bookings[0].delivery_date else None}})
    db.session.flush()
    action.result={'id':str(asn.id),'message':'Non-delivery reason recorded. ASN marked Not Delivered.'}
    return action.result
