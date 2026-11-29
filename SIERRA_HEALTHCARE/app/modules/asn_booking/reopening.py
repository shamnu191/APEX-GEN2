"""Dedicated, audited restoration of an unissued closed ASN. Caller commits."""
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.workflow_actions import begin_action
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.modules.operations import booking_services as canonical
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine as L, OperationsBooking as B
from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
from apex_runtime.business_dates import planned
from .models import UNSUCCESSFUL
from .access import require_action
from .services import get_header, validate_asn_line
from .lifecycle import locked_bookings, reason_value
from .editor import assert_snapshot

def eligible(asn, bookings):
    ids=[b.id for b in bookings]
    if asn.status in UNSUCCESSFUL and db.session.scalar(select(B.id).where(B.fulfillment_owner_booking_id.in_(ids),B.id.not_in(ids)).limit(1)):
        return False
    return (asn.status in UNSUCCESSFUL and len(bookings)==1
        and all(b.status=='CANCELLED' and not b.transfer_out_id and not b.fulfillment_owner_booking_id
            and not lifecycle.booking_lines([b]) and not lifecycle.booking_returned(b)
            and not any(a.status in ('ACTIVE','CONSUMED') for a in b.batch_allocations) for b in bookings))

def reopen(user, asn_id, data):
    # Creating a commitment and changing a header both require their existing permissions.
    for action in ('create','date','cancel'): require_action(user,action)
    action,replay=begin_action(user,'asn_reopen',{'asn_id':str(asn_id),**data})
    asn=get_header(user,asn_id,manage=True,lock=True)
    if replay:return action.result
    bookings=locked_bookings(asn.id)
    assert_snapshot(asn,bookings,data)
    if not eligible(asn,bookings):raise ValueError('Only an unissued Cancelled, Rejected or Not Delivered ASN may be reopened. Returned and delivered history remains locked.')
    from .services import status_value
    state=status_value(data.get('status'))
    if state not in ('New','Approved'):raise ValueError('Select New or Approved before reopening.')
    if state=='Approved':require_action(user,'status')
    reason=reason_value(data.get('reason'))
    when=planned(data.get('delivery_date'),future=True,optional=False)
    b=bookings[0]
    line=db.session.scalar(select(L).where(L.id==b.operations_entry_id).with_for_update().execution_options(populate_existing=True))
    validate_asn_line(line)
    quantity=int(b.booked_qty)
    available=int(tracking_quantity_snapshots_by_line_ids([line.id])[line.id].bookable_qty)
    if quantity>available:raise ValueError(f'Cannot restore {quantity:,} units: this PO line has only {available:,} remaining available to book. No quantities were changed.')
    before={'status':asn.status,'delivery_date':b.delivery_date.isoformat() if b.delivery_date else None,
        'booking_id':str(b.id),'commitment_qty':0,'physical_qty':0,'cancel_reason':b.cancellation_reason}
    original_updated=line.updated_at
    canonical.apply_booking(line,quantity)
    line.updated_at=original_updated
    b.status='AWAITING_DELIVERY';b.delivery_date=when;b.updated_at=utcnow()
    b.cancelled_at=None;b.cancelled_by=None;b.cancellation_reason=None
    asn.status=state
    add_audit_event(module='asn_booking',action='asn_reopened',summary=f'ASN {asn.asn_number} reopened as {state}; fresh stock allocation required.',
        entity_type='asn_booking',entity_id=asn.id,reference=asn.asn_number,actor_id=user.id,
        metadata={'before':before,'after':{'status':state,'delivery_date':when.isoformat(),'booking_id':str(b.id),
            'commitment_qty':quantity,'physical_qty':0,'reason':reason}})
    db.session.flush()
    action.result={'id':str(asn.id),'message':f'ASN reopened as {state}. Fresh stock allocation is required before delivery.'}
    return action.result
