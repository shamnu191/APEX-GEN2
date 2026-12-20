"""One transactional netting pass across all consumers of the affected materials.

Every mutation uses the caller's Life session and never sends or places a PO.
The inventory position is decremented at issue, not at consumption. Eligible
physical stock and unreceived supplier orders are distinct pools.
"""
from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal as D, InvalidOperation, localcontext
from zoneinfo import ZoneInfo
from flask import has_request_context
from flask_login import current_user
from sqlalchemy import select, func, or_, and_, exists, text
from sqlalchemy.orm import selectinload, joinedload

from ...core.references import next_serial_reference, reserve_serial_references
from ...extensions import db
from ...independent.models import LifeCustomerOrder
from ..locations.models import Location
from ..warehouses.models import Warehouse
from ..inventory.models import (InventoryReceipt as Receipt, InventoryReceiptLocation as Position,
                                InventoryStockRemoval, StockActivity)
from ..items.models import Item
from ..procurement.models import (PurchaseOrder as PO, PurchaseOrderLine as Line,
        PurchaseOrderCancellationAction as Cancel, SupplierResponseLine as Response)
from .common import audit
from .material_models import (Requirement, RawLot, Reservation, Coverage, MaterialUsage, RawRequest)
from .master_models import FactoryItem, BomEntry, Bom
from .models import Work, Change

def today():
    return datetime.now(ZoneInfo('Asia/Riyadh')).date()

def actor():
    return int(current_user.id) if has_request_context() and current_user.is_authenticated else None

def measure(value, zero=False, signed=False):
    try:
        s=str(value).strip()
        if len(s)>32 or not s or 'e' in s.lower() or '_' in s:
            raise ValueError
        amount=D(s)
        if not amount.is_finite() or amount.as_tuple().exponent < -9 or abs(amount)>=10**19:
            raise ValueError
        if (not signed and amount<0) or (not zero and amount==0):
            raise ValueError
        return amount
    except (ValueError,InvalidOperation):
        raise ValueError('Check the material quantity. Use up to nine decimal places.') from None

def _lock():
    db.session.execute(text('SELECT pg_advisory_xact_lock(309110)'))
    db.session.flush()

def _snapshot(obj, fields):
    def show(v):
        return format(v.normalize(),'f') if isinstance(v,D) else str(v)
    return {k:show(getattr(obj,k)) for k in fields.split()}

def _change(action,obj,values,work_id=None,reason=None):
    before=_snapshot(obj,' '.join(values))
    for k,v in values.items():
        setattr(obj,k,v)
    after=_snapshot(obj,' '.join(values))
    if before!=after:
        audit(action,obj,before,after,reason,work_id=work_id)

def _lot_rows(ids):
    from .material_inventory import stock_rows
    return stock_rows(ids)

def _lot_release_conditions(lot,rec,loc,wh):
    from .material_inventory import eligible_clause
    return (eligible_clause(lot,rec,loc,wh),)

def _eligible(lot,pos,rec,loc,wh):
    from .material_inventory import eligible
    return eligible(lot,pos,rec,loc,wh)

def eligible_lot_quantities(ids):
    from .material_inventory import eligible_quantities
    return eligible_quantities(ids)


def refresh_uncommitted_boms(*, work_ids=None, material_ids=None, item_ids=None, reason=None):
    from .demand_bom import refresh_uncommitted_boms as refresh
    _lock()
    kwargs = dict(work_ids=work_ids, material_ids=material_ids, item_ids=item_ids)
    if reason:
        kwargs['reason'] = reason
    return refresh(**kwargs)

def _supply(ids):
    """Count each supply once, net of receipts, accepted revisions and cancellation."""
    received=(select(Receipt.purchase_order_line_id.label('lid'),func.sum(Receipt.received_qty).label('qty'))
        .where(Receipt.item_id.in_(ids),Receipt.purchase_order_line_id.is_not(None))
        .group_by(Receipt.purchase_order_line_id).subquery())
    cancelled=(select(Cancel.purchase_order_line_id.label('lid'),func.sum(Cancel.approved_cancel_qty).label('qty'))
        .join(Line,Line.id==Cancel.purchase_order_line_id).where(Line.item_id.in_(ids))
        .group_by(Cancel.purchase_order_line_id).subquery())
    return (select(PO,Line,Response,RawRequest,func.coalesce(received.c.qty,0),func.coalesce(cancelled.c.qty,0))
        .select_from(Line).join(PO,PO.id==Line.purchase_order_id)
        .outerjoin(Response,and_(Response.purchase_order_line_id==Line.id,Response.response_recorded.is_(True)))
        .outerjoin(RawRequest,RawRequest.po_line_id==Line.id)
        .outerjoin(received,received.c.lid==Line.id).outerjoin(cancelled,cancelled.c.lid==Line.id)
        .where(Line.item_id.in_(ids),~PO.status.in_(['CANCELLED','RECEIVED_IN_WAREHOUSE','SUPPLIER_NOT_CONFIRMED']),
               ~exists(select(1).where(LifeCustomerOrder.purchase_order_id==PO.id)),
               or_(RawRequest.id.is_(None),RawRequest.retired.is_(False)))
        .order_by(PO.id,Line.id))

def pending(po):
    return po.status in ('DRAFT','EMAIL_FAILED') and not po.issued_version and not po.placed_at and po.email_status!='SENT'

def _drafts(items,pools,need,links):
    """Reduce existing reviewed requests; only explicit submission can buy more."""
    if not pools:
        return
    retained=defaultdict(list)
    known=defaultdict(set)
    for lid,wid in db.session.execute(select(Coverage.po_line_id,Requirement.work_id)
            .join(Requirement,Requirement.id==Coverage.requirement_id).where(
            Coverage.po_line_id.in_([line.id for _,line,_ in pools.values()]))):
        known[lid].add(wid)
    for key,parts in need.items():
        if key not in pools:
            continue
        balance=D(pools[key][1].ordered_qty)
        for requirement,quantity in parts:
            if requirement.work_id not in known[pools[key][1].id]:
                continue
            take=min(balance,quantity)
            if take:
                retained[key].append((requirement,take))
                balance-=take
    need=retained
    touched=set()
    retired_refs=iter(reserve_serial_references('PCA',sum(1 for k in pools if not need.get(k))))
    for key,(po,line,tag) in pools.items():
        parts=need.get(key,[])
        target=sum(q for _,q in parts)
        if not target:
            tag.retired=True
            db.session.add(Cancel(action_ref=next(retired_refs),purchase_order_id=po.id,purchase_order_line_id=line.id,
                action_type='DIRECT_PARTIAL',approved_cancel_qty=line.ordered_qty,
                remarks='Unplaced raw requirement withdrawn',performed_by=actor()))
            touched.add(po.id)
            audit('Pending shortage withdrawn',line,{'qty':str(line.ordered_qty)},{'qty':'0'})
        elif target!=line.ordered_qty:
            _change('Pending shortage adjusted',line,dict(ordered_qty=target))
            po.updated_by=actor()
        for r,q in parts:
            links[r.id,line.id]=(q,True)
            r.incoming+=q
            r.purchase=max(D(0),r.purchase-q)
    db.session.flush()
    if touched:
        active=set(db.session.scalars(select(Line.purchase_order_id).join(RawRequest,RawRequest.po_line_id==Line.id)
            .where(Line.purchase_order_id.in_(touched),RawRequest.retired.is_(False))))
        for po,_,_ in pools.values():
            if po.id in touched-active:
                po.status='CANCELLED'

def _sync_rows(cls,field,flag,wanted,rmap,action):
    keys=tuple(rmap)
    if not keys:
        return
    rows={(r.requirement_id,getattr(r,field)):r for r in db.session.scalars(
        select(cls).where(cls.requirement_id.in_(keys)).order_by(cls.id).with_for_update())}
    changed=[]
    for key in sorted(set(wanted)|set(rows)):
        r=rows.get(key)
        if cls is Reservation and r is not None and r.qty and not r.provisional:
            # A retained hard reservation is not an editable planning estimate.
            # Only its authorized commitment/issue correction can release it.
            continue
        qty,mode=wanted.get(key,(0,False))
        if r is None:
            r=cls(requirement_id=key[0],**{field:key[1]})
            db.session.add(r)
        if r.qty==qty and getattr(r,flag)==mode:
            continue
        before=_snapshot(r,'qty '+flag)
        r.qty=qty
        setattr(r,flag,mode)
        changed.append((r,before))
    db.session.flush()
    for r,before in changed:
        audit(action,r,before,_snapshot(r,'qty '+field+' '+flag),work_id=rmap[r.requirement_id].work_id)

def reconcile(work_ids=None, *, material_ids=None):
    with localcontext() as ctx:
        ctx.prec=64
        _reconcile(set(work_ids or []),set(material_ids or []))

def _reconcile(work_ids,ids):
    _lock()
    from .demand_bom import refresh_uncommitted_boms as refresh, quantities
    from .material_inventory import free_quantity
    seed = set(work_ids)
    # A changed recipe can remove one material and introduce another. Expand
    # only those changed material pools; unaffected recipes are not traversed.
    while True:
        updated = refresh(work_ids=seed, material_ids=ids)
        work_ids.update(updated['work_ids'])
        extra = updated['material_ids'] - ids
        if not extra:
            break
        ids.update(extra)
    if seed:
        ids.update(db.session.scalars(select(Requirement.material_id).where(Requirement.work_id.in_(seed))))
    if not ids:
        return
    from .material_refresh import capture_revisions, mark_reconciled
    capture_revisions(ids)
    # Retain parent-update serialization without blocking the FK KEY SHARE locks
    # of stock movements that already hold their receipt/position rows.
    items={r.id:r for r in db.session.scalars(select(Item).where(Item.id.in_(ids))
        .options(joinedload(Item.supplier)).order_by(Item.id)
        .with_for_update(key_share=True,of=Item))}
    # Work whose demand was just cancelled or fully issued must be revisited too.
    old={(r.work_id,r.bom_id,r.material_id):r for r in db.session.scalars(select(Requirement)
        .where(Requirement.material_id.in_(ids),or_(Requirement.required>0,Requirement.work_id.in_(work_ids)))
        .order_by(Requirement.id).with_for_update())}
    works={w.id:w for w in db.session.scalars(select(Work).where(or_(
        Work.id.in_(work_ids|{k[0] for k in old}),
        and_(Work.status.in_(['PENDING','PROPOSED','CONFIRMED']),Work.bom_id.in_(
            select(BomEntry.bom_id).where(BomEntry.material_id.in_(ids))),Work.ordered>Work.produced)))
        .order_by(Work.priority.desc(),Work.due_date.asc().nullslast(),Work.id).with_for_update(of=Work))}
    if works:
        for r in db.session.scalars(select(Requirement).where(Requirement.material_id.in_(ids),
                Requirement.work_id.in_(works),Requirement.required==0)):
            old[r.work_id,r.bom_id,r.material_id]=r
    proposed=dict(db.session.execute(select(Change.work_id,Change.proposed_qty).where(
        Change.work_id.in_(works),Change.status=='PENDING')).all())
    remaining, legacy_scopes, targets, commitment_review = quantities(works, proposed=proposed, include_review=True)
    scope_qty = defaultdict(int)
    for key, quantity in legacy_scopes.items():
        if key[1]:
            scope_qty[key] += quantity
    for w in works.values():
        if w.bom_id:
            scope_qty[w.id, w.bom_id] += remaining[w.id]
    bom=defaultdict(list)
    for e in db.session.scalars(select(BomEntry).join(Bom,Bom.id==BomEntry.bom_id)
            .where(BomEntry.bom_id.in_({bid for _,bid in scope_qty}),
                   Bom.status.in_(['APPROVED','RETIRED'])).order_by(BomEntry.id)):
        bom[e.bom_id].append(e)
    source=dict(db.session.execute(select(PO.id,PO.planned_etd)
        .where(PO.id.in_({w.po_id for w in works.values()}))).all())
    from .production_orders import hard_booked
    # NO KEY UPDATE still serializes supply changes and permits StockActivity's
    # purchase_order_id FK check while its inventory positions are locked.
    list(db.session.scalars(select(PO).join(Line,Line.purchase_order_id==PO.id)
        .where(Line.item_id.in_(ids),~PO.status.in_(['CANCELLED','RECEIVED_IN_WAREHOUSE']),
               ~exists(select(1).where(LifeCustomerOrder.purchase_order_id==PO.id)))
        .order_by(PO.id).with_for_update(key_share=True,of=PO).execution_options(populate_existing=True)))
    supply=defaultdict(list)
    draft={}
    for po,line,response,tag,arrived,cancelled in db.session.execute(_supply(ids)):
        if tag and pending(po) and (po.supplier_id,line.item_id) not in draft:
            draft[po.supplier_id,line.item_id]=(po,line,tag)
            continue
        active=max(0,D(line.ordered_qty)-cancelled)
        qty=max(0,(min(active,response.approved_qty) if response else active)-arrived)
        if qty:
            supply[line.item_id,None].append([qty,response.eta if response else None,line.id,tag,pending(po)])
        elif tag:
            tag.surplus=0
    lots=defaultdict(list)
    free={}
    physical=list(db.session.execute(_lot_rows(ids).with_for_update(of=(RawLot,Position))))
    hard=hard_booked([lot.id for lot,*_ in physical])
    legacy_rows=list(db.session.scalars(select(Reservation).where(
        Reservation.lot_id.in_([lot.id for lot,*_ in physical]),Reservation.qty>0,
        ~Reservation.provisional).order_by(Reservation.id).with_for_update()))
    legacy_hard=defaultdict(D)
    for reservation in legacy_rows:
        legacy_hard[reservation.lot_id]+=reservation.qty
    hard_available={}
    for lot,pos,rec,loc,wh in physical:
        key=(rec.item_id,None)
        if _eligible(lot,pos,rec,loc,wh):
            lots[key].append(lot.id)
            free[lot.id]=max(D(0),free_quantity(pos)-hard.get(lot.id,0)-legacy_hard.get(lot.id,0))
            hard_available[lot.id]=max(D(0),free_quantity(pos)-hard.get(lot.id,0))
    # Retain exact old hard reservations. Credit their own requirement only;
    # they are not free stock that another order may use.
    hard_credit=defaultdict(D)
    for reservation in legacy_rows:
        take=min(reservation.qty,hard_available.get(reservation.lot_id,D(0)))
        hard_available[reservation.lot_id]=max(D(0),hard_available.get(reservation.lot_id,D(0))-take)
        hard_credit[reservation.requirement_id]+=take
    todo=[]
    fresh=[]
    before={}
    allocations={}
    covered={}
    need=defaultdict(list)
    active=set()
    version_scope=defaultdict(list)
    for wid,bid in scope_qty:
        version_scope[wid].append(bid)
    for w in works.values():
        if w.status not in ('PENDING','PROPOSED','CONFIRMED') or not w.bom_id:
            continue
        # Pinned old slots are funded before this Work's uncommitted remainder.
        versions=sorted(version_scope[w.id],
            key=lambda bid:(not bool(legacy_scopes.get((w.id,bid))),bid))
        entries=[e for bid in versions for e in bom[bid]]
        for e in entries:
            if e.material_id not in ids:
                continue
            m=items[e.material_id]
            key=(w.id,e.bom_id,e.material_id)
            active.add(key)
            r=old.get(key)
            if r is None:
                r=Requirement(work_id=w.id,bom_id=e.bom_id,material_id=m.id,promised_qty=0)
                db.session.add(r)
                fresh.append(r)
                old[key]=r
            before[key]=_snapshot(r,'required allocated incoming purchase state supplier_id customer_id arrival')
            r.customer_id=None
            r.supplier_id=m.supplier_id
            r.due_date=w.due_date or source.get(w.po_id)
            r.required=D(scope_qty[w.id,e.bom_id])*w.pieces_per_unit*e.qty
            if r.required>=10**19 or r.required!=r.required.quantize(D('.000000001')):
                raise ValueError('Material requirement exceeds the supported stock precision.')
            r.shortage=r.required
            r.allocated=r.incoming=r.purchase=0
            r.state='READY'
            r.arrival=None
            todo.append((r,w,e))
    for key,r in old.items():
        if key not in active and r.required:
            before[key]=_snapshot(r,'required allocated incoming purchase state supplier_id customer_id arrival')
            r.required=r.allocated=r.shortage=r.incoming=r.purchase=0
            r.state='CLOSED'
    if fresh:
        db.session.flush(fresh)
    for r,w,e in todo:
        m=items[r.material_id]
        key=(m.id,None)
        if not m.is_active or m.uom_id!=e.uom_id:
            r.state='BOM_INVALID'
            continue
        retained=min(r.required,hard_credit[r.id])
        r.allocated+=retained
        r.shortage-=retained
        candidates=lots[key]
        if r.preferred_lot_id in candidates:
            candidates=[r.preferred_lot_id]+[k for k in candidates if k!=r.preferred_lot_id]
        for lid in candidates:
            if not r.shortage:
                break
            q=min(r.shortage,free[lid])
            if q:
                free[lid]-=q
                r.shortage-=q
                r.allocated+=q
                allocations[r.id,lid]=(q,True)
        if not r.shortage:
            continue
        dates=[]
        for source in supply[key]:
            q=min(source[0],r.shortage-r.incoming)
            if not q:
                continue
            source[0]-=q
            r.incoming+=q
            dates.append(source[1])
            if source[2]:
                covered[r.id,source[2]]=(q,source[4])
        if r.promised_qty and r.shortage>r.incoming:
            r.incoming+=min(r.promised_qty,r.shortage-r.incoming)
            dates.append(r.promised_date)
        r.arrival=max(dates) if dates and all(dates) else None
        r.state='INCOMING'
        if r.shortage>r.incoming:
            if not m.supplier or not m.supplier.is_active:
                r.state='SUPPLIER_SETUP'
            else:
                r.purchase=r.shortage-r.incoming
                need[m.supplier_id,m.id].append((r,r.purchase))
                r.state='SHORTAGE'
    for sources in supply.values():
        for balance,_,_,tag,_ in sources:
            if tag and tag.surplus!=balance:
                _change('Review placed supply surplus',tag,{'surplus':balance})
    with db.session.no_autoflush:
        _drafts(items,draft,need,covered)
    for requirement,work,entry in todo:
        if requirement.state=='SHORTAGE' and not requirement.purchase:
            requirement.state='INCOMING'
    rmap={r.id:r for r in old.values()}
    _sync_rows(Reservation,'lot_id','provisional',allocations,rmap,'Material reservation changed')
    _sync_rows(Coverage,'po_line_id','pending',covered,rmap,'Supply allocation changed')
    for key,snapshot in before.items():
        r=old[key]
        after=_snapshot(r,'required allocated incoming purchase state supplier_id customer_id arrival')
        if snapshot!=after:
            audit('Material shortage' if r.shortage else 'Material requirement updated',r,snapshot,after,work_id=r.work_id)
    db.session.flush()
    other={(r.work_id,r.bom_id,r.material_id):r for r in db.session.scalars(select(Requirement).where(
        Requirement.work_id.in_(works),~Requirement.material_id.in_(ids)))}
    for w in works.values():
        if w.id in commitment_review and w.status in ('PENDING','PROPOSED','CONFIRMED'):
            if w.can_produce or w.material_status != 'COMMITMENT_REVIEW':
                _change('Production commitments require review', w,
                        dict(can_produce=0, material_status='COMMITMENT_REVIEW'), w.id,
                        'Independent production commitments exceed the approved quantity. Review their permanent identities; no slots or bookings were merged.')
            continue
        if w.status not in ('PENDING','PROPOSED','CONFIRMED') or not bom[w.bom_id]:
            w.can_produce=0
            w.material_status='SETUP' if w.status=='SETUP' else w.status
            continue
        remains=remaining[w.id]
        limits=[]
        states=set()
        for e in bom[w.bom_id]:
            key=(w.id,w.bom_id,e.material_id)
            r=old.get(key) or other.get(key)
            pinned=D(legacy_scopes.get((w.id,w.bom_id),0))*w.pieces_per_unit*e.qty
            available=max(D(0),D(r.allocated)-pinned) if r else D(0)
            limits.append(int(available//(e.qty*w.pieces_per_unit)))
            states.add(r.state if r else 'BOM_INVALID')
        possible=min([remains]+limits)
        state=next((s for s in ('BOM_INVALID','SUPPLIER_SETUP') if s in states),None)
        if not state:
            state=('FULFILLED' if w.produced>=targets[w.id] else 'ISSUED' if not remains else 'READY' if possible==remains else
                   'ISSUED' if states=={'READY'} else 'PARTIAL' if possible>0 else
                   'INCOMING' if states<= {'INCOMING','READY'} else 'SHORTAGE')
        if w.can_produce!=possible or w.material_status!=state:
            _change('Material readiness changed',w,dict(can_produce=possible,material_status=state),w.id)
    db.session.flush()
    mark_reconciled(ids)

def movement(pos,rec,qty,activity,reason,source,ref=None,initial=False):
    ledger=activity in ('RAW_ISSUE','RAW_RETURN') and not initial
    if ledger:
        from .material_inventory import current_quantity
        before=current_quantity(pos)
    else:
        before=D(0 if initial else pos.quantity)
    if before+qty<0 or not qty:
        raise ValueError('The lot does not have enough uncommitted material.')
    after=before+qty
    if ledger:
        # Maintain the read annotation for repeated movements in this same
        # transaction. The canonical base allocation remains untouched.
        pos.material_on_hand_qty=after
    else:
        pos.quantity=after
    row=StockActivity(activity_ref=ref or next_serial_reference('RMA'),inventory_receipt_id=rec.id,
        item_id=rec.item_id,activity_type=activity,source_reference=source,
        purchase_order_id=rec.purchase_order_id,reason=reason,old_quantity=before,
        new_quantity=after,balance_allocation_id=pos.id if ledger else None,
        performed_by=actor(),quantity_in=qty if qty>0 else None,
        quantity_out=-qty if qty<0 else None,to_location_id=pos.location_id if qty>0 else None,
        from_location_id=pos.location_id if qty<0 else None)
    db.session.add(row)

def issue(batch_id,allocations,*,bom_ids=None):
    with localcontext() as ctx:
        ctx.prec = 64
        return _issue(batch_id, allocations,bom_ids=bom_ids)


def _issue(batch_id,allocations,*,bom_ids=None):
    """Issue a legacy confirmed slot using its pinned recipe and live stock.

    Planning reservations are estimates. Actual issue validates exact FEFO
    positions under the same material lock used by modern production bookings.
    """
    if not allocations:
        raise ValueError('Select production quantities first.')
    _lock()
    from .production_models import BatchAllocation
    from .material_inventory import free_quantity
    plans={int(w):int(q) for w,q in allocations.items()}
    snapshots=dict(db.session.execute(select(BatchAllocation.work_id,BatchAllocation.bom_id)
        .where(BatchAllocation.batch_id==batch_id)).all())
    if set(snapshots)!=set(plans) or any(not bid for bid in snapshots.values()) or (bom_ids is not None and snapshots!=bom_ids):
        raise ValueError('Review the original BOM identities for this confirmed production slot.')
    if db.session.scalar(select(MaterialUsage.id).where(MaterialUsage.batch_id==batch_id).limit(1)):
        raise ValueError('Materials have already been issued to this batch.')
    works={w.id:w for w in db.session.scalars(select(Work).where(Work.id.in_(plans)).with_for_update())}
    if set(plans)!=set(works) or any(q<=0 or works[wid].status!='CONFIRMED'
                                    or works[wid].confirmed<q+works[wid].produced for wid,q in plans.items()):
        raise ValueError('Check confirmed quantities before starting.')
    entries=defaultdict(list)
    for e in db.session.scalars(select(BomEntry).join(Bom,Bom.id==BomEntry.bom_id)
            .where(BomEntry.bom_id.in_(set(snapshots.values())),Bom.status.in_(('APPROVED','RETIRED')),
                   Bom.approved_at.is_not(None)).options(joinedload(BomEntry.material)).order_by(BomEntry.id)):
        if not e.material.is_active or e.material.uom_id!=e.uom_id:
            raise ValueError('Review the material and stock unit of the original BOM.')
        entries[e.bom_id].append(e)
    if any(not entries[bid] for bid in snapshots.values()):
        raise ValueError('The approved production recipe is unavailable.')
    expected={(wid,e.material_id):D(plans[wid])*works[wid].pieces_per_unit*e.qty
        for wid in plans for e in entries[snapshots[wid]]}
    if any(q>=10**19 or q!=q.quantize(D('.000000001')) for q in expected.values()):
        raise ValueError('Material requirement exceeds the supported stock precision.')
    physical=list(db.session.execute(_lot_rows({mid for _,mid in expected}).with_for_update(of=(RawLot,Position))))
    hard=_balances([lot.id for lot,*_ in physical])
    reserves=list(db.session.execute(select(Reservation,Requirement).join(Requirement)
        .where(Reservation.lot_id.in_([lot.id for lot,*_ in physical]),Reservation.qty>0,
               ~Reservation.provisional).order_by(Reservation.id).with_for_update(of=Reservation)))
    own=defaultdict(list)
    for reservation,requirement in reserves:
        if snapshots.get(requirement.work_id)==requirement.bom_id:
            own[requirement.work_id,reservation.lot_id].append(reservation)
    free={lot.id:max(D(0),free_quantity(pos)-hard.get(lot.id,0))
        for lot,pos,rec,loc,wh in physical if _eligible(lot,pos,rec,loc,wh)}
    grouped=defaultdict(list)
    for row in physical:
        if row[0].id in free:grouped[row[2].item_id].append(row)
    rows=[]
    for (wid,mid),amount in expected.items():
        candidates=sorted(grouped[mid],key=lambda row:not bool(own.get((wid,row[0].id))))
        for lot,pos,rec,loc,wh in candidates:
            reservations=own.get((wid,lot.id),())
            reserved=sum((r.qty for r in reservations),D(0))
            # Physical stock must cover all hard commitments, including this
            # work's old reservation, before any part can be issued.
            net=free_quantity(pos)
            available=free[lot.id]+(reserved if net>=hard.get(lot.id,0) else D(0))
            qty=min(amount,available)
            if not qty:continue
            own_used=min(qty,reserved)
            release=own_used
            for reservation in reservations:
                part=min(release,reservation.qty)
                if part:
                    _change('Reserved material issued',reservation,dict(qty=reservation.qty-part),wid)
                    release-=part
            free[lot.id]-=qty-own_used
            rows.append((wid,mid,lot,pos,rec,qty))
            amount-=qty
            if not amount:break
        expected[wid,mid]=amount
    if not expected or any(expected.values()):
        raise ValueError('Insufficient eligible stock for the original confirmed BOM. Review the production slot.')
    changes=[]
    for (wid,mid,lot,pos,rec,qty),ref in zip(rows,reserve_serial_references('RMA',len(rows))):
        movement(pos,rec,-qty,'RAW_ISSUE','Material issued to production',f'Batch {batch_id}',ref)
        usage=MaterialUsage(batch_id=batch_id,work_id=wid,material_id=mid,
                            lot_id=lot.id,expected=qty,issued=qty)
        db.session.add(usage)
        changes.append(usage)
    db.session.flush()
    for row in changes:
        audit('Material issued',row,after=_snapshot(row,'batch_id lot_id issued'),work_id=row.work_id)
    reconcile(plans)

def _used(batch_id,lock=True, *, usage_model=MaterialUsage):
    MaterialUsage = usage_model
    stmt=(select(MaterialUsage,RawLot,Position,Receipt,Location,Warehouse)
        .join(RawLot,RawLot.id==MaterialUsage.lot_id).join(Position,Position.id==RawLot.allocation_id)
        .join(Receipt,Receipt.id==Position.receipt_id).join(Location,Location.id==Position.location_id)
        .join(Warehouse,Warehouse.id==Location.warehouse_id)
        .where(MaterialUsage.batch_id==batch_id).options(joinedload(MaterialUsage.material).joinedload(Item.uom)).order_by(MaterialUsage.id))
    if lock:
        stmt=stmt.with_for_update(of=(MaterialUsage,RawLot,Position))
    from .material_inventory import with_balances
    return db.session.execute(with_balances(stmt,allocation_ids=select(RawLot.allocation_id)
        .join(MaterialUsage,MaterialUsage.lot_id==RawLot.id).where(MaterialUsage.batch_id==batch_id))).all()

def _balances(lot_ids):
    from .production_orders import hard_booked
    held=hard_booked(lot_ids)
    if lot_ids:
        for lid,qty in db.session.execute(select(Reservation.lot_id,func.sum(Reservation.qty)).where(
                Reservation.lot_id.in_(lot_ids),Reservation.qty>0,~Reservation.provisional).group_by(Reservation.lot_id)):
            held[lid]=held.get(lid,D(0))+qty
    return held

def extra_issue(batch_id,usage_id,qty,reason, *, usage_model=MaterialUsage):
    _lock()
    reason=str(reason or '').strip()
    amount=measure(qty)
    from .material_inventory import free_quantity
    records=_used(batch_id, usage_model=usage_model)
    if usage_model is MaterialUsage:
        reconcile({row[0].work_id for row in records})
    for u,lot,pos,rec,loc,wh in _used(batch_id, usage_model=usage_model):
        if u.id!=int(usage_id):
            continue
        if (not reason or u.settled or not _eligible(lot,pos,rec,loc,wh)
              or free_quantity(pos)-_balances([lot.id]).get(lot.id,0)<amount):
            raise ValueError('Enter a reason and select an eligible lot with sufficient unreserved stock.')
        movement(pos,rec,-amount,'RAW_ISSUE',reason,f'Batch {batch_id}')
        _change('Additional material issued',u,dict(issued=u.issued+amount),u.work_id,reason)
        return
    raise ValueError('This source lot is not part of the selected batch.')

def consume(batch_id,entries,*,correction_reason=None):
    _lock()
    from .material_inventory import free_quantity
    if not entries or not all(isinstance(row,dict) for row in entries):
        raise ValueError('Enter actual consumption, return and loss for every source lot.')
    data={int(row.get('id') or 0):row for row in entries}
    records=_used(batch_id)
    if len(data)!=len(entries) or set(data)!={row[0].id for row in records}:
        raise ValueError('Each issued batch and lot must be reconciled exactly once.')
    held=_balances([row[1].id for row in records])
    units,previous=usage_units.options([row[0] for row in records], save=True)
    reason=str(correction_reason or '').strip()
    for usage,lot,pos,rec,loc,wh in records:
        if usage.settled and not reason:
            raise ValueError('A correction requires a reason.')
        row=data[usage.id]
        actual=measure(row.get('consumed'),True)
        returned=measure(row.get('returned'),True)
        loss=measure(row.get('loss',row.get('waste')),True)
        actual,returned,loss=usage_units.normalize(usage, row, (actual,returned,loss), units,previous,reason, rec.batch)
        delta=returned-usage.returned
        if delta<0 and (not _eligible(lot,pos,rec,loc,wh) or free_quantity(pos)+delta<held.get(lot.id,0)):
            raise ValueError('A correction cannot draw from ineligible or already committed stock.')
        if delta:
            movement(pos,rec,delta,'RAW_RETURN' if delta>0 else 'RAW_ISSUE',
                     reason or 'Unused material returned',f'Batch {batch_id}')
        _change('Consumption corrected' if usage.settled else 'Material consumed',usage,
                dict(consumed=actual,returned=returned,loss=loss,settled=True),usage.work_id,reason)
    db.session.flush()
    if reason:
        reconcile({row[0].work_id for row in records})

def issues(batch_id):
    return [dict(id=str(u.id),material=m.item_name,lot=rec.batch,issued=str(u.issued),expected=str(u.expected),
            uom=m.uom_display,consumed=str(u.consumed),returned=str(u.returned),waste=str(u.loss),loss=str(u.loss))
        for u,m,rec in db.session.execute(select(MaterialUsage,Item,Receipt)
            .join(Item,Item.id==MaterialUsage.material_id).join(RawLot,RawLot.id==MaterialUsage.lot_id)
            .join(Position,Position.id==RawLot.allocation_id).join(Receipt,Receipt.id==Position.receipt_id)
            .where(MaterialUsage.batch_id==batch_id).options(joinedload(Item.uom)).order_by(MaterialUsage.id))]

# Route imports after service definitions allow CLI use and avoid model cycles.
from . import material_routes, usage_units, shortages
