"""Small, scoped projections for the mobile price tables. No writes or caches."""
from decimal import Decimal
from importlib import import_module
from math import ceil
from flask import abort, jsonify, request, url_for
from flask_login import current_user
from sqlalchemy import and_, case, func, literal, or_, select, true, union_all

from .mobile_stock import identity, number
from .stock_units import label
from .submodule_access import endpoint_access


def _load(space, name):
    return import_module('SIERRA_' + space.upper() + '.app.' + name)


def _can(space, endpoint):
    return endpoint_access(current_user, space, endpoint)


def _unit(value, life):
    return value if life or not value else label(value)


def _day(day):
    return day.isoformat() if day else None


def _summary(groups, money, life):
    count = sum(r.cnt for r in groups)
    result = dict(count=count, units=[dict(unit=_unit(g.unit, life), **{
        key:number(getattr(g,key)) for key in ('qty','invoiced','remaining')}) for g in groups])
    if money:
        net = sum(g.net for g in groups) if all(g.net is not None for g in groups) else None
        total = sum(g.gross for g in groups) if all(g.gross is not None for g in groups) else None
        rates = {r.low for r in groups} | {r.high for r in groups}
        result.update(net=number(net) if net is not None else None,
            gross=number(total) if total is not None else None,
            vat=number(total-net) if None not in (total,net) else None,
            rate=number(rates.pop()) if len(rates)==1 and None not in rates else None)
    return result


def _page(session, stmt, data, *, matches=None):
    """Rank before filtering for the printed sequence. Page by matched rank.
    Grouped sums keep full and matched amounts in the same DB snapshot.
    """
    args = request.args
    money, life = data['money'], data['life']
    po = data['kind']=='order'
    source = stmt.order_by(None).cte('folio_source')
    c = source.c
    term = args.get('_find', '').strip()[:120]
    criteria = []
    if term:
        text = or_(*(col.icontains(term, autoescape=True) for col in (c.code,c.name,c.line)))
        if matches is not None:
            text = or_(text, c.id.in_(matches(term)))
        criteria.append(text)
    if po:
        status = args.get('_which')
        if status == 'open':
            criteria.append(and_(c.remaining>0, c.requested==0, ~c.cancelled, c.active, c.item_id.is_not(None)))
        elif status == 'complete':
            criteria.append(c.remaining<=0)
        elif status == 'requested':
            criteria.append(c.requested>0)
    hit = and_(*criteria) if criteria else literal(True)
    # Group by UOM and match flag in one pass, so mixed units never become a
    # single quantity. Incomplete financial snapshots are never priced at zero.
    sums = [func.sum(getattr(c,k)).label(k) for k in ('qty','invoiced','remaining')]
    if money:
        sums.extend([case((func.count(col)==func.count(),func.sum(col))).label(col.key)
                     for col in (c.net,c.gross)])
        sums += [func.min(c.rate).label('low'),func.max(c.rate).label('high')]
    flag = hit if criteria else true()
    groups = session.execute(select(c.unit,flag.label('matched'),func.count().label('cnt'),*sums)
        .group_by(c.unit,*(['matched'] if criteria else [])).order_by(c.unit)).all()
    if not groups:
        abort(404)
    # If both matching and nonmatching rows exist, merge only identical units.
    data['all'] = _summary(groups,money,life)
    combined = {}
    for row in data['all']['units']:
        target = combined.setdefault(row['unit'],dict(unit=row['unit'],qty=0,invoiced=0,remaining=0))
        for key in ('qty','invoiced','remaining'):
            target[key] = number(Decimal(target[key])+Decimal(row[key]))
    data['all']['units'] = list(combined.values())
    data['matched'] = _summary([r for r in groups if r.matched],money,life)
    total = data['matched']['count']
    size = 4 if args.get('_all')!='1' or po else min(100,max(total,4))
    pages = max(1,ceil(total/size))
    page = max(1,args.get('_p',1,type=int))
    line_id = identity('_line')
    jump = args.get('_jump','').strip()[:120]
    ranked = select(c.id, c.line,func.row_number().over(order_by=c.ordinal).label('idx')).where(hit).subquery()
    if jump or line_id:
        test = ranked.c.id==line_id if line_id else ranked.c.line==jump
        found = session.execute(select(ranked).where(test).limit(2)).all()
        if not found and not line_id and jump.isascii() and jump.isdigit():
            found = session.execute(select(ranked).where(ranked.c.line.op('~')('^[0-9]+$'),
                func.ltrim(ranked.c.line,'0')==jump.lstrip('0')).limit(2)).all()
        if len(found)!=1:
            return dict(ok=False,error='Enter the exact PO line number.' if len(found)>1 else
                        'This line is not available in the current selection.')
        line_id = found[0].id
        page = (found[0].idx-1)//size+1
        data['focus']=str(line_id)
    if page>pages:
        page=1
    data.update(page=page,pages=pages,size=size,rows=[],total=total)
    if total:
        for row in session.execute(select(source).where(hit).order_by(c.ordinal)
                .offset((page-1)*size).limit(size)).mappings():
            output={}
            for key,value in row.items():
                if key in ('id','item_id','po_id','source_id','area_id'):
                    value = str(value) if value is not None else None
                elif key == 'unit':
                    value = _unit(value,life)
                elif key == 'due':
                    value = _day(value)
                elif key in ('net','gross','price','inclusive','qty','invoiced','requested','booked','hold','remaining','ordered','rate'):
                    value = number(value) if value is not None else None
                output[key]=value
            if money:
                output['vat'] = number(row['gross']-row['net']) if None not in (row['net'],row['gross']) else None
            data['rows'].append(output)
    return data


def _item_columns(space, statement, item):
    if space == 'life':
        unit = _load(space,'modules.inventory.queries').MeasurementUnit
        return statement.outerjoin(unit,unit.id==item.uom_id), [unit.display_label.label('unit'),literal(None).label('pack')]
    return statement,[item.stock_uom.label('unit'),item.pack_size.label('pack')]


def order_view(space, state, restricted):
    life = space=='life'
    reg = _load(space,'modules.operations.register_queries')
    routes = _load(space,'modules.operations.routes')
    session=reg.db.session
    L, O, I = reg.Line, reg.Order, reg.Item
    order_id = identity('po_id')
    if not order_id:
        abort(400)
    # The outer queue and its search do not reduce the document. Authorization
    # and the mandatory action scope are applied by the canonical query.
    stmt,q = reg.line_statement({},user=current_user,order_ids=[order_id],
                                include_sort=False,quantities=True,prefix='folio_order')
    order = session.scalar(select(O).where(O.id==order_id,
        stmt.with_only_columns(L.id).order_by(None).exists()))
    if not order:
        abort(404)
    stmt, item_columns = _item_columns(space,stmt,I)
    dr=_load(space,'modules.delivery_requests.services')
    if life:
        ordering=(func.length(func.ltrim(L.line_number,'0')),L.line_number,L.id)
    else:
        from SIERRA_HEALTHCARE.app.modules.operations.line_ordering import po_line_ordering
        ordering=po_line_ordering()
    D,DL=dr.DeliveryRequest,dr.DeliveryRequestLine
    pending=(select(DL.operations_entry_id,func.sum(DL.requested_qty).label('qty')).join(
        D,D.id==DL.delivery_request_id).where(dr.active_request_predicate(),
        DL.operations_entry_id.in_(select(L.id).where(L.operations_order_id==order_id)))
        .group_by(DL.operations_entry_id).subquery())
    stmt=stmt.outerjoin(pending,pending.c.operations_entry_id==L.id)
    requested=func.coalesce(pending.c.qty,0)
    money=not restricted
    fields=[L.id, L.item_id, func.row_number().over(order_by=ordering).label('ordinal'),
        L.line_number.label('line'),func.coalesce(I.item_code,L.item_code).label('code'),
        func.coalesce(I.item_name,L.product_description,L.adjustment_description).label('name'),
        L.schedule_date.label('due'), L.area_id.label('area_id'), L.quantity.label('qty'), L.is_cancelled.label('cancelled'),L.is_active.label('active'),
        q['invoiced_qty'].label('invoiced'), q['remaining_qty'].label('remaining'),
        requested.label('requested'),q['booked_qty'].label('booked'), q['on_hold_qty'].label('hold'),
        *item_columns]
    if money:
        gross=reg.legacy.total_financial_value_expression()
        fields.extend([L.price_wo_vat.label('price'),L.price_w_vat.label('inclusive'),L.vat_rate.label('rate'),
            case((L.line_type=='PENALTY',L.adjustment_value),else_=L.price_wo_vat*L.quantity).label('net'),
            gross.label('gross')])
    status=getattr(order,'po_status','Active')
    data=dict(ok=True,kind='order',life=life,id=str(order_id),money=money,
        ref=order.external_po_number,currency=getattr(order,'currency',None),
        date=_day(order.po_date),status='Closed' if order.is_closed else status,
        identifier=order.operations_ref,register=url_for('operations.order_tracking',**({'legacy':1} if life else {})))
    result=_page(session,stmt.with_only_columns(*fields),data)
    if not result['ok']:
        return jsonify(result)
    meta=_load(space,'modules.operations.card_presentation').metadata_for_orders(
        [order_id],current_user,fields=('po_type','area','facility_name','delivery_mode','hospital'))[order_id]
    for key in ('facility_name','area','po_type','delivery_mode','hospital'):
        data[key]=meta.get(key+'_summary')
    if life:
        for name,field in [('po_type','delivery_type'),('hospital','hospital'),('delivery_mode','location')]:
            data[name]=meta.get('card_values',{}).get(field)
    if _can(space,'invoices.list_invoices'):
        data['invoices']=url_for('operations.order_tracking',po_id=order_id,**({'legacy':1} if life else {}))
    visible_inventory=_can(space,'inventory.list_inventory')
    data['full']=url_for('operations.full_view',q=order.external_po_number,sort='line_number',dir='asc')
    edit=routes.module_permissions(current_user,routes.PERMISSION_KEY).edit
    request_edit=routes.module_permissions(current_user,'operations_delivery_request').edit
    if edit or (not life and restricted and routes.sales_order_access_context()['sales_order_request_allowed']):
        data['edit']=url_for('operations.order_tracking_add_entry',po_id=order_id)
    deliver=not order.is_closed and status=='Active' and ((edit and not life) or request_edit)
    if deliver and (not life or _can(space,'delivery_requests.request_from_sales_po')):
        celiac_line_predicate=_load(space,'modules.delivery_requests.celiac').celiac_line_predicate
        celiac = session.scalar(select(L.id).where(L.operations_order_id==order_id,
            L.is_active.is_(True),celiac_line_predicate()).limit(1)) is not None
        data['celiac']=celiac
        data['delivery']=(url_for('delivery_requests.celiac_request_page',po_number=order.external_po_number)
            if celiac else url_for('delivery_requests.request_from_sales_po',po_id=order_id,
                return_to=url_for('operations.order_tracking',po_id=order_id)))
    ids=[int(row['id']) for row in data['rows']]
    links=dr.active_request_links_by_entry(ids,current_user)
    for row in data['rows']:
        key=int(row['id'])
        row['url']=url_for('operations.line_details',line_id=key)
        row['requests']=[dict(reference=link['reference'],url=url_for('delivery_requests.operations_request_details',
            request_id=link['id'])) for link in links.get(key,())]
        if visible_inventory and row['item_id']:
            row['stock']=url_for('inventory.list_inventory',_item=row['item_id'])
        if ('delivery' in data and row['active'] and not row['cancelled'] and row['item_id']
                and (request_edit or (edit and not restricted))):
            if celiac:
                row['delivery']=url_for('delivery_requests.celiac_request_page',
                    po_number=order.external_po_number,area_id=row['area_id'])
            elif Decimal(row['remaining'] or 0)>0 and not Decimal(row['requested']):
                row['delivery']=url_for('delivery_requests.po_request_page',
                    po_number=order.external_po_number,line_id=key)
    return jsonify(result),200,{'Cache-Control':'private, no-store'}



def _batch_sources(line_ids):
    """Return physical splits with permanent lineage, never an item-only join.

    Booking and replacement pools can serve more than one invoice line.
    Only use a pool as a line quantity where a single entitlement owns it.
    """
    from SIERRA_HEALTHCARE.app.modules.customer_delivery import models as m, queries as qr
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOutLine as T
    from SIERRA_HEALTHCARE.app.modules.operations import models as ops
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt as R
    C,P=m.DeliveryCoverage,m.DeliveryPhysical
    transfers=select(P.transfer_out_line_id).join(C,C.shipment_id==P.shipment_id).where(
        C.invoice_line_id.in_(line_ids),C.revoked_correction_id.is_(None))
    physical=qr.physical_quantities_subquery('folio_net',transfer_line_ids=transfers)
    p=physical.c
    pools=select(C.shipment_id).where(C.revoked_correction_id.is_(None),
        C.shipment_id.in_(select(C.shipment_id).where(C.invoice_line_id.in_(line_ids)))
        ).group_by(C.shipment_id).having(func.count()==1)
    direct=(select(C.invoice_line_id.label('line_id'),T.inventory_receipt_id.label('receipt_id'),
        T.inventory_receipt_location_id.label('position'),T.item_id,T.batch,T.mfg_date,T.exp_date,
        p.net_qty.label('amount'),literal('Delivered').label('source'))
        .select_from(C).join(physical,and_(p.shipment_id==C.shipment_id,
           or_(p.original_coverage_id==C.id,and_(p.original_coverage_id.is_(None),C.shipment_id.in_(pools)))))
        .join(T,T.id==p.transfer_out_line_id).where(C.invoice_line_id.in_(line_ids),
          C.revoked_correction_id.is_(None),p.net_qty>0))
    RC=m.DeliveryReconciliationCoverage
    verified=(select(RC.reconciliation_id).where(RC.reconciliation_id.in_(
        select(RC.reconciliation_id).where(RC.invoice_line_id.in_(line_ids))))
        .group_by(RC.reconciliation_id).having(func.count()==1))
    recon=qr.reconciled_physical_subquery('folio_reconciled',reconciliation_ids=verified)
    reassigned=(select(RC.invoice_line_id,T.inventory_receipt_id,T.inventory_receipt_location_id,
        T.item_id,T.batch,T.mfg_date,T.exp_date,recon.c.net_qty,literal('Reconciled'))
        .select_from(RC).join(recon,recon.c.reconciliation_id==RC.reconciliation_id)
        .join(P,P.id==recon.c.physical_id).join(T,T.id==P.transfer_out_line_id)
        .where(RC.invoice_line_id.in_(line_ids),recon.c.net_qty>0))
    A,B,F=ops.OperationsBatchAllocation,ops.OperationsBatchAllocationLine,m.BookingInvoiceAllocation
    single=(select(F.booking_id).where(F.booking_id.in_(select(F.booking_id).where(
        F.invoice_line_id.in_(line_ids))),F.revoked_correction_id.is_(None))
        .group_by(F.booking_id).having(func.count()==1))
    unissued=B.allocated_qty-B.issued_qty
    planned=(select(F.invoice_line_id,R.id,B.inventory_allocation_id,R.item_id,R.batch,R.mfg_date,
        R.exp_date,unissued,literal('Reserved')).select_from(F)
        .join(A,A.operations_booking_id==F.booking_id).join(B,B.allocation_id==A.id)
        .join(R,R.id==B.inventory_receipt_id).where(F.invoice_line_id.in_(line_ids),
            F.booking_id.in_(single),F.revoked_correction_id.is_(None),A.status=='ACTIVE',
            A.allocated_qty<=F.quantity,unissued>0))
    return union_all(direct,reassigned,planned).subquery('folio_positions')


def life_invoice_activity(invoice_id, cursor):
    """Only display invoice milestones. Keep internal audit details private."""
    from SIERRA_LIFE.app.core.models import AuditEvent as A
    from SIERRA_LIFE.app.core.timezone import to_business_tz
    from SIERRA_LIFE.app.extensions import db
    from SIERRA_LIFE.app.modules.invoices.models import InvoiceLine
    from SIERRA_LIFE.app.modules.invoices.queries import visible_lines_statement

    if not invoice_id:
        abort(400)
    lines = visible_lines_statement(current_user, [invoice_id]).with_only_columns(InvoiceLine.id).order_by(None)
    if not db.session.scalar(select(lines.exists())):
        abort(404)
    rows = select(A.id, A.action, A.created_at).where(
        A.entity_type == 'Invoice', A.entity_id == invoice_id, A.module == 'INVOICES',
        A.action.in_(('INVOICE_CREATED', 'INVOICE_EDITED', 'INVOICE_CANCELLED')))
    if cursor:
        rows = rows.where(A.id < cursor)
    events = db.session.execute(rows.order_by(A.id.desc()).limit(21)).all()
    return jsonify(
        ok=True, invoice_id=str(invoice_id),
        history=[dict(action=e.action, created_display=to_business_tz(e.created_at).strftime('%d-%m-%Y %H:%M'))
                 for e in events[:20]],
        next_cursor=str(events[19].id) if len(events) > 20 else None,
    ), 200, {'Cache-Control': 'private, no-store'}


def invoice_view(space, invoice_id):
    life=space=='life'
    if not invoice_id or not 0<invoice_id<2**63:
        abort(400)
    model=_load(space,'modules.invoices.models')
    session=model.db.session
    reg=_load(space,'modules.operations.register_queries')
    L,O,I,F=reg.Line,reg.Order,reg.Item,model.InvoiceLine
    data=dict(kind='invoice',id=str(invoice_id),life=life,ok=True)
    if life:
        visible=_load(space,'modules.invoices.queries').visible_lines_statement(current_user,[invoice_id])
        ids=visible.with_only_columns(F.id).order_by(None)
        inv=session.scalar(select(model.Invoice).where(model.Invoice.id==invoice_id,ids.exists()))
        if inv is None:
            abort(404)
        money=not _load(space,'modules.invoices.routes')._money_hidden()
        from SIERRA_LIFE.app.core.security import module_permissions
        if inv.status == model.INVOICE_STATUS_ACTIVE and module_permissions(current_user, 'invoices').edit:
            data['header_update'] = url_for('invoices.update_invoice_header', invoice_id=invoice_id)
        data['header_version'] = inv.updated_at.isoformat()
        data.update(ref=inv.invoice_number,gr='GR' if inv.receipt else 'NO',
            payment='Paid' if inv.paid else 'Unpaid',status=inv.status,
            date=_day(_load(space,'core.timezone').to_business_tz(inv.created_at).date()),
            currency=None)
        # Only already-authorized invoice header values. Never use an order
        # line or an unrelated invoice to fill a missing receipt reference.
        data['receipt_info'] = dict(gr_number=inv.gr_number, sus=inv.sus_number,
            asn=inv.asn_number, paid_on=_day(inv.payment_date), remarks=inv.remarks,
            history_url=url_for('invoices.list_invoices', selected_invoice=invoice_id, _folio='invoice_activity'),
            updated=_day(_load(space,'core.timezone').to_business_tz(inv.updated_at).date()),
            created=_day(_load(space,'core.timezone').to_business_tz(inv.created_at).date()))
        stmt=select(F).where(F.id.in_(ids))
        from SIERRA_LIFE.app.modules.operations.models import OperationsOrderLine as LifeLine
        names=session.execute(select(func.array_agg(func.distinct(LifeLine.hospital)),
            func.array_agg(func.distinct(LifeLine.area)),func.array_agg(func.distinct(LifeLine.type)))
            .select_from(F).join(LifeLine, LifeLine.id==F.operations_order_line_id).where(F.id.in_(ids))).one()
        for key,values in zip(('facility_name','area','po_type'),names):
            data[key]=', '.join(sorted({x.strip() for x in values if x and x.strip()})) or None
    else:
        from SIERRA_HEALTHCARE.app.modules.invoices import operations_services as service
        service.require_permission(current_user,'view')
        head=service.register_row(current_user,invoice_id,include_delivery=False)
        money=not service.permissions(current_user)['money_hidden']
        card=service._card(head,money=money)
        data.update(ref=card['invoice_number'],gr=card['gr_status'],date=card['invoice_date'],
            status=card['record_status'],payment=card['payment_status'],currency=head['currency'],
            facility_name=card['facility'] or card['customer_name'],area=card['area'] or card['city'],
            po_type=card['operation_label'],direct=card['operation_type']=='direct_customers')
        # Reuse the register's scoped projection. Load notes and activity
        # only on disclosure, through the normal permission-checked routes.
        data['receipt_info'] = dict(
            gr_number=None if data['direct'] else card.get('gr_number'),
            nupco_gr=None if data['direct'] else card.get('nupco_gr_number'),
            sus=None if data['direct'] else (card.get('nupco_invoice_number') or head.get('sus_number')),
            asn=card.get('asn_number'), asn_date=card.get('asn_delivery_date'),
            asns=[dict(number=a.get('number'), date=a.get('date'))
                  for a in (card.get('asn_bookings') or []) if a.get('number')],
            proforma=card.get('proforma_number'), paid_on=card.get('payment_date'),
            received_on=service._date_display(head.get('gr_received_at')),
            created=service._date_display(head.get('created_at')),
            remarks_url=url_for('invoices.api_remarks_read', invoice_id=invoice_id),
            history_url=url_for('invoices.api_history', invoice_id=invoice_id))
        stmt=select(F).where(F.invoice_id==invoice_id)
    data['register']=url_for('invoices.list_invoices')
    data['record']=(url_for('invoices.list_invoices',selected_invoice=invoice_id) if life else
                    url_for('invoices.invoice_full_detail',invoice_id=invoice_id))
    data['money']=money
    stmt=stmt.join(I,I.id==F.item_id).outerjoin(L,and_(L.id==F.operations_order_line_id,
        L.operations_order_id==F.operations_order_id)).outerjoin(O,O.id==L.operations_order_id)
    stmt,items=_item_columns(space,stmt,I)
    if not life:
        items = [*items, I.nupco_code.label('trade')]
    cancelled = not life and card['cancellation_status']=='FULL'
    qty=F.invoice_qty if life else func.greatest(F.invoice_qty+F.amendment_qty_delta,0) if cancelled else F.effective_qty
    fields=[F.id,F.item_id,func.row_number().over(order_by=F.id).label('ordinal'),
        I.item_name.label('name'),I.item_code.label('code'),L.line_number.label('line'),
        L.id.label('source_id'),L.operations_order_id.label('po_id'),O.external_po_number.label('po_ref'),
        qty.label('qty'),qty.label('invoiced'),literal(0).label('remaining'),*items]
    if money:
        if life:
            # The original Life invoice stores an inclusive price only.
            # Expose a tax breakdown only when the exact PO line still
            # verifies that price. Never guess a VAT rate from a header.
            verified=and_(F.unit_price==L.price_w_vat,L.vat_rate.is_not(None),
                          L.price_wo_vat.is_not(None))
            price=case((verified,L.price_wo_vat))
            rate=case((verified,L.vat_rate))
            net=func.round(price*qty,3)
            gross=F.line_value
        else:
            price=case((~F.financial_review_required,F.net_unit_price))
            net=func.round(price*qty,3)
            rate=case((~F.financial_review_required,F.vat_rate))
            if cancelled:
                gross=case((F.financial_review_required,func.round(qty*F.unit_price,3)),
                    else_=net+func.round(net*rate/100,3))
            else:
                gross=F.effective_value
        fields.extend([price.label('price'),F.unit_price.label('inclusive'),rate.label('rate'),
                       net.label('net'),gross.label('gross')])
    def batch_match(term):
        sub=_batch_sources(select(F.id).where(F.invoice_id==invoice_id))
        return select(sub.c.line_id).where(sub.c.batch.icontains(term,autoescape=True))
    result=_page(session,stmt.with_only_columns(*fields),data,matches=None if life else batch_match)
    if not result['ok']:
        return result
    data['orders']=[]
    if _can(space,'operations.order_tracking'):
        permitted,_=reg.line_statement({},user=current_user,include_sort=False,
            line_ids=stmt.with_only_columns(F.operations_order_line_id).order_by(None))
        targets=permitted.with_only_columns(L.id).order_by(None)
        order_refs=session.execute(stmt.where(L.id.in_(targets))
            .with_only_columns(O.id,O.external_po_number,func.min(F.id).label('first'))
            .group_by(O.id,O.external_po_number).order_by(func.min(F.id))).all()
        data['orders']=[dict(ref=r.external_po_number,id=str(r.id),
            url=url_for('operations.order_tracking',po_id=r.id,**({'legacy':1} if life else {}))) for r in order_refs]
        accessible={str(i):number(q) for i,q in session.execute(select(L.id,L.quantity).where(
            L.id.in_(targets),L.id.in_([int(r['source_id']) for r in data['rows'] if r['source_id']])))} 
        for row in data['rows']:
            if row['source_id'] in accessible:
                row['ordered']=accessible[row['source_id']]
                row['order']=url_for('operations.order_tracking',po_id=row['po_id'],
                    _line=row['source_id'],**({'legacy':1} if life else {}))
    if not life and data['rows']:
        by_id={int(r['id']):r for r in data['rows']}
        positions=_batch_sources(list(by_id))
        p=positions.c
        stock=_can(space,'inventory.list_inventory')
        for r in session.execute(select(positions,I.item_name,I.stock_uom).join(I,I.id==p.item_id)
                .order_by(p.line_id,p.receipt_id,p.position,p.source)):
            part=dict(batch=r.batch,mfg=_day(r.mfg_date),exp=_day(r.exp_date),
                qty=number(r.amount),source=r.source,unit=_unit(r.stock_uom,False),name=r.item_name,other=str(r.item_id)!=by_id[r.line_id]['item_id'])
            if stock:
                part.update(receipt=str(r.receipt_id),position=str(r.position),
                    url=url_for('inventory.list_inventory',_item=r.item_id,_receipt=r.receipt_id,_pos=r.position))
            by_id[r.line_id].setdefault('batches',[]).append(part)
    return data


def linked_documents(space, kind, line=None):
    """Drill down through scoped line IDs, independent of saved register filters."""
    if kind not in ('bills','related','life_history'):
        abort(400)
    reg=_load(space,'modules.operations.register_queries')
    models=_load(space,'modules.invoices.models')
    L,O,I,F=reg.Line,reg.Order,models.Invoice,models.InvoiceLine
    session=reg.db.session
    life=space=='life'
    args={'legacy':1} if life else {}
    per=10
    page=max(1,request.args.get('_p',1,type=int))
    result=dict(ok=True,links=kind,rows=[],size=per,life=life)
    if kind=='related':
        item_id=identity('_item')
        if not item_id or not (_can(space,'inventory.list_inventory') or _can(space,'inventory.inventory_summary')):
            abort(403)
        allowed,_=reg.line_statement({},user=current_user,include_sort=False)
        same = L.item_id == item_id
        if not life:
            from SIERRA_HEALTHCARE.app.modules.inventory.product_scope import members
            same = L.item_id.in_(members([item_id]))
        stmt=(allowed.where(same).order_by(None)
              .with_only_columns(O.id,O.external_po_number.label('ref'),O.po_date.label('day'),
                                 func.min(reg.Item.item_name).label('title'),func.count(L.id).label('cnt'))
              .group_by(O.id).order_by(O.po_date.desc().nulls_last(),O.id.desc()))
    else:
        if line is None:
            order_id=identity('po_id')
            if not order_id:
                abort(400)
            allowed,_=reg.line_statement({},user=current_user,include_sort=False,order_ids=[order_id])
            line_ids=allowed.with_only_columns(L.id).order_by(None)
        else:
            order_id=line.operations_order_id
            line_ids=[line.id]
        if not _can(space,'invoices.list_invoices'):
            if line is None:
                abort(403)
            return None
        match=and_(F.operations_order_id==order_id,F.operations_order_line_id.in_(line_ids))
        if life:
            statement=_load(space,'modules.invoices.queries').invoice_line_list_statement(current_user,{'status':'ALL'})
            stmt=(statement.where(match).with_only_columns(I.id,I.invoice_number.label('ref'),
                  I.created_at.label('day'),I.status,I.receipt,I.gr_number,I.asn_number,
                  func.sum(F.invoice_qty).label('qty')).order_by(None).group_by(I.id)
                  .order_by(I.created_at.desc(),I.id.desc()))
        else:
            from SIERRA_HEALTHCARE.app.modules.invoices import operations_services as service
            service.require_permission(current_user,'view')
            ids=select(F.invoice_id).where(match).distinct()
            visible=service._base_register(current_user,invoice_ids=ids,include_delivery=False,
                                            include_transfer_refs=False).c
            stmt=select(visible.id,visible.invoice_number.label('ref'),visible.invoice_date.label('day'),
                   visible.status,visible.gr_status).where(visible.is_deleted.is_(False)).order_by(
                   visible.invoice_date.desc().nulls_last(),visible.id.desc())
    if line is None:
        result['total']=session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
        result['pages']=max(1,ceil(result['total']/per))
        if page>result['pages']:
            page=1
        result['page']=page
        stmt=stmt.offset((page-1)*per).limit(per)
    for r in session.execute(stmt):
        if kind=='related':
            result['rows'].append(dict(id=str(r.id),ref=r.ref,title=r.title,date=_day(r.day),count=r.cnt,
                url=url_for('operations.order_tracking',po_id=r.id,**args)))
            continue
        if life:
            url=url_for('invoices.list_invoices',selected_invoice=r.id)
            day=_day(_load(space,'core.timezone').to_business_tz(r.day).date())
            gr='GR' if r.receipt else 'NO'
        else:
            url=url_for('invoices.api_detail',invoice_id=r.id)
            day=_day(r.day)
            gr=r.gr_status
        if line is not None:
            result['rows'].append(dict(id=str(r.id),reference=r.ref,qty=number(r.qty),date=day,
                gr=gr,gr_number=r.gr_number,asns=[dict(reference=r.asn_number)] if r.asn_number else [],
                api=url,url=url))
        else:
            result['rows'].append(dict(id=str(r.id),ref=r.ref,status=r.status,date=day,gr=gr,url=url))
    if line is not None:
        return result['rows']
    return jsonify(result),200,{'Cache-Control':'private, no-store'}


def life_line_history(line):
    from SIERRA_LIFE.app.modules.operations.booking_queries import (
        OperationsBooking as B, booking_list_statement, _effective_returned_qty_expr)
    from SIERRA_LIFE.app.extensions import db
    docs=linked_documents('life','life_history',line)
    bookings=None
    if _can('life','operations.booked_qty'):
        bookings=[]
        stmt=(booking_list_statement(user=current_user,include_details=False)
              .where(B.operations_entry_id==line.id).order_by(None)
              .with_only_columns(B.id,B.booking_ref,B.delivery_date,B.status,B.booked_qty,
                                 _effective_returned_qty_expr().label('returned'))
              .order_by(B.delivery_date.desc().nulls_last(),B.id.desc()))
        for b in db.session.execute(stmt):
            status=b.status.replace('_',' ').title()
            if b.returned:
                status='Returned' if b.returned>=b.booked_qty else 'Partially Returned'
            bookings.append(dict(reference=b.booking_ref,date=_day(b.delivery_date),
                qty=number(b.booked_qty),status=status,url=url_for('operations.booked_qty',open_booking=b.id)))
    return jsonify(ok=True,line_id=str(line.id),documents=dict(invoices=docs,bookings=bookings,
        received=sum(1 for x in docs or () if x['gr']=='GR'),
        failed=sum(1 for x in bookings or () if x['status'] in ('Rejected','Not Delivered')))),200,{'Cache-Control':'private, no-store'}

