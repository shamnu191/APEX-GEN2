"""Item-level read model of existing Booking and physical reservation ownership."""
from collections import defaultdict
from datetime import date,datetime,time,timedelta
from zoneinfo import ZoneInfo
from flask import current_app
from sqlalchemy import and_,case,func,literal,or_,select
from sqlalchemy.orm import aliased, joinedload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.timezone import business_today,format_business_datetime
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt,StockActivity
from SIERRA_HEALTHCARE.app.modules.inventory.balances import operational_location_balance_subquery, nonexpired_stock_predicate
from SIERRA_HEALTHCARE.app.modules.inventory.reservations import held_positions_subquery
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking as B,OperationsOrderLine as L,OperationsOrder as O,OperationsBatchAllocation as A,OperationsBatchAllocationLine as P
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate,scope_for_user
from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseHoldingAction,WarehouseHoldingActionLine
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.queries import holding_totals_subquery
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.accounting import whole
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest

STATUSES=('All Active','Approved','Not Delivered','Awaiting Delivery','ACTIVE','PARTIALLY RELEASED','PARTIALLY TRANSFERRED','PARTIALLY COMPLETED','AWAITING_RESPONSE','CHANGES_REQUESTED')

def filters(args):
    result={k:str(args.get(k) or '').strip()[:200] for k in ('q','item_code','nupco','warehouse_id','kind','status','date_from','date_to')}
    result['kind']=result['kind'] or 'all';result['status']=result['status'] or 'All Active'
    if result['kind'] not in ('all','bookings','holdings','both'):raise ValueError('Choose All, Booking Only, Holding Only or Both.')
    if result['status'] not in STATUSES:raise ValueError('Choose a valid active reference status.')
    if result['warehouse_id']:result['warehouse_id']=str(whole(result['warehouse_id'],'Warehouse'))
    for key in ('date_from','date_to'):
        if result[key]:
            try:day=date.fromisoformat(result[key])
            except ValueError:raise ValueError('Date filters must use YYYY-MM-DD.') from None
            if day==date.max:raise ValueError('Date is outside the supported filter range.')
    if result['date_from'] and result['date_to'] and result['date_from']>result['date_to']:raise ValueError('From date must not be after To date.')
    return result

def dated(stmt,column,f):
    tz=ZoneInfo(current_app.config['APP_TIMEZONE'])
    if f.get('date_from'):stmt=stmt.where(column>=datetime.combine(date.fromisoformat(f['date_from']),time.min,tz))
    if f.get('date_to'):stmt=stmt.where(column<datetime.combine(date.fromisoformat(f['date_to'])+timedelta(days=1),time.min,tz))
    return stmt

def position_statement(user,f,*,item_ids=None):
    from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import physical_booked_positions
    p=physical_booked_positions(user,'report_booked_positions',item_ids=item_ids)
    stmt=select(p)
    if f.get('warehouse_id'):stmt=stmt.join(Location,Location.id==p.c.location_id).where(Location.warehouse_id==int(f['warehouse_id']))
    if f['status']!='All Active':stmt=stmt.where(p.c.display_status==f['status'])
    return dated(stmt,p.c.created_at,f)


def booking_statement(user,f,*,item_ids=None):
    p=position_statement(user,f,item_ids=item_ids).subquery('report_scoped_positions')
    columns=[p.c.kind,p.c.booking_id.label('id'),p.c.item_id,p.c.parent_id.label('booking_header_id'),
        p.c.booking_ref,p.c.operations_entry_id,p.c.created_by,p.c.created_at,p.c.delivery_date,
        p.c.po_number,p.c.line_number,p.c.asn_number,p.c.display_status,p.c.committed_qty]
    return select(*columns,func.sum(p.c.quantity).label('booked_qty')).group_by(*columns)

def holding_statement(user,f,*,item_ids=None,include_status=True):
    h=held_positions_subquery('report_holding_owners',item_ids=item_ids)
    totals=None
    if include_status or f['status']!='All Active':
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHoldingLine
        owner_ids=(select(WarehouseStockHoldingLine.holding_id).where(WarehouseStockHoldingLine.item_id.in_(item_ids))) if item_ids is not None else None
        totals=holding_totals_subquery('report_manual_status',holding_ids=owner_ids)
    state=case((h.c.kind=='manual',totals.c.effective_status),else_=h.c.status) if totals is not None else literal(None)
    stmt=select(h,state.label('display_status'),DeliveryRequest.request_ref)
    if totals is not None:stmt=stmt.outerjoin(totals,and_(h.c.kind=='manual',totals.c.holding_id==h.c.owner_id))
    stmt=stmt.outerjoin(DeliveryRequest,DeliveryRequest.id==h.c.request_id)
    if scope_for_user(user).restricted:
        # Manual reservations have no Sales-area assignment. Restricted users
        # may see their own, never another user's unrelated Warehouse Holding.
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import operations_delivery_request_statement
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequestLine,DeliveryRequestOfferLine
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.approval_services import full_request_scope_predicate
        visible=operations_delivery_request_statement(user=user).with_only_columns(DeliveryRequest.id).order_by(None)
        own_lines=(select(DeliveryRequestOfferLine.id).join(DeliveryRequestLine,DeliveryRequestLine.id==DeliveryRequestOfferLine.delivery_request_line_id)
            .outerjoin(L,L.id==DeliveryRequestLine.operations_entry_id)
            .where(or_(and_(DeliveryRequestLine.operations_entry_id.is_not(None),operations_line_scope_predicate(user)),
                       DeliveryRequest.request_type.in_(('PRIVATE','CELIAC'))),
                   or_(DeliveryRequestOfferLine.replacement_group_id.is_(None),full_request_scope_predicate(user))))
        stmt=stmt.where(or_(and_(h.c.kind=='manual',h.c.creator_id==user.id),
                           and_(h.c.kind=='response',h.c.request_id.in_(visible),h.c.line_id.in_(own_lines))))
    if f.get('warehouse_id'):stmt=stmt.where(h.c.location_id.in_(select(Location.id).where(Location.warehouse_id==int(f['warehouse_id']))))
    if f['status']!='All Active':stmt=stmt.where(state==f['status'])
    return dated(stmt,h.c.created_at,f)

def item_statement(user,f,*,item_ids=None):
    bookings=booking_statement(user,f,item_ids=item_ids).subquery('report_visible_bookings')
    holds=holding_statement(user,f,item_ids=item_ids,include_status=False).subquery('report_visible_holds')
    b=select(bookings.c.item_id,func.sum(bookings.c.booked_qty).label('booked')).group_by(bookings.c.item_id).subquery()
    h=(select(holds.c.item_id,func.sum(holds.c.quantity).label('held'),
        func.sum(case((nonexpired_stock_predicate(),holds.c.quantity),else_=0)).label('current_held'))
        .join(InventoryReceipt,InventoryReceipt.id==holds.c.receipt_id).group_by(holds.c.item_id).subquery())
    booked=func.coalesce(b.c.booked,0);held=func.coalesce(h.c.held,0)
    stmt=select(Item.id.label('item_id'),Item.item_name,Item.item_code,Item.nupco_code,booked.label('booked'),held.label('held'),func.coalesce(h.c.current_held,0).label('current_held'),(held-func.coalesce(h.c.current_held,0)).label('expired_held')).outerjoin(b,b.c.item_id==Item.id).outerjoin(h,h.c.item_id==Item.id).where(or_(booked>0,held>0))
    if item_ids is not None:stmt=stmt.where(Item.id.in_(item_ids))
    for key,columns in [('q',(Item.item_name,Item.item_code,Item.nupco_code,Item.nupco_shared_code)),('item_code',(Item.item_code,)),('nupco',(Item.nupco_code,Item.nupco_shared_code))]:
        if f.get(key):
            p='%'+f[key].replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
            stmt=stmt.where(or_(*(c.ilike(p,escape='\\') for c in columns)))
    if f['kind']=='bookings':stmt=stmt.where(booked>0,held==0)
    elif f['kind']=='holdings':stmt=stmt.where(held>0,booked==0)
    elif f['kind']=='both':stmt=stmt.where(booked>0,held>0)
    # Aggregate by Item identity before pagination; reference joins never fan out
    # the parent queue or multiply its quantities.
    return stmt.order_by(Item.item_name,Item.item_code,Item.id)


def item_ids_statement(user,f):
    """Positive ownership determines membership; page quantities are separate."""
    positions=position_statement(user,f).subquery('report_member_bookings')
    holds=holding_statement(user,f,include_status=False).subquery('report_member_holds')
    booked=Item.id.in_(select(positions.c.item_id))
    held=Item.id.in_(select(holds.c.item_id))
    stmt=select(Item.id).where(or_(booked,held))
    for key,columns in [('q',(Item.item_name,Item.item_code,Item.nupco_code,Item.nupco_shared_code)),('item_code',(Item.item_code,)),('nupco',(Item.nupco_code,Item.nupco_shared_code))]:
        if f.get(key):
            pattern='%'+f[key].replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
            stmt=stmt.where(or_(*(c.ilike(pattern,escape='\\') for c in columns)))
    if f['kind']=='bookings':stmt=stmt.where(booked,~held)
    elif f['kind']=='holdings':stmt=stmt.where(held,~booked)
    elif f['kind']=='both':stmt=stmt.where(booked,held)
    return stmt.order_by(Item.item_name,Item.item_code,Item.id)

def identity_name(users,user_id):
    return users.get(user_id) or 'Actor not recorded'

def details(user,item_id,f,*,session=None,include_history=True):
    session = session if session is not None else db.session
    item_id=whole(item_id,'Item')
    summary=session.execute(item_statement(user,f,item_ids=[item_id])).mappings().first()
    if summary is None:raise PermissionError('Item has no active references in your authorized report scope.')
    booking_query=booking_statement(user,f,item_ids=[item_id]).subquery('report_item_bookings')
    visible = select(booking_query, L.facility_name).outerjoin(
        L, L.id == booking_query.c.operations_entry_id).where(booking_query.c.item_id == item_id)
    # Keep the physical item counters unchanged. Include a pending line without
    # sources only within an already visible item and outside warehouse filters.
    if not f.get('warehouse_id') and f['kind'] != 'holdings':
        state = func.coalesce(ASNBooking.status, 'Awaiting Delivery')
        pending = (select(literal('booking'), B.id, B.item_id, B.booking_header_id,
                          B.booking_ref, B.operations_entry_id, B.created_by, B.created_at,
                          B.delivery_date, O.external_po_number, L.line_number, ASNBooking.asn_number,
                          state, B.booked_qty, literal(0), L.facility_name)
                   .join(L, L.id == B.operations_entry_id).join(O, O.id == L.operations_order_id)
                   .outerjoin(ASNBooking, ASNBooking.id == B.booking_header_id)
                   .where(B.item_id == item_id, B.status == 'AWAITING_DELIVERY',
                          B.fulfillment_mode == 'NORMAL', state.in_(('New','Approved','Awaiting Delivery')),
                          ~select(A.id).where(A.operations_booking_id == B.id, A.status == 'ACTIVE').exists()))
        guard = operations_line_scope_predicate(user)
        if guard is not None:
            pending = pending.where(guard)
        if f['status'] != 'All Active':
            pending = pending.where(state == f['status'])
        visible = visible.union_all(dated(pending, B.created_at, f))
    lines = visible.subquery('report_booking_breakdown')
    bookings = list(session.execute(select(lines).order_by(lines.c.created_at.desc(), lines.c.id)).mappings())
    hs=holding_statement(user,f,item_ids=[item_id]).subquery('report_detail_holds')
    old_location=aliased(Location)
    holds=list(session.execute(select(hs,InventoryReceipt.batch,InventoryReceipt.mfg_date,InventoryReceipt.exp_date,
        Location,old_location).join(InventoryReceipt,InventoryReceipt.id==hs.c.receipt_id)
        .join(Location,Location.id==hs.c.location_id).join(old_location,old_location.id==hs.c.original_location_id)
        .where(hs.c.item_id==item_id).order_by(hs.c.created_at.desc(),hs.c.owner_id,hs.c.position_id)))
    uids={r.created_by for r in bookings}|{r.creator_id for r in holds}
    users=dict(session.execute(select(User.id,User.username).where(User.id.in_([x for x in uids if x]))).all())
    b=operational_location_balance_subquery('report_item_stock',item_ids=[item_id])
    physical=select(func.coalesce(func.sum(b.c.remaining_qty),0),func.coalesce(func.sum(b.c.available_qty),0)).join(InventoryReceipt,InventoryReceipt.id==b.c.receipt_id).where(InventoryReceipt.item_id==item_id)
    if f.get('warehouse_id'):physical=physical.join(Location,Location.id==b.c.location_id).where(Location.warehouse_id==int(f['warehouse_id']))
    onhand,available=session.execute(physical).one()
    positions=position_statement(user,f,item_ids=[item_id]).subquery('report_detail_positions')
    sources=defaultdict(list)
    for row in session.execute(select(positions,InventoryReceipt,Location,Item.item_name.label('source_item'),Item.item_code.label('source_code'))
        .options(joinedload(Location.warehouse))
        .join(InventoryReceipt,InventoryReceipt.id==positions.c.receipt_id).join(Item,Item.id==positions.c.item_id)
        .join(Location,Location.id==positions.c.location_id).where(positions.c.item_id==item_id).order_by(positions.c.position_id)):
        lot,loc=row._mapping[InventoryReceipt],row._mapping[Location]
        sources[(row.kind,row.booking_id)].append({'source_id':str(row.allocation_id),'quantity':int(row.quantity),
            'batch':lot.batch,'mfg':lot.mfg_date,'exp':lot.exp_date,'location':loc.display_name,
            'item':row.source_item+' - '+row.source_code,'expired':lot.exp_date<business_today()})
    grouped={}
    for row in bookings:
        key=('asn' if row.asn_number else row.kind,row.booking_header_id or row.id)
        group=grouped.setdefault(key,{'id':str(row.booking_header_id or row.id),'reference':row.asn_number or row.booking_ref,
            'booked':0,'allocated':0,'status':row.display_status,'creators':set(),'dates':[], 'lines':[]})
        child={'kind':row.kind,'booking_id':str(row.id),'booking_reference':row.booking_ref,'po':row.po_number,'line':row.line_number,
            'facility':row.facility_name or '—','booked':int(row.committed_qty),'allocated':sum(s['quantity'] for s in sources[(row.kind,row.id)]),
            'sources':sources[(row.kind,row.id)],'delivery_date':row.delivery_date,'status':row.display_status,
            'creator':identity_name(users,row.created_by),'created_at':format_business_datetime(row.created_at)}
        group['lines'].append(child);group['booked']+=child['booked'];group['allocated']+=child['allocated']
        group['creators'].add(child['creator']);group['dates'].append(row.created_at)
    for g in grouped.values():g['creator']=', '.join(sorted(g.pop('creators')));g['created_at']=format_business_datetime(min(g.pop('dates')))
    held_groups={}
    for row in holds:
        key=(row.kind,row.owner_id)
        g=held_groups.setdefault(key,{'id':str(row.owner_id),'kind':row.kind,
            'reference':(row.request_ref+' / '+row.reference) if row.request_ref else row.reference,
            'held':0,'original':0,'status':row.display_status,'creator':identity_name(users,row.creator_id),
            'created_at':format_business_datetime(row.created_at),'sources':[],'line_ids':set(),'history':[]})
        # Original manual line quantity is added once, including split positions.
        if row.kind=='response' or row.line_id not in g['line_ids']:g['original']+=int(row.original_quantity);g['line_ids'].add(row.line_id)
        loc,old=row[-2],row[-1]
        g['held']+=int(row.quantity)
        g['sources'].append({'position_id':str(row.position_id),'line_id':str(row.line_id),
            'source_id':str(row.allocation_id),'batch':row.batch,'mfg':row.mfg_date,'exp':row.exp_date,
            'original_location':old.display_name,'location':loc.display_name,'quantity':int(row.quantity),
            'expired':row.exp_date<business_today(),'mode':row.reservation_mode})
    # A released batch still belongs to the original reference and its history.
    # Include all same-Item lines for active references, without adding their
    # already-released quantities back into Held Stock.
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHoldingLine
    manual_ids=[key[1] for key in held_groups if key[0]=='manual']
    for key,g in held_groups.items():
        if key[0]=='manual':g['original']=0;g['line_ids']=set()
    if manual_ids:
        for owner,line_id,original in session.execute(select(WarehouseStockHoldingLine.holding_id,
            WarehouseStockHoldingLine.id,WarehouseStockHoldingLine.held_qty).where(
                WarehouseStockHoldingLine.holding_id.in_(manual_ids),WarehouseStockHoldingLine.item_id==item_id)):
            group=held_groups[('manual',owner)];group['original']+=int(original);group['line_ids'].add(line_id)
    all_line_ids=set().union(*(g['line_ids'] for g in held_groups.values() if g['kind']=='manual')) if held_groups else set()
    if include_history and all_line_ids:
        for action,event,name in session.execute(select(WarehouseHoldingAction,WarehouseHoldingActionLine,User.username)
            .join(WarehouseHoldingActionLine,WarehouseHoldingActionLine.action_id==WarehouseHoldingAction.id)
            .outerjoin(User,User.id==WarehouseHoldingAction.actor_id)
            .where(WarehouseHoldingActionLine.holding_line_id.in_(all_line_ids))
            .order_by(WarehouseHoldingAction.created_at,WarehouseHoldingActionLine.id)):
            g=held_groups[('manual',action.holding_id)]
            g['history'].append({'action':action.kind,'quantity':int(event.quantity),'reason':action.reason,
                'creator':name or 'Actor not recorded','date':format_business_datetime(action.created_at)})
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.queries import reconciliation_history
    for event in reconciliation_history([key[1] for key in held_groups if key[0]=='manual'],item_id=item_id,session=session) if include_history else ():
        held_groups[('manual',event['holding_id'])]['history'].append(event)
    for g in held_groups.values():g.pop('line_ids')
    return {**dict(summary),'item_id':str(item_id),'booked':int(summary.booked),'held':int(summary.held),
            'physical':int(onhand),'available':int(available),'bookings':list(grouped.values()),'holdings':list(held_groups.values())}


def holding_history(user,item_id,holding_id,f,*,session=None):
    session=session if session is not None else db.session
    h=holding_statement(user,f,item_ids=[item_id]).subquery('history_permitted_owner')
    if not session.scalar(select(h.c.owner_id).where(h.c.kind=='manual',h.c.owner_id==holding_id).limit(1)):
        raise PermissionError('Holding history is outside your authorized report scope.')
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHoldingLine
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.queries import reconciliation_history
    lines=select(WarehouseStockHoldingLine.id).where(WarehouseStockHoldingLine.holding_id==holding_id,WarehouseStockHoldingLine.item_id==item_id)
    result=[]
    for action,event,name in session.execute(select(WarehouseHoldingAction,WarehouseHoldingActionLine,User.username)
        .join(WarehouseHoldingActionLine,WarehouseHoldingActionLine.action_id==WarehouseHoldingAction.id)
        .outerjoin(User,User.id==WarehouseHoldingAction.actor_id)
        .where(WarehouseHoldingActionLine.holding_line_id.in_(lines))
        .order_by(WarehouseHoldingAction.created_at,WarehouseHoldingActionLine.id)):
        result.append({'action':action.kind,'quantity':int(event.quantity),'reason':action.reason,
            'creator':name or 'Actor not recorded','date':format_business_datetime(action.created_at)})
    return result+list(reconciliation_history([holding_id],item_id=item_id,session=session))
