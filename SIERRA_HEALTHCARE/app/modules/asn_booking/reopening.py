"""Dedicated, audited restoration of an unissued closed ASN. Caller commits."""
from collections import defaultdict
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
    if asn.status not in UNSUCCESSFUL or not bookings:return False
    if not all(b.status=='CANCELLED' and not b.transfer_out_id and not b.fulfillment_owner_booking_id
        and not any(a.status in ('ACTIVE','CONSUMED') for a in b.batch_allocations) for b in bookings):return False
    ids=[b.id for b in bookings]
    if db.session.scalar(select(B.id).where(B.fulfillment_owner_booking_id.in_(ids),B.id.not_in(ids)).limit(1)):
        return False
    # A confirmed issue (and consequently any confirmed return) disqualifies
    # the whole parent. Resolve all physical lineage in one bounded query.
    return not lifecycle.booking_lines(bookings)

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
    quantities=defaultdict(int)
    for b in bookings:
        if not b.operations_entry_id:raise ValueError('An ASN Booking line has no canonical Sales PO line. No quantities were changed.')
        quantities[b.operations_entry_id]+=int(b.booked_qty)
    lines={line.id:line for line in db.session.scalars(select(L).where(L.id.in_(sorted(quantities)))
        .order_by(L.id).with_for_update().execution_options(populate_existing=True))}
    for line_id in sorted(quantities):validate_asn_line(lines.get(line_id))
    if any(b.item_id!=lines[b.operations_entry_id].item_id for b in bookings):
        raise ValueError('An ASN item no longer matches its canonical Sales PO line. No quantities were changed.')
    available=tracking_quantity_snapshots_by_line_ids(sorted(quantities))
    shortages=[]
    for line_id,quantity in sorted(quantities.items()):
        remaining=int(available[line_id].bookable_qty) if line_id in available else 0
        if quantity>remaining:
            line=lines[line_id]
            shortages.append(f'PO {line.order.external_po_number} / Line {line.line_number}: cannot restore {quantity:,} units; only {max(0,remaining):,} remain available to book.')
    if shortages:raise ValueError(' '.join(shortages)+' No quantities were changed.')
    before={'status':asn.status,'delivery_date':bookings[0].delivery_date.isoformat() if bookings[0].delivery_date else None,
        'booking_id':str(bookings[0].id) if len(bookings)==1 else None,'commitment_qty':0,'physical_qty':0,
        'cancel_reason':bookings[0].cancellation_reason if len(bookings)==1 else None,
        'proforma_number':asn.proforma_number,
        'lines':[{'booking_id':str(b.id),'po_line_id':str(b.operations_entry_id),'quantity':int(b.booked_qty),
            'delivery_date':b.delivery_date.isoformat() if b.delivery_date else None,'cancel_reason':b.cancellation_reason} for b in bookings]}
    # Validate the entire parent first, then restore each canonical commitment
    # once. Multiple historical children on one PO line share its aggregate.
    for line_id,quantity in sorted(quantities.items()):
        line=lines[line_id];original_updated=line.updated_at
        canonical.apply_booking(line,quantity)
        line.updated_at=original_updated
    restored_at=utcnow()
    for b in bookings:
        b.status='AWAITING_DELIVERY';b.delivery_date=when;b.updated_at=restored_at
        b.cancelled_at=None;b.cancelled_by=None;b.cancellation_reason=None
    asn.status=state
    add_audit_event(module='asn_booking',action='asn_reopened',summary=f'ASN {asn.asn_number} reopened as {state}; fresh stock allocation required.',
        entity_type='asn_booking',entity_id=asn.id,reference=asn.asn_number,actor_id=user.id,
        metadata={'before':before,'after':{'status':state,'delivery_date':when.isoformat(),
            'booking_id':str(bookings[0].id) if len(bookings)==1 else None,
            'proforma_number':asn.proforma_number,'commitment_qty':sum(quantities.values()),'physical_qty':0,'reason':reason,
            'lines':[{'booking_id':str(b.id),'po_line_id':str(b.operations_entry_id),'commitment_qty':int(b.booked_qty)} for b in bookings]}})
    db.session.flush()
    action.result={'id':str(asn.id),'message':f'ASN reopened as {state}. Fresh stock allocation is required before delivery.'}
    return action.result
