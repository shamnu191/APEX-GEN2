"""Life raw material inventory and decimal-aware PO details."""
from collections import defaultdict
from hashlib import sha256
from secrets import token_hex
from datetime import date
from flask import request, url_for, redirect, render_template, abort, flash, has_request_context
from sqlalchemy import select, func, exists, or_, and_
from sqlalchemy.orm import joinedload
from ...independent.models import LifeCustomer, LifeCustomerOrder
from ...extensions import db
from ...core.security import module_permissions
from flask_login import current_user
from ...core.measures import quantity_text
from ...core.references import next_serial_reference
from ..procurement.models import SupplierResponse, SupplierResponseLine
from ..procurement.confirmation_models import SupplierConfirmationEvent, SupplierConfirmationEventLine
from ..suppliers.models import Supplier
from . import bp, material_reports
from .common import require, can, audit, page, work_scope, work_for, tr, raw_scope, customer_scope
from .material_models import LotAction
from .materials import (PO,Line,Receipt,Position,Location,Warehouse,Item,FactoryItem,Work,
    Requirement,RawLot,RawRequest,MaterialUsage,Coverage,Reservation,actor,today,measure,movement,
    _balances,_change,_eligible,_lot_rows,_snapshot,_lock,reconcile,pending)
from .models import Child

MAT_READ=('materials','quality','release','planner','orders','production','reports','procurement')
LOT_READ=('materials','quality','release','reports')
PO_READ=('procurement','materials','reports')

def _render(name,**kwargs):
    return render_template('flow/'+name+'.html',fmt=quantity_text,nonce=lambda:token_hex(24),
        current_day=today(),q=request.args.get('q','').strip()[:150],
        export_url=url_for(request.endpoint,**{**(request.view_args or {}),**{k:request.args[k] for k in
            ('q','sort','state','work_id','material_id','line_id','requirement_id') if k in request.args},'download':'xlsx'}) if request.endpoint else '',
        **kwargs)

def _arg(k):
    return request.args.get(k,0,type=int)

def _field(k,n=2000,optional=False):
    v=request.form.get(k,'').strip()
    if len(v)>n or (not v and not optional):
        raise ValueError(tr('Check the required field','راجع الحقل المطلوب')+' · '+k)
    return v

def _date(k,optional=False):
    s=_field(k,10,optional)
    return date.fromisoformat(s) if s else None

def _filter(stmt,cols,id_column):
    q=request.args.get('q','').strip()[:150]
    if q:
        stmt=stmt.where(or_(*(c.icontains(q,autoescape=True) for c in cols)))
    return stmt.order_by(id_column.asc() if request.args.get('sort')=='oldest' else id_column.desc())

def _unique(lot):
    k=sha256((str(actor())+'|'+_field('key',80)).encode()).hexdigest()
    if db.session.scalar(select(LotAction.id).where(LotAction.key_digest==k)):
        raise ValueError(tr('Already posted. Reopen the form.', 'تم التسجيل بالفعل. أعد فتح النموذج.'))
    db.session.add(LotAction(actor_id=actor(),lot_id=lot.id,key_digest=k))

def _material_order():
    """Do not reinterpret a legacy mixed PO when one item is classified."""
    sibling=Line.__table__.alias('raw_sibling')
    kind=FactoryItem.__table__.alias('raw_profile')
    return ~exists(select(1).select_from(sibling.outerjoin(kind,kind.c.item_id==sibling.c.item_id))
        .where(sibling.c.purchase_order_id==PO.id,kind.c.kind.is_distinct_from('RAW')).correlate(PO))

def _raw_lines():
    return (select(Line).join(FactoryItem,FactoryItem.item_id==Line.item_id)
        .join(PO,PO.id==Line.purchase_order_id)
        .where(FactoryItem.kind=='RAW',_material_order(),~exists(select(1).where(LifeCustomerOrder.purchase_order_id==PO.id)),
            ~exists(select(1).where(RawRequest.po_line_id==Line.id,RawRequest.retired.is_(True))))
        .options(joinedload(Line.item).joinedload(Item.uom),joinedload(Line.purchase_order)))

def _receipts(line_ids):
    return dict(db.session.execute(select(Receipt.purchase_order_line_id,func.sum(Receipt.received_qty))
        .where(Receipt.purchase_order_line_id.in_(line_ids)).group_by(Receipt.purchase_order_line_id)).all())

def _responses(line_ids):
    return {r.purchase_order_line_id:r for r in db.session.scalars(select(SupplierResponseLine).where(
        SupplierResponseLine.purchase_order_line_id.in_(line_ids),SupplierResponseLine.response_recorded.is_(True)))}

@bp.get('/materials')
def materials():
    require(MAT_READ)
    stmt=(select(Requirement).join(Work,Work.id==Requirement.work_id)
        .join(Item,Item.id==Requirement.material_id).outerjoin(Child,Child.id==Work.child_id)
        .join(PO,PO.id==Work.po_id).outerjoin(LifeCustomerOrder,LifeCustomerOrder.purchase_order_id==Work.po_id)
        .where(work_scope()).options(
            joinedload(Requirement.work).joinedload(Work.child),joinedload(Requirement.work).joinedload(Work.po_line),
            joinedload(Requirement.work).joinedload(Work.item),joinedload(Requirement.material).joinedload(Item.uom),
            joinedload(Requirement.customer),joinedload(Requirement.supplier)))
    for param,column in [('work_id',Requirement.work_id),('line_id',Work.line_id),('material_id',Requirement.material_id),
                         ('requirement_id',Requirement.id)]:
        if _arg(param):
            stmt=stmt.where(column==_arg(param))
    stmt=_filter(stmt,[Item.item_code,Item.item_name,Child.reference,PO.po_ref,
                         LifeCustomerOrder.customer_order_reference],Requirement.id)
    from .material_refresh import refresh_view
    refresh_view(stmt.with_only_columns(Work.id,maintain_column_froms=True))
    stmt=stmt.where(Requirement.required>0)
    selected=request.args.get('state','')
    if selected=='short':
        stmt=stmt.where(Requirement.shortage>0)
    elif selected:
        stmt=stmt.where(Requirement.state==selected)
    if request.args.get('download')=='xlsx':
        return material_reports.need_report(stmt)
    pg=page(stmt)
    ids=[r.id for r in pg.items]
    mats={r.material_id for r in pg.items}
    available=defaultdict(int)
    reserved=defaultdict(int)
    lots=defaultdict(list)
    links=defaultdict(list)
    if mats:
        from .shortages import _stock_totals, _material_scope
        from .materials import eligible_lot_quantities
        keys={(r.material_id,r.customer_id) for r in pg.items}
        for key,(qty,held) in _stock_totals(keys).items():
            available[key]=qty
            reserved[key]=held
        if can('materials',edit=True):
            choices=(eligible_lot_quantities(mats).where(_material_scope(keys,Receipt.item_id,RawLot.customer_id))
                     .add_columns(Receipt.batch,Location.location_ref)
                     .order_by(Receipt.exp_date.asc().nullslast(),RawLot.received_on,RawLot.id))
            for lot_id,mid,cid,_,batch,location in db.session.execute(choices):
                lots[mid,cid].append((lot_id,batch,location))
        if can(('materials','procurement','planner','reports')):
            for rid,lid,pid,reference,qty in db.session.execute(select(Coverage.requirement_id,Coverage.po_line_id,
                    PO.id,PO.po_ref,Coverage.qty).join(Line,Line.id==Coverage.po_line_id).join(PO,PO.id==Line.purchase_order_id)
                    .where(Coverage.requirement_id.in_(ids),Coverage.qty>0)):
                links[rid].append((pid,reference,qty))
    return _render('materials',pg=pg,lots=lots,available=available,reserved=reserved,links=links,state=selected)

@bp.post('/materials/<int:rid>/plan')
def plan_material(rid):
    require(('materials','planner'),edit=True)
    r=db.session.get(Requirement,rid) or abort(404)
    w=work_for(r.work_id,lock=True)
    require(('materials','planner'),edit=True,line_id=w.line_id)
    reason=_field('reason')
    values={'notes':reason,'owner_id':actor()}
    if 'preferred' in request.form:
        require('materials',edit=True)
        lid=request.form.get('preferred',type=int)
        if lid and not any(row[0].id==lid and row[0].customer_id==r.customer_id and _eligible(*row)
                for row in db.session.execute(_lot_rows([r.material_id]).where(RawLot.id==lid))):
            raise ValueError('The selected lot is unavailable.')
        values.update(preferred_lot_id=lid)
    if 'promised' in request.form:
        qty=measure(request.form.get('promised') or 0,True)
        if qty>r.shortage:
            raise ValueError('Expected supply cannot exceed the remaining shortage.')
        values.update(promised_qty=qty,promised_date=_date('arrival') if qty else None)
    _change('Material supply plan revised',r,values,w.id,reason)
    reconcile([w.id])
    db.session.commit()
    if request.headers.get('X-Apex-Material')=='plan':
        return {'ok':True,'message':tr('Supply plan saved.','تم حفظ خطة التوريد.')}
    return redirect(url_for('flow.materials',work_id=w.id))

@bp.get('/materials/lots')
def raw_stock():
    """Retain old bookmarks without retaining a second stock workflow."""
    if not module_permissions(current_user, 'inventory').view:
        abort(403)
    return redirect(url_for('inventory.list_inventory'), code=302)


def _identifier(value, label):
    raw = str(value or '').strip()
    if not raw.isascii() or not raw.isdigit() or len(raw)>19 or not 0<int(raw)<2**63:
        raise ValueError('Select a valid '+label+'.')
    return int(raw)


def _receipt_text(value, label, limit):
    raw=str(value or '').strip()
    if not raw or len(raw)>limit or '\0' in raw:
        raise ValueError(f'Enter {label} (up to {limit} characters).')
    return raw


def _receipt_date(value, optional=False):
    if optional and value in ('',None):
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ValueError('Enter a valid receipt, manufacture or expiry date.') from None


def _receipt_items(ids):
    from ..items.models import MeasurementUnit
    rows = db.session.scalars(select(Item).join(FactoryItem, FactoryItem.item_id==Item.id)
        .join(MeasurementUnit, MeasurementUnit.id==Item.uom_id)
        .where(FactoryItem.kind=='RAW',Item.is_active,Item.id.in_(ids),
               ~Item.uom_correction_required,MeasurementUnit.is_active)
        .options(joinedload(Item.uom)).order_by(Item.id)
        .with_for_update(of=(Item,FactoryItem,MeasurementUnit))
        .execution_options(populate_existing=True))
    items={r.id:r for r in rows}
    if ids!=items.keys():
        raise ValueError('Select an active raw material with a valid stock unit.')
    return items


def _material_recalculate(ids):
    from ...independent.ownership import controlled_material_projection
    from .bridge import publish
    # Inventory pages normally exclude customer orders. The internal projection
    # reads both demand and local supply without returning customer rows to them.
    with controlled_material_projection():
        reconcile(material_ids=ids)
        if has_request_context() and (request.endpoint or '').startswith(('inventory.','warehouse_map.','raw.receipt')):
            for po_id in sorted(db.session.info.get('flow_publish',())):
                publish(po_id,immediate=True)


def receive_controlled_lot(**fields):
    recalculate=fields.pop('recalculate',True)
    return receive_controlled_lots([fields],recalculate=recalculate)[0]


def receive_controlled_lots(rows, *, recalculate=True):
    """One Inventory posting path for raw direct, supplier and Excel receipts.

    The caller commits. Preload and lock the current item, location, supplier
    and source keys as sets. All movement, audit and retry records share the
    transaction with the canonical receipt and its physical position.
    """
    from decimal import Decimal, localcontext
    from ...core.references import reserve_serial_references
    from ...core.timezone import utcnow
    from ..inventory.sfda import SFDA_NOT_APPLICABLE
    from .common import serialize
    from .material_inventory import physical_clause
    from .uom_conversion import choices,common_units
    if not any(module_permissions(current_user,key).edit for key in
               ('inventory','direct_stock_entry','warehouse_receipt')):
        abort(403)
    serialize()
    _lock()
    rows=[dict(row) for row in rows]
    if not rows:
        return []
    today_local=today()
    keys=set()
    for row in rows:
        row['location_id']=_identifier(row.get('location_id'),'physical location')
        row['item_id']=_identifier(row.get('item_id'),'raw material')
        # No client field can record a Quality or ownership decision here.
        row['state']='INVENTORY'
        row['owner']=row.get('owner') or 'FACTORY'
        if row['owner'] not in ('PURCHASE','FACTORY'):
            raise ValueError('Use normal Inventory for factory-owned stock. Existing third-party stock requires ownership review.')
        if len(rows)>1 and row['owner']!='FACTORY':
            raise ValueError('Use individual receipts for customer or supplier deliveries.')
        if row['owner']!='PURCHASE' and row.get('po_line_id'):
            raise ValueError('Select the correct purchase source.')
        key=_receipt_text(row.get('key'),'a unique receipt key',80)
        row['digest']=sha256(('inventory-raw|'+key).encode()).hexdigest()
        row['legacy_digest']=sha256((str(actor())+'|'+key).encode()).hexdigest()
        keys.add(row['digest'])
        row['reason']=_receipt_text(row.get('reason'),'the receipt reference or remarks',2000)
        row['batch']=_receipt_text(row.get('batch'),'the batch or lot',128)
        received=row['received']=_receipt_date(row.get('received'))
        mfg=row['manufactured']=_receipt_date(row.get('manufactured'),True)
        exp=row['expires']=_receipt_date(row.get('expires'),True)
        if received>today_local or (mfg and (mfg>received or (exp and mfg>=exp))):
            raise ValueError('Check manufacture, receipt and expiry dates.')
    prior_keys=keys|{row['legacy_digest'] for row in rows}
    if len(keys)!=len(rows) or db.session.scalar(select(LotAction.id).where(LotAction.key_digest.in_(prior_keys)).limit(1)):
        raise ValueError(tr('Receipt already recorded. Check Inventory history.', 'تم تسجيل الاستلام بالفعل. راجع سجل المخزون.'))
    locations={r.id:r for r in db.session.scalars(select(Location).join(Warehouse,Warehouse.id==Location.warehouse_id)
        .where(Location.id.in_({r['location_id'] for r in rows}),physical_clause()).order_by(Location.id)
        .with_for_update(of=(Location, Warehouse)).execution_options(populate_existing=True))}
    items=_receipt_items({r['item_id'] for r in rows})
    choices_by_item=choices({k:v.uom for k,v in items.items()},{},common_units())
    pending=[]
    promises=defaultdict(Decimal)
    line=po=None
    for row,ref in zip(rows,reserve_serial_references('RM',len(rows))):
        item=items[row['item_id']]
        location=locations.get(row['location_id'])
        if not location or (row.get('warehouse_id') is not None and location.warehouse_id!=_identifier(row['warehouse_id'],'warehouse')):
            raise ValueError('Select an active physical location within the selected warehouse.')
        entered=measure(row.get('quantity'))
        unit=str(row.get('entered_uom') or item.uom_id)
        option=next((o for o in choices_by_item[item.id] if o['id']==unit),None)
        if not option:
            raise ValueError('The selected unit is incompatible with this material.')
        with localcontext() as ctx:
            ctx.prec=64
            qty=entered*Decimal(option['factor'])
            if qty>=10**19 or qty!=qty.quantize(Decimal('0.000000001')):
                raise ValueError('Stock quantity must fit nine decimal places and nineteen whole digits.')
        owner=row['owner']
        customer_id=supplier_id=None
        if owner=='PURCHASE':
            lid=_identifier(row.get('po_line_id'),'purchase line')
            line=db.session.scalar(_raw_lines().where(Line.id==lid,Line.item_id==item.id)
                                   .with_for_update(of=(Line,PO))) or abort(404)
            po=line.purchase_order
            response=_responses([lid]).get(lid)
            if (not response or po.status in ('CANCELLED','RECEIVED_IN_WAREHOUSE') or not po.issued_version
                    or qty+_receipts([lid]).get(lid,0)>response.approved_qty):
                raise ValueError('Quantity exceeds the confirmed outstanding material balance.')
            supplier_id=po.supplier_id
            owner='FACTORY'
        else:
            supplier_id=item.supplier_id
        rec=Receipt(inventory_ref=ref,item_id=item.id,batch=row['batch'],received_qty=qty,
            exp_date=row['expires'],mfg_date=row['manufactured'],created_by=actor(),
            stock_issue_status='CLEAR',sfda_status=SFDA_NOT_APPLICABLE,
            purchase_order_id=po.id if po else None,purchase_order_line_id=line.id if line else None)
        pos=Position(receipt=rec,quantity=qty,location_id=location.id)
        lot=RawLot(allocation=pos,supplier_id=supplier_id,customer_id=customer_id,owner=owner,
                  received_on=row['received'],notes=row['reason'],status='INVENTORY',
                  inventory_verified_at=utcnow())
        db.session.add(lot)
        pending.append((rec,lot,row,option,location))
        if not po:
            promises[item.id,customer_id]+=qty
    db.session.flush()
    for (rec,lot,row,option,location),ref in zip(pending,reserve_serial_references('RMA',len(pending))):
        db.session.add(LotAction(actor_id=actor(),lot_id=lot.id,key_digest=row['digest']))
        movement(lot.allocation,rec,rec.received_qty,'RAW_RECEIPT',row['reason'],rec.inventory_ref,ref=ref,initial=True)
        audit('Raw inventory received',lot,after={'receipt':rec.inventory_ref,
            'receipt_id':str(rec.id),'allocation_id':str(lot.allocation_id),'qty':str(rec.received_qty),
            'entered_qty':str(row['quantity']),'unit_id':option['source'],'factor':option['factor'],
            'base_unit_id':str(items[rec.item_id].uom_id),'status':lot.status,'received':str(lot.received_on),
            'batch':rec.batch,'location':location.location_ref,'location_id':str(location.id),
            'source':row['owner'],'inventory_verified':True},reason=row['reason'])
    if po:
        lids=[r.id for r in db.session.scalars(_raw_lines().where(Line.purchase_order_id==po.id))]
        totals,answers=_receipts(lids),_responses(lids)
        if all(i in answers and totals.get(i,0)>=answers[i].approved_qty for i in lids):
            _change('Raw materials received',po,{'status':'RECEIVED_IN_WAREHOUSE'},reason=rows[0]['reason'])
    else:
        for req in db.session.scalars(select(Requirement).where(Requirement.material_id.in_(items.keys()),
            Requirement.promised_qty>0).order_by(Requirement.promised_date,Requirement.id).with_for_update()):
            key=req.material_id,req.customer_id
            use=min(promises.get(key,0),req.promised_qty)
            if use:
                _change('Expected material received',req,{'promised_qty':req.promised_qty-use},req.work_id,
                        rows[0]['reason'] if len(rows)==1 else 'Raw inventory received')
                promises[key]-=use
    if recalculate:
        _material_recalculate(items.keys())
    return [(rec,lot) for rec,lot,*_ in pending]


@bp.post('/materials/lots/receive')
def raw_receive():
    abort(410, description='Raw stock entry moved to Inventory → Direct Entry. Reopen Inventory before submitting a receipt.')


@bp.post('/materials/lots/<int:lot_id>')
def raw_update(lot_id):
    abort(410, description='Raw lot edits are retired. Use the authorized Flag, Unflag, Remove or Relocate action in Inventory.')

@bp.get('/materials/supply')
def raw_supply():
    require(PO_READ)
    stmt=(_raw_lines().join(Item,Item.id==Line.item_id).join(Supplier,Supplier.id==PO.supplier_id)
        .where(~PO.status.in_(['CANCELLED','RECEIVED_IN_WAREHOUSE'])))
    if _arg('material_id'):
        stmt=stmt.where(Line.item_id==_arg('material_id'))
    if request.args.get('state')=='surplus':
        stmt=stmt.where(exists(select(1).where(RawRequest.po_line_id==Line.id,RawRequest.surplus>0)))
    elif request.args.get('state')=='pending':
        stmt=stmt.where(PO.status.in_(['DRAFT','EMAIL_FAILED']),PO.issued_version==0)
    elif request.args.get('state')=='open':
        stmt=stmt.where(PO.issued_version>0)
    if not can(('procurement','materials')):
        stmt=stmt.where(_covered_scope())
    stmt=_filter(stmt,[Item.item_code,Item.item_name,PO.po_ref,Supplier.name],Line.id)
    if request.args.get('download')=='xlsx':
        return material_reports.supply_report(stmt)
    pg=page(stmt)
    return _raw_view(pg.items,pg)

def _covered_scope():
    return exists(select(1).select_from(Coverage).join(Requirement,Requirement.id==Coverage.requirement_id)
        .join(Work,Work.id==Requirement.work_id)
        .where(Coverage.po_line_id==Line.id,Coverage.qty>0,work_scope()).correlate(Line))

def _raw_view(lines,pg=None,po=None):
    ids=[l.id for l in lines]
    totals=_receipts(ids)
    surplus=dict(db.session.execute(select(RawRequest.po_line_id,RawRequest.surplus)
        .where(RawRequest.po_line_id.in_(ids))).all())
    detail=defaultdict(list)
    if can(('materials','procurement','reports')):
        for lid,rid,q,ref,num in db.session.execute(select(Coverage.po_line_id,Coverage.requirement_id,
                Coverage.qty,Child.reference,Line.line_number).join(Requirement,Requirement.id==Coverage.requirement_id)
                .join(Work,Work.id==Requirement.work_id).join(Child,Child.id==Work.child_id)
                .join(Line,Line.id==Work.po_line_id).where(Coverage.po_line_id.in_(ids),Coverage.qty>0,work_scope())):
            detail[lid].append((rid,q,ref,num))
    return _render('raw_supply',pg=pg,po=po,lines=lines,arrived=totals,answers=_responses(ids),detail=detail,surplus=surplus)

@bp.get('/materials/supply/<int:po_id>')
def raw_po(po_id):
    if not can(PO_READ):
        if not module_permissions(current_user,'procurement_purchase_orders').view and not (
                module_permissions(current_user,'procurement_open_orders').view and
                db.session.scalar(select(SupplierResponse.id).where(SupplierResponse.purchase_order_id==po_id))):
            abort(403)
    stmt=_raw_lines().where(PO.id==po_id)
    if can('reports') and not can(('procurement','materials')):
        stmt=stmt.where(_covered_scope())
    lines=list(db.session.scalars(stmt.order_by(Line.id)))
    if not lines:
        abort(404)
    return _raw_view(lines,po=lines[0].purchase_order)

@bp.post('/materials/supply/<int:po_id>/confirm')
def raw_confirm(po_id):
    """Decimal response to a placed raw PO. Use the canonical supplier response
    and event tables. Net any shortfall back through the existing draft queue."""
    require('procurement',edit=True)
    _lock()
    lines=list(db.session.scalars(_raw_lines().where(PO.id==po_id).order_by(Line.id).with_for_update(of=(PO,Line))))
    if not lines:
        abort(404)
    po=lines[0].purchase_order
    if (not po.issued_version or po.status in ('CANCELLED','RECEIVED_IN_WAREHOUSE') or
            db.session.scalar(select(SupplierResponse.id).where(SupplierResponse.purchase_order_id==po.id))):
        raise ValueError('Review the placed supplier PO. It is already answered, unplaced or closed.')
    if request.form.get('version',type=int)!=po.issued_version:
        raise ValueError('Review the latest supplier document first.')
    ref=_field('reference',255)
    etd=_date('etd')
    notes=_field('notes',optional=True)
    approvals=[]
    for l in lines:
        qty=measure(_field('qty_'+str(l.id),32),True)
        if qty>l.ordered_qty:
            raise ValueError('A response cannot exceed a material line.')
        approvals.append((l,qty,_date('eta_'+str(l.id),optional=not qty)))
    status='SHORTFALL' if any(l.ordered_qty>q for l,q,_ in approvals) else 'CONFIRMED'
    response=SupplierResponse(response_ref=next_serial_reference('SR'),purchase_order_id=po.id,
        ordered_qty=sum(l.ordered_qty for l in lines),approved_qty=sum(q for _,q,_ in approvals),
        supplier_reference=ref,etd=etd,remarks=notes,status=status,recorded_by=actor())
    db.session.add(response)
    db.session.flush()
    event=SupplierConfirmationEvent(purchase_order_id=po.id,supplier_response_id=response.id,
        request_key=token_hex(20),payload_sha256=sha256(str(sorted(request.form.items())).encode()).hexdigest(),
        supplier_reference=ref,etd=etd,remarks=notes,status=status,actor_id=actor())
    for l,q,eta in approvals:
        db.session.add(SupplierResponseLine(supplier_response_id=response.id,purchase_order_line_id=l.id,
            ordered_qty=l.ordered_qty,approved_qty=q,response_recorded=True,eta=eta))
        event.lines.append(SupplierConfirmationEventLine(purchase_order_line_id=l.id,ordered_qty=l.ordered_qty,
            previous_qty=0,added_qty=q,current_qty=q,waiting_qty=0,shortfall_qty=l.ordered_qty-q,current_eta=eta))
    db.session.add(event)
    po.status='SUPPLIER_'+status
    db.session.flush()
    audit('Raw supplier confirmation',event,after={'po':po.po_ref,'confirmed':str(response.approved_qty),
        'status':status,'etd':str(etd)},reason=notes)
    reconcile(material_ids={l.item_id for l in lines})
    db.session.commit()
    if request.headers.get('X-Apex-Material')=='supply':
        return {'ok':True,'message':tr('Supply updated.','تم تحديث التوريد.')}
    return redirect(url_for('flow.raw_po',po_id=po_id))

@bp.post('/materials/supply/line/<int:lid>')
def raw_eta(lid):
    require('procurement',edit=True)
    _lock()
    line=db.session.scalar(_raw_lines().where(Line.id==lid).with_for_update(of=(PO,Line))) or abort(404)
    answer=_responses([lid]).get(lid)
    if not answer or answer.approved_qty<=_receipts([lid]).get(lid,0) or line.purchase_order.status=='CANCELLED':
        raise ValueError('No expected supply remains for this line.')
    _change('Material arrival changed',answer,dict(eta=_date('eta')),reason=_field('reason'))
    reconcile(material_ids=[line.item_id])
    db.session.commit()
    if request.headers.get('X-Apex-Material')=='supply':
        return {'ok':True,'message':tr('Supply updated.','تم تحديث التوريد.')}
    return redirect(url_for('flow.raw_po',po_id=line.purchase_order_id))

def material_preview(po):
    """Pending/Open Orders use a raw-aware preview without integer formatting."""
    raw=list(db.session.scalars(_raw_lines().where(PO.id==po.id).order_by(Line.id)))
    if not raw:
        return None
    ids=[l.id for l in raw]
    totals=_receipts(ids)
    replies=_responses(ids)
    lines=[]
    for line in raw:
        answer=replies.get(line.id)
        lines.append(dict(id=str(line.id),line_number=line.line_number,item_name=line.item.item_name,
            item_code=line.item.item_code,unit=line.item.uom_display,ordered=quantity_text(line.ordered_qty),
            confirmed=quantity_text(answer.approved_qty) if answer else '—',
            received=quantity_text(totals.get(line.id,0)),eta=str(answer.eta) if answer and answer.eta else '—'))
    return dict(id=str(po.id),id_exact=str(po.id),po_ref=po.po_ref,status_label=po.status_label,
        supplier_name=po.supplier_name_snapshot,lines=lines,open_order_status_label=po.status_label,
        raw_url=url_for('flow.raw_po',po_id=po.id))

@bp.before_app_request
def guard_material_po():
    # Existing email hand-off and placement retain all native checks. Blocks
    # alternate integer mutation routes for controlled raw purchases only.
    po_id=(request.view_args or {}).get('po_id')
    if (request.method!='POST' or not po_id or not (request.blueprint or '').startswith('procurement')
            or request.blueprint=='procurement_email' or request.endpoint in
            ('procurement.send_po','procurement.retry_po_email','procurement.place_order')):
        return
    from flask_login import current_user
    if current_user.is_authenticated and db.session.scalar(
        _raw_lines().with_only_columns(Line.id).where(PO.id==po_id).limit(1)):
        abort(409,description='Open the raw material order for quantity, delivery and receipt actions.')

@bp.get('/materials/usage')
def raw_usage():
    require(('materials','planner','reports','production','quality'))
    from .production_models import Batch
    u=MaterialUsage
    stmt=(select(u).join(Work,Work.id==u.work_id).join(Child,Child.id==Work.child_id)
        .join(Batch,Batch.id==u.batch_id).join(Item,Item.id==u.material_id)
        .join(RawLot,RawLot.id==u.lot_id).join(Position,Position.id==RawLot.allocation_id)
        .join(Receipt,Receipt.id==Position.receipt_id)
        .where(work_scope()).options(joinedload(u.material).joinedload(Item.uom),
            joinedload(u.work).joinedload(Work.child),joinedload(u.work).joinedload(Work.po_line),
            joinedload(u.lot).joinedload(RawLot.allocation).joinedload(Position.receipt)))
    if _arg('work_id'):
        stmt=stmt.where(u.work_id==_arg('work_id'))
    if _arg('material_id'):
        stmt=stmt.where(u.material_id==_arg('material_id'))
    if request.args.get('state')=='variance':
        stmt=stmt.where(u.settled,or_(u.expected!=u.consumed,u.loss>0))
    elif request.args.get('state')=='issued':
        stmt=stmt.where(~u.settled)
    elif request.args.get('state')=='settled':
        stmt=stmt.where(u.settled)
    stmt=_filter(stmt,[Child.reference,Batch.batch_number,Item.item_code,Item.item_name,Receipt.batch,Receipt.inventory_ref],u.id)
    if request.args.get('download')=='xlsx':
        return material_reports.usage_report(stmt)
    pg=page(stmt)
    batches=dict(db.session.execute(select(Batch.id,Batch.batch_number)
        .where(Batch.id.in_([v.batch_id for v in pg.items]))).all())
    return _render('raw_usage',pg=pg,batches=batches)
