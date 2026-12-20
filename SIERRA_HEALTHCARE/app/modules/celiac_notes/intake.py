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


def limits(row,lock=False):
    from .fulfillment import by_value,validate as live
    if by_value(row):
        view=live(row,lock)
        data=defaultdict(lambda:dict(remaining=0,booked=0,available=0))
        plans={int(p['line']):p for p in row.celiac_calculation_snapshot['assignments']}
        for line in row.lines:
            plan=plans.get(line.operations_entry_id)
            if not plan or (str(line.item_id),line.requested_qty)!=(plan['item'],plan['qty']):
                raise Error('The item assignment changed. Review its agreed value before preparing stock.')
            q=response_requested_quantity(line)
            data[line.operations_entry_id]=dict(remaining=q,booked=0,available=q)
        return data,view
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
    from .fulfillment import by_value
    if by_value(row):
        validate(row,lock=True,strict=True)
        return
    # A single offer may consume multiple invoices on the same PO line.
    _,view=limits(row,True)
    cfg=row.celiac_calculation_snapshot or {}
    reviewed={int(p['line']):{int(s['invoice_line']):s['qty'] for s in p['slices']}
              for p in cfg.get('assignments',[]) if cfg.get('mode')=='QUANTITY' and row.workflow_cycle==1}
    for line in offer.lines:
        if line.disposition!='STOCK_PROPOSED':
            continue
        origin=next(l for l in row.lines if l.id==line.delivery_request_line_id)
        left=int(line.original_qty_consumed)
        for v in view['lines']:
            if v['po_line_id']!=origin.operations_entry_id or not left:
                continue
            portions=reviewed.get(origin.operations_entry_id)
            qty=min(v['available'],left)
            if portions is not None:
                qty=min(qty,portions.get(v['id'],0))
                if qty:
                    portions[v['id']]-=qty
            if qty:
                db.session.add(BookingInvoiceAllocation(allocation_ref=next_reference('BIA'),
                    delivery_request_offer_line_id=line.id,invoice_line_id=v['id'],quantity=qty,
                    created_by=actor_id))
                v['available']-=qty
                left-=qty
        if left:
            raise Error(f'{origin.item.item_name} exceeds the available quantity on {row.celiac_note_reference}.')
    db.session.flush()

