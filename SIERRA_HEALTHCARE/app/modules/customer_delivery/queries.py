"""Bounded canonical coverage projections shared by every delivery entry point."""
from collections import defaultdict
from SIERRA_HEALTHCARE.app.modules.delivery_notes.po_links import active_predicate as active_po_link
from ..transfer_out.stock_labels import FLAVOUR_ON, STOCK_NAME, STOCK_CODE, ItemFlavour
from ..items.flavours import stock_code, stock_name
from sqlalchemy import select, func, case, literal, union_all, and_, or_
from sqlalchemy.orm import aliased, joinedload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut, TransferOutLine, TransferOutReturn, TransferOutReturnLine
from SIERRA_HEALTHCARE.app.modules.inventory.balances import confirmed_return_qty_by_transfer_line_subquery
from .models import (DeliveryArrangement,DeliveryShipment,DeliveryCoverage,DeliveryPhysical,
    DeliveryReconciliation,DeliveryReconciliationPhysical,DeliveryReconciliationCoverage,
    DeliveryCoverageAdjustment,BookingInvoiceAllocation)


def active_reconciliation_ids():
    return select(DeliveryReconciliation.id).where(DeliveryReconciliation.revoked_correction_id.is_(None))



def physical_quantities_subquery(name='customer_physical_net',transfer_line_ids=None):
    returned=confirmed_return_qty_by_transfer_line_subquery(name+'_returned')
    if transfer_line_ids is not None:
        # Retain the canonical confirmed-return predicate while placing the
        # source restriction inside its GROUP BY, not around the resulting
        # register-wide aggregate.
        returned=returned.element.where(TransferOutReturnLine.transfer_out_line_id.in_(transfer_line_ids)).subquery(name+'_returned')
    previous=func.coalesce(func.sum(DeliveryPhysical.physical_qty).over(partition_by=DeliveryPhysical.transfer_out_line_id,
        order_by=DeliveryPhysical.id,rows=(None,-1)),0)
    raw=select(DeliveryPhysical.id.label('physical_id'),DeliveryPhysical.shipment_id,DeliveryPhysical.delivery_note_id,
        DeliveryPhysical.original_coverage_id,DeliveryPhysical.transfer_out_line_id,DeliveryPhysical.physical_qty,
        TransferOutLine.item_id,TransferOutLine.transfer_out_id,
        func.least(DeliveryPhysical.physical_qty,func.greatest(0,TransferOutLine.quantity-func.coalesce(returned.c.returned_qty,0)-previous)).label('net_qty'))\
        .join(TransferOutLine,TransferOutLine.id==DeliveryPhysical.transfer_out_line_id)\
        .join(TransferOut,TransferOut.id==TransferOutLine.transfer_out_id)\
        .outerjoin(returned,returned.c.transfer_out_line_id==TransferOutLine.id)\
        .where(TransferOut.status=='Confirmed')
    if transfer_line_ids is not None:raw=raw.where(DeliveryPhysical.transfer_out_line_id.in_(transfer_line_ids))
    return raw.subquery(name)


def reconciled_physical_subquery(name='customer_reconciled_physical',reconciliation_ids=None):
    physical_ids=select(DeliveryReconciliationPhysical.delivery_physical_id).where(DeliveryReconciliationPhysical.reconciliation_id.in_(reconciliation_ids)) if reconciliation_ids is not None else None
    transfer_ids=select(DeliveryPhysical.transfer_out_line_id).where(DeliveryPhysical.id.in_(physical_ids)) if physical_ids is not None else None
    physical=physical_quantities_subquery(name+'_physical',transfer_line_ids=transfer_ids)
    previous=func.coalesce(func.sum(DeliveryReconciliationPhysical.physical_qty).over(
        partition_by=DeliveryReconciliationPhysical.delivery_physical_id,order_by=DeliveryReconciliationPhysical.id,rows=(None,-1)),0)
    statement=select(DeliveryReconciliationPhysical.id.label('id'),DeliveryReconciliationPhysical.reconciliation_id,
        DeliveryReconciliationPhysical.delivery_physical_id.label('physical_id'),DeliveryReconciliationPhysical.physical_qty,
        physical.c.delivery_note_id,physical.c.item_id,physical.c.transfer_out_id,
        func.least(DeliveryReconciliationPhysical.physical_qty,func.greatest(0,physical.c.net_qty-previous)).label('net_qty'))\
        .join(physical,physical.c.physical_id==DeliveryReconciliationPhysical.delivery_physical_id)\
        .where(DeliveryReconciliationPhysical.reconciliation_id.in_(active_reconciliation_ids()))
    if physical_ids is not None:statement=statement.where(DeliveryReconciliationPhysical.delivery_physical_id.in_(physical_ids))
    if reconciliation_ids is None:return statement.subquery(name)
    # The window must see competing reconciliations of each physical source.
    # Restrict the returned rows only after assigning that shared quantity.
    assigned=statement.subquery(name+'_source_budget')
    return select(assigned).where(assigned.c.reconciliation_id.in_(reconciliation_ids)).subquery(name)


def original_reconciliation_coverage_subquery(assigned,name='original_reconciliation_coverage',reconciliation_ids=None):
    """Allocate net Original stock to its authoritative PO line before free stock.

    Same-item lines on different PO lines are independent commitments. A Return
    against one booked source cannot release another line's delivered coverage.
    Direct invoice-only sources remain free to follow an explicitly corrected
    PO association, and use permanent coverage-ID order within the item pool.
    """
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNoteLine
    from hashlib import sha256
    name='original_net_'+sha256(name.encode()).hexdigest()[:12]
    assigned=select(assigned).cte(name+'_assigned')
    physical=aliased(DeliveryPhysical,name=name+'_physical_row')
    shipment=aliased(DeliveryShipment,name=name+'_shipment')
    transfer_line=aliased(TransferOutLine,name=name+'_transfer_line')
    original=aliased(DeliveryCoverage,name=name+'_original_source')
    original_invoice=aliased(InvoiceLine,name=name+'_source_invoice')
    original_note=aliased(DeliveryNoteLine,name=name+'_source_note')
    line_booking=aliased(OperationsBooking,name=name+'_line_booking')
    shipment_booking=aliased(OperationsBooking,name=name+'_shipment_booking')
    legacy_bookings=select(OperationsBooking.transfer_out_id,OperationsBooking.item_id,
        func.count(func.distinct(OperationsBooking.operations_entry_id)).label('line_count'),
        func.min(OperationsBooking.operations_entry_id).label('line_id')).where(
            OperationsBooking.transfer_out_id.in_(select(assigned.c.transfer_out_id)),OperationsBooking.fulfillment_mode=='NORMAL')\
        .group_by(OperationsBooking.transfer_out_id,OperationsBooking.item_id).subquery(name+'_legacy_booking')
    anchor=func.coalesce(line_booking.operations_entry_id,shipment_booking.operations_entry_id,
        original_note.operations_order_line_id,
        case((shipment.delivery_request_id.is_not(None),original_invoice.operations_order_line_id)),
        case((and_(physical.delivery_note_id.is_(None),legacy_bookings.c.line_count==1),legacy_bookings.c.line_id)))
    owner_item=func.coalesce(original_note.item_id,original_invoice.item_id,
        line_booking.item_id,shipment_booking.item_id,assigned.c.item_id)
    sources=select(assigned.c.reconciliation_id,owner_item.label('item_id'),assigned.c.net_qty,
        anchor.label('anchor_line_id')).select_from(assigned).join(physical,physical.id==assigned.c.physical_id)\
        .join(shipment,shipment.id==physical.shipment_id).join(transfer_line,transfer_line.id==physical.transfer_out_line_id)\
        .outerjoin(original,original.id==physical.original_coverage_id)\
        .outerjoin(original_invoice,original_invoice.id==original.invoice_line_id)\
        .outerjoin(original_note,original_note.id==original.delivery_note_line_id)\
        .outerjoin(line_booking,line_booking.id==transfer_line.operations_booking_id)\
        .outerjoin(shipment_booking,shipment_booking.id==shipment.operations_booking_id)\
        .outerjoin(legacy_bookings,and_(legacy_bookings.c.transfer_out_id==assigned.c.transfer_out_id,legacy_bookings.c.item_id==assigned.c.item_id)).cte(name+'_sources')
    anchored=select(sources.c.reconciliation_id,sources.c.item_id,sources.c.anchor_line_id,func.sum(sources.c.net_qty).label('qty'))\
        .where(sources.c.anchor_line_id.is_not(None)).group_by(sources.c.reconciliation_id,sources.c.item_id,sources.c.anchor_line_id).subquery(name+'_anchored')
    free=select(sources.c.reconciliation_id,sources.c.item_id,func.sum(sources.c.net_qty).label('qty'))\
        .where(sources.c.anchor_line_id.is_(None)).group_by(sources.c.reconciliation_id,sources.c.item_id).subquery(name+'_free')
    prior=func.coalesce(func.sum(DeliveryReconciliationCoverage.covered_qty).over(
        partition_by=(DeliveryReconciliationCoverage.reconciliation_id,InvoiceLine.item_id,InvoiceLine.operations_order_line_id),
        order_by=DeliveryReconciliationCoverage.id,rows=(None,-1)),0)
    exact=func.least(DeliveryReconciliationCoverage.covered_qty,func.greatest(0,func.coalesce(anchored.c.qty,0)-prior))
    selected=select(DeliveryReconciliationCoverage.id,DeliveryReconciliationCoverage.reconciliation_id,InvoiceLine.item_id,
        exact.label('exact_qty'),(DeliveryReconciliationCoverage.covered_qty-exact).label('free_requirement'))\
        .join(InvoiceLine,InvoiceLine.id==DeliveryReconciliationCoverage.invoice_line_id)\
        .join(DeliveryReconciliation,DeliveryReconciliation.id==DeliveryReconciliationCoverage.reconciliation_id)\
        .outerjoin(anchored,and_(anchored.c.reconciliation_id==DeliveryReconciliationCoverage.reconciliation_id,
            anchored.c.item_id==InvoiceLine.item_id,anchored.c.anchor_line_id==InvoiceLine.operations_order_line_id))\
        .where(DeliveryReconciliation.method=='ORIGINAL',DeliveryReconciliation.revoked_correction_id.is_(None))
    if reconciliation_ids is not None:selected=selected.where(DeliveryReconciliationCoverage.reconciliation_id.in_(reconciliation_ids))
    selected=selected.subquery(name+'_requirements')
    preceding_free=func.coalesce(func.sum(selected.c.free_requirement).over(
        partition_by=(selected.c.reconciliation_id,selected.c.item_id),order_by=selected.c.id,rows=(None,-1)),0)
    return select(selected.c.id,(selected.c.exact_qty+func.least(selected.c.free_requirement,
        func.greatest(0,func.coalesce(free.c.qty,0)-preceding_free))).label('covered_qty'))\
        .outerjoin(free,and_(free.c.reconciliation_id==selected.c.reconciliation_id,free.c.item_id==selected.c.item_id)).subquery(name)


def coverage_rows_subquery(name='customer_effective_coverage',invoice_line_ids=None,note_line_ids=None):
    direct_ids=reconciliation_ids=transfer_ids=None
    if invoice_line_ids is not None or note_line_ids is not None:
        direct_ids=select(DeliveryCoverage.id).where(DeliveryCoverage.invoice_line_id.in_(invoice_line_ids)) if invoice_line_ids is not None else select(DeliveryCoverage.id).where(DeliveryCoverage.delivery_note_line_id.in_(note_line_ids))
        reconciliation_ids=select(DeliveryReconciliationCoverage.reconciliation_id).where(DeliveryReconciliationCoverage.invoice_line_id.in_(invoice_line_ids)) if invoice_line_ids is not None else []
        # Reconciled physical sources are calculated separately below. Direct
        # coverage needs only the complete Transfer Out line partitions of its
        # own Original sources.
        transfer_ids=select(DeliveryPhysical.transfer_out_line_id).where(DeliveryPhysical.original_coverage_id.in_(direct_ids))
    physical=physical_quantities_subquery(name+'_physical',transfer_line_ids=transfer_ids)
    original=select(physical.c.original_coverage_id,func.sum(physical.c.net_qty).label('qty'))\
        .where(physical.c.original_coverage_id.is_not(None))
    if direct_ids is not None:original=original.where(physical.c.original_coverage_id.in_(direct_ids))
    original=original.group_by(physical.c.original_coverage_id).subquery(name+'_original')
    released=select(DeliveryCoverageAdjustment.coverage_id,func.sum(DeliveryCoverageAdjustment.released_qty).label('qty'))\
        .where(DeliveryCoverageAdjustment.coverage_id.is_not(None))
    if direct_ids is not None:released=released.where(DeliveryCoverageAdjustment.coverage_id.in_(direct_ids))
    released=released.group_by(DeliveryCoverageAdjustment.coverage_id).subquery(name+'_released')
    direct=select(DeliveryCoverage.invoice_line_id,DeliveryCoverage.delivery_note_line_id,
        DeliveryCoverage.id.label('coverage_id'),literal(None).cast(DeliveryCoverage.id.type).label('reconciliation_coverage_id'),
        case((DeliveryArrangement.method=='ORIGINAL',func.least(DeliveryCoverage.covered_qty,func.coalesce(original.c.qty,0))),
            else_=func.greatest(0,DeliveryCoverage.covered_qty-func.coalesce(released.c.qty,0))).label('covered_qty'))\
        .join(DeliveryShipment,DeliveryShipment.id==DeliveryCoverage.shipment_id)\
        .join(DeliveryArrangement,DeliveryArrangement.id==DeliveryShipment.arrangement_id)\
        .join(TransferOut,TransferOut.id==DeliveryShipment.transfer_out_id)\
        .outerjoin(original,original.c.original_coverage_id==DeliveryCoverage.id)\
        .outerjoin(released,released.c.coverage_id==DeliveryCoverage.id).where(TransferOut.status=='Confirmed',DeliveryCoverage.revoked_correction_id.is_(None))
    if direct_ids is not None:direct=direct.where(DeliveryCoverage.id.in_(direct_ids))
    assigned=reconciled_physical_subquery(name+'_assigned',reconciliation_ids=reconciliation_ids)
    original_reconciled=original_reconciliation_coverage_subquery(assigned,name+'_original_reconciled',reconciliation_ids)
    adjustments=select(DeliveryCoverageAdjustment.reconciliation_coverage_id,func.sum(DeliveryCoverageAdjustment.released_qty).label('qty'))\
        .where(DeliveryCoverageAdjustment.reconciliation_coverage_id.is_not(None))
    if reconciliation_ids is not None:
        adjustment_ids=select(DeliveryReconciliationCoverage.id).where(DeliveryReconciliationCoverage.reconciliation_id.in_(reconciliation_ids))
        adjustments=adjustments.where(DeliveryCoverageAdjustment.reconciliation_coverage_id.in_(adjustment_ids))
    adjustments=adjustments.group_by(DeliveryCoverageAdjustment.reconciliation_coverage_id).subquery(name+'_reconciliation_released')
    recon=select(DeliveryReconciliationCoverage.invoice_line_id,literal(None).cast(DeliveryCoverage.delivery_note_line_id.type).label('delivery_note_line_id'),
        literal(None).cast(DeliveryCoverage.id.type).label('coverage_id'),DeliveryReconciliationCoverage.id.label('reconciliation_coverage_id'),
        case((DeliveryReconciliation.method=='ORIGINAL',func.coalesce(original_reconciled.c.covered_qty,0)),
            else_=func.greatest(0,DeliveryReconciliationCoverage.covered_qty-func.coalesce(adjustments.c.qty,0))).label('covered_qty'))\
        .join(DeliveryReconciliation,DeliveryReconciliation.id==DeliveryReconciliationCoverage.reconciliation_id)\
        .join(InvoiceLine,InvoiceLine.id==DeliveryReconciliationCoverage.invoice_line_id)\
        .outerjoin(original_reconciled,original_reconciled.c.id==DeliveryReconciliationCoverage.id)\
        .outerjoin(adjustments,adjustments.c.reconciliation_coverage_id==DeliveryReconciliationCoverage.id)\
        .where(DeliveryReconciliation.revoked_correction_id.is_(None))
    if reconciliation_ids is not None:recon=recon.where(DeliveryReconciliationCoverage.reconciliation_id.in_(reconciliation_ids))
    return union_all(direct,recon).subquery(name)


def invoice_coverage_by_association(line_ids):
    ids=sorted({int(identity) for identity in line_ids})
    if not ids:return {},{}
    rows=coverage_rows_subquery('association_effective_coverage',invoice_line_ids=ids)
    direct={};reconciled={}
    for did,rid,quantity in db.session.execute(select(rows.c.coverage_id,rows.c.reconciliation_coverage_id,rows.c.covered_qty)):
        (direct if did is not None else reconciled)[int(did if did is not None else rid)]=int(quantity)
    return direct,reconciled


def invoice_coverage_subquery(name='customer_invoice_coverage',line_ids=None):
    rows=coverage_rows_subquery(name+'_rows',invoice_line_ids=line_ids)
    stmt=select(rows.c.invoice_line_id,func.sum(rows.c.covered_qty).label('covered_qty')).where(rows.c.invoice_line_id.is_not(None))
    if line_ids is not None:stmt=stmt.where(rows.c.invoice_line_id.in_(line_ids))
    return stmt.group_by(rows.c.invoice_line_id).subquery(name)


def invoice_coverage_by_line_ids(line_ids):
    ids=sorted({int(i) for i in line_ids})
    if not ids:return {}
    q=invoice_coverage_subquery(line_ids=ids)
    return {int(i):int(qty) for i,qty in db.session.execute(select(q.c.invoice_line_id,q.c.covered_qty))}


def note_line_coverage(line_ids):
    ids=sorted({int(i) for i in line_ids})
    if not ids:return {}
    q=coverage_rows_subquery('customer_note_coverage_rows',note_line_ids=ids)
    return {int(i):int(qty) for i,qty in db.session.execute(select(q.c.delivery_note_line_id,func.sum(q.c.covered_qty))
        .where(q.c.delivery_note_line_id.in_(ids)).group_by(q.c.delivery_note_line_id))}


def _invoice_transfer_paths(name, invoice_ids=None, transfer_ids=None):
    """Canonical direct, reconciled DN/booking and pre-canonical invoice paths.

    This identity-only stream deliberately performs no physical reconciliation
    or return arithmetic. A repeated relationship is deduplicated only by the
    caller that needs a display count; an IN search needs no such aggregate.
    """
    direct=select(InvoiceLine.invoice_id,DeliveryShipment.transfer_out_id)\
        .join(DeliveryCoverage,DeliveryCoverage.invoice_line_id==InvoiceLine.id)\
        .join(DeliveryShipment,DeliveryShipment.id==DeliveryCoverage.shipment_id)\
        .where(DeliveryCoverage.revoked_correction_id.is_(None))
    reconciled=select(InvoiceLine.invoice_id,DeliveryShipment.transfer_out_id)\
        .join(DeliveryReconciliationCoverage,DeliveryReconciliationCoverage.invoice_line_id==InvoiceLine.id)\
        .join(DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.reconciliation_id==DeliveryReconciliationCoverage.reconciliation_id)\
        .join(DeliveryPhysical,DeliveryPhysical.id==DeliveryReconciliationPhysical.delivery_physical_id)\
        .join(DeliveryShipment,DeliveryShipment.id==DeliveryPhysical.shipment_id)\
        .where(DeliveryReconciliationCoverage.reconciliation_id.in_(active_reconciliation_ids()))
    legacy=select(TransferOut.source_record_id.label('invoice_id'),TransferOut.id.label('transfer_out_id'))\
        .where(TransferOut.source_type=='Invoice',TransferOut.source_record_id.is_not(None),TransferOut.status=='Confirmed',~select(DeliveryShipment.id).where(DeliveryShipment.transfer_out_id==TransferOut.id).exists())
    if invoice_ids is not None:
        direct=direct.where(InvoiceLine.invoice_id.in_(invoice_ids));reconciled=reconciled.where(InvoiceLine.invoice_id.in_(invoice_ids));legacy=legacy.where(TransferOut.source_record_id.in_(invoice_ids))
    if transfer_ids is not None:
        direct=direct.where(DeliveryShipment.transfer_out_id.in_(transfer_ids))
        reconciled=reconciled.where(DeliveryShipment.transfer_out_id.in_(transfer_ids))
        legacy=legacy.where(TransferOut.id.in_(transfer_ids))
    return union_all(direct,reconciled,legacy).subquery(name)


def invoice_transfer_reference_predicate(invoice_id, pattern):
    """Search every applicable invoice's actual confirmed Transfer Out refs.

    The existing invoice permission predicate remains the caller's authority.
    Matching references are resolved through the same permanent relationships
    used by Show Transfer Out, including reconciled Delivery Note sources.
    """
    transfer_ids=select(TransferOut.id).where(TransferOut.status=='Confirmed',TransferOut.transfer_ref.ilike(pattern))
    paths=_invoice_transfer_paths('invoice_search_transfer_paths',transfer_ids=transfer_ids)
    return invoice_id.in_(select(paths.c.invoice_id))


def invoice_transfer_refs_subquery(name='customer_invoice_transfer_refs',invoice_ids=None):
    ids=_invoice_transfer_paths(name+'_paths',invoice_ids=invoice_ids)
    unique=select(ids.c.invoice_id,ids.c.transfer_out_id).distinct().subquery(name+'_unique')
    return select(unique.c.invoice_id,func.count(TransferOut.id).label('transfer_count'),
        func.min(TransferOut.transfer_ref).label('first_reference'),func.array_agg(TransferOut.transfer_ref).label('references'),
        func.array_agg(TransferOut.id).label('transfer_ids'))\
        .join(TransferOut,TransferOut.id==unique.c.transfer_out_id).where(TransferOut.status=='Confirmed')\
        .group_by(unique.c.invoice_id).subquery(name)


def invoice_delivery_summary(invoice_ids):
    ids=list({int(i) for i in invoice_ids})
    if not ids:return {}
    cov=invoice_coverage_subquery('summary_invoice_coverage',line_ids=select(InvoiceLine.id).where(InvoiceLine.invoice_id.in_(ids)))
    refs=invoice_transfer_refs_subquery('summary_invoice_refs',invoice_ids=ids)
    result={i:{'covered_qty':'0','required_qty':'0','transfer_count':0,'references':[],'transfer_ids':[]} for i in ids}
    for iid,required,covered in db.session.execute(select(InvoiceLine.invoice_id,func.sum(InvoiceLine.effective_qty),
            func.sum(func.least(InvoiceLine.effective_qty,func.coalesce(cov.c.covered_qty,0))))
            .outerjoin(cov,cov.c.invoice_line_id==InvoiceLine.id).where(InvoiceLine.invoice_id.in_(ids)).group_by(InvoiceLine.invoice_id)):
        result[int(iid)].update(required_qty=str(required),covered_qty=str(covered))
    for row in db.session.execute(select(refs).where(refs.c.invoice_id.in_(ids))).mappings():
        result[int(row['invoice_id'])].update(transfer_count=int(row['transfer_count']),references=list(row['references']),transfer_ids=[str(i) for i in row['transfer_ids']])
    return result


def invoice_reconciliation_evidence(value,invoice_id,*,user=None):
    """Scope an invoice's audit projection without changing its global audit.

    A shared physical pool may cover another invoice. That invoice's line names,
    quantities and number belong to its own authorized history. Physical Delivery
    Cost source snapshots retain the same Staff-only gate as live delivery detail.
    """
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed,is_delivery_cost_label,item_cost_visibility_predicate
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    identity=str(invoice_id);source_keys={'sources','physical','physical_sources','available_sources'}
    physical_ids=set();restricted_physical=user is not None and not delivery_cost_allowed(user)
    def collect(node,source=False):
        if isinstance(node,dict):
            if source and str(node.get('item_id','')).isdigit():physical_ids.add(int(node['item_id']))
            for key,part in node.items():collect(part,source or key in source_keys)
        elif isinstance(node,(list,tuple)):
            for part in node:collect(part,source)
    if restricted_physical:collect(value)
    visible=set(db.session.scalars(select(Item.id).where(Item.id.in_(physical_ids),item_cost_visibility_predicate(user)))) if physical_ids else set()
    def allowed_source(row):
        if not restricted_physical or not isinstance(row,dict):return True
        if is_delivery_cost_label(row.get('item_name')):return False
        item_id=str(row.get('item_id',''))
        return not item_id.isdigit() or int(item_id) in visible
    def clean(node):
        if isinstance(node,(list,tuple)):return [clean(part) for part in node]
        if not isinstance(node,dict):return node
        result={}
        for key,part in node.items():
            if key=='targets' and isinstance(part,list) and any(isinstance(row,dict) and ('invoice_id' in row or 'invoice_line_id' in row) for row in part):
                result[key]=[clean(row) for row in part if isinstance(row,dict) and str(row.get('invoice_id'))==identity]
            elif key in source_keys and isinstance(part,list):
                allowed=[row for row in part if allowed_source(row)]
                result[key]=[clean(row) for row in allowed]
                if len(allowed)!=len(part):result['restricted_physical_sources']=True
            elif key in ('legacy_source_invoice_id','legacy_source_invoice_number') and str(node.get('legacy_source_invoice_id'))!=identity:
                continue
            elif key=='affected_invoice_ids' and isinstance(part,list):result[key]=[row for row in part if str(row)==identity]
            else:result[key]=clean(part)
        return result
    return clean(value)


def invoice_connection_history(user,invoice_id,*,loaded=None):
    """Historical references explicitly separate from live financial coverage."""
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote
    from .models import DeliveryConnectionCorrection
    invoice,lines=loaded if loaded is not None else _load_invoice(user,int(invoice_id))
    if int(invoice.id)!=int(invoice_id):raise ValueError('Invoice history scope does not match the requested invoice.')
    ids=[line.id for line in lines]
    direct=list(db.session.scalars(select(DeliveryCoverage).where(DeliveryCoverage.invoice_line_id.in_(ids))
        .options(joinedload(DeliveryCoverage.shipment).joinedload(DeliveryShipment.transfer),
            joinedload(DeliveryCoverage.shipment).joinedload(DeliveryShipment.arrangement)).order_by(DeliveryCoverage.id)))
    reconciled=list(db.session.scalars(select(DeliveryReconciliation).where(DeliveryReconciliation.id.in_(
        select(DeliveryReconciliationCoverage.reconciliation_id).where(DeliveryReconciliationCoverage.invoice_line_id.in_(ids)))).order_by(DeliveryReconciliation.id)))
    reconciliation_ids=[row.id for row in reconciled]
    physical_by_reconciliation=defaultdict(list);coverage_by_reconciliation=defaultdict(list);note_ids=set()
    if reconciliation_ids:
        for rid,physical in db.session.execute(select(DeliveryReconciliationPhysical.reconciliation_id,DeliveryPhysical)
                .join(DeliveryPhysical,DeliveryPhysical.id==DeliveryReconciliationPhysical.delivery_physical_id)
                .where(DeliveryReconciliationPhysical.reconciliation_id.in_(reconciliation_ids))
                .options(joinedload(DeliveryPhysical.shipment).joinedload(DeliveryShipment.transfer)).order_by(DeliveryPhysical.id)):
            physical_by_reconciliation[rid].append(physical)
            if physical.delivery_note_id:note_ids.add(physical.delivery_note_id)
        for row in db.session.scalars(select(DeliveryReconciliationCoverage).where(
                DeliveryReconciliationCoverage.reconciliation_id.in_(reconciliation_ids),DeliveryReconciliationCoverage.invoice_line_id.in_(ids))
                .order_by(DeliveryReconciliationCoverage.id)):
            coverage_by_reconciliation[row.reconciliation_id].append(row)
    note_rows={row.id:row for row in db.session.execute(select(DeliveryNote.id,DeliveryNote.note_ref,DeliveryNote.note_date)
        .where(DeliveryNote.id.in_(note_ids)))} if note_ids else {}
    transfers={};notes={};connections=[];corrections=set()
    for coverage in direct:
        shipment=coverage.shipment;transfer=shipment.transfer
        transfers[transfer.id]={'id':str(transfer.id),'reference':transfer.transfer_ref,'date':transfer.transfer_date.isoformat()}
        connections.append({'kind':'DIRECT','id':str(coverage.id),'reference':coverage.coverage_ref,'method':shipment.arrangement.method,
            'invoice_line_id':str(coverage.invoice_line_id),'covered_qty':str(coverage.covered_qty),
            'active':coverage.revoked_correction_id is None,'transfer_ids':[str(transfer.id)],'delivery_note_ids':[]})
        if coverage.revoked_correction_id:corrections.add(coverage.revoked_correction_id)
    for reconciliation in reconciled:
        tids=set();nids=set()
        for physical in physical_by_reconciliation[reconciliation.id]:
            transfer=physical.shipment.transfer;tids.add(transfer.id)
            transfers[transfer.id]={'id':str(transfer.id),'reference':transfer.transfer_ref,'date':transfer.transfer_date.isoformat()}
            if physical.delivery_note_id:
                note=note_rows[physical.delivery_note_id];nids.add(note.id)
                notes[note.id]={'id':str(note.id),'reference':note.note_ref,'date':note.note_date.isoformat()}
        for coverage in coverage_by_reconciliation[reconciliation.id]:
            connections.append({'kind':'RECONCILED','id':str(coverage.id),'reference':coverage.coverage_ref,'reconciliation_id':str(reconciliation.id),
                'reconciliation_ref':reconciliation.reconciliation_ref,'method':reconciliation.method,'invoice_line_id':str(coverage.invoice_line_id),
                'covered_qty':str(coverage.covered_qty),'active':reconciliation.revoked_correction_id is None,
                'transfer_ids':[str(value) for value in sorted(tids)],'delivery_note_ids':[str(value) for value in sorted(nids)]})
        if reconciliation.revoked_correction_id:corrections.add(reconciliation.revoked_correction_id)
        if reconciliation.created_correction_id:corrections.add(reconciliation.created_correction_id)
    for transfer in db.session.scalars(select(TransferOut).where(TransferOut.source_type=='Invoice',TransferOut.source_record_id==invoice.id).order_by(TransferOut.id)):
        transfers[transfer.id]={'id':str(transfer.id),'reference':transfer.transfer_ref,'date':transfer.transfer_date.isoformat()}
    history=[{'id':str(row.id),'reference':row.correction_ref,'reason':row.reason,'actor':row.actor_name,'created_at':row.created_at.isoformat(),
        'before':row.previous_values,'after':row.new_values} for row in db.session.scalars(select(DeliveryConnectionCorrection).where(
            or_(DeliveryConnectionCorrection.id.in_(corrections),DeliveryConnectionCorrection.invoice_id==invoice.id)).order_by(DeliveryConnectionCorrection.id.desc()))]
    return {'transfers':[transfers[key] for key in sorted(transfers)],'delivery_notes':[notes[key] for key in sorted(notes)],'connections':connections,
        'corrections':invoice_reconciliation_evidence(history,invoice.id,user=user)}


def booking_allocation_source_validity():
    """Shared current-source predicate for booking coverage and corrections.

    Callers join InvoiceLine / Invoice and outer-join OperationsBooking,
    DeliveryRequestOfferLine / DeliveryRequestLine / DeliveryRequestOffer /
    DeliveryRequest. Completed physical sources remain historical connections;
    cancelled bookings and obsolete Private response cycles cannot reserve an
    invoice's financial capacity for another active booking.
    """
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestLine, DeliveryRequestOfferLine, DeliveryRequestOffer
    # A note commits already invoiced units from the initial proposal.
    # Ordinary PO offers acquire an invoice link only in a reopened cycle.
    note = DeliveryRequest.celiac_note_id
    invoice_cycle = DeliveryRequest.workflow_cycle > 1
    if note is not None:
        invoice_cycle = or_(invoice_cycle,
                            and_(DeliveryRequest.request_type == 'CELIAC', note.is_not(None)))
    reopened_offer = and_(invoice_cycle,
        DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle,
        DeliveryRequestOffer.status == 'AWAITING_RESPONSE',
        DeliveryRequest.status.in_(('PENDING_WAREHOUSE_REVIEW', 'AWAITING_REQUESTER_RESPONSE', 'AWAITING_WAREHOUSE_REVISION')))
    return and_(BookingInvoiceAllocation.revoked_correction_id.is_(None),Invoice.status=='ACTIVE',or_(
        and_(BookingInvoiceAllocation.booking_id.is_not(None),OperationsBooking.status!='CANCELLED',
            InvoiceLine.operations_order_line_id==OperationsBooking.operations_entry_id,
            InvoiceLine.item_id==OperationsBooking.item_id),
        and_(BookingInvoiceAllocation.delivery_request_offer_line_id.is_not(None),
            InvoiceLine.item_id==DeliveryRequestLine.item_id,
            DeliveryRequestLine.delivery_request_id==DeliveryRequestOffer.delivery_request_id,
            DeliveryRequestOffer.workflow_cycle==DeliveryRequest.workflow_cycle,
            or_(and_(DeliveryRequest.request_type=='PRIVATE', InvoiceLine.operations_order_line_id.is_(None),
                     or_(and_(DeliveryRequest.status.in_(('ACCEPTED','COMPLETED')),
                              DeliveryRequestOffer.status.in_(('ACCEPTED','CONVERTED_TO_BOOKING'))), reopened_offer)),
                and_(DeliveryRequest.request_type.in_(('PO_DELIVERY','CELIAC')),
                     InvoiceLine.operations_order_line_id==DeliveryRequestLine.operations_entry_id,
                     reopened_offer)))))


def booking_invoice_allocation_subquery(name='customer_booking_invoice_effective', *,
        booking_ids=None, offer_line_ids=None, header_ids=None, request_ids=None,
        operations_line_ids=None, invoice_line_ids=None, pending=False):
    """Current exact financial coverage of existing booked source lines.

    Source bounds first select their invoice-line identities. The invoice budget
    window still sees every allocation of those lines, including allocations to
    other sources. The source budget then sees every invoice on each requested
    booking. Neither pagination nor a cancelled/revoked link can create credit.
    """
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBookingHeader
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestLine, DeliveryRequestOfferLine, DeliveryRequestOffer
    source_filters=[]
    if invoice_line_ids is not None:source_filters.append(BookingInvoiceAllocation.invoice_line_id.in_(invoice_line_ids))
    if booking_ids is not None:source_filters.append(BookingInvoiceAllocation.booking_id.in_(booking_ids))
    if offer_line_ids is not None:source_filters.append(BookingInvoiceAllocation.delivery_request_offer_line_id.in_(offer_line_ids))
    if header_ids is not None:
        source_filters.append(BookingInvoiceAllocation.booking_id.in_(select(OperationsBooking.id).where(OperationsBooking.booking_header_id.in_(header_ids))))
    if operations_line_ids is not None:
        source_filters.append(BookingInvoiceAllocation.booking_id.in_(select(OperationsBooking.id).where(OperationsBooking.operations_entry_id.in_(operations_line_ids))))
    if request_ids is not None:
        source_filters.extend((BookingInvoiceAllocation.booking_id.in_(select(OperationsBooking.id)
            .join(OperationsBookingHeader,OperationsBookingHeader.id==OperationsBooking.booking_header_id)
            .where(OperationsBookingHeader.source_delivery_request_id.in_(request_ids))),
            BookingInvoiceAllocation.delivery_request_offer_line_id.in_(select(DeliveryRequestOfferLine.id)
            .join(DeliveryRequestOffer,DeliveryRequestOffer.id==DeliveryRequestOfferLine.offer_id)
            .where(DeliveryRequestOffer.delivery_request_id.in_(request_ids)))))
    selected_ids=(select(BookingInvoiceAllocation.id).where(or_(*source_filters))) if source_filters else None
    selected_invoices=(select(BookingInvoiceAllocation.invoice_line_id).where(or_(*source_filters))) if source_filters else None
    valid=booking_allocation_source_validity()
    raw=select(BookingInvoiceAllocation.id,BookingInvoiceAllocation.booking_id,
        BookingInvoiceAllocation.delivery_request_offer_line_id,BookingInvoiceAllocation.invoice_line_id,
        InvoiceLine.effective_qty.label('line_qty'),
        func.coalesce(OperationsBooking.booked_qty,DeliveryRequestOfferLine.original_qty_consumed,0).label('source_qty'),
        case((valid,BookingInvoiceAllocation.quantity),else_=0).label('recorded_qty'))\
        .join(InvoiceLine,InvoiceLine.id==BookingInvoiceAllocation.invoice_line_id).join(Invoice,Invoice.id==InvoiceLine.invoice_id)\
        .outerjoin(OperationsBooking,OperationsBooking.id==BookingInvoiceAllocation.booking_id)\
        .outerjoin(DeliveryRequestOfferLine,DeliveryRequestOfferLine.id==BookingInvoiceAllocation.delivery_request_offer_line_id)\
        .outerjoin(DeliveryRequestLine,DeliveryRequestLine.id==DeliveryRequestOfferLine.delivery_request_line_id)\
        .outerjoin(DeliveryRequestOffer,DeliveryRequestOffer.id==DeliveryRequestOfferLine.offer_id)\
        .outerjoin(DeliveryRequest,DeliveryRequest.id==DeliveryRequestOffer.delivery_request_id)
    if selected_invoices is not None:raw=raw.where(BookingInvoiceAllocation.invoice_line_id.in_(selected_invoices))
    raw=raw.subquery(name+'_valid')
    prior=func.coalesce(func.sum(raw.c.recorded_qty).over(partition_by=raw.c.invoice_line_id,order_by=raw.c.id,rows=(None,-1)),0)
    issued=select(raw.c.id,raw.c.booking_id,raw.c.delivery_request_offer_line_id,raw.c.invoice_line_id,raw.c.source_qty,
        func.least(raw.c.recorded_qty,func.greatest(0,raw.c.line_qty-prior)).label('invoice_qty')).subquery(name+'_issued')
    if selected_ids is not None:
        issued=select(issued).where(issued.c.id.in_(selected_ids)).subquery(name+'_bounded')
    previous=func.coalesce(func.sum(issued.c.invoice_qty).over(
        partition_by=(issued.c.booking_id,issued.c.delivery_request_offer_line_id),order_by=issued.c.id,rows=(None,-1)),0)
    result = select(issued.c.id,issued.c.booking_id,issued.c.delivery_request_offer_line_id,issued.c.invoice_line_id,
        func.least(issued.c.invoice_qty,func.greatest(0,issued.c.source_qty-previous)).label('effective_qty')).subquery(name if not pending else name+'_total')
    if not pending:
        return result
    # A partial shipment's explicitly recorded invoice coverage has already
    # fulfilled that part of this source. Do not treat unrelated Delivery Note
    # coverage or a different invoice line as financial overlap.
    owner = func.coalesce(OperationsBooking.fulfillment_owner_booking_id, OperationsBooking.id)
    delivered = (select(func.coalesce(func.sum(DeliveryCoverage.covered_qty), 0))
        .join(DeliveryShipment, DeliveryShipment.id == DeliveryCoverage.shipment_id)
        .join(TransferOut, TransferOut.id == DeliveryShipment.transfer_out_id)
        .where(DeliveryCoverage.invoice_line_id == result.c.invoice_line_id,
            DeliveryCoverage.revoked_correction_id.is_(None), TransferOut.status == 'Confirmed',
            or_(and_(result.c.booking_id.is_not(None), DeliveryShipment.operations_booking_id == owner),
                and_(result.c.delivery_request_offer_line_id.is_not(None),
                     DeliveryShipment.delivery_request_offer_line_id == result.c.delivery_request_offer_line_id)))
        .correlate(result, OperationsBooking).scalar_subquery())
    return (select(result.c.id, result.c.booking_id, result.c.delivery_request_offer_line_id,
        result.c.invoice_line_id, func.greatest(0, result.c.effective_qty-delivered).label('effective_qty'))
        .outerjoin(OperationsBooking, OperationsBooking.id == result.c.booking_id)).subquery(name)


def booking_invoiced_subquery(name='customer_booking_invoiced', **source_bounds):
    q=booking_invoice_allocation_subquery(name+'_rows', **source_bounds)
    return select(q.c.booking_id,func.sum(q.c.effective_qty).label('invoiced_qty')).where(q.c.booking_id.is_not(None)).group_by(q.c.booking_id).subquery(name)


def invoice_booking_coverage_evidence(invoice_id):
    """This invoice's recorded/current booking coverage for permanent audit.

    The projection sees competing invoices only while calculating the shared
    budget. Returned identities and values always belong to the requested
    invoice, including preserved zero-effective financial line revisions.
    """
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBookingHeader
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestOffer, DeliveryRequestOfferLine
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    target_lines=select(InvoiceLine.id).where(InvoiceLine.invoice_id==int(invoice_id))
    source_rows=list(db.session.execute(select(BookingInvoiceAllocation.booking_id,BookingInvoiceAllocation.delivery_request_offer_line_id)
        .where(BookingInvoiceAllocation.invoice_line_id.in_(target_lines),BookingInvoiceAllocation.revoked_correction_id.is_(None))))
    if not source_rows:return []
    projected=booking_invoice_allocation_subquery('invoice_booking_audit_cover',
        booking_ids={int(row.booking_id) for row in source_rows if row.booking_id is not None},
        offer_line_ids={int(row.delivery_request_offer_line_id) for row in source_rows if row.delivery_request_offer_line_id is not None})
    rows=db.session.execute(select(BookingInvoiceAllocation.id,BookingInvoiceAllocation.allocation_ref,
        BookingInvoiceAllocation.booking_id,OperationsBooking.booking_header_id,
        BookingInvoiceAllocation.delivery_request_offer_line_id,BookingInvoiceAllocation.invoice_line_id,
        BookingInvoiceAllocation.quantity,func.coalesce(projected.c.effective_qty,0).label('effective_qty'),
        OperationsBookingHeader.booking_ref,DeliveryRequest.id.label('request_id'),DeliveryRequest.request_ref,
        DeliveryRequestOffer.offer_ref,ASNBooking.asn_number,
        OperationsBooking.fulfillment_mode,DeliveryRequestOfferLine.preparation_method)
        .outerjoin(OperationsBooking,OperationsBooking.id==BookingInvoiceAllocation.booking_id)
        .outerjoin(OperationsBookingHeader,OperationsBookingHeader.id==OperationsBooking.booking_header_id)
        .outerjoin(ASNBooking,ASNBooking.id==OperationsBookingHeader.id)
        .outerjoin(DeliveryRequestOfferLine,DeliveryRequestOfferLine.id==BookingInvoiceAllocation.delivery_request_offer_line_id)
        .outerjoin(DeliveryRequestOffer,DeliveryRequestOffer.id==DeliveryRequestOfferLine.offer_id)
        .outerjoin(DeliveryRequest,DeliveryRequest.id==func.coalesce(OperationsBookingHeader.source_delivery_request_id,DeliveryRequestOffer.delivery_request_id))
        .outerjoin(projected,projected.c.id==BookingInvoiceAllocation.id)
        .where(BookingInvoiceAllocation.invoice_line_id.in_(target_lines),BookingInvoiceAllocation.revoked_correction_id.is_(None))
        .order_by(BookingInvoiceAllocation.id))
    result=[]
    for row in rows:
        result.append({'connection_id':str(row.id),'connection_ref':row.allocation_ref,
            'booking_id':str(row.booking_id) if row.booking_id is not None else None,
            'booking_header_id':str(row.booking_header_id) if row.booking_header_id is not None else None,
            'delivery_request_id':str(row.request_id) if row.request_id is not None else None,
            'delivery_request_offer_line_id':str(row.delivery_request_offer_line_id) if row.delivery_request_offer_line_id is not None else None,
            'invoice_line_id':str(row.invoice_line_id),'recorded_qty':str(row.quantity),'effective_qty':str(row.effective_qty),
            'booking_ref':row.booking_ref or row.request_ref,'source_reference':row.asn_number or row.request_ref or row.booking_ref,
            'offer_ref':row.offer_ref,'stored_fulfillment_method':row.fulfillment_mode or row.preparation_method})
    return result


def note_po_physical_used_by_ids(physical_ids, *, include_excluded=False):
    """Physical units unavailable for a new PO promise, in assignment order.

    Invoicing may consume an earlier PO-linked pool. A later PO connection may
    only use stock which neither that earlier invoice nor another PO consumed.
    Separate totals, or their maximum, lose this distinction after interleaving.
    """
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNotePOLink,DeliveryNotePOLinkPhysical
    from .models import DeliveryConnectionCorrection
    from sqlalchemy import DateTime,cast
    ids=sorted({int(i) for i in physical_ids})
    if not ids:return {}
    invoiced=select(DeliveryReconciliationPhysical.delivery_physical_id.label('physical_id'),
        DeliveryReconciliation.created_at.label('created_at'),literal(0).label('kind'),
        DeliveryReconciliationPhysical.id.label('event_id'),DeliveryReconciliationPhysical.physical_qty.label('qty'))\
        .join(DeliveryReconciliation,DeliveryReconciliation.id==DeliveryReconciliationPhysical.reconciliation_id)\
        .where(DeliveryReconciliationPhysical.delivery_physical_id.in_(ids),DeliveryReconciliation.revoked_correction_id.is_(None))
    linked=select(DeliveryNotePOLinkPhysical.delivery_physical_id.label('physical_id'),
        func.coalesce(cast(DeliveryConnectionCorrection.previous_values['connection']['allocation_started_at'].astext,DateTime(timezone=True)),
            DeliveryNotePOLink.created_at).label('created_at'),literal(1).label('kind'),
        DeliveryNotePOLinkPhysical.id.label('event_id'),DeliveryNotePOLinkPhysical.physical_qty.label('qty'))\
        .join(DeliveryNotePOLink,DeliveryNotePOLink.id==DeliveryNotePOLinkPhysical.link_id)\
        .outerjoin(DeliveryConnectionCorrection,DeliveryConnectionCorrection.id==DeliveryNotePOLink.created_correction_id)\
        .where(DeliveryNotePOLinkPhysical.delivery_physical_id.in_(ids),active_po_link(include_excluded=include_excluded))
    events=union_all(invoiced,linked).subquery('note_physical_assignment_events')
    used=defaultdict(int);open_po=defaultdict(int)
    # These actions hold the same source locks. Indistinguishable timestamps
    # conservatively put an invoice first, so no already invoiced unit is freed.
    for identity,created_at,kind,event_id,qty in db.session.execute(select(events).order_by(
            events.c.physical_id,events.c.created_at,events.c.kind,events.c.event_id)):
        identity=int(identity);qty=int(qty)
        if kind:
            used[identity]+=qty;open_po[identity]+=qty
        else:
            overlap=min(qty,open_po[identity]);open_po[identity]-=overlap
            used[identity]+=qty-overlap
    return dict(used)


def note_physical_rows(user,note_ids):
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import load_note
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    ids=sorted({int(i) for i in note_ids})
    if not ids:return []
    for identity in ids:load_note(user,identity)
    physical=physical_quantities_subquery('note_physical_rows_net',transfer_line_ids=select(DeliveryPhysical.transfer_out_line_id).where(DeliveryPhysical.delivery_note_id.in_(ids)))
    selected_physical=select(DeliveryPhysical.id).where(DeliveryPhysical.delivery_note_id.in_(ids))
    used=select(DeliveryReconciliationPhysical.delivery_physical_id,func.sum(DeliveryReconciliationPhysical.physical_qty).label('qty'))\
        .where(DeliveryReconciliationPhysical.delivery_physical_id.in_(selected_physical),
            DeliveryReconciliationPhysical.reconciliation_id.in_(active_reconciliation_ids()))\
        .group_by(DeliveryReconciliationPhysical.delivery_physical_id).subquery('note_physical_assigned')
    q=select(physical,DeliveryPhysical.physical_ref,DeliveryArrangement.method,DeliveryArrangement.id.label('arrangement_id'),
        DeliveryNote.note_ref,TransferOut.transfer_ref,TransferOut.transfer_date,STOCK_NAME,STOCK_CODE,Item.nupco_code,
        InventoryReceipt.batch,InventoryReceipt.mfg_date,InventoryReceipt.exp_date,TransferOutLine.location_id,
        func.coalesce(used.c.qty,0).label('assigned_qty'),func.greatest(0,physical.c.net_qty-func.coalesce(used.c.qty,0)).label('available_qty'))\
        .join(DeliveryPhysical,DeliveryPhysical.id==physical.c.physical_id).join(DeliveryShipment,DeliveryShipment.id==DeliveryPhysical.shipment_id)\
        .join(DeliveryArrangement,DeliveryArrangement.id==DeliveryShipment.arrangement_id)\
        .join(DeliveryNote,DeliveryNote.id==physical.c.delivery_note_id).join(TransferOut,TransferOut.id==physical.c.transfer_out_id)\
        .join(TransferOutLine,TransferOutLine.id==physical.c.transfer_out_line_id).join(Item,Item.id==physical.c.item_id)\
        .join(InventoryReceipt,InventoryReceipt.id==TransferOutLine.inventory_receipt_id).outerjoin(ItemFlavour,FLAVOUR_ON)\
        .outerjoin(used,used.c.delivery_physical_id==physical.c.physical_id).where(physical.c.delivery_note_id.in_(ids)).order_by(physical.c.physical_id)
    result=[]
    for row in db.session.execute(q).mappings():
        record={key:(value.isoformat() if hasattr(value,'isoformat') else str(value) if key.endswith('_id') or key.endswith('_qty') else value) for key,value in row.items()}
        record['delivery_physical_id']=str(row['physical_id']);record['returned_qty']=str(row['physical_qty']-row['net_qty'])
        result.append(record)
    return result


def note_progress(note_ids):
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote,DeliveryNoteLine,DeliveryNotePOLink
    ids=sorted({int(i) for i in note_ids})
    if not ids:return {}
    result={i:dict(delivered_qty=0,pending_qty=0,physical_qty=0,returned_qty=0,assigned_physical_qty=0,uninvoiced_physical_qty=0,
        po_linked=False,invoice_count=0,transfer_count=0,transfer_refs=[],invoice_refs=[]) for i in ids}
    lines=list(db.session.execute(select(DeliveryNoteLine.id,DeliveryNoteLine.delivery_note_id,DeliveryNoteLine.effective_qty).where(DeliveryNoteLine.delivery_note_id.in_(ids))))
    coverage=note_line_coverage(row.id for row in lines)
    for lid,nid,amount in lines:
        covered=min(int(amount),coverage.get(int(lid),0));result[int(nid)]['delivered_qty']+=covered;result[int(nid)]['pending_qty']+=max(0,int(amount)-covered)
    for nid in db.session.scalars(select(DeliveryNote.id).where(DeliveryNote.id.in_(ids),DeliveryNote.operations_order_id.is_not(None))):result[int(nid)]['po_linked']=True
    for nid in db.session.scalars(select(DeliveryNotePOLink.delivery_note_id).where(DeliveryNotePOLink.delivery_note_id.in_(ids),active_po_link()).distinct()):result[int(nid)]['po_linked']=True
    physical=physical_quantities_subquery('note_progress_physical',transfer_line_ids=select(DeliveryPhysical.transfer_out_line_id).where(DeliveryPhysical.delivery_note_id.in_(ids)))
    used=select(DeliveryReconciliationPhysical.delivery_physical_id,func.sum(DeliveryReconciliationPhysical.physical_qty).label('qty')).where(DeliveryReconciliationPhysical.reconciliation_id.in_(active_reconciliation_ids())).group_by(DeliveryReconciliationPhysical.delivery_physical_id).subquery('note_progress_used')
    for nid,original,net,assigned,free in db.session.execute(select(physical.c.delivery_note_id,func.sum(physical.c.physical_qty),func.sum(physical.c.net_qty),
            func.sum(func.least(physical.c.net_qty,func.coalesce(used.c.qty,0))),func.sum(func.greatest(0,physical.c.net_qty-func.coalesce(used.c.qty,0))))
            .outerjoin(used,used.c.delivery_physical_id==physical.c.physical_id).where(physical.c.delivery_note_id.in_(ids)).group_by(physical.c.delivery_note_id)):
        result[int(nid)].update(physical_qty=int(net),returned_qty=int(original-net),assigned_physical_qty=int(assigned),uninvoiced_physical_qty=int(free))
    for nid,tid,ref in db.session.execute(select(DeliveryPhysical.delivery_note_id,TransferOut.id,TransferOut.transfer_ref)
            .join(DeliveryShipment,DeliveryShipment.id==DeliveryPhysical.shipment_id).join(TransferOut,TransferOut.id==DeliveryShipment.transfer_out_id)
            .where(DeliveryPhysical.delivery_note_id.in_(ids)).distinct()):result[int(nid)]['transfer_refs'].append({'id':str(tid),'reference':ref})
    for nid,iid,num in db.session.execute(select(DeliveryPhysical.delivery_note_id,Invoice.id,Invoice.invoice_number)
            .join(DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.delivery_physical_id==DeliveryPhysical.id)
            .join(DeliveryReconciliationCoverage,DeliveryReconciliationCoverage.reconciliation_id==DeliveryReconciliationPhysical.reconciliation_id)
            .join(InvoiceLine,InvoiceLine.id==DeliveryReconciliationCoverage.invoice_line_id).join(Invoice,Invoice.id==InvoiceLine.invoice_id)
            .where(DeliveryPhysical.delivery_note_id.in_(ids),DeliveryReconciliationPhysical.reconciliation_id.in_(active_reconciliation_ids())).distinct()):result[int(nid)]['invoice_refs'].append({'id':str(iid),'reference':num})
    for row in result.values():
        row['transfer_count']=len(row['transfer_refs']);row['invoice_count']=len(row['invoice_refs'])
        if row['invoice_count']:row['po_linked']=True
    return result


def note_po_link_overlap_credit(note_ids, line_ids):
    """Exact issued PO promise not already represented by a later PO link.

    This is only the current notes' own overlap. It cannot release another
    note, booking, hold or financial invoice contribution.
    """
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNoteLine, DeliveryNotePOLink, DeliveryNotePOLinkCoverage
    notes=sorted({int(i) for i in note_ids}); lines=sorted({int(i) for i in line_ids})
    if not notes or not lines:return {}
    original={(int(nid),int(lid)):int(qty) for nid,lid,qty in db.session.execute(select(
        DeliveryNoteLine.delivery_note_id,DeliveryNoteLine.operations_order_line_id,func.sum(DeliveryNoteLine.effective_qty))
        .where(DeliveryNoteLine.delivery_note_id.in_(notes),DeliveryNoteLine.operations_order_line_id.in_(lines))
        .group_by(DeliveryNoteLine.delivery_note_id,DeliveryNoteLine.operations_order_line_id))}
    for nid,lid,qty in db.session.execute(select(DeliveryNotePOLink.delivery_note_id,
            DeliveryNotePOLinkCoverage.operations_order_line_id,func.sum(DeliveryNotePOLinkCoverage.covered_qty))
            .join(DeliveryNotePOLink,DeliveryNotePOLink.id==DeliveryNotePOLinkCoverage.link_id)
            .where(DeliveryNotePOLink.delivery_note_id.in_(notes),DeliveryNotePOLinkCoverage.operations_order_line_id.in_(lines),active_po_link())
            .group_by(DeliveryNotePOLink.delivery_note_id,DeliveryNotePOLinkCoverage.operations_order_line_id)):
        key=(int(nid),int(lid));original[key]=max(0,original.get(key,0)-int(qty))
    credits=defaultdict(int)
    for (nid,lid),qty in original.items():credits[lid]+=qty
    return dict(credits)


def unbilled_note_commitments_by_line_ids(line_ids,exclude_note_ids=()):
    """Outstanding DN promises, excluding the same booked/invoiced obligation.

    This guards new promises separately; the canonical Remaining formula is not
    changed. Exact invoicing allocations are capped against current invoice qty.
    """
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote,DeliveryNoteLine,DeliveryNotePOLink,DeliveryNotePOLinkCoverage
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
    from .models import DeliveryReconciliationCommitment
    ids=sorted({int(i) for i in line_ids})
    if not ids:return {}
    excluded={int(i) for i in exclude_note_ids}
    result=defaultdict(int)
    released=reconciliation_commitments_subquery('dn_commitment_released',line_ids=ids)
    note_released={int(i):int(q) for i,q in db.session.execute(select(released.c.delivery_note_line_id,func.sum(released.c.qty))
        .where(released.c.delivery_note_line_id.is_not(None)).group_by(released.c.delivery_note_line_id))}
    link_released={int(i):int(q) for i,q in db.session.execute(select(released.c.po_link_coverage_id,func.sum(released.c.qty))
        .where(released.c.po_link_coverage_id.is_not(None)).group_by(released.c.po_link_coverage_id))}
    rows=list(db.session.execute(select(DeliveryNoteLine.id,DeliveryNoteLine.delivery_note_id,DeliveryNoteLine.operations_order_line_id,
        DeliveryNoteLine.effective_qty,DeliveryNote.source_booking_header_id)
        .join(DeliveryNote,DeliveryNote.id==DeliveryNoteLine.delivery_note_id)
        .where(DeliveryNoteLine.operations_order_line_id.in_(ids),~DeliveryNote.note_ref.startswith('CV-'),DeliveryNote.status=='ACTIVE').order_by(DeliveryNoteLine.id)))
    headers={int(r.source_booking_header_id) for r in rows if r.source_booking_header_id}
    represented=defaultdict(int)
    if headers:
        invoiced=booking_invoiced_subquery('dn_bound_booking_invoiced')
        for header,line,status,qty,inv in db.session.execute(select(OperationsBooking.booking_header_id,OperationsBooking.operations_entry_id,
                OperationsBooking.status,OperationsBooking.booked_qty,func.coalesce(invoiced.c.invoiced_qty,0))
                .outerjoin(invoiced,invoiced.c.booking_id==OperationsBooking.id).where(OperationsBooking.booking_header_id.in_(headers))):
            represented[(int(header),int(line))]+=int(qty) if status=='AWAITING_DELIVERY' else min(int(qty),int(inv))
    obligations={}
    for row in rows:
        key=(int(row.delivery_note_id),int(row.operations_order_line_id))
        entry=obligations.setdefault(key,{'base':0,'linked':0,'released':0,'header':row.source_booking_header_id})
        entry['base']+=int(row.effective_qty);entry['released']+=note_released.get(int(row.id),0)
    for cid,nid,lid,qty in db.session.execute(select(DeliveryNotePOLinkCoverage.id,DeliveryNotePOLink.delivery_note_id,
            DeliveryNotePOLinkCoverage.operations_order_line_id,DeliveryNotePOLinkCoverage.covered_qty)
            .join(DeliveryNotePOLink,DeliveryNotePOLink.id==DeliveryNotePOLinkCoverage.link_id)
            .join(DeliveryNote,DeliveryNote.id==DeliveryNotePOLink.delivery_note_id)
            .where(DeliveryNotePOLinkCoverage.operations_order_line_id.in_(ids),DeliveryNote.status=='ACTIVE',active_po_link())):
        entry=obligations.setdefault((int(nid),int(lid)),{'base':0,'linked':0,'released':0,'header':None})
        entry['linked']+=int(qty);entry['released']+=link_released.get(int(cid),0)
    for (nid,lid),entry in sorted(obligations.items()):
        # A link to the note's existing exact PO line describes the same promise.
        # Its explicit invoice releases share one budget, never two deductions.
        need=max(0,max(entry['base'],entry['linked'])-entry['released'])
        key=(int(entry['header']),lid) if entry['header'] else None
        overlap=min(need,represented[key]) if key else 0
        if key:represented[key]-=overlap
        if nid not in excluded:result[lid]+=need-overlap
    return dict(result)


def booking_invoice_amendment_credits(invoice_line_ids):
    """Available overlap on this invoice's already explicit active bookings.

    A partial booking invoice may be increased to cover more of its same booked
    source. The credit is the source's actual currently uninvoiced quantity,
    counted once even when several financial revisions reference that booking.
    Unrelated bookings sharing a PO line never enter this set.
    """
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestLine, DeliveryRequestOfferLine, DeliveryRequestOffer
    ids={int(i) for i in invoice_line_ids}
    if not ids:return {}
    explicit=(select(OperationsBooking.id.label('booking_id'),OperationsBooking.operations_entry_id.label('line_id'),OperationsBooking.booked_qty)
        .select_from(BookingInvoiceAllocation)
        .join(InvoiceLine,InvoiceLine.id==BookingInvoiceAllocation.invoice_line_id).join(Invoice,Invoice.id==InvoiceLine.invoice_id)
        .join(OperationsBooking,OperationsBooking.id==BookingInvoiceAllocation.booking_id)
        .outerjoin(DeliveryRequestOfferLine,DeliveryRequestOfferLine.id==BookingInvoiceAllocation.delivery_request_offer_line_id)
        .outerjoin(DeliveryRequestLine,DeliveryRequestLine.id==DeliveryRequestOfferLine.delivery_request_line_id)
        .outerjoin(DeliveryRequestOffer,DeliveryRequestOffer.id==DeliveryRequestOfferLine.offer_id)
        .outerjoin(DeliveryRequest,DeliveryRequest.id==DeliveryRequestOffer.delivery_request_id)
        .where(BookingInvoiceAllocation.invoice_line_id.in_(ids),OperationsBooking.status=='AWAITING_DELIVERY',booking_allocation_source_validity())
        .distinct().subquery('booking_amendment_explicit_sources'))
    total=booking_invoiced_subquery('booking_amendment_total',booking_ids=select(explicit.c.booking_id))
    rows=db.session.execute(select(explicit.c.line_id,
        func.sum(func.greatest(0,explicit.c.booked_qty-func.coalesce(total.c.invoiced_qty,0))))
        .outerjoin(total,total.c.booking_id==explicit.c.booking_id).group_by(explicit.c.line_id))
    return {int(line_id):int(quantity) for line_id,quantity in rows}


def invoice_delivery_details(user,invoice_id,*,loaded=None,coverage_by_line=None):
    """Load one invoice's physical detail with a fixed set of scoped batches.

    All shared-source windows retain their complete source partitions. Only the
    resulting invoice connections, selected shipments and their actual physical
    lines are serialized. Callers that already authorized/loaded this invoice
    can pass ``loaded=(invoice, lines)`` to avoid repeating that work.
    """
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
    invoice,lines=loaded if loaded is not None else _load_invoice(user,int(invoice_id))
    if int(invoice.id)!=int(invoice_id):raise ValueError('Invoice detail scope does not match the requested invoice.')
    by_line={line.id:line for line in lines}
    direct_rows=list(db.session.scalars(select(DeliveryCoverage).where(
        DeliveryCoverage.invoice_line_id.in_(by_line),DeliveryCoverage.revoked_correction_id.is_(None)).order_by(DeliveryCoverage.id)))
    reconciled_rows=list(db.session.execute(select(DeliveryReconciliationCoverage,
        DeliveryReconciliation.method,DeliveryReconciliation.reconciliation_ref)
        .join(DeliveryReconciliation,DeliveryReconciliation.id==DeliveryReconciliationCoverage.reconciliation_id)
        .where(DeliveryReconciliationCoverage.invoice_line_id.in_(by_line),DeliveryReconciliation.revoked_correction_id.is_(None))
        .order_by(DeliveryReconciliationCoverage.id)))
    # Most historical invoices have no physical relationship. Do not build any
    # reconciliation windows for that common case, or invent delivery evidence.
    if not direct_rows and not reconciled_rows:
        return {'rows':[],'groups':[],'transfer_count':0,'coverage_by_line':{}}
    recon_ids={row[0].reconciliation_id for row in reconciled_rows}
    recon_shipments=defaultdict(set)
    if recon_ids:
        for rid,sid in db.session.execute(select(DeliveryReconciliationPhysical.reconciliation_id,DeliveryPhysical.shipment_id)
                .join(DeliveryPhysical,DeliveryPhysical.id==DeliveryReconciliationPhysical.delivery_physical_id)
                .where(DeliveryReconciliationPhysical.reconciliation_id.in_(recon_ids)).distinct()):
            recon_shipments[int(sid)].add(int(rid))
    shipment_ids={row.shipment_id for row in direct_rows}|set(recon_shipments)
    shipments=list(db.session.scalars(select(DeliveryShipment).where(DeliveryShipment.id.in_(shipment_ids))
        .options(joinedload(DeliveryShipment.transfer),joinedload(DeliveryShipment.arrangement)).order_by(DeliveryShipment.id)))
    actual_ids=set(db.session.scalars(select(TransferOutLine.item_id).join(DeliveryPhysical,DeliveryPhysical.transfer_out_line_id==TransferOutLine.id)
        .where(DeliveryPhysical.shipment_id.in_(shipment_ids)).distinct()))
    visible=set(db.session.scalars(select(Item.id).where(Item.id.in_(actual_ids),item_cost_visibility_predicate(user)))) if actual_ids else set()
    if actual_ids!=visible:
        cov=coverage_by_line if coverage_by_line is not None else invoice_coverage_by_line_ids(by_line)
        return {'rows':[],'groups':[],'restricted':True,'transfer_count':len({row.transfer_out_id for row in shipments}),
            'coverage_by_line':{str(k):str(v) for k,v in cov.items()}}
    direct_values,reconciled_values=invoice_coverage_by_association(by_line)
    cov=defaultdict(int)
    direct_by_shipment=defaultdict(list)
    for row in direct_rows:
        direct_by_shipment[row.shipment_id].append(row)
        cov[row.invoice_line_id]+=direct_values.get(row.id,0)
    reconciled_by_id={}
    for row,method,reference in reconciled_rows:
        reconciled_by_id.setdefault(row.reconciliation_id,[]).append((row,method,reference))
        cov[row.invoice_line_id]+=reconciled_values.get(row.id,0)
    if coverage_by_line is not None:cov=coverage_by_line
    physical=physical_quantities_subquery('invoice_details_physical',transfer_line_ids=
        select(DeliveryPhysical.transfer_out_line_id).where(DeliveryPhysical.shipment_id.in_(shipment_ids)))
    physical_by_shipment=defaultdict(list)
    transfer_line_ids=set();note_ids=set()
    for raw in db.session.execute(select(physical,DeliveryPhysical.physical_ref)
            .join(DeliveryPhysical,DeliveryPhysical.id==physical.c.physical_id)
            .where(physical.c.shipment_id.in_(shipment_ids)).order_by(physical.c.physical_id)).mappings():
        physical_by_shipment[raw['shipment_id']].append(raw)
        transfer_line_ids.add(raw['transfer_out_line_id'])
        if raw['delivery_note_id']:note_ids.add(raw['delivery_note_id'])
    transfer_lines={row.id:row for row in db.session.scalars(select(TransferOutLine).where(TransferOutLine.id.in_(transfer_line_ids))
        .options(joinedload(TransferOutLine.inventory_receipt),joinedload(TransferOutLine.item),joinedload(TransferOutLine.location).joinedload(Location.warehouse)))} if transfer_line_ids else {}
    notes=dict(db.session.execute(select(DeliveryNote.id,DeliveryNote.note_ref).where(DeliveryNote.id.in_(note_ids))).all()) if note_ids else {}
    items={row.id:row for row in db.session.execute(select(Item.id,Item.item_name,Item.item_code).where(Item.id.in_({line.item_id for line in lines})))}
    returns_by_line=defaultdict(list)
    if transfer_line_ids:
        for lid,rid,ref,when,qty in db.session.execute(select(TransferOutReturnLine.transfer_out_line_id,
                TransferOutReturn.id,TransferOutReturn.return_ref,TransferOutReturn.created_at,TransferOutReturnLine.return_qty)
                .join(TransferOutReturn,TransferOutReturn.id==TransferOutReturnLine.return_id)
                .where(TransferOutReturnLine.transfer_out_line_id.in_(transfer_line_ids),TransferOutReturn.status=='Confirmed')
                .order_by(TransferOutReturnLine.id)):
            returns_by_line[lid].append({'return_id':str(rid),'reference':ref,'date':when.isoformat(),'quantity':str(qty)})
    result=[];groups=[];transfers=set();shown_reconciliation_coverage=set()
    for shipment in shipments:
        transfer=shipment.transfer;transfers.add(transfer.id);coverages=[]
        for row in direct_by_shipment[shipment.id]:
            line=by_line[row.invoice_line_id];item=items[line.item_id]
            coverages.append({'coverage_id':str(row.id),'invoice_line_id':str(line.id),
                'invoice_line_ref':line.line_ref,'original_item_name':item.item_name,'original_item_code':item.item_code,
                'covered_qty':str(direct_values.get(row.id,0)),'recorded_covered_qty':str(row.covered_qty),
                'connection_method':shipment.arrangement.method})
        for rid in sorted(recon_shipments[shipment.id]):
            for row,method,reference in reconciled_by_id.get(rid,()):
                # One pooled financial relationship can use multiple Transfer
                # Outs; retain its quantity exactly once in the rendered view.
                if row.id in shown_reconciliation_coverage:continue
                shown_reconciliation_coverage.add(row.id)
                line=by_line[row.invoice_line_id];item=items[line.item_id]
                coverages.append({'reconciliation_coverage_id':str(row.id),'invoice_line_id':str(line.id),
                    'invoice_line_ref':line.line_ref,'original_item_name':item.item_name,'original_item_code':item.item_code,
                    'covered_qty':str(reconciled_values.get(row.id,0)),'recorded_covered_qty':str(row.covered_qty),
                    'connection_method':method,'reconciliation_id':str(rid),'reconciliation_ref':reference})
        group={'shipment_id':str(shipment.id),'shipment_ref':shipment.shipment_ref,'arrangement_id':str(shipment.arrangement_id),
            'arrangement_ref':shipment.arrangement.arrangement_ref,'method':shipment.arrangement.method,
            'transfer_id':str(transfer.id),'transfer_ref':transfer.transfer_ref,'transfer_date':transfer.transfer_date.isoformat(),
            'coverage':coverages,'physical':[]}
        for raw in physical_by_shipment[shipment.id]:
            transfer_line=transfer_lines[raw['transfer_out_line_id']];item=transfer_line.item
            note_id=raw['delivery_note_id']
            itemrow={'physical_id':str(raw['physical_id']),'physical_ref':raw['physical_ref'],'item_id':str(item.id),'item_name':stock_name(item,transfer_line.inventory_receipt.flavour),'item_code':stock_code(item,transfer_line.inventory_receipt.flavour),
                'batch':transfer_line.batch,'mfg_date':transfer_line.mfg_date.isoformat() if transfer_line.mfg_date else None,
                'exp_date':transfer_line.exp_date.isoformat() if transfer_line.exp_date else None,'location':location_display_name(transfer_line.location),
                'physical_qty':str(raw['physical_qty']),'returned_qty':str(raw['physical_qty']-raw['net_qty']),'net_physical_qty':str(raw['net_qty']),
                'delivery_note_id':str(note_id) if note_id else None,'delivery_note_ref':notes.get(note_id),'returns':returns_by_line[transfer_line.id]}
            group['physical'].append(itemrow)
            result.append({**{k:v for k,v in group.items() if k not in ('physical','coverage')},**itemrow,
                'coverage':coverages if len(group['physical'])==1 else [],'covered_qty':str(sum(int(c['covered_qty']) for c in coverages)) if len(group['physical'])==1 else None,
                'original_item_name':', '.join(dict.fromkeys(c['original_item_name'] for c in coverages)),
                'invoice_line_id':coverages[0]['invoice_line_id'] if len(coverages)==1 else None,
                'invoice_line_ref':coverages[0]['invoice_line_ref'] if len(coverages)==1 else None})
        groups.append(group)
    return {'rows':result,'groups':groups,'transfer_count':len(transfers),'coverage_by_line':{str(k):str(v) for k,v in cov.items()}}

def additional_note_delivery_commitments_by_line_ids(line_ids):
    """Extra DN quantity beyond the existing canonical delivery/booking guard."""
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote,DeliveryNoteLine
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
    ids=sorted({int(i) for i in line_ids})
    if not ids:return {}
    unbilled=unbilled_note_commitments_by_line_ids(ids)
    if not any(unbilled.values()):return unbilled
    related=defaultdict(int)
    # A source-bound DN and a delivered booking are the same exact PO promise.
    bound=select(DeliveryNoteLine.id,DeliveryNoteLine.operations_order_line_id,DeliveryNoteLine.effective_qty,
        OperationsBooking.id.label('booking_id'),OperationsBooking.booked_qty)
    bound=bound.join(DeliveryNote,DeliveryNote.id==DeliveryNoteLine.delivery_note_id).join(OperationsBooking,
        and_(OperationsBooking.booking_header_id==DeliveryNote.source_booking_header_id,OperationsBooking.operations_entry_id==DeliveryNoteLine.operations_order_line_id))\
        .where(DeliveryNote.status=='ACTIVE',DeliveryNoteLine.operations_order_line_id.in_(ids),OperationsBooking.status=='DELIVERED')
    seen=set();booking_left={}
    for nid,lid,qty,bid,booked in db.session.execute(bound.order_by(OperationsBooking.id,DeliveryNoteLine.id)):
        remaining=booking_left.setdefault(int(bid),int(booked));amount=min(int(qty),remaining);booking_left[int(bid)]-=amount
        related[int(lid)]+=amount;seen.add((int(nid),int(bid)))
    # Existing documents may be selected only at delivery, without source_header.
    for nid,lid,bid,qty in db.session.execute(select(DeliveryNoteLine.id,DeliveryNoteLine.operations_order_line_id,DeliveryShipment.operations_booking_id,func.sum(DeliveryCoverage.covered_qty))
            .join(DeliveryCoverage,DeliveryCoverage.delivery_note_line_id==DeliveryNoteLine.id).join(DeliveryShipment,DeliveryShipment.id==DeliveryCoverage.shipment_id)
            .join(OperationsBooking,OperationsBooking.id==DeliveryShipment.operations_booking_id).join(DeliveryNote,DeliveryNote.id==DeliveryNoteLine.delivery_note_id)
            .where(DeliveryNoteLine.operations_order_line_id.in_(ids),~DeliveryNote.note_ref.startswith('CV-'),DeliveryNote.status=='ACTIVE',OperationsBooking.status=='DELIVERED')
            .group_by(DeliveryNoteLine.id,DeliveryNoteLine.operations_order_line_id,DeliveryShipment.operations_booking_id)):
        if (int(nid),int(bid)) not in seen:related[int(lid)]+=int(qty)
    tracking=tracking_quantity_snapshots_by_line_ids(ids)
    return {identity:max(0,int(amount)-min(related.get(identity,0),int(tracking[identity].delivered_uninvoiced_qty) if identity in tracking else 0)) for identity,amount in unbilled.items()}


def authorized_transfer(user,transfer_id):
    from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import load_note
    authorize(user,'transfer_out')
    transfer=db.session.get(TransferOut,int(transfer_id))
    if transfer is None:raise PermissionError('The Transfer Out is unavailable.')
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
    actual=set(db.session.scalars(select(TransferOutLine.item_id).where(TransferOutLine.transfer_out_id==transfer.id)))
    visible=set(db.session.scalars(select(Item.id).where(Item.id.in_(actual),item_cost_visibility_predicate(user))))
    if actual!=visible:raise PermissionError('Access to every actual transferred item is required.')
    invoices=set(db.session.scalars(select(InvoiceLine.invoice_id).join(DeliveryCoverage,DeliveryCoverage.invoice_line_id==InvoiceLine.id)
        .join(DeliveryShipment,DeliveryShipment.id==DeliveryCoverage.shipment_id).where(DeliveryShipment.transfer_out_id==transfer.id,DeliveryCoverage.revoked_correction_id.is_(None))))
    notes=set(db.session.scalars(select(DeliveryPhysical.delivery_note_id).join(DeliveryShipment,DeliveryShipment.id==DeliveryPhysical.shipment_id)
        .where(DeliveryShipment.transfer_out_id==transfer.id,DeliveryPhysical.delivery_note_id.is_not(None))))
    invoices.update(db.session.scalars(select(InvoiceLine.invoice_id).join(DeliveryReconciliationCoverage,DeliveryReconciliationCoverage.invoice_line_id==InvoiceLine.id)\
        .join(DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.reconciliation_id==DeliveryReconciliationCoverage.reconciliation_id)\
        .join(DeliveryPhysical,DeliveryPhysical.id==DeliveryReconciliationPhysical.delivery_physical_id).join(DeliveryShipment,DeliveryShipment.id==DeliveryPhysical.shipment_id)\
        .where(DeliveryShipment.transfer_out_id==transfer.id,DeliveryReconciliationCoverage.reconciliation_id.in_(active_reconciliation_ids()))))
    if transfer.source_type=='Invoice' and transfer.source_record_id and db.session.scalar(select(DeliveryShipment.id).where(DeliveryShipment.transfer_out_id==transfer.id).limit(1)) is None:invoices.add(int(transfer.source_record_id))
    for identity in sorted(invoices):_load_invoice(user,identity)
    for identity in sorted(notes):load_note(user,identity)
    return transfer


def reconciliation_commitments_subquery(name='customer_financial_commitments',line_ids=None):
    from .models import DeliveryReconciliationCommitment as Commitment
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNotePOLinkCoverage,DeliveryNotePOLink
    active_coverage=select(DeliveryNotePOLinkCoverage.id).join(DeliveryNotePOLink,DeliveryNotePOLink.id==DeliveryNotePOLinkCoverage.link_id).where(active_po_link())
    preceding=func.coalesce(func.sum(Commitment.quantity).over(partition_by=Commitment.invoice_line_id,order_by=Commitment.id,rows=(None,-1)),0)
    statement=select(Commitment.id,Commitment.delivery_note_line_id,Commitment.po_link_coverage_id,Commitment.invoice_line_id,
        case((Invoice.status=='ACTIVE',func.least(Commitment.quantity,func.greatest(0,InvoiceLine.effective_qty-preceding))),else_=0).label('qty'))\
        .join(InvoiceLine,InvoiceLine.id==Commitment.invoice_line_id).join(Invoice,Invoice.id==InvoiceLine.invoice_id)
    statement=statement.where(or_(Commitment.po_link_coverage_id.is_(None),Commitment.po_link_coverage_id.in_(active_coverage)))
    if line_ids is not None:statement=statement.where(InvoiceLine.operations_order_line_id.in_(list(line_ids)))
    return statement.subquery(name)


def note_outstanding_commitments_subquery(name='customer_note_outstanding_commitments',note_ids=None):
    """Outstanding financial promises, with exact same-note PO overlap counted once."""
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote,DeliveryNoteLine,DeliveryNotePOLink,DeliveryNotePOLinkCoverage
    released=reconciliation_commitments_subquery(name+'_released')
    note_released=select(released.c.delivery_note_line_id,func.sum(released.c.qty).label('qty')).where(
        released.c.delivery_note_line_id.is_not(None)).group_by(released.c.delivery_note_line_id).subquery(name+'_note_released')
    link_released=select(released.c.po_link_coverage_id,func.sum(released.c.qty).label('qty')).where(
        released.c.po_link_coverage_id.is_not(None)).group_by(released.c.po_link_coverage_id).subquery(name+'_link_released')
    notes=select(DeliveryNoteLine.delivery_note_id.label('note_id'),DeliveryNoteLine.operations_order_line_id.label('line_id'),
        DeliveryNoteLine.effective_qty.label('base_qty'),literal(0).label('linked_qty'),func.coalesce(note_released.c.qty,0).label('released_qty'))        .join(DeliveryNote,DeliveryNote.id==DeliveryNoteLine.delivery_note_id)        .outerjoin(note_released,note_released.c.delivery_note_line_id==DeliveryNoteLine.id)        .where(DeliveryNote.status=='ACTIVE',~DeliveryNote.note_ref.startswith('CV-'),DeliveryNoteLine.operations_order_line_id.is_not(None))
    links=select(DeliveryNotePOLink.delivery_note_id.label('note_id'),DeliveryNotePOLinkCoverage.operations_order_line_id.label('line_id'),
        literal(0).label('base_qty'),DeliveryNotePOLinkCoverage.covered_qty.label('linked_qty'),func.coalesce(link_released.c.qty,0).label('released_qty'))        .join(DeliveryNotePOLink,DeliveryNotePOLink.id==DeliveryNotePOLinkCoverage.link_id)        .join(DeliveryNote,DeliveryNote.id==DeliveryNotePOLink.delivery_note_id)        .outerjoin(link_released,link_released.c.po_link_coverage_id==DeliveryNotePOLinkCoverage.id).where(DeliveryNote.status=='ACTIVE',active_po_link())
    if note_ids is not None:
        ids=sorted({int(i) for i in note_ids})
        notes=notes.where(DeliveryNoteLine.delivery_note_id.in_(ids));links=links.where(DeliveryNotePOLink.delivery_note_id.in_(ids))
    obligations=union_all(notes,links).subquery(name+'_obligations')
    by_line=select(obligations.c.note_id,obligations.c.line_id,
        func.greatest(0,func.greatest(func.sum(obligations.c.base_qty),func.sum(obligations.c.linked_qty))-
            func.sum(obligations.c.released_qty)).label('qty')).group_by(obligations.c.note_id,obligations.c.line_id).subquery(name+'_by_line')
    return select(by_line.c.note_id,func.sum(by_line.c.qty).label('outstanding_commitment_qty')).group_by(by_line.c.note_id).subquery(name)


def replacement_return_coverage_options(user,transfer_id):
    """Explicit original coverage choices for the existing physical Return form."""
    from SIERRA_HEALTHCARE.app.core.security import module_permissions
    from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNoteLine
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import load_note
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    if not (module_permissions(user,'customer_delivery').edit and module_permissions(user,'delivery_notes_reconcile').edit):return []
    authorize(user,'transfer_return',edit=True)
    transfer=db.session.get(TransferOut,int(transfer_id))
    if transfer is None:raise PermissionError('The Transfer Out is unavailable.')
    arrangements=list(db.session.scalars(select(DeliveryShipment.arrangement_id).join(DeliveryArrangement,DeliveryArrangement.id==DeliveryShipment.arrangement_id)
        .where(DeliveryShipment.transfer_out_id==transfer.id,DeliveryArrangement.method=='REPLACEMENT')))
    corrections=select(DeliveryCoverageAdjustment.coverage_id,func.sum(DeliveryCoverageAdjustment.released_qty).label('qty')).where(DeliveryCoverageAdjustment.coverage_id.in_(select(DeliveryCoverage.id).join(DeliveryShipment,DeliveryShipment.id==DeliveryCoverage.shipment_id).where(DeliveryShipment.arrangement_id.in_(arrangements)))).group_by(DeliveryCoverageAdjustment.coverage_id).subquery('return_options_released')
    result=[];authorized=set()
    for row,used in db.session.execute(select(DeliveryCoverage,func.coalesce(corrections.c.qty,0)).join(DeliveryShipment,DeliveryShipment.id==DeliveryCoverage.shipment_id)
            .outerjoin(corrections,corrections.c.coverage_id==DeliveryCoverage.id).where(DeliveryShipment.arrangement_id.in_(arrangements),DeliveryCoverage.revoked_correction_id.is_(None)).order_by(DeliveryCoverage.id)):
        remaining=int(row.covered_qty)-int(used)
        if remaining<=0:continue
        if row.invoice_line_id:
            line=db.session.get(InvoiceLine,row.invoice_line_id);kind='INVOICE';did=line.invoice_id
            if (kind,did) not in authorized:_load_invoice(user,did);authorized.add((kind,did))
            ref=line.invoice.invoice_number
        else:
            line=db.session.get(DeliveryNoteLine,row.delivery_note_line_id);kind='DELIVERY_NOTE';did=line.delivery_note_id
            if (kind,did) not in authorized:load_note(user,did);authorized.add((kind,did))
            ref=line.note.note_ref
        result.append({'coverage_id':str(row.id),'reconciliation_coverage_id':None,'source_kind':kind,'source_ref':ref,
            'line_ref':line.line_ref,'item_name':line.item.item_name,'item_code':line.item.item_code,
            'covered_qty':str(row.covered_qty),'remaining_qty':str(remaining)})
    reconciliation_ids=select(DeliveryReconciliationPhysical.reconciliation_id).join(DeliveryPhysical,DeliveryPhysical.id==DeliveryReconciliationPhysical.delivery_physical_id)
    reconciliation_ids=reconciliation_ids.join(DeliveryShipment,DeliveryShipment.id==DeliveryPhysical.shipment_id).where(DeliveryShipment.transfer_out_id==transfer.id)
    corrections=select(DeliveryCoverageAdjustment.reconciliation_coverage_id,func.sum(DeliveryCoverageAdjustment.released_qty).label('qty')).where(DeliveryCoverageAdjustment.reconciliation_coverage_id.in_(select(DeliveryReconciliationCoverage.id).where(DeliveryReconciliationCoverage.reconciliation_id.in_(reconciliation_ids)))).group_by(DeliveryCoverageAdjustment.reconciliation_coverage_id).subquery('return_options_recon_released')
    for row,used in db.session.execute(select(DeliveryReconciliationCoverage,func.coalesce(corrections.c.qty,0)).join(DeliveryReconciliation,DeliveryReconciliation.id==DeliveryReconciliationCoverage.reconciliation_id)
            .outerjoin(corrections,corrections.c.reconciliation_coverage_id==DeliveryReconciliationCoverage.id)
            .where(DeliveryReconciliation.method=='REPLACEMENT',DeliveryReconciliation.revoked_correction_id.is_(None),DeliveryReconciliationCoverage.reconciliation_id.in_(reconciliation_ids)).order_by(DeliveryReconciliationCoverage.id)):
        remaining=int(row.covered_qty)-int(used)
        if remaining<=0:continue
        line=db.session.get(InvoiceLine,row.invoice_line_id)
        if ('INVOICE',line.invoice_id) not in authorized:_load_invoice(user,line.invoice_id);authorized.add(('INVOICE',line.invoice_id))
        result.append({'coverage_id':None,'reconciliation_coverage_id':str(row.id),'source_kind':'INVOICE','source_ref':line.invoice.invoice_number,
            'line_ref':line.line_ref,'item_name':line.item.item_name,'item_code':line.item.item_code,'covered_qty':str(row.covered_qty),'remaining_qty':str(remaining)})
    return result
