"""An invoiced request uses note availability and the existing DRQ lifecycle."""
from collections import defaultdict
from sqlalchemy import select
from ...core.models import User
from ...core.references import next_reference
from ...core.security import module_permissions
from ...extensions import db
from ..delivery_requests.models import (DeliveryRequest as Request, DeliveryRequestLine as Line,
    CeliacRequestPOLine, DELIVERY_REQUEST_PENDING_WAREHOUSE as PENDING)
from ..delivery_requests.services import DeliveryRequestValidationError as Error
from ..delivery_requests.delivery_timing import requested_delivery_input,parse_delivery_window,apply_requested_delivery
from ..delivery_requests.presentation import clean_delivery_location
from ..delivery_requests.request_quantities import response_requested_quantity
from ..customer_delivery.models import BookingInvoiceAllocation
from . import ledger


def create(user,nid,form):
    from ..delivery_requests.approval_services import submit_new_request_for_approval
    perm=module_permissions(user,'operations_order_tracking')
    if not user.is_active or user.access_status!='ACTIVE' or not perm.view or not (
            perm.edit or module_permissions(user,'operations_delivery_request').edit):
        raise Error('Sales Orders view and Delivery Request edit access are required.')
    token=ledger.identity(form.get('token'))
    values=ledger.quantities(form)
    timing=requested_delivery_input(form)
    location=clean_delivery_location(form.get('delivery_location'))
    remarks=(form.get('remarks') or '').strip()
    choice=form.get('replacement_allowed')
    if choice not in ('yes','no') or len(remarks)>2000:
        raise Error('Choose the replacement rule and limit remarks to 2,000 characters.')
    fingerprint=ledger.digest([str(nid),values,timing,location,remarks,choice])
    db.session.execute(select(User.id).where(User.id==user.id).with_for_update())
    previous=db.session.scalar(select(Request).where(Request.requested_by_user_id==user.id,
        Request.celiac_submission_key==token))
    if previous:
        if (previous.celiac_calculation_snapshot or {}).get('submission_digest')!=fingerprint:
            raise Error('This form was already submitted with different details.')
        return previous
    n=ledger.get(user,nid,lock=True)
    view=ledger.snapshot(n,user)
    portions=ledger.split(view,values)
    allowed=choice=='yes'
    row=Request(request_ref=next_reference('DRQ',date_format='%y%m%d'),request_type='CELIAC',
        request_mode='REPLACEMENT_ALLOWED' if allowed else 'ORIGINAL_ONLY',requested_by_user_id=user.id,
        celiac_note_id=n.id,celiac_area_id=n.area_id,celiac_hospital_id=n.hospital_id,
        celiac_internal_po=n.internal_po,hospital_name=n.hospital,number_of_meals=0,number_of_breads=0,
        celiac_calculation_snapshot={'note_reference':n.reference,'submission_digest':fingerprint,
            'note_id':str(n.id),'source_lines':[[str(v['id']),str(q)] for v,q in portions]},
        replacement_allowed=allowed,celiac_submission_key=token,status=PENDING,
        remarks=remarks or None,delivery_location=location,operations_order_id=n.order_id)
    apply_requested_delivery(row,parse_delivery_window(timing))
    db.session.add(row)
    db.session.flush()
    amounts=defaultdict(int)
    for v,q in portions:
        amounts[v['po_line_id']]+=q
    for pid,item in sorted({(v['po_line_id'],v['item_id']) for v in view['lines']}):
        db.session.add(CeliacRequestPOLine(delivery_request_id=row.id,operations_entry_id=pid,item_id=item))
        if amounts[pid]:
            row.lines.append(Line(operations_entry_id=pid,item_id=item,requested_qty=amounts[pid],status=PENDING))
    db.session.flush()
    ledger.audit(user,n,'delivery_requested',request_id=row.id,request_reference=row.request_ref,quantities=values)
    submit_new_request_for_approval(row,actor_user=user)
    db.session.flush()
    return row


def limits(row,lock=False):
    try:
        n=ledger.get(row.requested_by,row.celiac_note_id,lock=lock)
        if (n.status,n.order_id,n.internal_po,n.hospital_id,n.area_id)!=(
                'ACTIVE',row.operations_order_id,row.celiac_internal_po,row.celiac_hospital_id,row.celiac_area_id):
            raise Error('The Delivery Note no longer matches this request.')
        view=ledger.snapshot(n,row.requested_by,exclude=row.id)
    except ValueError as exc:
        raise Error(str(exc)) from exc
    data=defaultdict(lambda:dict(remaining=0,booked=0,available=0))
    for v in view['lines']:
        totals=data[v['po_line_id']]
        for k in ('remaining','booked','available'):
            totals[k]+=v[k]
    return data,view


def validate(row,lock=False,strict=False):
    totals,_=limits(row,lock)
    result={}
    for line in row.lines:
        v=totals[line.operations_entry_id]
        wanted=response_requested_quantity(line)
        error=None
        if line.item_id!=line.operations_entry.item_id or wanted>v['available']:
            error=f"{line.item.item_name} · {v['available']:,} available on {row.celiac_note_reference}."
            if strict:
                raise Error(error)
        result[str(line.id)]=dict(request_line_id=str(line.id),requested_qty=str(wanted),
            remaining_eligible_qty=str(v['available']),remaining_qty=str(v['remaining']),
            booked_qty=str(v['booked']),denomination=None,denomination_version=None,unit_of_measure=None,
            item_category=None,box_size=None,error=error,errors=[error] if error else [])
    return result


def connect(row,offer,actor_id):
    # A single offer may consume multiple invoices on the same PO line.
    _,view=limits(row,True)
    for line in offer.lines:
        if line.disposition!='STOCK_PROPOSED':
            continue
        origin=next(l for l in row.lines if l.id==line.delivery_request_line_id)
        left=int(line.original_qty_consumed)
        for v in view['lines']:
            if v['po_line_id']!=origin.operations_entry_id or not left:
                continue
            qty=min(v['available'],left)
            if qty:
                db.session.add(BookingInvoiceAllocation(allocation_ref=next_reference('BIA'),
                    delivery_request_offer_line_id=line.id,invoice_line_id=v['id'],quantity=qty,
                    created_by=actor_id))
                v['available']-=qty
                left-=qty
        if left:
            raise Error(f'{origin.item.item_name} exceeds the available quantity on {row.celiac_note_reference}.')
    db.session.flush()

