"""Review a location quantity without mutating its receipt or physical ledger."""
from datetime import date
from decimal import Decimal
import re
from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature
from sqlalchemy import select, func, or_
from sqlalchemy.orm import lazyload, contains_eager

from ...extensions import db
from ...core.audit import add_audit_event
from ...core.timezone import business_today
from ..inventory.physical_export import shelf_life_fraction
from ...core.workflow_actions import authorize, begin_action
from ..inventory.models import InventoryReceipt as Receipt, InventoryReceiptLocation as Position
from ..inventory.internal_movements import lock_inventory_receipts
from ..inventory.balances import inventory_location_balance_subquery
from ..inventory.services import record_stock_activity
from ..items.models import Item
from ..locations.models import Location
from ..warehouses.models import Warehouse
from ..warehouse_stock_holdings.accounting import whole, request_token
from ..expired_return.services import _digest
from ..stock_adjustment.services import active_item, receipt_scope, position_scope, unit_display
from ..hospital_return.models import ExpiryPortion


def permission(user):
    authorize(user,'inventory_expired_stock')
    authorize(user,'inventory',True)


def _shelf_limit(raw):
    if raw is None or not str(raw).strip():
        return None
    value = str(raw).strip()
    if len(value) <= 128 and re.fullmatch(r'(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)', value):
        limit = Decimal(value)
        if limit <= 100:
            return limit
    raise ValueError('Enter Remaining Shelf Life as a number from 0 to 100 without a % sign.')


def _shelf_display(lot, today):
    if not lot.mfg_date or not lot.exp_date or lot.exp_date <= lot.mfg_date:
        return None
    pct = shelf_life_fraction(lot.mfg_date, lot.exp_date, today) * 100
    return format(pct, '.2f').rstrip('0').rstrip('.')


def sources(user, filters, ids=None, *, as_of=None):
    balance = inventory_location_balance_subquery('classify_balance', allocation_ids=ids)
    from ..items.models import ItemFlavour as F
    from sqlalchemy.orm import joinedload
    stmt = (select(Position,Receipt,Item,Location,Warehouse,balance.c.available_qty,
                   balance.c.remaining_qty,balance.c.allocated_qty,balance.c.warehouse_held_qty,
                   balance.c.classified_qty)
            .select_from(Position)
            .join(Receipt, Receipt.id==Position.receipt_id)
            .join(Item, Item.id==Receipt.item_id).outerjoin(F,F.id==Receipt.flavour_id)
            .join(Location,Location.id==Position.location_id)
            .join(Warehouse,Warehouse.id==Location.warehouse_id)
            .join(balance,balance.c.allocation_id==Position.id)
            .options(lazyload('*'),joinedload(Receipt.flavour),contains_eager(Location.warehouse))
            .where(active_item(user), receipt_scope(), position_scope(), balance.c.available_qty>0)
            .order_by(Item.item_name,Receipt.exp_date,Receipt.id,Position.id))
    if ids is not None:
        return stmt.where(Position.id.in_(ids)).execution_options(populate_existing=True)
    for key,columns in [('item',(Item.item_name,Item.item_code,F.name,F.code)),('batch',(Receipt.batch,))]:
        value=str(filters.get(key) or '').strip()[:200]
        if value:
            stmt=stmt.where(or_(*(col.icontains(value,autoescape=True) for col in columns)))
    for key,column in [('mfg',Receipt.mfg_date),('exp',Receipt.exp_date)]:
        if filters.get(key):
            try: day=date.fromisoformat(filters[key])
            except ValueError: raise ValueError('Choose a valid '+key.upper()+' date.') from None
            stmt=stmt.where(column==day)
    limit = _shelf_limit(filters.get('shelf_life'))
    if limit is not None:
        # PostgreSQL date subtraction gives whole days. Cross multiplication
        # preserves exact decimal boundaries and never divides by an invalid span.
        span = Receipt.exp_date - Receipt.mfg_date
        days = func.least(span, func.greatest(Receipt.exp_date - (as_of or business_today()), 0))
        stmt = stmt.where(Receipt.mfg_date.is_not(None), Receipt.exp_date.is_not(None),
                          span > 0, days * 100 <= span * limit)
    return stmt


def row_data(row):
    pos,lot,item,loc,wh,free,physical,booked,held,classified=row[:10]
    values=dict(id=str(pos.id), receipt=str(lot.id), ref=lot.display_reference,
                item=str(item.id), name=(item.item_name+" — "+lot.flavour.name if lot.flavour else item.item_name),code=(lot.flavour.code if lot.flavour else item.item_code),unit=unit_display(lot,item),
                batch=lot.batch,mfg=lot.mfg_date.isoformat() if lot.mfg_date else None,
                exp=lot.exp_date.isoformat() if lot.exp_date else None,
                warehouse=wh.warehouse_code,location=loc.display_name, location_id=str(loc.id),
                available=str(int(free)),physical=str(int(physical)),allocated=str(int(booked)),
                held=str(int(held)),classified=str(int(classified)))
    values['snapshot']=_digest(values)
    return values


def search(user,args):
    permission(user)
    from ...core.list_pagination import list_size
    size=list_size()
    page=max(1,min(10000000,args.get('page',1,type=int) or 1))
    today = business_today()
    stmt=sources(user,args,as_of=today).add_columns(func.count().over().label('total'))
    rows=db.session.execute(stmt.offset((page-1)*size).limit(size)).all()
    if not rows and page!=1:
        page=1
        rows=db.session.execute(stmt.limit(size)).all()
    total=rows[0].total if rows else 0
    # A display-only percentage must not alter a signed stock snapshot.
    results = [dict(row_data(row), shelf_life=_shelf_display(row[1], today)) for row in rows]
    return dict(rows=results,page=page,total=total,pages=max(1,(total+size-1)//size))


def _review(user,payload,lock=False):
    lines=payload.get('lines')
    if not isinstance(lines,list) or not 1<=len(lines)<=500:
        raise ValueError('Select between 1 and 500 stock positions.')
    chosen={}
    for line in lines:
        if not isinstance(line,dict):raise ValueError('Invalid stock selection.')
        pid=whole(line.get('id'),'Position')
        if pid in chosen:raise ValueError('A position may be selected only once.')
        chosen[pid]=line
    ids=sorted(chosen)
    if lock:
        lots=select(Position.receipt_id).where(Position.id.in_(ids))
        receipts,positions=lock_inventory_receipts(db.session.scalars(lots))
        if not set(ids)<=positions.keys():raise ValueError('A stock position disappeared. Search again.')
        for model,keys in [(Item,{lot.item_id for lot in receipts.values()}),
                           (Location,{positions[k].location_id for k in ids}),
                           (Warehouse,{positions[k].location.warehouse_id for k in ids})]:
            db.session.execute(select(model.id).where(model.id.in_(keys)).order_by(model.id).with_for_update(read=True)).all()
        permission(user)
    current={row[0].id:row_data(row) for row in db.session.execute(sources(user,{},ids))}
    review=[]
    errors=[]
    for pid in ids:
        row=current.get(pid)
        line=chosen[pid]
        amount=whole(line.get('quantity'),'Quantity to expire')
        if not row:
            errors.append(f'Position #{pid} no longer available')
        elif line.get('snapshot')!=row['snapshot'] or amount>int(row['available']):
            errors.append(f"{row['ref']} · {row['location']} (#{pid}) now has {row['available']} available")
        else:
            review.append(dict(row,quantity=str(amount),after=str(int(row['available'])-amount)))
    if errors:raise ValueError('. '.join(errors)+'. Search again and review before confirming.')
    return (review, receipts) if lock else review


def _signer():
    return URLSafeTimedSerializer(current_app.secret_key,salt='healthcare.expire.positions.v1')


def preview(user,payload):
    permission(user)
    lines=_review(user,payload)
    return dict(lines=lines,review_token=_signer().dumps([str(user.id),request_token(payload.get('request_key')),_digest(lines)]))


def confirm(user,payload):
    permission(user)
    action,replay=begin_action(user,'classify_expired_stock',payload)
    if replay:return action.result
    if payload.get('confirmed') is not True:raise ValueError('Review your selection first.')
    try: reviewed=_signer().loads(payload.get('review_token') or '',max_age=1800)
    except BadSignature:raise ValueError('Review expired. Search again.') from None
    lines,receipts=_review(user,payload,True)
    if reviewed!=[str(user.id),action.request_key,_digest(lines)]:
        raise ValueError('The selection changed. Review again.')
    for line in lines:
        quantity=int(line['quantity'])
        receipt=receipts[int(line['receipt'])]
        db.session.add(ExpiryPortion(action_id=action.id,receipt_id=receipt.id,
            position_id=int(line['id']),location_id=int(line['location_id']),quantity=quantity,
            pending_qty=quantity,actor_id=user.id))
        record_stock_activity(receipt=receipt,activity_type='EXPIRY_CLASSIFICATION',
            reason='Marked expired pending physical clearance',actor_id=user.id,
            old_quantity=int(line['physical']),new_quantity=int(line['physical']),
            metadata={**line,'inventory_allocation_id':int(line['id']),'action_id':action.id})
    action.result={'positions':len(lines),'receipts':sorted({x['receipt'] for x in lines})}
    add_audit_event(module='inventory',action='expiry_classification',summary=f'{len(lines)} positions marked for clearance.',
        entity_type='healthcare_workflow_action',entity_id=action.id,actor_id=user.id,metadata={'lines':lines})
    db.session.flush()
    return action.result
