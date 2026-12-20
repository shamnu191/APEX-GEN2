"""SAR including VAT, in thousandths, matching InvoiceLine.effective_value.

Money applied to a contribution is separate from the identity of shipped goods.
A request is priced once under the document locks. Its ordered slices are consumed
only for net confirmed coverage and the undelivered part of its active commitment.
"""
from collections import defaultdict, Counter
import re
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from sqlalchemy import select, func
from ...extensions import db
from ..delivery_requests.models import (DeliveryRequest as R, DeliveryRequestLine as L,
    DeliveryRequestOffer as Offer, DELIVERY_REQUEST_TERMINAL_STATUSES as FINAL,
    DELIVERY_REQUEST_ACCEPTED as ACCEPTED)
from ..operations.models import OperationsBooking as B
from ..operations.delivery_progress import booking_outstanding


def amount(raw):
    try:
        if isinstance(raw,str) and not re.fullmatch(r'[0-9]{1,18}(?:[.][0-9]{1,3})?',raw):
            raise ValueError
        value=Decimal(str(raw))
        if value.is_finite() and 0<value<10**18 and value*1000==int(value*1000):
            return int(value*1000)
    except (ValueError,InvalidOperation,OverflowError):
        pass
    raise ValueError('Enter a positive SAR amount with at most three decimal places.')


def sar(mills):
    return format(Decimal(mills)/1000,'.3f')


def fraction(total,part,whole):
    return (2*total*part+whole)//(2*whole)


def slice_value(v,q):
    return fraction(v['total_value'],q,v['qty'])


def spend(plan,delivered,booked,pending,balances):
    """Consume each saved line's reserved slices once, in stable invoice order."""
    wanted=[delivered,booked,pending]
    for detail in plan['slices']:
        v=balances.get(int(detail['invoice_line']))
        if v is None or v['cid']!=int(detail['contribution']):
            raise ValueError('An invoice contribution changed. Review the note.')
        cap=detail['mills']
        for i,key in enumerate(('delivered_value','booked_value','pending_value')):
            delta=min(wanted[i],cap)
            v[key]+=delta
            cap-=delta
            wanted[i]-=delta
    if any(wanted):
        raise ValueError('A delivery exceeds the reviewed monetary coverage.')


def _shipments(ids):
    """Only current net coverage survives returns or revoked connections."""
    from ..customer_delivery.models import DeliveryShipment as S,DeliveryCoverage as C,DeliveryPhysical as P
    from ..customer_delivery.queries import coverage_rows_subquery,physical_quantities_subquery
    from ..transfer_out.models import TransferOut as T
    from ..items.models import Item
    if not ids:
        return {},{}
    lids=select(C.delivery_note_line_id).join(S,S.id==C.shipment_id).where(
        S.operations_booking_id.in_(ids),C.delivery_note_line_id.is_not(None))
    q=coverage_rows_subquery('cv_coverage',note_line_ids=lids)
    rows=db.session.execute(select(S.operations_booking_id,T.id,T.transfer_ref,T.transfer_date,T.confirmed_at,
        q.c.delivery_note_line_id,q.c.covered_qty,S.id).select_from(q)
        .join(C,C.id==q.c.coverage_id).join(S,S.id==C.shipment_id)
        .join(T,T.id==S.transfer_out_id).where(T.status=='Confirmed',S.operations_booking_id.in_(ids))
        .order_by(T.confirmed_at,T.id,C.id)).all()
    physical=defaultdict(list)
    if rows:
        transfers=select(P.transfer_out_line_id).where(P.shipment_id.in_({r[-1] for r in rows}))
        net=physical_quantities_subquery('cv_physical',transfer_line_ids=transfers)
        for sid,item,code,name,uom,qty in db.session.execute(select(net.c.shipment_id,Item.id,Item.item_code,
                Item.item_name,Item.stock_uom,net.c.net_qty).join(Item,Item.id==net.c.item_id).order_by(net.c.physical_id)):
            if qty:
                physical[sid].append((item,code,name,uom,int(qty)))
    return rows,physical


def add_extra(items,identity,name,code,uom):
    return items.setdefault(identity,dict(id=identity,name=name,code=code,uom=uom,extra=True,
        qty=0,booked=0,remaining=0,available=0,pending=0,total_value=0,delivered_value=0,
        pending_value=0,booked_value=0,remaining_value=0,available_value=0))


def value_activity(note,lines,columns,items,exclude):
    from apex_runtime.stock_units import label
    overdue=select(Offer.id).where(Offer.delivery_request_id==R.id,Offer.workflow_cycle==R.workflow_cycle,
        Offer.status=='AWAITING_RESPONSE',Offer.expires_at<=func.current_timestamp()).correlate(R).exists()
    stmt=select(R,overdue).where(R.celiac_note_id==note.id,R.celiac_calculation_snapshot['mode'].astext=='VALUE').order_by(R.id)
    requests={r.id:(r,late) for r,late in db.session.execute(stmt)}
    if not requests:return
    mappings={}
    groups={}
    for rid,(r,late) in requests.items():
        for group in r.celiac_calculation_snapshot.get('delivery_groups',[]):
            for tid in group['transfers']:
                groups[int(tid)]=int(group['transfers'][0])
        for plan in r.celiac_calculation_snapshot['assignments']:
            mappings[(rid,int(plan['line']))]=plan
    bookings={b.id:(rid,b) for rid,b in db.session.execute(select(L.delivery_request_id,B)
        .join(B,B.source_delivery_request_line_id==L.id).where(L.delivery_request_id.in_(requests)).order_by(B.id))}
    issued=Counter()
    reserved=Counter()
    shipment_values=Counter()
    events={}
    net,physical=_shipments(list(bookings))
    for bid,tid,ref,day,when,lid,qty,sid in net:
        rid,b=bookings[bid]
        key=(rid,b.operations_entry_id)
        plan=mappings[key]
        # A collective shipment can cover several original booking lines.
        linked=next((p for p in requests[rid][0].celiac_calculation_snapshot['assignments']
                     if str(lid) in p.get('document_lines',[])),None)
        if linked:
            plan=linked
            key=(rid,int(plan['line']))
        value=int(qty)*plan['price']
        issued[key]+=value
        shipment_values[tid,sid]+=value
        events[tid]=dict(id='cv-'+str(tid),transfer_id=tid,delivered_on=day,created_at=when,
                         voided_at=None,reference=ref)
    for rid,b in bookings.values():
        if b.status=='AWAITING_DELIVERY':
            key=(rid,b.operations_entry_id)
            reserved[key]+=booking_outstanding(b)*mappings[key]['price']
    for key,plan in mappings.items():
        rid,pid=key
        r,late=requests[rid]
        active=rid!=exclude and not late and r.status not in FINAL and r.status!=ACCEPTED
        pending=max(0,plan['mills']-issued[key]-reserved[key]) if active else 0
        spend(plan,issued[key],reserved[key],pending,lines)
    for (tid,sid),money in shipment_values.items():
        event=SimpleNamespace(**events[tid])
        col=columns.setdefault(('value',groups.get(tid,tid)),dict(event=event,refs=[],actor='Warehouse',
            qty=Counter(),value=Counter(),physical=True))
        if event.reference not in col['refs']:col['refs'].append(event.reference)
        rows=physical.get(sid,[])
        total=sum(e[-1] for e in rows)
        allocated=0
        for pos,(item,code,name,unit,num) in enumerate(rows):
            add_extra(items,item,name,code,label(unit or 'H87'))
            col['qty'][item]+=num
            share=money-allocated if pos==len(rows)-1 else fraction(money,num,total)
            share=min(money-allocated,share)
            col['value'][item]+=share
            allocated+=share
        if not rows and money:
            col['unassigned']=col.get('unassigned',0)+money


def project(n,docs,lines,columns,exclude=None):
    items={}
    for v in lines.values():
        done=v['manual']+v['delivered']
        v['delivered_value']=slice_value(v,done)
        v['booked_value']=slice_value(v,done+v['booked'])-v['delivered_value']
        v['pending_value']=slice_value(v,done+v['booked']+v['pending'])-slice_value(v,done+v['booked'])
    value_activity(n,lines,columns,items,exclude)
    fields=('qty','remaining','available','booked','pending','total_value','delivered_value',
            'remaining_value','available_value','booked_value','pending_value')
    for v in lines.values():
        v['remaining_value']=v['total_value']-v['delivered_value']
        free=v['remaining_value']-v['booked_value']
        v['available_value']=free-v['pending_value']
        if v['available_value']<0:
            raise ValueError('Invoice value changed below existing delivery commitments. Review this note.')
        if v['total_value']:
            def capacity(money):
                # Whole units only. Preserve entitlement for true zero-rounding residuals.
                return min(v['qty'],((2*money+1)*v['qty']-1)//(2*v['total_value']))
            v['remaining']=min(v['remaining'],capacity(v['remaining_value']))
            v['available']=min(v['available'],capacity(v['available_value']))
            v['booked']=max(v['booked'],v['remaining']-capacity(free))
        item=add_extra(items,v['item_id'],v['name'],v['code'],v['uom'])
        item['extra']=False
        for k in fields:item[k]+=v[k]
    totals={k:sum(v[k] for v in lines.values()) for k in fields if k.endswith('_value')}
    units=sorted({v['uom'] for v in items.values()})
    def by_unit(values):
        return {unit:sum(values.get(i,0) for i,v in items.items() if v['uom']==unit) for unit in units}
    dated=sorted(columns.values(),key=lambda c:(c['event'].delivered_on,str(c['event'].created_at),str(c['event'].id)))
    for c in dated:
        c['units']=by_unit(c['qty'])
        c['amount']=sum(c['value'].values())+c.get('unassigned',0)
    return dict(note=n,docs=docs,lines=list(lines.values()),rows=list(items.values()),columns=dated,
        totals=totals,units={k:by_unit({i:v[k] for i,v in items.items()}) for k in ('qty','booked','remaining')},sar=sar)

