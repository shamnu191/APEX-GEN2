"""Permission-scoped register, exact receipt choices and event history."""
from collections import defaultdict
from flask import abort, url_for
from sqlalchemy import BigInteger, cast, and_, exists, func, literal, or_, select, union_all
from sqlalchemy.orm import lazyload, aliased

from apex_runtime.stock_units import label
from ...core.security import module_permissions
from ...core.timezone import to_business_tz
from ...extensions import db
from ..hospitals.models import Hospital
from ..inventory.balances import inventory_location_balance_subquery
from ..items.flavours import stock_name, stock_code
from ..items.models import ItemFlavour as Flavour
from ..stock_adjustment.routes import search
from . import services as old, shelf
from .shelf import (Record, Line, Event, Part, Position, Warehouse, Location, Receipt,
                    Item, User, stock, Invalid, identifier)

SIZE = 10


def _date(value):
    return value.strftime('%d-%m-%Y') if value else ''


def _when(value):
    return to_business_tz(value).strftime('%d-%m-%Y %H:%M')


def _page(stmt, page, convert):
    try:
        page = max(1,min(1000000,int(page)))
    except (ValueError,TypeError):
        page = 1
    # Window counts include every scoped match, including later pages.
    result = db.session.execute(stmt.add_columns(func.count().over().label('_total'))
                               .limit(SIZE).offset((page-1)*SIZE)).all()
    total = result[0]._total if result else 0
    if not result and page>1:
        total = db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    return dict(ok=True, page=page, pages=(total+SIZE-1)//SIZE, total=total,
                rows=[convert(*row[:-1]) for row in result])


def _summary(row):
    return dict(id=str(row.id), legacy=row.legacy, reference=row.reference,
        url=url_for('damage_samples.detail',record_id=row.id) if row.legacy else None,
        kind=row.kind, status=row.status, status_label=shelf.LABELS[row.status],
        requested_by=row.username, date=_when(row.created_at), item_name=row.item_name,
        item_code=row.item_code, flavour=row.flavour or '', batch=row.batch or '',
        qty=str(row.qty), remaining=str(row.remaining_qty), uom=label(row.uom) or row.uom)


def _register_arm(user, legacy, pending, kind, status, q):
    cls = old.Record if legacy else Record
    if legacy:
        rid = (select(func.min(old.Line.receipt_id)).where(
            old.Line.request_id==cls.id).correlate(cls).scalar_subquery())
        condition = old.review_scope(user) if pending else old.scope(user)
    else:
        rid = Record.receipt_id
        condition = shelf.scope(user)
    stmt = (select(cls.id, literal(legacy).label('legacy'), cls.reference, cls.kind, cls.status,
                   User.username, cls.created_at,
                   (Item.item_name+func.coalesce(' — '+Flavour.name,'')).label('item_name'),
                   func.coalesce(Flavour.code,Item.item_code).label('item_code'),
                   Flavour.name.label('flavour'), Receipt.batch, cls.qty,
                   literal(0).label('remaining_qty') if legacy else Record.remaining_qty, cls.uom)
            .select_from(cls).join(Item, Item.id==cls.item_id).join(User,User.id==cls.requested_by)
            .outerjoin(Receipt,and_(Receipt.id==rid,Receipt.item_id==cls.item_id))
            .outerjoin(Flavour,and_(Flavour.id==Receipt.flavour_id,Flavour.item_id==cls.item_id))
            .where(condition))
    if kind in ('DAMAGE','SAMPLES'):
        stmt = stmt.where(cls.kind==kind)
    if status in shelf.LABELS:
        stmt = stmt.where(cls.status==status)
    if status=='ACTIVE':
        stmt = stmt.where(cls.status.in_(['PENDING_CLEARANCE','RESERVED','PENDING']))
    return search(stmt,q,cls.reference,cls.serial_number,Item.item_name,Item.item_code,User.username,
                  Receipt.inventory_ref,Receipt.batch,Flavour.name,Flavour.code)


def register(user,args):
    pending = args.get('action_required')=='damage_samples.approval'
    if pending and not old.grants(user)['edit']:
        abort(403)
    status = 'PENDING' if pending else args.get('status')
    choices = [True] if status in old.LABELS else ([False] if status in shelf.LABELS else [False,True])
    sub = union_all(*[_register_arm(user,legacy,pending,args.get('kind'),status,
                                    args.get('q','').strip()[:150]) for legacy in choices]).subquery()
    stmt = select(sub).order_by(sub.c.created_at.desc(),sub.c.legacy,sub.c.id.desc())
    return _page(stmt,args.get('page'),lambda *v:_summary(_summary_row(sub,v)))


def _summary_row(sub,values):
    from types import SimpleNamespace
    return SimpleNamespace(**dict(zip(sub.c.keys(),values)))


def products(user, q, page):
    allowed = getattr(user,'warehouse_ids',None)
    candidate = stock.candidate_positions()
    if allowed is not None:
        candidate = candidate.where(Warehouse.id.in_(allowed))
    batch = (select(Receipt.id).where(Receipt.item_id==Item.id,stock.receipt_scope(),
                                      exists(candidate)).correlate(Item))
    stmt = select(Item.id,Item.item_name,Item.item_code).where(stock.active_item(user),exists(batch))
    if q:
        child = search(select(Flavour.id).where(Flavour.item_id==Item.id),q,Flavour.code,Flavour.name)
        stmt = stmt.where(or_(Item.item_code.icontains(q,autoescape=True),
            Item.item_name.icontains(q,autoescape=True),exists(child)))
    return _page(stmt.order_by(Item.item_name,Item.id),page,
                 lambda pk,name,code:dict(id=str(pk),name=name,code=code))


def batches(user, item_id, q, page):
    item = old.item_for(user, item_id)
    live = inventory_location_balance_subquery('shelf_options', item_ids=[item.id])
    sums = (select(live.c.receipt_id,func.sum(live.c.available_qty).label('available'))
        .join_from(live, Location, Location.id==live.c.location_id)
        .join(Warehouse,Warehouse.id==Location.warehouse_id)
        .where(stock.position_scope(),live.c.available_qty>0).group_by(live.c.receipt_id))
    if getattr(user,'warehouse_ids',None) is not None:
        sums = sums.where(Warehouse.id.in_(user.warehouse_ids))
    sums = sums.subquery()
    stmt = (select(Receipt,Flavour,sums.c.available).select_from(Receipt)
        .join(sums, sums.c.receipt_id==Receipt.id)
        .outerjoin(Flavour,and_(Flavour.id==Receipt.flavour_id, Flavour.item_id==item.id))
        .where(Receipt.item_id==item.id, stock.receipt_scope()).options(lazyload('*')))
    stmt = search(stmt,q,Receipt.batch,Receipt.inventory_ref,Flavour.code,Flavour.name)
    def shape(receipt,flavour,available):
        return dict(id=str(receipt.id),batch=receipt.batch,receipt_ref=receipt.inventory_ref,
            flavour=flavour.name if flavour else '',mfg=_date(receipt.mfg_date),exp=_date(receipt.exp_date),
            uom=stock.unit_display(receipt,item),item_name=stock_name(item,flavour),
            item_code=stock_code(item,flavour),available=str(int(available)))
    return _page(stmt.order_by(Receipt.exp_date.asc().nulls_last(),Receipt.id),page,shape)


def positions(user, item_id, receipt_id):
    item = old.item_for(user,item_id)
    rows = old.positions(user,item.id,[identifier(receipt_id)])
    return dict(ok=True,rows=[dict(position=str(pid),warehouse=r['warehouse'].warehouse_name,
        location=r['location'].display_name,before=str(r['before']),available=str(r['available']))
        for pid,r in rows.items()])


def roster(q,page):
    return _page(search(shelf.staff(),q,User.username).order_by(User.username,User.id),page,
                 lambda pk,name:dict(id=str(pk), name=name))


def customers(user,q,page):
    directory = search(select(Hospital.id,Hospital.name).where(Hospital.is_active),q,Hospital.name)
    if module_permissions(user,'invoices').view:
        from ..invoices.access import invoice_line_scope_predicate
        from ..invoices.models import Invoice, InvoiceLine
        from ..operations.models import OperationsOrderLine
        # Direct customers use a free-text name. A suggestion never passes an
        # invoice identity as a hospital or confers access to invoice details.
        direct = (select(cast(literal(None),BigInteger),Invoice.customer_name).select_from(Invoice)
            .join(InvoiceLine,InvoiceLine.invoice_id==Invoice.id).join(Item, Item.id==InvoiceLine.item_id)
            .outerjoin(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id)
            .where(InvoiceLine.operations_order_id.is_(None), invoice_line_scope_predicate(user),
                   func.btrim(Invoice.customer_name)!='',stock.item_scope(user)).distinct())
        direct = search(direct,q,Invoice.customer_name)
        directory = union_all(directory,direct)
    sub = directory.subquery()
    return _page(select(sub).order_by(sub.c.name,sub.c.id),page,
                 lambda pk,name:dict(id=str(pk) if pk else '',name=name))


def detail(user, pk):
    from . import proofs
    record = shelf.authorized_record(user,pk)
    item,receipt,flavour,owner,eligible = db.session.execute(
        select(Item,Receipt,Flavour,User.username,and_(stock.active_item(user),stock.receipt_scope()))
        .select_from(Receipt).join(Item,Item.id==Receipt.item_id)
        .join(User,User.id==record.requested_by)
        .outerjoin(Flavour,and_(Flavour.id==Receipt.flavour_id,Flavour.item_id==Item.id))
        .where(Receipt.id==record.receipt_id,Item.id==record.item_id).options(lazyload('*'))).one()
    can_edit = old.grants(user)['edit']
    entries = db.session.execute(select(Line,Warehouse.warehouse_name,Location)
        .select_from(Line).join(Warehouse, Warehouse.id==Line.warehouse_id)
        .join(Location,Location.id==Line.location_id)
        .where(Line.record_id==record.id).order_by(Line.position_id).options(lazyload('*'))).all()
    names, positions = {}, []
    for line,warehouse,location in entries:
        names[line.id]=dict(position=str(line.position_id),warehouse=warehouse,location=location.display_name)
        positions.append(dict(**names[line.id],qty=str(line.qty),remaining=str(line.remaining_qty),
            delivered=str(line.delivered_qty),released=str(line.released_qty),cleared=str(line.cleared_qty)))
    requester = aliased(User)
    events = db.session.execute(select(Event,User.username,requester.username)
        .select_from(Event).join(User,User.id==Event.actor_id)
        .outerjoin(requester,requester.id==Event.requester_id)
        .where(Event.record_id==record.id).order_by(Event.version.desc())).all()
    refs = {e.id:e.reference for e,_,_ in events}
    undone = {e.reverses_id for e,_,_ in events if e.reverses_id}
    parts = defaultdict(list)
    for part in db.session.scalars(select(Part).join(Event, Event.id==Part.event_id)
            .where(Event.record_id==record.id).order_by(Part.id)):
        parts[part.event_id].append(dict(**names[part.shelf_position_id],qty=str(part.qty)))
    deliveries, activity = [], []
    for e,actor,requested in events:
        info=dict(id=str(e.id),reference=e.reference,date=_when(e.created_at),action=e.action,
            reverses=refs.get(e.reverses_id),qty=str(e.qty),customer=e.customer,requested_by=requested,
            confirmed_by=actor,positions=parts[e.id],reversed=e.id in undone)
        activity.append(info)
        if e.action=='DELIVER' and e.id not in undone:
            deliveries.append(info)
    result = dict(id=str(record.id),legacy=False,version=str(record.version),kind=record.kind,
        reference=record.reference,date=_when(record.created_at),requested_by=owner,
        item_name=stock_name(item,flavour),item_code=stock_code(item,flavour),
        flavour=flavour.name if flavour else '',batch=record.batch,receipt=str(receipt.id),
        receipt_ref=receipt.inventory_ref,mfg=_date(receipt.mfg_date),exp=_date(receipt.exp_date),
        uom=label(record.uom) or record.uom,qty=str(record.qty),remaining=str(record.remaining_qty),
        delivered=str(sum(l.delivered_qty for l,_,_ in entries)),released=str(sum(l.released_qty for l,_,_ in entries)),
        cleared=str(sum(l.cleared_qty for l,_,_ in entries)),status=record.status,status_label=shelf.LABELS[record.status],
        remarks=record.remarks,serial_number=record.serial_number,can_edit=can_edit,
        can_deliver=bool(can_edit and record.kind=='SAMPLES' and record.remaining_qty and eligible),
        positions=positions,activity=activity,deliveries=deliveries,evidence=proofs.detail(user,record))
    return dict(ok=True,record=result)
