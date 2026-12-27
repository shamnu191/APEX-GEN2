"""Read-only, scoped card projections; transaction and spreadsheet services are unchanged."""
from flask import abort, request, url_for
from sqlalchemy import select, func, case
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.pagination import Page, paginate


def workspace_url(**changes):
    args = request.args.to_dict(flat=False)
    if "po_page" in changes or ("po_id" in changes and str(changes["po_id"]) != request.args.get('line_for')):
        args.pop('line_find',None)
        args.pop('line_for',None)
    if "po_page" in changes:
        args.pop("po_id",None); args.pop("item_page",None)
    if "invoice_page" in changes:
        args.pop("selected_invoice",None); args.pop("invoice_item_page",None)
    args.update(changes)
    return url_for(request.endpoint, **{k:v for k,v in args.items() if v is not None})


def _page(stmt, key, *, total=None, scalar=False, fallback=None):
    from .list_pagination import list_size
    per_page = list_size(key)
    if total is None:
        total = db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    default_page = request.args.get(fallback, 1, type=int) if fallback else 1
    page = max(1, request.args.get(key, default_page, type=int) or 1)
    if page > max(1, (total+per_page-1)//per_page): page=1
    result = db.session.execute(stmt.limit(per_page).offset((page-1)*per_page))
    return Page(list(result.scalars() if scalar else result.mappings()), page, per_page, total)


def sales_workspace(state, user, summary=None, *, preview_only=False):
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine as L
    from SIERRA_HEALTHCARE.app.modules.operations.register_queries import parent_page, selected_line_page, line_statement, prepare_display_quantities
    from SIERRA_HEALTHCARE.app.modules.operations.register_cards import cards_for_orders
    from SIERRA_HEALTHCARE.app.modules.operations.card_presentation import metadata_for_orders, summarize_po_lines
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import attach_stock_availability
    from SIERRA_HEALTHCARE.app.core.security import module_permissions
    from .side_cards import configuration, definition
    selected_card_id=request.args.get('po_id',type=int)
    cards_only=request.headers.get('X-APEX-Cards-Only')=='1'
    selected_id=None if cards_only else selected_card_id
    if preview_only and (selected_id is None or not 0 < selected_id <= 9223372036854775807):
        abort(404)
    page=Page([],1,10,0) if preview_only else parent_page(state,user)
    ids=list(page.items)
    if selected_id and selected_id not in ids:ids.append(selected_id)
    projected={card['id']:card for card in cards_for_orders(ids,state,user)}
    selected=projected.get(selected_id)
    if preview_only and selected is None:abort(404)
    fields=configuration(user,definition(user,'operations.order_tracking'))['fields'] if page.items else []
    metadata_filters = state if state.get('area') or state.get('facility_name') else None
    metadata=metadata_for_orders(page.items,user,fields=fields,filters=metadata_filters)
    empty=summarize_po_lines(())
    cards=Page([dict(projected[identity],**metadata.get(identity,empty)) for identity in page.items if identity in projected],page.page,page.per_page,page.total)
    if selected:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac import celiac_line_predicate
        selected=dict(selected,**metadata_for_orders([selected_id],user,filters=metadata_filters,fields=('po_type','delivery_mode','area','facility_name','schedule_date','invoiced_qty','remaining_qty'))[selected_id])
        selected['is_celiac']=db.session.scalar(select(L.id).where(L.operations_order_id==selected_id,L.is_active.is_(True),celiac_line_predicate()).limit(1)) is not None
    lines=selected_line_page(state,user,selected_id) if selected else Page([],1,10,0)
    quantities=prepare_display_quantities(lines.items)
    attach_stock_availability(lines.items)
    related=[]
    if selected and module_permissions(user,'operations_delivery_request').view:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import operations_delivery_request_statement
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestLine, DELIVERY_REQUEST_STATUS_LABELS
        scoped,_=line_statement(state,user=user,order_ids=[selected_id],include_sort=False)
        scoped_ids=scoped.with_only_columns(L.id).order_by(None)
        related=[dict(row,status_label=DELIVERY_REQUEST_STATUS_LABELS.get(row.status,row.status.replace('_',' ').title())) for row in db.session.execute(
            operations_delivery_request_statement(user=user).where(DeliveryRequest.lines.any(DeliveryRequestLine.operations_entry_id.in_(scoped_ids)))
            .with_only_columns(DeliveryRequest.id,DeliveryRequest.request_ref,DeliveryRequest.status).limit(10)).mappings()]
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.services import active_requested_qty_by_entry, active_request_links_by_entry
    line_ids=[line.id for line in lines.items]
    return dict(cards=cards,selected=selected,selected_card_id=selected_card_id if cards_only or selected else None,lines=lines,quantities=quantities,requested=active_requested_qty_by_entry(line_ids),
        active_requests=active_request_links_by_entry(line_ids,user),open_orders=None,attention=None,requests=related,
        invoice_access=module_permissions(user,'invoices').view)


def invoice_workspace(filters,user, *, preview_only=False):
    from SIERRA_HEALTHCARE.app.modules.invoices.queries import invoice_line_list_statement
    from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice,InvoiceLine as L
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder
    base=invoice_line_list_statement(user,filters)
    if preview_only:
        selected_id=request.args.get('selected_invoice',type=int)
        if selected_id is None or not 0 < selected_id <= 9223372036854775807:
            abort(404)
        base=base.where(L.invoice_id==selected_id)
    source=base.with_only_columns(L.id,L.invoice_id,L.effective_value.label("line_value"),L.effective_qty.label("invoice_qty"),OperationsOrder.external_po_number.label('po'),L.hospital_store_snapshot.label('hospital'),L.tender_snapshot.label('tender'),
        func.row_number().over(order_by=base._order_by_clauses).label('rank')).order_by(None).subquery()
    grouped=select(source.c.invoice_id,func.count().label('count'),func.sum(source.c.line_value).label('value'),func.sum(source.c.invoice_qty).label('quantity'),
        func.min(source.c.po).label('po'),func.count(func.distinct(source.c.po)).label('po_count'),func.min(source.c.hospital).label('hospital'),func.count(func.distinct(source.c.hospital)).label('destinations'),func.min(source.c.tender).label('tender'),func.count(func.distinct(source.c.tender)).label('tenders'),func.min(source.c.rank).label('rank')).group_by(source.c.invoice_id).subquery()
    stmt=select(Invoice.id,Invoice.invoice_number.label('number'),Invoice.receipt,Invoice.paid,Invoice.created_at,Invoice.updated_at,Invoice.payment_date,Invoice.asn_number,Invoice.gr_number,Invoice.sus_number,Invoice.remarks,Invoice.status,*[c for c in grouped.c if c.key!='invoice_id']).join(grouped,grouped.c.invoice_id==Invoice.id).order_by(grouped.c.rank)
    if not preview_only:
        from .queue_sort import chronological
        stmt = chronological(stmt, Invoice.created_at, Invoice.id)
    cards=Page([],1,10,0) if preview_only else _page(stmt,'invoice_page')
    selected_id=request.args.get('selected_invoice',type=int)
    selected=db.session.execute(stmt.where(Invoice.id==selected_id)).mappings().first() if selected_id else None
    if preview_only and selected is None: abort(404)
    lines=_page(base.where(L.invoice_id==selected['id']),'invoice_item_page',total=selected['count'],scalar=True) if selected else Page([],1,10,0)
    counts={}
    if not preview_only:
        counts=db.session.execute(select(func.count().label('total'),func.count().filter(Invoice.receipt.is_(True)).label('gr'),func.count().filter(Invoice.paid.is_(True)).label('paid'),func.count().filter(Invoice.receipt.is_(False)).label('pending')).select_from(Invoice).join(grouped,grouped.c.invoice_id==Invoice.id)).mappings().one()
    return dict(cards=cards,selected=selected,lines=lines,counts=counts)
