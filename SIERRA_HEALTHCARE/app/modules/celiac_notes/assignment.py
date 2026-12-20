"""Warehouse assignment of an approved, hospital-bound Celiac request."""
from collections import Counter,defaultdict
from types import SimpleNamespace
from flask import render_template
from sqlalchemy import select,delete
from apex_runtime.stock_units import label
from ...extensions import db
from ..delivery_requests.models import (CeliacRequestPOLine as Member, DeliveryRequestLine as Line,
    DeliveryRequestOffer as Offer)
from ..delivery_requests.celiac_snapshots import snapshot_items,snapshot_errors
from ..delivery_requests.celiac_selection import hospital_for
from ..delivery_requests.celiac_quantities import _source_lines
from ..delivery_requests.preparation import _authorized_request
from ..delivery_requests.celiac_preparation import _prep
from . import ledger
from .models import Note
from .values import sar,amount,fraction,slice_value


def scale(rows,target,available):
    normal=sum(r['base']*r['price'] for r in rows)
    if not normal:
        raise ValueError('The requested mix has zero value. Check the box, categories and counts.')
    if target>available:
        raise ValueError(f'Only SAR {sar(available)} is available on this note.')
    for r in rows:
        r['calculated']=r['base']*target//normal
    used=sum(r['price']*r['calculated'] for r in rows)
    # Largest fractional remainders first. At most one rounding unit per line.
    for r in sorted(rows,key=lambda v: (-(v['base']*target%normal),v['id'])):
        if r['base'] and used+r['price']<=available and abs(target-used-r['price'])<abs(target-used):
            r['calculated']+=1
            used+=r['price']


def matching(row,n):
    if n.status!='ACTIVE' or (n.area_id,n.hospital_id)!=(row.celiac_area_id,row.celiac_hospital_id):
        raise ValueError('Choose an active Delivery Note for this hospital and area.')


def _review(row,user,nid,mode,target,lock=False):
    if row.delivery_source!='NOTE' or (row.celiac_note_id and not (row.celiac_calculation_snapshot or {}).get('assignments')):
        raise ValueError('This request has a fixed source.')
    if _prep(row,lock=lock) or db.session.scalar(select(Offer.id).where(Offer.delivery_request_id==row.id).limit(1)):
        raise ValueError('Stock preparation has started. The approved note and assignment are fixed.')
    hospital=hospital_for(row.requested_by,row.celiac_hospital_id,lock=lock)
    if hospital.area_id!=row.celiac_area_id:
        raise ValueError('The hospital mapping changed. Review the original request.')
    n=ledger.get(user,nid,lock=lock)
    matching(row,n)
    view=ledger.snapshot(n,row.requested_by,exclude=row.id)
    if any(d['currency']!='SAR' for d in view['docs']):
        raise ValueError('Choose a note with SAR invoices.')
    if not mode:return view,[],None
    if mode not in ('VALUE','QUANTITY'):
        raise ValueError('Select Quantity or Value.')
    errors=snapshot_errors(row)
    if errors:raise ValueError(' '.join(errors))
    ctx=SimpleNamespace(celiac_area_id=row.celiac_area_id,requested_by=row.requested_by,celiac_internal_po=n.internal_po)
    entries=_source_lines(ctx,n.order_id,user,lock=lock)
    if not entries:raise ValueError('No authorized active Celiac PO lines match this note.')
    applied=snapshot_items(row)
    vmap=defaultdict(list)
    for v in sorted(view['lines'],key=lambda v:v['cid']):vmap[v['po_line_id']].append(v)
    if set(vmap)-{e.id for e in entries}:
        raise ValueError('The linked PO has unavailable or restricted items.')
    rows=[]
    seen=set()
    prices={}
    for e in entries:
        item=e.item
        saved=applied.get(e.item_id)
        if not saved or not item or not item.is_active:
            raise ValueError(f'Check the active item and saved denomination for line {e.line_number}.')
        if saved.get('configuration_error'):
            raise ValueError(saved['configuration_error'])
        box=saved['boxes'].get(row.box_size)
        category=saved.get('item_category')
        if not box or box.get('denomination') is None or category not in ('BREAD','MEALS'):
            raise ValueError(f'{item.item_name} needs a Bread or Meals denomination for this box.')
        splits=vmap[e.id]
        try:
            price=amount(e.price_w_vat) if mode=='VALUE' else (
                fraction(sum(v['total_value'] for v in splits),1,sum(v['qty'] for v in splits)) if splits else 0)
        except ValueError:
            raise ValueError(f'{item.item_name} · line {e.line_number} needs a valid PO price including VAT.') from None
        if mode=='VALUE':
            if prices.setdefault(e.item_id,price)!=price:
                raise ValueError(f'{item.item_name} has ambiguous prices in this Internal PO group.')
        base=0 if e.item_id in seen else int(saved.get('requested_qty') or 0)
        seen.add(e.item_id)
        rows.append(dict(id=e.id,item=e.item_id,code=item.item_code,name=item.item_name,line=e.line_number,
            unit=label(item.stock_uom or 'H87'),category=category,box=box,base=base,price=price,calculated=base,
            remaining=sum(v['remaining'] for v in splits),booked=sum(v['booked'] for v in splits),
            available=sum(v['available'] for v in splits),prices=[[str(v['available']),str(v['qty']),str(v['total_value'])] for v in splits]))
    for category,count in [('BREAD',row.number_of_breads),('MEALS',row.number_of_meals)]:
        if count and not any(r['base'] for r in rows if r['category']==category):
            raise ValueError(f'No valid {category.title()} denomination applies to the selected box and PO.')
    if mode=='QUANTITY':
        # A repeated item has one denomination. Distribute across the note's actual lines.
        by_item=defaultdict(list)
        for r in rows:by_item[r['item']].append(r)
        for same in by_item.values():
            left=same[0]['base']
            for r in same:
                r['calculated']=min(left,r['available'])
                left-=r['calculated']
            same[-1]['calculated']+=left
    elif target:
        scale(rows,amount(target),view['totals']['available_value'])
    elif lock:
        raise ValueError('Enter the target delivery value.')
    else:
        return view,[],None
    version=ledger.digest([row.id,row.box_size,row.number_of_meals,row.number_of_breads,row.celiac_note_id,
        (row.celiac_calculation_snapshot or {}).get('assignment_key'),n.id,n.internal_po,mode,rows,view['totals'],
        [(v['cid'],v['available'],v['available_value']) for v in view['lines']]])
    return view,rows,version


def screen(row,user,args):
    cfg=row.celiac_calculation_snapshot or {}
    restore='note' not in args and 'q' not in args and row.celiac_note_id
    nid=args.get('note') or (row.celiac_note_id if restore else None)
    mode=args.get('mode',cfg.get('mode') if restore else '')
    target=args.get('target',cfg.get('target') if restore else '') or ''
    q=args.get('q','').strip()[:150]
    page=max(1,min(100000,args.get('page',1,type=int)))
    notes=[]
    view=error=version=None
    rows=[]
    more=False
    try:
        if nid:
            view,rows,version=_review(row,user,nid,mode,target)
            previous={int(p['line']):p['qty'] for p in cfg.get('assignments',[])} if restore else None
            for r in rows:
                r['assigned']=previous.get(r['id'],0) if previous is not None else r['calculated']
        else:
            query=ledger.visible(user,q).where(Note.hospital_id==row.celiac_hospital_id,
                Note.area_id==row.celiac_area_id,Note.status=='ACTIVE').order_by(Note.id.desc())
            found=list(db.session.scalars(query.offset((page-1)*10).limit(11)))
            more=len(found)>10
            for n in found[:10]:
                try:
                    option=ledger.snapshot(n,row.requested_by,exclude=row.id)
                    if option['totals']['available_value']>0 and all(d['currency']=='SAR' for d in option['docs']):
                        notes.append(option)
                except ValueError:
                    continue
    except ValueError as exc:
        error=str(exc)
        if nid:
            try:view=_review(row,user,nid,None,None)[0]
            except ValueError:pass
    return render_template('delivery_requests/note_assignment.html',row=row,notes=notes,q=q,page=page,
        more=more,view=view,rows=rows,error=error,mode=mode,target=target,version=version,sar=sar)


def allocate(rows,values,mode,view):
    pool={v['cid']:v['available_value'] for v in view['lines']}
    assignments=[]
    for r in rows:
        qty=values[r['id']]
        if not qty:continue
        if mode=='QUANTITY' and qty>r['available']:
            raise ValueError(f"{r['name']} · {r['available']} {r['unit']} available on the Delivery Note.")
        slices=[]
        left=qty if mode=='QUANTITY' else qty*r['price']
        for v in sorted(view['lines'],key=lambda v:(v['po_line_id']!=r['id'],v['cid'])):
            if not left:break
            if mode=='QUANTITY':
                if v['po_line_id']!=r['id']:continue
                take=min(left,v['available'])
                if not take:continue
                cost=slice_value(v,take)
                left-=take
            else:
                take=None
                cost=min(pool[v['cid']],left)
                if not cost:continue
                left-=cost
            if cost<=0 or cost>pool[v['cid']]:
                raise ValueError(f"Check the available value and price for {r['name']}.")
            pool[v['cid']]-=cost
            slices.append(dict(contribution=str(v['cid']),invoice_line=str(v['id']),qty=take,mills=cost))
        if left:raise ValueError(f"Available SAR {sar(view['totals']['available_value'])}. Reduce the assigned quantities.")
        assignments.append(dict(line=str(r['id']),item=str(r['item']),unit=r['unit'],qty=qty,price=r['price'],
            calculated=r['calculated'],mills=sum(s['mills'] for s in slices),slices=slices))
    if not assignments:raise ValueError('Assign at least one positive item quantity.')
    return assignments


def assign(request_id,user,form):
    nid=ledger.positive(form.get('note'))
    chosen=ledger.get(user,nid)
    row=_authorized_request(request_id,user,lock=True,extra_po_id=chosen.order_id)
    key=ledger.digest([user.id,request_id,sorted(form.items(multi=True))])
    cfg=row.celiac_calculation_snapshot or {}
    if cfg.get('assignment_key')==key:return
    mode=form.get('mode')
    target=form.get('target')
    view,rows,version=_review(row,user,nid,mode,target,True)
    n=view['note']
    if not version or version!=form.get('version'):
        raise ValueError('The note, price, or request changed. Refresh the assignment for review.')
    values={}
    for field in form:
        if field.startswith('qty_'):
            if len(form.getlist(field))!=1:raise ValueError('Duplicate item assignment.')
            value=form[field]
            values[ledger.positive(field[4:])]=0 if value=='0' else ledger.positive(value)
    if set(values)!={r['id'] for r in rows}:raise ValueError('Review all current PO lines.')
    assignments=allocate(rows,values,mode,view)
    total=sum(p['mills'] for p in assignments)
    if mode=='VALUE' and amount(target)!=total and form.get('variance')!='yes':
        raise ValueError('Confirm the signed difference from the target before proceeding.')
    if str(total)!=form.get('reviewed'):raise ValueError('Review the recalculated value and confirm again.')
    existing={l.operations_entry_id:l for l in row.lines}
    row.operations_order_id=n.order_id
    row.celiac_note_id=n.id
    row.celiac_internal_po=n.internal_po
    previous=cfg.get('note_reference')
    row.celiac_calculation_snapshot={**cfg,'mode':mode,'note_reference':n.reference,'note_id':str(n.id),
        'target':sar(amount(target)) if mode=='VALUE' else None,'actual':sar(total),
        'basis':'SAR incl. VAT','assignments':assignments,'assignment_key':key}
    selected=[]
    db.session.execute(delete(Member).where(Member.delivery_request_id==row.id))
    db.session.flush()
    for r in rows:
        pid=r['id']
        db.session.add(Member(delivery_request_id=row.id,operations_entry_id=pid,item_id=r['item']))
        if not values[pid]:continue
        line=existing.get(pid) or Line(operations_entry_id=pid,item_id=r['item'],status=row.status)
        line.requested_qty=values[pid]
        line.celiac_item_category=r['category']
        line.celiac_number_of_breads=row.number_of_breads
        line.celiac_number_of_meals=row.number_of_meals
        line.celiac_uom=r['box']['unit_of_measure']
        line.celiac_denomination_id=int(r['box']['id'])
        line.celiac_denomination=r['box']['denomination']
        line.celiac_denomination_version=r['box']['version']
        selected.append(line)
    row.lines[:]=selected
    db.session.flush()
    ledger.audit(user,n,'warehouse_assignment',request_id=row.id,previous=previous,mode=mode,
        target=target,actual=sar(total),assignments=assignments)

