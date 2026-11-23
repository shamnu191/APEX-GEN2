"""Line-wise read-only fulfillment progress for the shared current PO status.

Stages are compared independently for every canonical PO line. No sum of
unrelated line quantities decides whether a whole order is complete. The
confirmation and receipt services remain authoritative for their quantities.
"""
from sqlalchemy import and_, case, func, or_, select, union_all

from .confirmation_queries import confirmation_lines_statement, confirmation_stage_lines_statement
from .local_routing import sierra_supplier_condition
from .models import (PurchaseOrder, PurchaseOrderLine, PurchaseOrderDispatch,
                     PurchaseOrderDispatchLine, SupplierResponse, SupplierResponseLine)
from .receiving_balance import receipt_totals_by_po_line
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.shipments.models import (Shipment, ShipmentLine, SHIPMENT_IN_TRANSIT,
    SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE,
    SHIPMENT_RECEIVED_WAREHOUSE)


def operational_line_statement(po_ids=None):
    """Canonical per-line quantities and recorded fulfillment stages (read-only)."""
    from SIERRA_HEALTHCARE.app.modules.factory.dispatch import factory_dispatch_authority

    ids = tuple(int(value) for value in po_ids) if po_ids is not None else None
    selected = select(PurchaseOrderLine.id)
    if ids is not None:
        selected = selected.where(PurchaseOrderLine.purchase_order_id.in_(ids))
    answers = (confirmation_lines_statement(ids)
        .add_columns(SupplierResponseLine.ordered_qty.label('response_ordered'),
                     SupplierResponse.id.label('response_id'))
        .subquery('status_accepted_line_response'))
    confirmation_stages = confirmation_stage_lines_statement(ids).subquery('status_confirmation_stages')
    # A normalized child and its compatibility header are never counted twice.
    normalized = (select(PurchaseOrderDispatchLine.purchase_order_line_id.label('line_id'),
                         PurchaseOrderDispatchLine.dispatched_qty.label('quantity'))
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .outerjoin(Shipment, Shipment.dispatch_id == PurchaseOrderDispatch.id)
        .where(PurchaseOrderDispatch.is_active.is_(True),
               or_(Shipment.id.is_(None), Shipment.is_active.is_(True)),
               PurchaseOrderDispatchLine.purchase_order_line_id.in_(selected)))
    legacy = (select(PurchaseOrderDispatch.purchase_order_line_id.label('line_id'),
                     PurchaseOrderDispatch.dispatched_qty.label('quantity'))
        .outerjoin(Shipment, Shipment.dispatch_id == PurchaseOrderDispatch.id)
        .where(PurchaseOrderDispatch.is_active.is_(True),
               or_(Shipment.id.is_(None), Shipment.is_active.is_(True)),
               PurchaseOrderDispatch.purchase_order_line_id.in_(selected),
               ~select(PurchaseOrderDispatchLine.id).where(
                   PurchaseOrderDispatchLine.dispatch_id == PurchaseOrderDispatch.id).exists()))
    source = union_all(normalized, legacy).subquery('status_active_dispatch_sources')
    dispatches = (select(source.c.line_id, func.sum(source.c.quantity).label('quantity'))
        .group_by(source.c.line_id).subquery('status_dispatch_totals'))
    receipts = receipt_totals_by_po_line(selected, ids)
    stages = {
        'in_transit': (SHIPMENT_IN_TRANSIT,),
        'arrived': (SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT,
                    SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE),
        'cleared': (SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE),
        'warehouse_arrived': (SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE),
    }
    shipments = (select(ShipmentLine.purchase_order_line_id.label('line_id'),
        *[func.sum(case((Shipment.status.in_(codes), ShipmentLine.shipped_qty), else_=0)).label(key)
          for key, codes in stages.items()])
        .join(Shipment, Shipment.id == ShipmentLine.shipment_id)
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == Shipment.dispatch_id)
        .where(Shipment.is_active.is_(True), PurchaseOrderDispatch.is_active.is_(True),
               ShipmentLine.purchase_order_line_id.in_(selected))
        .group_by(ShipmentLine.purchase_order_line_id).subquery('status_shipment_line_stages'))
    local = sierra_supplier_condition(Supplier.name)
    dispatched = func.coalesce(dispatches.c.quantity, 0)
    received = func.coalesce(receipts.c.received, 0)
    # Recorded movement remains historical evidence. It is never a synthetic
    # supplier response, for this line or for an unanswered sibling line.
    responded = and_(answers.c.responded, ~confirmation_stages.c.unresolved)
    confirmed = answers.c.confirmed
    authority = case((local, factory_dispatch_authority(answers.c.ordered, confirmed,
        answers.c.response_ordered, responded)),
        else_=case((responded, func.greatest(func.least(answers.c.ordered, confirmed), 0)), else_=0))
    line_values = (select(answers.c.po_id, answers.c.line_id,
        answers.c.ordered.label('active_ordered'), responded.label('responded'),
        authority.label('authority'), dispatched.label('dispatched'), received.label('received'),
        *[case((local, 0), else_=func.coalesce(shipments.c[key], 0)).label(key) for key in stages])
        .select_from(answers).join(PurchaseOrder, PurchaseOrder.id == answers.c.po_id)
        .join(confirmation_stages, confirmation_stages.c.line_id == answers.c.line_id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .outerjoin(dispatches, dispatches.c.line_id == answers.c.line_id)
        .outerjoin(receipts, receipts.c.line_id == answers.c.line_id)
        .outerjoin(shipments, shipments.c.line_id == answers.c.line_id)
        .subquery('status_current_line_progress'))
    return select(line_values)


def operational_progress_statement(po_ids=None):
    """One aggregate row per PO, with the unchanged line completion rules."""
    line_values = operational_line_statement(po_ids).subquery('status_progress_lines')
    stages = ('in_transit', 'arrived', 'cleared', 'warehouse_arrived')
    applicable = (line_values.c.active_ordered > 0) & (line_values.c.authority > 0)
    waiting = (line_values.c.active_ordered > 0) & ~line_values.c.responded
    return select(line_values.c.po_id,
        func.sum(case((applicable, 1), else_=0)).label('applicable_lines'),
        func.sum(case((waiting, 1), else_=0)).label('waiting_lines'),
        *[func.sum(case((line_values.c[key] > 0, 1), else_=0)).label(key + '_started')
          for key in ('dispatched', 'received', *stages)],
        *[func.sum(case((applicable & (line_values.c[key] < line_values.c.authority), 1), else_=0)).label(key + '_outstanding')
          for key in ('dispatched', 'received', *stages)],
    ).group_by(line_values.c.po_id)


def fulfillment_status_expression(progress):
    """A later actual stage wins; incomplete lines prevent a complete badge."""
    def complete(stage):
        return and_(func.coalesce(progress.c.applicable_lines, 0) > 0,
                    func.coalesce(progress.c.waiting_lines, 0) == 0,
                    func.coalesce(progress.c[stage + '_outstanding'], 0) == 0)
    def started(stage):
        return func.coalesce(progress.c[stage + '_started'], 0) > 0
    return case(
        (started('received'), case((complete('received'), 'RECEIVED_IN_WAREHOUSE'), else_='PARTIALLY_RECEIVED')),
        (started('warehouse_arrived'), case((complete('warehouse_arrived'), 'ARRIVED_AT_WAREHOUSE'), else_='PARTIALLY_ARRIVED')),
        (started('cleared'), case((complete('cleared'), 'CLEARED_FROM_PORT'), else_='PARTIALLY_ARRIVED')),
        (started('arrived'), case((complete('arrived'), 'ARRIVED_AT_PORT'), else_='PARTIALLY_ARRIVED')),
        (started('in_transit'), 'IN_TRANSIT'),
        (started('dispatched'), case((complete('dispatched'), 'FULLY_DISPATCHED'), else_='PARTIALLY_DISPATCHED')),
        else_=None)
