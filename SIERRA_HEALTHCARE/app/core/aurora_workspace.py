"""Read-only, scoped card projections; transaction and spreadsheet services are unchanged."""
from flask import abort, request, url_for
from sqlalchemy import select, func, case
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.pagination import Page, paginate


def workspace_url(**changes):
    args = request.args.to_dict(flat=False)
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
    from SIERRA_HEALTHCARE.app.modules.operations.queries import operations_line_statement, tracking_remaining_qty_expression
    from SIERRA_HEALTHCARE.app.modules.operations.line_ordering import po_line_ordering
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine as L
    from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import attach_stock_availability, available_by_item_statement
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_operations_line_predicate
    base=operations_line_statement(state, user=user)
    if preview_only:
        selected_id=request.args.get('po_id', type=int)
        if selected_id is None or not 0 < selected_id <= 9223372036854775807:
            abort(404)
        # The existing permission/area/filter predicate stays in this statement.
        base=base.where(L.operations_order_id==selected_id)
    # Rank each visible line using the existing committed sort, then group its PO.
    source=base.with_only_columns(L.id.label('line_id'),L.operations_order_id.label('order_id'),L.item_id,L.line_type,
        L.hospital,L.delivery_location,L.area,L.type,OperationsOrder.is_closed,OperationsOrder.po_status,POType.name.label("po_type"),
        tracking_remaining_qty_expression().label('remaining'),
        delivery_cost_operations_line_predicate().label('cost_only'),
        func.row_number().over(order_by=base._order_by_clauses).label('rank')).order_by(None).subquery()
    grouped=select(source.c.order_id,func.count().label('count'),func.sum(source.c.remaining).label('remaining'),
        func.min(source.c.hospital).label('hospital'),func.count(func.distinct(source.c.hospital)).label('destinations'),
        func.min(source.c.delivery_location).label('location'),func.count(func.distinct(source.c.delivery_location)).label('locations'),
        func.min(source.c.area).label('area'),func.min(source.c.type).label('delivery_type'),
        func.min(source.c.po_type).label('po_type'),func.count(func.distinct(source.c.po_type)).label('po_types'),
        func.max(case((source.c.remaining>0,1),else_=0)).label('has_open'),func.min(source.c.rank).label('rank')).group_by(source.c.order_id).subquery()
    stmt=select(OperationsOrder.id,OperationsOrder.external_po_number.label('number'),OperationsOrder.po_date,
        OperationsOrder.created_at,OperationsOrder.updated_at,OperationsOrder.is_closed,OperationsOrder.po_status,*[c for c in grouped.c if c.key!='order_id']).join(grouped,grouped.c.order_id==OperationsOrder.id).order_by(grouped.c.rank)
    if not preview_only:
        from .queue_sort import chronological
        stmt = chronological(stmt, OperationsOrder.created_at, OperationsOrder.id)
    cards=Page([],1,10,0) if preview_only else _page(stmt,'po_page',total=summary['po_count'])
    selected_id=request.args.get('po_id',type=int)
    selected=db.session.execute(stmt.where(OperationsOrder.id==selected_id)).mappings().first() if selected_id else None
    if preview_only and selected is None: abort(404)
    # Corrected metadata is projected once for the authorized PO lines behind
    # this queue page and selected record. Search still controls membership and
    # Matching Item Lines; it does not substitute a random matching line's data
    # for the PO's canonical Facility Name, Delivery Mode or Schedule Date.
    from SIERRA_HEALTHCARE.app.modules.operations.card_presentation import metadata_for_orders, summarize_po_lines
    metadata = metadata_for_orders(
        [card['id'] for card in cards.items] + ([selected['id']] if selected else []), user)
    empty_metadata = summarize_po_lines(())
    cards = Page([dict(card, **metadata.get(card['id'], empty_metadata)) for card in cards.items],
                 cards.page, cards.per_page, cards.total)
    if selected is not None:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac import celiac_line_predicate
        selected = dict(selected, **metadata.get(selected['id'], empty_metadata))
        # Classify the canonical whole PO, not only the currently filtered item page.
        selected['is_celiac'] = db.session.scalar(select(L.id).where(
            L.operations_order_id == selected['id'], L.is_active.is_(True),
            celiac_line_predicate()).limit(1)) is not None
    # The PO queue retains its existing filter/sort; lines within its selected
    # preview always follow their canonical numeric PO Line Number.
    lines=_page(base.where(L.operations_order_id==selected['id']).order_by(None).order_by(*po_line_ordering()),'item_page',total=selected['count'],scalar=True,fallback='page') if selected else Page([],1,10,0)
    attach_stock_availability(lines.items)
    attention=opened=0
    if not preview_only:
        stock=available_by_item_statement(item_id_query=select(source.c.item_id).distinct()).subquery()
        attention=db.session.scalar(select(func.count(func.distinct(source.c.order_id))).select_from(source).outerjoin(stock,stock.c.item_id==source.c.item_id).where(
            source.c.is_closed.is_(False),source.c.po_status == 'Active',source.c.remaining>0,source.c.line_type=='NORMAL',source.c.cost_only.is_(False),source.c.item_id.is_not(None),func.coalesce(stock.c.available_qty,0)<source.c.remaining))
        opened=db.session.scalar(select(func.count()).select_from(grouped).join(OperationsOrder, OperationsOrder.id==grouped.c.order_id).where(grouped.c.has_open==1, OperationsOrder.is_closed.is_(False)))
    related=[]
    from SIERRA_HEALTHCARE.app.core.security import module_permissions
    if selected and module_permissions(user,'operations_delivery_request').view:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import operations_delivery_request_statement
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestLine, DELIVERY_REQUEST_STATUS_LABELS
        scoped_ids=select(source.c.line_id).where(source.c.order_id==selected['id'])
        related=[dict(r, status_label=DELIVERY_REQUEST_STATUS_LABELS.get(r.status,r.status.replace('_',' ').title())) for r in db.session.execute(operations_delivery_request_statement(user=user).where(DeliveryRequest.lines.any(DeliveryRequestLine.operations_entry_id.in_(scoped_ids))).with_only_columns(DeliveryRequest.id,DeliveryRequest.request_ref,DeliveryRequest.status).limit(10)).mappings()]
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.services import active_requested_qty_by_entry, active_request_links_by_entry
    line_ids=[line.id for line in lines.items]
    return dict(cards=cards,selected=selected,lines=lines,quantities={},requested=active_requested_qty_by_entry(line_ids),
        active_requests=active_request_links_by_entry(line_ids,user),open_orders=int(opened or 0),attention=int(attention or 0),requests=related,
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
