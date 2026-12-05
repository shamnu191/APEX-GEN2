"""Authorized, server-paged delivery documents and independent progress views."""
from collections import defaultdict
from math import ceil
from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.orm import joinedload
from apex_runtime.business_dates import actual
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.timezone import format_business_datetime
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine, OperationsBooking, OperationsBookingHeader
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine, InvoiceWorkflow
from SIERRA_HEALTHCARE.app.modules.invoices.manual import _line_statement, _options
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut
from .models import DeliveryNote, DeliveryNoteLine, DeliveryNoteHistory, DeliveryNotePOLink, DeliveryNotePOLinkCoverage, DeliveryNotePOLinkPhysical
from .services import authorize_notes, permissions, visible_statement, load_note, DeliveryNoteError, text_value, integer, _fingerprint

DELIVERY_LABELS = {'PENDING_DELIVERY':'Pending Delivery','PARTIALLY_DELIVERED':'Partially Delivered','DELIVERED':'Delivered','CANCELLED':'Cancelled'}
PO_LABELS = {'AWAITING_PO':'Awaiting PO','PO_AVAILABLE':'PO Available','NO_PO_REQUIRED':'No PO'}
INVOICE_LABELS = {'PENDING_INVOICE':'Pending Invoice','PARTIALLY_INVOICED':'Partially Invoiced','INVOICED':'Invoiced'}


def status_projection(note_ids=None):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryReconciliationPhysical,DeliveryReconciliationCoverage,DeliveryPhysical
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import coverage_rows_subquery, physical_quantities_subquery, note_outstanding_commitments_subquery, active_reconciliation_ids
    scoped_lines = select(DeliveryNoteLine.id).where(DeliveryNoteLine.delivery_note_id.in_(note_ids)) if note_ids is not None else None
    scoped_transfer_lines = select(DeliveryPhysical.transfer_out_line_id).where(DeliveryPhysical.delivery_note_id.in_(note_ids)) if note_ids is not None else None
    scoped_physical = select(DeliveryPhysical.id).where(DeliveryPhysical.delivery_note_id.in_(note_ids)) if note_ids is not None else None
    coverage = coverage_rows_subquery('dn_queue_coverage_rows', note_line_ids=scoped_lines)
    per_line = select(coverage.c.delivery_note_line_id, func.sum(coverage.c.covered_qty).label('qty')).where(
        coverage.c.delivery_note_line_id.is_not(None)).group_by(coverage.c.delivery_note_line_id).subquery('dn_queue_coverage')
    quantities = select(DeliveryNoteLine.delivery_note_id, func.count(DeliveryNoteLine.id).label('item_count'),
        func.sum(DeliveryNoteLine.effective_qty).label('total_qty'),
        func.sum(func.least(DeliveryNoteLine.effective_qty, func.coalesce(per_line.c.qty, 0))).label('delivered_qty'))\
        .outerjoin(per_line, per_line.c.delivery_note_line_id == DeliveryNoteLine.id)
    if note_ids is not None: quantities = quantities.where(DeliveryNoteLine.delivery_note_id.in_(note_ids))
    quantities = quantities.group_by(DeliveryNoteLine.delivery_note_id).subquery('dn_queue_quantities')
    physical = physical_quantities_subquery('dn_queue_physical', transfer_line_ids=scoped_transfer_lines)
    assigned = select(DeliveryReconciliationPhysical.delivery_physical_id,
        func.sum(DeliveryReconciliationPhysical.physical_qty).label('qty')).where(DeliveryReconciliationPhysical.reconciliation_id.in_(active_reconciliation_ids()))
    if scoped_physical is not None: assigned = assigned.where(DeliveryReconciliationPhysical.delivery_physical_id.in_(scoped_physical))
    assigned = assigned.group_by(DeliveryReconciliationPhysical.delivery_physical_id).subquery('dn_queue_assigned')
    pool = select(physical.c.delivery_note_id, func.sum(physical.c.net_qty).label('physical_qty'),
        func.sum(func.least(physical.c.net_qty, func.coalesce(assigned.c.qty, 0))).label('assigned_qty'),
        func.sum(func.greatest(0, physical.c.net_qty-func.coalesce(assigned.c.qty, 0))).label('uninvoiced_qty'))\
        .outerjoin(assigned, assigned.c.delivery_physical_id == physical.c.physical_id)
    if note_ids is not None: pool = pool.where(physical.c.delivery_note_id.in_(note_ids))
    pool = pool.group_by(physical.c.delivery_note_id).subquery('dn_queue_pool')
    total = func.coalesce(quantities.c.total_qty, 0); delivered = func.coalesce(quantities.c.delivered_qty, 0)
    physical_qty = func.coalesce(pool.c.physical_qty, 0); assigned_qty = func.coalesce(pool.c.assigned_qty, 0)
    free = func.coalesce(pool.c.uninvoiced_qty, 0); pending = func.greatest(0, total-delivered)
    commitments = note_outstanding_commitments_subquery('dn_queue_original_commitments', note_ids=note_ids)
    outstanding = func.coalesce(commitments.c.outstanding_commitment_qty, 0)
    invoice_po=exists(select(DeliveryReconciliationPhysical.id).join(DeliveryPhysical,DeliveryPhysical.id == DeliveryReconciliationPhysical.delivery_physical_id)
        .join(DeliveryReconciliationCoverage,DeliveryReconciliationCoverage.reconciliation_id == DeliveryReconciliationPhysical.reconciliation_id)
        .join(InvoiceLine,InvoiceLine.id == DeliveryReconciliationCoverage.invoice_line_id).where(DeliveryPhysical.delivery_note_id == DeliveryNote.id,InvoiceLine.operations_order_id.is_not(None),DeliveryReconciliationPhysical.reconciliation_id.in_(active_reconciliation_ids())))
    po = or_(DeliveryNote.operations_order_id.is_not(None), exists(select(DeliveryNotePOLink.id).where(DeliveryNotePOLink.delivery_note_id == DeliveryNote.id)),invoice_po)
    # A genuine Direct Customers invoice settles its linked physical delivery
    # without inventing a PO. An unconnected note still awaits a PO as before.
    no_po_required=exists(select(DeliveryReconciliationPhysical.id)
        .join(DeliveryPhysical,DeliveryPhysical.id == DeliveryReconciliationPhysical.delivery_physical_id)
        .join(DeliveryReconciliationCoverage,DeliveryReconciliationCoverage.reconciliation_id == DeliveryReconciliationPhysical.reconciliation_id)
        .join(InvoiceLine,InvoiceLine.id == DeliveryReconciliationCoverage.invoice_line_id)
        .join(InvoiceWorkflow,InvoiceWorkflow.invoice_id == InvoiceLine.invoice_id).where(
            DeliveryPhysical.delivery_note_id == DeliveryNote.id,
            InvoiceLine.operations_order_id.is_(None),InvoiceLine.operations_order_line_id.is_(None),
            InvoiceWorkflow.resolved_operation_type == 'direct_customers',DeliveryReconciliationPhysical.reconciliation_id.in_(active_reconciliation_ids())))
    delivery_status = case((DeliveryNote.status == 'CANCELLED','CANCELLED'),(delivered == 0,'PENDING_DELIVERY'),(pending > 0,'PARTIALLY_DELIVERED'),else_='DELIVERED')
    invoice_status = case((assigned_qty == 0,'PENDING_INVOICE'),(or_(free > 0,outstanding > 0),'PARTIALLY_INVOICED'),else_='INVOICED')
    statement = select(DeliveryNote.id.label('note_id'), func.coalesce(quantities.c.item_count,0).label('item_count'),total.label('total_qty'),
        delivered.label('delivered_qty'),pending.label('pending_qty'),physical_qty.label('physical_qty'),assigned_qty.label('assigned_physical_qty'),free.label('uninvoiced_physical_qty'),
        outstanding.label('outstanding_commitment_qty'),
        delivery_status.label('delivery_status'),case((po,'PO_AVAILABLE'),(no_po_required,'NO_PO_REQUIRED'),else_='AWAITING_PO').label('po_status'),invoice_status.label('invoice_status'),
        and_(DeliveryNote.status == 'ACTIVE', or_(po,no_po_required), pending == 0, physical_qty > 0, free == 0, outstanding == 0).label('fully_reconciled'))\
        .outerjoin(quantities,quantities.c.delivery_note_id == DeliveryNote.id).outerjoin(pool,pool.c.delivery_note_id == DeliveryNote.id)\
        .outerjoin(commitments,commitments.c.note_id == DeliveryNote.id)
    if note_ids is not None: statement = statement.where(DeliveryNote.id.in_(note_ids))
    return statement.subquery('dn_queue_status')


def filtered_statement(user, filters, note_ids=None):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import active_reconciliation_ids
    authorize_notes(user)
    projection = status_projection(note_ids=note_ids)
    stmt = visible_statement(user).add_columns(*[c for c in projection.c if c.key != 'note_id']).join(projection,projection.c.note_id == DeliveryNote.id)
    query = text_value(filters.get('q'),'Search',200)
    if query:
        pattern = '%' + query.replace('\\','\\\\').replace('%','\\%').replace('_','\\_') + '%'
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryPhysical,DeliveryShipment,DeliveryReconciliationPhysical,DeliveryReconciliationCoverage
        item_match = exists(select(DeliveryNoteLine.id).where(DeliveryNoteLine.delivery_note_id == DeliveryNote.id,
            or_(DeliveryNoteLine.item_code_snapshot.ilike(pattern),DeliveryNoteLine.item_name_snapshot.ilike(pattern),DeliveryNoteLine.line_ref.ilike(pattern))))
        po_match = exists(select(OperationsOrder.id).where(OperationsOrder.id == DeliveryNote.operations_order_id,OperationsOrder.external_po_number.ilike(pattern)))
        linked_po = exists(select(DeliveryNotePOLink.id).join(OperationsOrder,OperationsOrder.id == DeliveryNotePOLink.operations_order_id).where(
            DeliveryNotePOLink.delivery_note_id == DeliveryNote.id,OperationsOrder.external_po_number.ilike(pattern)))
        transfer_match = exists(select(DeliveryPhysical.id).join(DeliveryShipment,DeliveryShipment.id == DeliveryPhysical.shipment_id)
            .join(TransferOut,TransferOut.id == DeliveryShipment.transfer_out_id).where(DeliveryPhysical.delivery_note_id == DeliveryNote.id,TransferOut.transfer_ref.ilike(pattern)))
        invoice_match = exists(select(DeliveryPhysical.id).join(DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.delivery_physical_id == DeliveryPhysical.id)
            .join(DeliveryReconciliationCoverage,DeliveryReconciliationCoverage.reconciliation_id == DeliveryReconciliationPhysical.reconciliation_id)
            .join(InvoiceLine,InvoiceLine.id == DeliveryReconciliationCoverage.invoice_line_id).join(Invoice,Invoice.id == InvoiceLine.invoice_id)
            .where(DeliveryPhysical.delivery_note_id == DeliveryNote.id,Invoice.invoice_number.ilike(pattern),DeliveryReconciliationPhysical.reconciliation_id.in_(active_reconciliation_ids())))
        stmt = stmt.where(or_(*[col.ilike(pattern) for col in (DeliveryNote.note_ref,DeliveryNote.customer_name,DeliveryNote.area,DeliveryNote.destination,DeliveryNote.remarks)],
            item_match,po_match,linked_po,transfer_match,invoice_match))
    for key, labels in (('delivery_status',DELIVERY_LABELS),('po_status',PO_LABELS),('invoice_status',INVOICE_LABELS)):
        value = filters.get(key)
        if value:
            if value not in labels: raise DeliveryNoteError('Choose a valid Delivery Note status.')
            stmt = stmt.where(projection.c[key] == value)
    if filters.get('fully_reconciled') == '1': stmt = stmt.where(projection.c.fully_reconciled)
    for key in ('customer_name','area'):
        value = text_value(filters.get(key),key.replace('_',' ').title(),300)
        if value: stmt = stmt.where(getattr(DeliveryNote,key).ilike('%'+value+'%'))
    for key, op in (('date_from',DeliveryNote.note_date.__ge__),('date_to',DeliveryNote.note_date.__le__)):
        if filters.get(key):
            try: when = actual(filters[key],key.replace('_',' ').title())
            except ValueError as exc: raise DeliveryNoteError(str(exc)) from None
            stmt = stmt.where(op(when))
    if filters.get('date_from') and filters.get('date_to') and actual(filters['date_from'],'From date') > actual(filters['date_to'],'To date'):
        raise DeliveryNoteError('The date range must end on or after its start.')
    sort = filters.get('sort') or 'newest'
    if sort not in ('newest','oldest'): raise DeliveryNoteError('Choose Newest First or Oldest First.')
    return stmt.order_by(DeliveryNote.id.asc() if sort == 'oldest' else DeliveryNote.id.desc())


def _card(row):
    note = row[0]; data = dict(row._mapping); data.pop('DeliveryNote',None)
    result = {'id':str(note.id),'note_ref':note.note_ref,'note_date':note.note_date.isoformat(),'customer_name':note.customer_name,
        'area':note.area,'destination':note.destination,'po_mode':note.po_mode,'status':note.status,'version':note.version,
        'operations_order_id':str(note.operations_order_id) if note.operations_order_id else None,'remarks':note.remarks or '',
        'created_at':note.created_at.isoformat(),**{key:(str(value) if key.endswith('_qty') else value) for key,value in data.items()}}
    result['delivery_label'] = DELIVERY_LABELS[result['delivery_status']]; result['po_label'] = PO_LABELS[result['po_status']]
    result['invoice_label'] = INVOICE_LABELS[result['invoice_status']]
    result['overall_label'] = 'Cancelled' if note.status == 'CANCELLED' else 'Fully Reconciled' if result['fully_reconciled'] else result['delivery_label']
    return result


def list_data(user, filters):
    stmt = filtered_statement(user,filters)
    try: page = max(1,int(filters.get('page') or 1)); per_page = min(100,max(1,int(filters.get('per_page') or 10)))
    except (ValueError,TypeError): raise DeliveryNoteError('Page and items per page must be whole numbers.') from None
    total = db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    pages = max(1,ceil(total/per_page)); page = page if page <= pages else 1
    items = [_card(row) for row in db.session.execute(stmt.limit(per_page).offset((page-1)*per_page))]
    aggregate = stmt.order_by(None).subquery('dn_filtered_summary')
    summary = db.session.execute(select(func.count().label('notes'),func.coalesce(func.sum(aggregate.c.total_qty),0).label('document_qty'),
        func.coalesce(func.sum(aggregate.c.pending_qty),0).label('pending_qty'),func.coalesce(func.sum(aggregate.c.uninvoiced_physical_qty),0).label('uninvoiced_physical_qty'),
        func.count().filter(aggregate.c.po_status == 'AWAITING_PO').label('awaiting_po'),func.count().filter(aggregate.c.fully_reconciled).label('fully_reconciled')).select_from(aggregate)).mappings().one()
    return {'results':items,'page':page,'per_page':per_page,'pages':pages,'total':total,
        'summary':{key:str(value) if key.endswith('_qty') else value for key,value in summary.items()}}


def detail(user, note_id):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import note_line_coverage,note_progress,invoice_coverage_by_association
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryReconciliation,DeliveryReconciliationPhysical,DeliveryReconciliationCoverage,DeliveryPhysical,DeliveryArrangement,DeliveryShipment,DeliveryCoverage
    note,lines = load_note(user,note_id)
    row = db.session.execute(filtered_statement(user,{}).where(DeliveryNote.id == note.id)).one()
    result = _card(row); coverage = note_line_coverage(line.id for line in lines); progress = note_progress([note.id])[note.id]
    result.update({key:str(value) if key.endswith('_qty') else value for key,value in progress.items()})
    result['source_booking_header_id'] = str(note.source_booking_header_id) if note.source_booking_header_id else None
    result['po_number'] = note.order.external_po_number if note.order else None
    result['po_references'] = po_references(note.id)
    result['lines'] = [{'id':str(line.id),'line_ref':line.line_ref,'item_id':str(line.item_id),'item_code':line.item_code_snapshot,
        'item_name':line.item_name_snapshot,'operations_line_id':str(line.operations_order_line_id) if line.operations_order_line_id else None,
        'line_number':line.operations_line.line_number if line.operations_line else None,
        'issued_qty':str(line.issued_qty),'amendment_qty_delta':str(line.amendment_qty_delta),'cancelled_qty':str(line.cancelled_qty),
        'effective_qty':str(line.effective_qty),'delivered_qty':str(min(line.effective_qty,coverage.get(line.id,0))),
        'pending_qty':str(max(0,line.effective_qty-coverage.get(line.id,0)))} for line in lines]
    result['physical_rows'] = physical_sources(user,[note.id])
    result['po_connections'] = []
    links = list(db.session.scalars(select(DeliveryNotePOLink).where(DeliveryNotePOLink.delivery_note_id == note.id).options(joinedload(DeliveryNotePOLink.order)).order_by(DeliveryNotePOLink.id)))
    link_ids = [link.id for link in links]; targets = defaultdict(list); sources = defaultdict(list)
    for line,po_line,item in db.session.execute(select(DeliveryNotePOLinkCoverage,OperationsOrderLine,Item).join(OperationsOrderLine,OperationsOrderLine.id == DeliveryNotePOLinkCoverage.operations_order_line_id)
        .join(Item,Item.id == OperationsOrderLine.item_id).where(DeliveryNotePOLinkCoverage.link_id.in_(link_ids))):
        targets[line.link_id].append({'id':str(line.id),'operations_line_id':str(po_line.id),'line_number':po_line.line_number,'item_name':item.item_name,'covered_qty':str(line.covered_qty)})
    for row in db.session.scalars(select(DeliveryNotePOLinkPhysical).where(DeliveryNotePOLinkPhysical.link_id.in_(link_ids))):
        sources[row.link_id].append({'id':str(row.id),'delivery_physical_id':str(row.delivery_physical_id),'physical_qty':str(row.physical_qty)})
    for link in links:
        result['po_connections'].append({'id':str(link.id),'reference':link.link_ref,'po_number':link.order.external_po_number,'operations_order_id':str(link.operations_order_id),
            'method':link.method,'remarks':link.remarks,'created_at':link.created_at.isoformat(),'targets':targets[link.id],'sources':sources[link.id]})
    recon_ids = select(DeliveryReconciliationPhysical.reconciliation_id).join(DeliveryPhysical,DeliveryPhysical.id == DeliveryReconciliationPhysical.delivery_physical_id).where(DeliveryPhysical.delivery_note_id == note.id)
    connection_line_ids=list(db.session.scalars(select(DeliveryReconciliationCoverage.invoice_line_id).where(DeliveryReconciliationCoverage.reconciliation_id.in_(recon_ids)).distinct()))
    unused_direct,active_connection_values=invoice_coverage_by_association(connection_line_ids)
    result['invoice_connections'] = []; result['historical_invoice_connections'] = []
    for connection in db.session.scalars(select(DeliveryReconciliation).where(DeliveryReconciliation.id.in_(recon_ids)).order_by(DeliveryReconciliation.id)):
        target_rows = list(db.session.execute(select(DeliveryReconciliationCoverage,InvoiceLine,Invoice).join(InvoiceLine,InvoiceLine.id == DeliveryReconciliationCoverage.invoice_line_id)
            .join(Invoice,Invoice.id == InvoiceLine.invoice_id).where(DeliveryReconciliationCoverage.reconciliation_id == connection.id)))
        connection_data={'id':str(connection.id),'reference':connection.reconciliation_ref,'method':connection.method,'remarks':connection.reason,
            'created_at':connection.created_at.isoformat(),'targets':[{'id':str(t.id),'invoice_line_id':str(l.id),'invoice_id':str(i.id),'invoice_number':i.invoice_number,
                'covered_qty':str(active_connection_values.get(t.id,0) if connection.revoked_correction_id is None else t.covered_qty),'recorded_covered_qty':str(t.covered_qty),
                'item_name':l.item.item_name,'item_code':l.item.item_code,'operations_order_id':str(l.operations_order_id) if l.operations_order_id else None,'po_number':l.operations_line.order.external_po_number if l.operations_line else None} for t,l,i in target_rows],
            'active':connection.revoked_correction_id is None,'revoked_correction_id':str(connection.revoked_correction_id) if connection.revoked_correction_id else None}
        result['historical_invoice_connections'].append(connection_data)
        if connection.revoked_correction_id is None:result['invoice_connections'].append(connection_data)
    result['history'] = [{'id':str(h.id),'reference':h.history_ref,'action':h.action,'reason':h.reason,'actor':h.actor_name,'created_at':h.created_at.isoformat(),
        'before':h.previous_values,'after':h.new_values} for h in db.session.scalars(select(DeliveryNoteHistory).where(DeliveryNoteHistory.delivery_note_id == note.id).order_by(DeliveryNoteHistory.id.desc()))]
    rights = permissions(user); active = note.status == 'ACTIVE'; free = int(progress['uninvoiced_physical_qty']) > 0
    arrangements=list(db.session.execute(select(DeliveryArrangement.id,DeliveryArrangement.arrangement_ref).join(DeliveryShipment,DeliveryShipment.arrangement_id == DeliveryArrangement.id)
        .join(DeliveryCoverage,DeliveryCoverage.shipment_id == DeliveryShipment.id).join(DeliveryNoteLine,DeliveryNoteLine.id == DeliveryCoverage.delivery_note_line_id)
        .join(TransferOut,TransferOut.id == DeliveryShipment.transfer_out_id).where(DeliveryNoteLine.delivery_note_id == note.id,
            DeliveryArrangement.method == 'REPLACEMENT',TransferOut.status == 'Confirmed').distinct().order_by(DeliveryArrangement.id)))
    result['replacement_arrangements']=[{'id':str(identity),'reference':reference} for identity,reference in arrangements]
    result['actions'] = {'prepare_transfer':active and rights['transfer'] and (progress['pending_qty'] > 0 or bool(arrangements)),
        'amend':active and rights['edit'],'cancel':active and rights['edit'] and progress['pending_qty'] > 0,
        'connect_po':active and note.po_mode == 'WITHOUT_PO' and rights['reconcile'] and any(int(row['po_available_qty']) > 0 for row in result['physical_rows']),
        'connect_invoice':active and rights['reconcile'] and rights['invoice_view'] and free,'convert_invoice':active and rights['reconcile'] and rights['invoice_create'] and free,
        'download_pdf':rights['export'],'manage_connections':rights['reconcile'] and rights['invoice_view'] and bool(result['physical_rows'])}
    result['connection_scope']='DELIVERY_NOTE'
    return result


def orders(user, query=''):
    authorize_notes(user)
    line_ids = _line_statement(user).with_only_columns(OperationsOrderLine.operations_order_id).order_by(None)
    stmt = select(OperationsOrder.id,OperationsOrder.external_po_number).where(OperationsOrder.id.in_(line_ids)).order_by(OperationsOrder.id.desc())
    query = text_value(query,'PO search',200)
    if query: stmt = stmt.where(OperationsOrder.external_po_number.ilike('%'+query+'%'))
    return [{'id':str(identity),'text':number} for identity,number in db.session.execute(stmt.limit(50))]


def order_lines(user, order_id, booking_header_id=None):
    authorize_notes(user)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import unbilled_note_commitments_by_line_ids
    rows = list(db.session.scalars(_line_statement(user).where(OperationsOrderLine.operations_order_id == order_id).options(*_options()).order_by(OperationsOrderLine.id)))
    tracking = tracking_quantity_snapshots_by_line_ids(line.id for line in rows)
    commitments = unbilled_note_commitments_by_line_ids(line.id for line in rows)
    bookings = list(db.session.execute(select(OperationsBookingHeader.id,OperationsBookingHeader.booking_ref).where(OperationsBookingHeader.operations_order_id == order_id).order_by(OperationsBookingHeader.id.desc())))
    caps = None
    if booking_header_id:
        bid = integer(booking_header_id,'Booking ID')
        if bid not in {b.id for b in bookings}: raise DeliveryNoteError('Choose a booking from the selected Sales PO.')
        caps = defaultdict(int)
        for lid,qty in db.session.execute(select(OperationsBooking.operations_entry_id,func.sum(OperationsBooking.booked_qty)).where(OperationsBooking.booking_header_id == bid,OperationsBooking.status == 'AWAITING_DELIVERY').group_by(OperationsBooking.operations_entry_id)): caps[lid] += int(qty)
        for lid,qty in db.session.execute(select(DeliveryNoteLine.operations_order_line_id,func.sum(DeliveryNoteLine.effective_qty)).join(DeliveryNote).where(DeliveryNote.source_booking_header_id == bid,DeliveryNote.status == 'ACTIVE').group_by(DeliveryNoteLine.operations_order_line_id)): caps[lid] -= int(qty)
    result = []
    for line in rows:
        context = {'item_id':str(line.item_id),'item_code':line.item.item_code,'item_name':line.item.item_name,'operations_line_id':str(line.id),
            'po_number':line.order.external_po_number,'line_number':line.line_number,'customer_name':line.facility_name or line.hospital}
        result.append({**context,'remaining_qty':str(tracking[line.id].remaining_qty),'available_qty':str(max(0,caps[line.id] if caps is not None else tracking[line.id].remaining_qty-commitments.get(line.id,0))),
            'area':line.area or '', 'destination':line.delivery_location or line.facility_name or line.hospital or '',
            'nupco_code':line.item.nupco_code,'source_fingerprint':_fingerprint(context)})
    return {'results':result,'bookings':[{'id':str(b.id),'reference':b.booking_ref} for b in bookings]}


def items(user, query='', page=1):
    authorize_notes(user)
    query = text_value(query,'Item search',200)
    stmt = select(Item).where(Item.is_active.is_(True),item_cost_visibility_predicate(user))
    if query: stmt = stmt.where(or_(Item.item_name.ilike('%'+query+'%'),Item.item_code.ilike('%'+query+'%'),Item.nupco_code.ilike('%'+query+'%')))
    try: page = max(1,int(page))
    except (ValueError,TypeError): raise DeliveryNoteError('Invalid item page.') from None
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery()))
    return {'results':[{'item_id':str(item.id),'item_name':item.item_name,'item_code':item.item_code,'nupco_code':item.nupco_code} for item in db.session.scalars(stmt.order_by(Item.item_name,Item.id).limit(25).offset((page-1)*25))],
        'page':page,'pages':max(1,ceil(total/25)),'total':total}


def customers(user, query=''):
    authorize_notes(user)
    query = text_value(query,'Customer search',200)
    notes = visible_statement(user).with_only_columns(DeliveryNote.customer_name,DeliveryNote.area,DeliveryNote.destination).where(DeliveryNote.customer_name.ilike('%'+query+'%')).distinct().limit(30)
    existing = [dict(customer_name=name,area=area,destination=destination) for name,area,destination in db.session.execute(notes)]
    po = _line_statement(user).where(or_(OperationsOrderLine.facility_name.ilike('%'+query+'%'),OperationsOrderLine.hospital.ilike('%'+query+'%'))).options(*_options()).limit(40)
    for line in db.session.scalars(po):
        name = line.facility_name or line.hospital
        row = dict(customer_name=name,area=line.area or '',destination=line.delivery_location or name)
        if name and row not in existing: existing.append(row)
    return existing[:50]


def invoice_candidates(user, query=''):
    authorize_notes(user,reconcile=True)
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _base_register
    register = _base_register(user)
    stmt = select(register.c.id,register.c.invoice_number,register.c.facility).where(register.c.status == 'ACTIVE')
    query = text_value(query,'Invoice search',200)
    if query: stmt = stmt.where(or_(register.c.invoice_number.ilike('%'+query+'%'),register.c.facility.ilike('%'+query+'%')))
    return [{'id':str(identity),'invoice_number':number,'customer_name':customer} for identity,number,customer in db.session.execute(stmt.order_by(register.c.id.desc()).limit(50))]


def invoice_lines(user, invoice_id):
    authorize_notes(user,reconcile=True)
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_coverage_by_line_ids
    invoice,workflow = _load_invoice(user,invoice_id,active=True)
    rows = list(db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == invoice.id).options(joinedload(InvoiceLine.item),joinedload(InvoiceLine.operations_line))))
    coverage = invoice_coverage_by_line_ids(line.id for line in rows)
    return [{'invoice_line_id':str(line.id),'invoice_id':str(invoice.id),'invoice_number':invoice.invoice_number,'operations_line_id':str(line.operations_order_line_id) if line.operations_order_line_id else None,
        'item_id':str(line.item_id),'item_name':line.item.item_name,'item_code':line.item.item_code,'invoice_qty':str(line.effective_qty),
        'covered_qty':str(coverage.get(line.id,0)),'available_qty':str(max(0,line.effective_qty-coverage.get(line.id,0)))} for line in rows if line.effective_qty > 0]


def physical_sources(user,note_ids):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import note_physical_rows,note_po_physical_used_by_ids
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryArrangement
    rows=note_physical_rows(user,note_ids)
    identities=[int(row['delivery_physical_id']) for row in rows]
    used=note_po_physical_used_by_ids(identities)
    arrangement_ids={int(row['arrangement_id']) for row in rows}
    arrangements=dict(db.session.execute(select(DeliveryArrangement.id,DeliveryArrangement.arrangement_ref).where(DeliveryArrangement.id.in_(arrangement_ids))).all())
    for row in rows:
        row['po_available_qty']=str(max(0,int(row['net_qty'])-used.get(int(row['delivery_physical_id']),0)))
        row['arrangement_ref']=arrangements[int(row['arrangement_id'])]
    return rows


def po_references(note_id):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import active_reconciliation_ids
    from sqlalchemy import union_all
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryReconciliationPhysical,DeliveryReconciliationCoverage,DeliveryPhysical
    direct=select(DeliveryNote.operations_order_id.label('po_id')).where(DeliveryNote.id == note_id,DeliveryNote.operations_order_id.is_not(None))
    linked=select(DeliveryNotePOLink.operations_order_id.label('po_id')).where(DeliveryNotePOLink.delivery_note_id == note_id)
    invoiced=select(InvoiceLine.operations_order_id.label('po_id')).join(DeliveryReconciliationCoverage,DeliveryReconciliationCoverage.invoice_line_id == InvoiceLine.id)
    invoiced=invoiced.join(DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.reconciliation_id == DeliveryReconciliationCoverage.reconciliation_id)\
        .join(DeliveryPhysical,DeliveryPhysical.id == DeliveryReconciliationPhysical.delivery_physical_id).where(DeliveryPhysical.delivery_note_id == note_id,DeliveryReconciliationPhysical.reconciliation_id.in_(active_reconciliation_ids()))
    paths=union_all(direct,linked,invoiced).subquery('dn_real_po_paths')
    return [{'id':str(identity),'reference':number} for identity,number in db.session.execute(select(OperationsOrder.id,OperationsOrder.external_po_number)
        .where(OperationsOrder.id.in_(select(paths.c.po_id))).order_by(OperationsOrder.id))]


def listing_state(user, note_id, filters):
    """Return the changed authorized card without replacing the current page."""
    identities = (int(note_id),)
    row = db.session.execute(filtered_statement(user, {}, note_ids=identities)).one_or_none()
    if row is None:
        raise DeliveryNoteError('Delivery Note was not found in your authorized workspace and scope.')
    matched = db.session.scalar(filtered_statement(user, filters or {}, note_ids=identities)
        .with_only_columns(DeliveryNote.id).order_by(None).limit(1))
    return {'matches': matched is not None, 'card': _card(row)}


def listing_aggregate_state(user, note_ids, filters):
    """Aggregate only affected notes, using the list's actual filter rules."""
    aggregate = filtered_statement(user, filters or {}, note_ids=note_ids).order_by(None).subquery('dn_mutation_summary')
    summary = db.session.execute(select(func.count().label('notes'),
        func.coalesce(func.sum(aggregate.c.total_qty), 0).label('document_qty'),
        func.coalesce(func.sum(aggregate.c.pending_qty), 0).label('pending_qty'),
        func.coalesce(func.sum(aggregate.c.uninvoiced_physical_qty), 0).label('uninvoiced_physical_qty'),
        func.count().filter(aggregate.c.po_status == 'AWAITING_PO').label('awaiting_po'),
        func.count().filter(aggregate.c.fully_reconciled).label('fully_reconciled')).select_from(aggregate)).mappings().one()
    return {'total': int(summary['notes']),
        'summary': {key: str(value) if key.endswith('_qty') else value for key, value in summary.items()}}
