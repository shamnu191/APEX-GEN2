"""Grouped, read-only Ready balances using canonical confirmation/commitments."""
from sqlalchemy import and_, case, exists, false, func, literal, or_, select, true

from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from .models import FactoryIssuedUnit, PurchaseOrder, PurchaseOrderLine, PurchaseOrderDispatch, PurchaseOrderDispatchLine, SupplierResponseLine, PurchaseOrderCancellationRequest
from .ready_models import ReadyToShip, ReadyToShipLine, ReadyToShipRelease, ReadyDispatchAllocation
from .local_routing import sierra_supplier_condition

FACTORY_PACK_UNITS = ('XCT', 'XPK', 'XBX')


def order_unit_column():
    """Display the immutable order unit on the existing item/supplier join."""
    issued = select(FactoryIssuedUnit.unit).where(
        FactoryIssuedUnit.po_id == PurchaseOrderLine.purchase_order_id,
        FactoryIssuedUnit.item_id == PurchaseOrderLine.item_id).correlate(PurchaseOrderLine).scalar_subquery()
    unit = func.coalesce(issued, Item.factory_order_uom)
    return case((and_(sierra_supplier_condition(), unit.in_(FACTORY_PACK_UNITS)),
                 unit), else_='PCS').label('unit')


def ready_record_scope(actor):
    """Procurement scope or the existing explicitly authorized Factory scope."""
    if not actor or not actor.is_active or actor.access_status != 'ACTIVE':
        return false()
    if module_permissions(actor, 'procurement_open_orders').view:
        return true()
    from SIERRA_HEALTHCARE.app.modules.factory.routing import supplier_scope
    if any(module_permissions(actor, key).view for key in ('factory_order_requests', 'factory_confirmed_orders')):
        return supplier_scope(actor)
    return false()


def ready_line_balances(*, ready_ids=None, ready_line_ids=None, po_line_ids=None):
    release = select(ReadyToShipRelease.ready_line_id.label('id'), func.sum(ReadyToShipRelease.released_qty).label('quantity')).group_by(ReadyToShipRelease.ready_line_id).subquery('rts_released')
    dispatched = (select(ReadyDispatchAllocation.ready_line_id.label('id'), func.sum(ReadyDispatchAllocation.quantity).label('quantity'))
        .join(PurchaseOrderDispatchLine, PurchaseOrderDispatchLine.id == ReadyDispatchAllocation.dispatch_line_id)
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .where(PurchaseOrderDispatch.is_active.is_(True)).group_by(ReadyDispatchAllocation.ready_line_id).subquery('rts_dispatched'))
    released = func.coalesce(release.c.quantity, 0)
    consumed = func.coalesce(dispatched.c.quantity, 0)
    raw = ReadyToShipLine.staged_qty - released - consumed
    statement = (select(ReadyToShipLine.id.label('ready_line_id'), ReadyToShipLine.ready_id,
        ReadyToShipLine.purchase_order_line_id.label('line_id'), ReadyToShipLine.item_id,
        ReadyToShipLine.staged_qty, ReadyToShipLine.ready_date, ReadyToShipLine.created_at.label('staged_at'),
        released.label('released_qty'), consumed.label('dispatched_qty'),
        func.greatest(raw, 0).label('raw_ready_qty'))
        .outerjoin(release, release.c.id == ReadyToShipLine.id)
        .outerjoin(dispatched, dispatched.c.id == ReadyToShipLine.id))
    if ready_ids is not None: statement = statement.where(ReadyToShipLine.ready_id.in_(tuple(ready_ids)))
    if ready_line_ids is not None: statement = statement.where(ReadyToShipLine.id.in_(tuple(ready_line_ids)))
    if po_line_ids is not None: statement = statement.where(ReadyToShipLine.purchase_order_line_id.in_(po_line_ids))
    return statement


def raw_ready_by_po_line(line_ids=None):
    rows = ready_line_balances(po_line_ids=line_ids).subquery('rts_raw_lines')
    return (select(rows.c.line_id, func.sum(rows.c.raw_ready_qty).label('raw_ready_qty'))
        .group_by(rows.c.line_id).subquery('rts_raw_by_po_line'))


def authoritative_line_values(line_ids=None, po_ids=None):
    """One PostgreSQL projection, including prior dispatch/receipt commitments.

    This never adds Ready to physical supply or subtracts the same receipt and
    Dispatch twice. Supplier response existence and Factory approval are gates.
    """
    from .confirmation_queries import confirmation_lines_statement, confirmation_summary_statement
    from .receiving_balance import commitment_totals_by_po_line
    from SIERRA_HEALTHCARE.app.modules.factory.dispatch import factory_dispatch_authority
    from SIERRA_HEALTHCARE.app.modules.factory.lifecycle_models import FactoryOrderRequest
    from SIERRA_HEALTHCARE.app.modules.factory.proposals import pending_proposal_exists
    qty = confirmation_lines_statement(po_ids)
    if line_ids is not None: qty = qty.where(PurchaseOrderLine.id.in_(line_ids))
    qty = qty.add_columns(SupplierResponseLine.ordered_qty.label('response_ordered'),
        SupplierResponseLine.updated_at.label('response_updated_at')).subquery('rts_confirmation')
    requested = line_ids if line_ids is not None else select(PurchaseOrderLine.id)
    commitments = commitment_totals_by_po_line(requested, po_ids, cte_prefix='ready_')
    summary = confirmation_summary_statement(po_ids).subquery('rts_confirmation_header')
    local = sierra_supplier_condition()
    pending_cancel = exists(select(PurchaseOrderCancellationRequest.id).where(
        PurchaseOrderCancellationRequest.purchase_order_id == PurchaseOrder.id,
        PurchaseOrderCancellationRequest.status == 'PENDING'))
    answered = func.coalesce(summary.c.confirmed_lines, 0) + func.coalesce(summary.c.shortfall_lines, 0)
    reviewed = and_(PurchaseOrder.issued_version > 0, PurchaseOrder.document_version == PurchaseOrder.issued_version,
        PurchaseOrderLine.added_version <= PurchaseOrder.issued_version,
        or_(FactoryOrderRequest.id.is_(None), and_(FactoryOrderRequest.document_version == PurchaseOrder.issued_version,
            FactoryOrderRequest.review_status.in_(('NEW', 'ACCEPTED')))),
        func.coalesce(summary.c.unresolved_lines, 0) == 0, answered > 0,
        ~pending_proposal_exists(PurchaseOrder.id))
    from .ready_receipt_scope import resolved_receipt_scope
    from .confirmation_eligibility import confirmation_ready_condition
    valid = and_(Supplier.is_active.is_(True), Item.is_active.is_(True), resolved_receipt_scope(PurchaseOrder.id),
        or_(PurchaseOrder.issued_version > 0, PurchaseOrder.email_status == 'SENT'),
        confirmation_ready_condition(),
        ~PurchaseOrder.status.in_(('CANCELLED', 'CANCELLATION_REQUESTED')), ~pending_cancel,
        qty.c.ordered > 0, qty.c.responded.is_(True), qty.c.confirmed > 0,
        or_(~local, reviewed))
    authority = case((local, factory_dispatch_authority(qty.c.ordered, qty.c.confirmed, qty.c.response_ordered, qty.c.responded)),
        else_=func.greatest(func.least(qty.c.confirmed, qty.c.ordered), 0))
    committed = func.coalesce(commitments.c.committed, 0)
    capacity = case((valid, func.greatest(authority - committed, 0)), else_=0)
    return (select(qty.c.line_id, qty.c.po_id, PurchaseOrder.po_ref, PurchaseOrderLine.line_number,
        PurchaseOrderLine.item_id, Item.item_code, Item.item_name, Item.nupco_code, order_unit_column(),
        PurchaseOrder.supplier_id, Supplier.name.label('supplier_name'),
        case((local, literal('LOCAL')), else_=literal('INTERNATIONAL')).label('workflow'),
        qty.c.ordered.label('active_ordered_qty'), qty.c.confirmed.label('confirmed_qty'),
        authority.label('accepted_confirmed_qty'), committed.label('committed_qty'),
        capacity.label('remaining_capacity'), valid.label('eligible'),
        PurchaseOrder.document_version, PurchaseOrder.issued_version, PurchaseOrder.updated_at.label('po_updated_at'),
        qty.c.response_updated_at, FactoryOrderRequest.review_status.label('factory_review_status'))
        .select_from(qty).join(PurchaseOrderLine, PurchaseOrderLine.id == qty.c.line_id)
        .join(PurchaseOrder, PurchaseOrder.id == qty.c.po_id)
        .join(Item, Item.id == PurchaseOrderLine.item_id).join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .outerjoin(commitments, commitments.c.line_id == qty.c.line_id)
        .outerjoin(summary, summary.c.po_id == PurchaseOrder.id)
        .outerjoin(FactoryOrderRequest, FactoryOrderRequest.purchase_order_id == PurchaseOrder.id))


def active_ready_by_po_line(line_ids=None):
    """Valid active staging for Item Analysis, never cumulative dispatched units."""
    details = ready_details_statement(po_line_ids=line_ids).subquery('rts_active_details')
    statement = select(details.c.line_id, func.sum(details.c.active_ready_qty).label('active_ready_qty'))
    if line_ids is not None: statement = statement.where(details.c.line_id.in_(line_ids))
    return statement.group_by(details.c.line_id).subquery('rts_active_by_po_line')


def ready_details_statement(*, ready_ids=None, ready_line_ids=None, po_line_ids=None):
    # FIFO attribution ensures a later confirmation/cancellation reduction does
    # not give each staging header the entire remaining PO-line allowance.
    selected = select(ReadyToShipLine.purchase_order_line_id).distinct()
    if ready_ids is not None: selected = selected.where(ReadyToShipLine.ready_id.in_(tuple(ready_ids)))
    if ready_line_ids is not None: selected = selected.where(ReadyToShipLine.id.in_(tuple(ready_line_ids)))
    if po_line_ids is not None: selected = selected.where(ReadyToShipLine.purchase_order_line_id.in_(po_line_ids))
    raw = ready_line_balances(po_line_ids=selected).subquery('rts_detail_raw')
    ordered = (select(raw, func.coalesce(func.sum(raw.c.raw_ready_qty).over(
        partition_by=raw.c.line_id, order_by=raw.c.ready_line_id, rows=(None, -1)), 0).label('prior_ready_qty'))
        .subquery('rts_detail_fifo'))
    authority = authoritative_line_values(selected).subquery('rts_detail_authority')
    active = case((and_(ReadyToShip.supplier_id == authority.c.supplier_id,
        ReadyToShip.purchase_order_id == authority.c.po_id, ordered.c.item_id == authority.c.item_id),
        func.least(ordered.c.raw_ready_qty, func.greatest(authority.c.remaining_capacity - ordered.c.prior_ready_qty, 0))), else_=0)
    stmt = (select(ordered, authority.c.po_id, authority.c.po_ref, authority.c.line_number, authority.c.item_code,
        authority.c.item_name, authority.c.nupco_code, authority.c.supplier_id, authority.c.supplier_name,
        authority.c.workflow, authority.c.unit, authority.c.confirmed_qty, authority.c.accepted_confirmed_qty,
        authority.c.active_ordered_qty, authority.c.committed_qty, authority.c.remaining_capacity,
        authority.c.eligible, authority.c.document_version, authority.c.issued_version,
        authority.c.po_updated_at, authority.c.response_updated_at, authority.c.factory_review_status,
        ReadyToShip.ready_ref, ReadyToShip.supplier_id.label('header_supplier_id'), active.label('active_ready_qty'))
        .join(authority, authority.c.line_id == ordered.c.line_id)
        .join(ReadyToShip, ReadyToShip.id == ordered.c.ready_id))
    if ready_ids is not None: stmt = stmt.where(ordered.c.ready_id.in_(tuple(ready_ids)))
    if ready_line_ids is not None: stmt = stmt.where(ordered.c.ready_line_id.in_(tuple(ready_line_ids)))
    return stmt
