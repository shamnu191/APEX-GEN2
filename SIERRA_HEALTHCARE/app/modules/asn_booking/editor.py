"""One ASN Update transaction; drafts are read-only and never reserve Inventory."""
from collections import defaultdict
from hashlib import sha256
import json
from hmac import compare_digest
from flask import url_for
from sqlalchemy import select,func
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.workflow_actions import begin_action,authorize
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking,OperationsOrder,OperationsOrderLine,OperationsBatchAllocation
from SIERRA_HEALTHCARE.app.modules.operations import booking_services as canonical
from SIERRA_HEALTHCARE.app.modules.operations.delivery_progress import remaining_allocation, booking_physical_outstanding
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import can_access_operations_line
from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.queries import matching_source_rows,serialize_source,lock_matching_sources
from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.rules import normalize_draft,validate_fefo,fefo_proposal
from . import services
from .access import require_action
from .remarks import line_remarks

OPEN=('New','Approved')
ALLOCATABLE=('Approved',)


def sources(booking):
    return [{'group_id':str(a.id),'source_id':str(s.id),'allocation_id':str(s.inventory_allocation_id),
        'inventory_id':str(s.inventory_receipt_id),'location_id':str(s.location_id),'item_id':str(a.item_id),'source_item_id':str(s.inventory_receipt.item_id),'uom':('PCS' if s.inventory_receipt.stock_uom=='H87' else s.inventory_receipt.stock_uom),
        'warehouse_id':str(s.location.warehouse_id or ''),'warehouse':s.location.warehouse.warehouse_name if s.location.warehouse else s.location.warehouse_code,
        'warehouse_code':s.location.warehouse_code,'batch':s.inventory_receipt.batch,
        'item_name':s.inventory_receipt.stock_name,'item_code':s.inventory_receipt.stock_code,
        'flavour':s.inventory_receipt.flavour.name if s.inventory_receipt.flavour else None,
        'mfg':s.inventory_receipt.mfg_date.isoformat() if s.inventory_receipt.mfg_date else None,
        'exp':s.inventory_receipt.exp_date.isoformat() if s.inventory_receipt.exp_date else None,
        'location':s.location.display_name,'quantity':remaining_allocation(s) if a.status=='ACTIVE' else int(s.allocated_qty),
        'original_quantity':int(s.allocated_qty),'issued_quantity':int(s.issued_qty or 0),'status':a.status}
        for a in sorted(booking.batch_allocations,key=lambda a:a.id) for s in sorted(a.lines,key=lambda s:s.id)
        if (remaining_allocation(s) if a.status=='ACTIVE' else int(s.allocated_qty)) > 0]


def snapshot(asn,bookings):
    # Opaque optimistic state: exact canonical IDs, versions, dates and sources.
    value={'id':str(asn.id),'status':asn.status,'proforma_number':asn.proforma_number,'lines':[{'id':b.id,'qty':int(b.booked_qty),
        'status':b.status,'date':str(b.delivery_date),'updated':str(b.updated_at),'transfer':b.transfer_out_id,
        'sources':sources(b)} for b in bookings]}
    return sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def assert_snapshot(asn,bookings,data):
    version=str(data.get('snapshot') or '')
    if not compare_digest(version,snapshot(asn,bookings)):
        raise ValueError('This ASN changed after the page was opened. Reload and review the current date, status and allocations before updating.')


def delivery_check(user,asn,b,*,returned=None,open_states=None):
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.services import exact_transfer_allowed
    if not (module_permissions(user,'asn_deliver').edit and module_permissions(user,'operations_booked_qty').edit and exact_transfer_allowed(user)):
        return 'Delivery / Transfer Out permission is required.'
    returned = services.stock_lifecycle.booking_returned(b) if returned is None else returned
    if asn.status=='Returned' or returned:return services.RETURNED_MESSAGE
    if asn.status not in ALLOCATABLE:return 'Approve the ASN and allocate stock before completing delivery.'
    if b.status!='AWAITING_DELIVERY':return 'This Booking is no longer open.'
    if not can_access_operations_line(user,b.operations_entry):return 'This Booking is outside your delivery scope.'
    try:
        if open_states is None:
            services.validate_asn_line(b.operations_entry)
        else:
            # Page hints read fresh eligibility in one batch. No write or stock
            # approval occurs; the real delivery transaction retains PO locks.
            state=open_states.get(b.operations_entry_id)
            from SIERRA_HEALTHCARE.app.modules.operations.closure import CLOSED_MESSAGE,INACTIVE_MESSAGE
            if state is None:raise ValueError('The Sales PO is no longer available.')
            if state.is_cancelled:raise ValueError('This PO line is cancelled. Reactivate an eligible line in Edit PO before requesting delivery or booking.')
            if state.po_status!='Active':raise ValueError(INACTIVE_MESSAGE)
            if state.is_closed:raise ValueError(CLOSED_MESSAGE)
            canonical.validate_booking_line(b.operations_entry,require_open=False,require_descriptive_fields=False)
        # Opening preparation never moves stock. Any missing batch allocation
        # is completed in the common interface and revalidated on confirmation.
        # This read-only hint has already checked the same header, source,
        # permission and return guards. Final delivery still calls the complete
        # canonical guard in its own transaction. No stock is approved here.
    except (ValueError,PermissionError) as error:return str(error)
    return None


def view(user,asn,rights,*,line_page=1,line_size=100):
    bookings=services.visible_bookings(user,asn.id)
    result=services.payload(user,asn,rows=bookings)
    from SIERRA_HEALTHCARE.app.modules.transfer_out.navigation import source_transfer_navigation
    result['transfer_navigation']=source_transfer_navigation(user,'ASN',asn.id)
    total=db.session.scalar(select(func.count()).select_from(OperationsBooking).where(OperationsBooking.booking_header_id==asn.id))
    full=len(bookings)==total
    from .reopening import eligible
    result['whole_record']=full
    if full and asn.status=='New' and asn.batch_instructions:
        result['pending_batches']=json.loads(asn.batch_instructions)
    result['can_reopen']=full and all(rights[k] for k in ('create','date','cancel')) and eligible(asn,bookings)
    result['status_history']=[]
    result['status_history_url']=url_for('asn_booking.history',asn_id=asn.id)
    from .review import review_information
    result['review_information']=review_information(asn,bookings)
    result['can_review']=full and rights['status'] and asn.status=='Review'
    result['can_reopen_approved']=rights['status']
    result['snapshot']=snapshot(asn,bookings)
    result['can_date']=not result['readonly'] and full and rights['date'] and all(b.status=='AWAITING_DELIVERY' for b in bookings)
    result['can_proforma']=full and rights['create'] and services.can_update_proforma(asn,bookings)
    # A historical header may still store Approved while the canonical physical
    # projection is Delivered or Partially Delivered. Keep the current control
    # aligned with that projection; otherwise the editor invents unsaved changes
    # and prevents the remaining open lines from reaching delivery preparation.
    allowed={result['status']}
    if full:
        if asn.status in OPEN:
            if rights['status'] and not any(b.status=='DELIVERED' for b in bookings):allowed.update(OPEN)
            if rights['cancel'] and not any(b.transfer_out_id or b.status in ('DELIVERED','RETURNED') for b in bookings):
                allowed.add('Cancelled')
                if not any(b.status=='DELIVERED' for b in bookings):allowed.add('Rejected')
        if asn.status in OPEN and rights['status'] and not any(b.transfer_out_id or b.status in ('DELIVERED','RETURNED') for b in bookings):allowed.add('Not Delivered')
    result['allowed_statuses']=[s for s in services.STATUSES if s in allowed]
    if result['status'] not in result['allowed_statuses']:
        result['allowed_statuses'].insert(0,result['status'])
    result['can_status']=not result['readonly'] and len(allowed)>1
    # Header quantities and the optimistic snapshot cover the complete parent.
    # Transfer only one child batch; later batches merge into the same editor
    # without replacing any staged allocation changes.
    line_size=min(100,max(1,int(line_size)))
    line_pages=max(1,(len(bookings)+line_size-1)//line_size)
    line_page=min(line_pages,max(1,int(line_page or 1)))
    start=(line_page-1)*line_size
    result['lines']=result['lines'][start:start+line_size]
    result['line_page']=line_page
    result['line_pages']=line_pages
    result['line_next_page']=line_page+1 if line_page<line_pages else None
    page_bookings=bookings[start:start+line_size]
    from .workflow import _physical
    _,returned_by_owner,_=_physical(page_bookings)
    open_states={r.id:r for r in db.session.execute(select(OperationsOrderLine.id,
        OperationsOrderLine.is_cancelled,OperationsOrder.po_status,OperationsOrder.is_closed)
        .join(OperationsOrder,OperationsOrder.id==OperationsOrderLine.operations_order_id)
        .where(OperationsOrderLine.id.in_([b.operations_entry_id for b in page_bookings])))}
    from ..operations.booking_amendments import available_lines
    editable = available_lines(user,page_bookings,asn=asn) if not result['readonly'] else set()
    for line,b in zip(result['lines'],page_bookings):
        line['remarks'] = line_remarks(result['original_remarks'], asn.status,
            result['closure_information'], b.cancellation_reason, asn.asn_number)
        line['can_edit_quantity'] = b.id in editable
        line['sources']=sources(b)
        line['active_sources']=[s for s in line['sources'] if s['status'] in ('ACTIVE','CONSUMED')]
        summary={}
        for source in line['active_sources']:
            key=source['inventory_id']
            entry=summary.setdefault(key,{**{k:source[k] for k in ('inventory_id','batch','flavour','item_name','item_code')},'quantity':0})
            entry['quantity']+=source['quantity']
        line['batches']=[{**value,'quantity':str(value['quantity'])} for value in summary.values()]
        for key in ('asn_qty','physical_required_qty','physical_pending_qty','booked','allocated','remaining','issued','unallocated'):line[key]=str(line[key])
        for source in line['sources']:source['quantity']=str(source['quantity'])
        line['can_allocate']=not result['readonly'] and rights['allocate'] and asn.status in ALLOCATABLE and b.status=='AWAITING_DELIVERY'
        line['delivery_error']=delivery_check(user,asn,b,returned=(b.status=='RETURNED' or bool(returned_by_owner[b.fulfillment_owner_booking_id or b.id])),open_states=open_states)
        line['delivery_url']=url_for('operations.booking_delivery',booking_id=b.id) if not line['delivery_error'] else None
    return result


def normalize_changes(asn,bookings,raw):
    if not isinstance(raw,list) or len(raw)>500:raise ValueError('Select at most 500 ASN lines per Update.')
    by_id={b.id:b for b in bookings};result={}
    for change in raw:
        if not isinstance(change,dict):raise ValueError('Invalid allocation change.')
        bid=services.whole(change.get('booking_id'),'Booking line')
        b=by_id.get(bid)
        if b is None:raise PermissionError('Booking line is outside this ASN or your authorized scope.')
        if bid in result:raise ValueError('Each ASN line may be changed only once per Update.')
        if asn.status not in ALLOCATABLE or b.status!='AWAITING_DELIVERY':raise ValueError('Approve the ASN before changing its allocation.')
        mode=change.get('mode')
        if mode not in ('add','remove','replace'):raise ValueError('Choose a valid allocation action.')
        active=sum(remaining_allocation(s) for a in b.batch_allocations if a.status=='ACTIVE' for s in a.lines)
        if mode in ('remove','replace') and active<=0:raise ValueError('This line has no active allocation to remove. Reload the ASN.')
        raw_lines=change.get('lines',[])
        if not isinstance(raw_lines,list) or len(raw_lines)>500:raise ValueError('Select at most 500 sources per line.')
        if mode=='remove':
            if raw_lines:raise ValueError('Remove Allocation cannot also contain new stock selections.')
            entries={};groups={}
        else:
            services.validate_asn_line(b.operations_entry)
            qty=sum(services.whole(r.get('quantity'),'Allocation Quantity') for r in raw_lines if isinstance(r,dict))
            if qty<=0 or qty>booking_physical_outstanding(b)-(active if mode=='add' else 0):raise ValueError('Allocation must be positive and cannot exceed the actual physical quantity remaining to allocate.')
            _,entries=normalize_draft([{'item_id':b.item_id,'required_qty':qty}],raw_lines)
            groups=defaultdict(dict)
            for r in raw_lines:
                wid=services.whole(r.get('warehouse_id',change.get('warehouse_id')),'Warehouse')
                groups[wid][int(r['allocation_id'])]=entries[int(r['allocation_id'])]
        result[bid]={'booking':b,'mode':mode,'entries':entries,'groups':groups}
    return result


def update(user,asn_id,data):
    authorize(user,'operations_asn')
    if 'proforma_number' in data:require_action(user,'create')
    if 'delivery_date' in data:require_action(user,'date')
    if 'status' in data:
        state=' '.join(str(data['status'] or '').split()).casefold()
        require_action(user,'cancel' if state in ('cancelled','rejected') else 'status')
    if data.get('allocations'):require_action(user,'allocate')
    action,replay=begin_action(user,'asn_update',{**data,'asn_id':str(asn_id)})
    asn=services.get_header(user,asn_id,manage=any(k in data for k in ('delivery_date','status','proforma_number')),lock=True)
    if replay and action.result.get('terminal_status')==asn.status:return action.result
    services.stock_lifecycle.guard_asn(asn)
    if replay:return action.result
    if not any(k in data for k in ('delivery_date','status','proforma_number')) and not data.get('allocations'):raise ValueError('There are no pending changes to update.')
    if 'status' in data:services.status_value(data['status'])
    db.session.refresh(asn)
    list(db.session.scalars(select(OperationsBooking).where(OperationsBooking.booking_header_id==asn.id).order_by(OperationsBooking.id).with_for_update().execution_options(populate_existing=True)))
    bookings=services.visible_bookings(user,asn.id,fresh=True)
    assert_snapshot(asn,bookings,data)
    proforma=(services.normalize_proforma(data['proforma_number']) or asn.proforma_number) if 'proforma_number' in data else asn.proforma_number
    if 'proforma_number' in data and not services.can_update_proforma(asn,bookings):
        raise ValueError('Only an open ASN without issued stock can change its Proforma Number.')
    if 'status' in data and services.status_value(data['status']) in services.UNSUCCESSFUL:
        if data.get('allocations') or 'delivery_date' in data or 'proforma_number' in data:raise ValueError('Confirm closure separately from date, Proforma or allocation edits.')
        impact=services.apply_header_change(user,asn,bookings,data,'status',data.get('reason'))
        from .lifecycle import success_message
        action.result={'id':str(asn.id),'terminal_status':asn.status,'message':success_message(asn.status,impact)}
        return action.result
    # Validate date and status before any staged reservation changes. An existing
    # Approved ASN on its scheduled day remains valid when allocation alone changes.
    final=services.status_value(data['status']) if 'status' in data else asn.status
    if 'delivery_date' in data or ('status' in data and final=='Approved'):
        from .lifecycle import approval_date
        approval_date(final,data.get('delivery_date',bookings[0].delivery_date))
    changes=normalize_changes(asn,bookings,data.get('allocations',[]))
    final_status=services.status_value(data['status']) if 'status' in data else asn.status
    if final_status not in ALLOCATABLE and any(c['mode']!='remove' for c in changes.values()):raise ValueError('Approve the ASN before saving new stock. Unsuccessful statuses release allocations and cannot save new ones.')
    before={'status':asn.status,'proforma_number':asn.proforma_number,'lines':[{'booking_id':str(b.id),'date':str(b.delivery_date) if b.delivery_date else None,'booked':int(b.booked_qty),'sources':sources(b)} for b in bookings]}
    # Match canonical booking/cancellation lock order; lock receipt/source roots
    # globally before releasing anything. Recheck stock after all staged releases.
    entries=sorted({b.operations_entry_id for b in bookings})
    list(db.session.scalars(select(OperationsOrderLine.id).where(OperationsOrderLine.id.in_(entries)).order_by(OperationsOrderLine.id).with_for_update()))
    if changes:
        ids={aid for c in changes.values() for aid in c['entries']}
        ids.update(int(s['allocation_id']) for c in changes.values() for s in sources(c['booking']) if s['status']=='ACTIVE')
        lock_matching_sources(None,tuple(sorted({c['booking'].item_id for c in changes.values()})),tuple(sorted(ids)))
    for bid,c in sorted(changes.items()):
        if c['mode'] in ('remove','replace'):
            canonical.release_active_booking_allocation(booking=c['booking'],actor_id=user.id,
                reason='ASN batch allocation '+('replaced' if c['mode']=='replace' else 'removed')+' through ASN Update')
    db.session.flush()
    # Re-read selected positions together after all releases. Validate each
    # exact receipt/location and one shared balance before creating any group.
    chosen={aid for c in changes.values() for aid in c['entries']}
    positions=defaultdict(list)
    if chosen:
        requested={c['booking'].item_id for c in changes.values() if c['entries']}
        for row in matching_source_rows(None,requested,actor=user,allocation_ids=chosen):
            positions[(row['warehouse_id'],row['item_id'])].append(row)
    spent=defaultdict(int)
    for bid,c in sorted(changes.items()):
        if c['mode']=='remove':continue
        b=c['booking']
        for wid,selected in sorted(c['groups'].items()):
            target=sum(e['quantity'] for e in selected.values())
            rows=[dict(s,available_qty=int(s['available_qty'])-spent[s['allocation_id']])
                  for s in positions[(wid,b.item_id)] if s['allocation_id'] in selected]
            validate_fefo({b.item_id:rows},{b.item_id:target},selected,complete=True)
            for key,entry in selected.items():spent[key]+=entry['quantity']
    for bid,c in sorted(changes.items()):
        if c['mode']=='remove':continue
        canonical.allocate_booking_stock(booking_id=bid,actor_id=user.id,allow_partial=True,
            lines=[{'allocation_id':aid,'quantity':r['quantity']} for aid,r in sorted(c['entries'].items())])
    if 'delivery_date' in data:
        services.apply_header_change(user,asn,bookings,data,'date','ASN delivery date changed by authorized user through ASN Update',system_generated=True)
    if 'status' in data:
        services.apply_header_change(user,asn,bookings,data,'status','ASN status changed by authorized user through ASN Update',system_generated=True)
    if 'proforma_number' in data:asn.proforma_number=proforma
    db.session.flush()
    bookings=services.visible_bookings(user,asn.id,fresh=True)
    after={'status':asn.status,'proforma_number':asn.proforma_number,'lines':[{'booking_id':str(b.id),'date':str(b.delivery_date) if b.delivery_date else None,'booked':int(b.booked_qty),'sources':sources(b)} for b in bookings],
        'system_description':'Authorized ASN Update','allocation_actions':{str(i):c['mode'] for i,c in changes.items()}}
    services.audit(user,asn,'updated',before,after)
    message='ASN Updated Successfully.'
    if any(c['mode']=='replace' for c in changes.values()):message+=' Previous batch allocation released and new allocation saved.'
    elif any(c['mode']=='remove' for c in changes.values()):message+=' Previous batch allocation released.'
    action.result={'id':str(asn.id),'message':message};return action.result


def preview_sources(user,asn_id,data):
    """Read-only preview. Exclude only active allocations explicitly staged for
    replacement on authorized children of this ASN; all other owners still count.
    Draft quantities reduce only this response, never any reservation ledger.
    """
    require_action(user,'allocate')
    asn=services.get_header(user,asn_id);services.stock_lifecycle.guard_asn(asn)
    bookings=services.visible_bookings(user,asn.id)
    assert_snapshot(asn,bookings,data)
    by_id={b.id:b for b in bookings}
    bid=services.whole(data.get('booking_id'),'Booking line');b=by_id.get(bid)
    if b is None:raise PermissionError('Booking line is outside this ASN or your authorized scope.')
    if asn.status not in ALLOCATABLE or b.status!='AWAITING_DELIVERY':raise ValueError('Approve the ASN before selecting new stock.')
    services.validate_asn_line(b.operations_entry)
    replacement_ids=data.get('release_booking_ids',[])
    if not isinstance(replacement_ids,list) or len(replacement_ids)>500:raise ValueError('Invalid staged allocation removals.')
    released={services.whole(i,'Booking line') for i in replacement_ids}
    if any(i not in by_id or by_id[i].status!='AWAITING_DELIVERY' for i in released):raise PermissionError('Staged removals must belong to authorized open lines of this ASN.')
    drafts=data.get('drafts',[])
    if not isinstance(drafts,list) or len(drafts)>500:raise ValueError('Invalid draft selections.')
    used=defaultdict(int);other_warehouses=0
    wid=services.whole(data.get('warehouse_id'),'Warehouse')
    for draft in drafts:
        if not isinstance(draft,dict):raise ValueError('Invalid draft selection.')
        owner=services.whole(draft.get('booking_id'),'Booking line')
        if owner not in by_id:raise PermissionError('Draft line is outside this ASN or your authorized scope.')
        rows=draft.get('lines',[])
        if not isinstance(rows,list) or len(rows)>500:raise ValueError('Invalid draft stock sources.')
        for row in rows:
            if not isinstance(row,dict):raise ValueError('Invalid draft stock source.')
            amount=services.whole(row.get('quantity'),'Draft Quantity');aid=services.whole(row.get('allocation_id'),'Source')
            if owner!=bid:used[aid]+=amount
            elif services.whole(row.get('warehouse_id'),'Warehouse')!=wid:other_warehouses+=amount
    rows=[dict(r) for r in matching_source_rows(wid,[b.item_id],actor=user,exclude_booking_ids=tuple(sorted(released)))]
    for row in rows:
        row['capacity_qty']=int(row['available_qty'])
        row['available_qty']=max(0,row['capacity_qty']-used[int(row['allocation_id'])])
    rows=[r for r in rows if r['available_qty']>0]
    search=str(data.get('q') or '').strip().casefold()[:160]
    if search:rows=[r for r in rows if search in (' '.join(str(serialize_source(r).get(k) or '') for k in ('batch','location','warehouse_code','item_code','item_name'))).casefold()]
    remaining=booking_physical_outstanding(b)-(0 if bid in released else services.allocation_total(b))
    needed=max(0,remaining-other_warehouses)
    proposed,shortfall=fefo_proposal(rows,needed) if needed else ([],0)
    page=max(1,int(data.get('page') or 1));pages=max(1,(len(rows)+9)//10);page=min(page,pages)
    return {'rows':[{**serialize_source(r),'capacity_qty':str(r['capacity_qty'])} for r in rows[(page-1)*10:page*10]],'page':page,'pages':pages,
        'remaining':str(remaining),'available':str(sum(r['available_qty'] for r in rows)),
        'proposal':[{**serialize_source(r),'capacity_qty':str(r['capacity_qty'])} for r in proposed],'shortfall':str(shortfall)}
