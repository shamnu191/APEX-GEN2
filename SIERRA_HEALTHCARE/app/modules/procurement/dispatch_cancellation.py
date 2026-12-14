"""Protected cancellation helpers for existing canonical Dispatch records.

Ready balances are restored by excluding inactive Dispatch allocations from the
existing projection. No new Ready entries, stock, or negative movements are made.
"""
from flask import g, has_request_context
from sqlalchemy import exists, or_, select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.security import module_permissions, verify_current_password
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.workspaces import invalidate_access_state
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch, PurchaseOrderDispatchLine
from SIERRA_HEALTHCARE.app.modules.procurement.ready_models import ReadyDispatchAllocation, ReadyToShip, ReadyToShipLine
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment, ShipmentActivity, WarehouseReceipt


def fresh_dispatch_actor(actor, *, local):
    actor_id = getattr(actor, 'id', None)
    fresh = db.session.scalar(select(User).where(User.id == actor_id).execution_options(populate_existing=True))
    if fresh is None or not fresh.is_active or fresh.access_status != 'ACTIVE':
        raise PermissionError('Active authorized Dispatch access is required.')
    invalidate_access_state(fresh.id)
    if has_request_context():
        g.pop('user_permission_map_' + str(fresh.id), None)
    key = 'factory_confirmed_orders' if local else 'procurement_open_orders'
    if not module_permissions(fresh, key).edit:
        raise PermissionError('Factory Confirmed Orders edit permission is required.' if local else
            'Procurement Open Orders edit permission is required to delete a Dispatch.')
    return fresh


def ready_restoration_payload(dispatch_line_ids):
    """Batched exact source lineage for the audit; does not change any quantity."""
    rows = db.session.execute(select(ReadyDispatchAllocation, ReadyToShipLine, ReadyToShip.ready_ref,
        ReadyToShip.purchase_order_id).join(ReadyToShipLine, ReadyToShipLine.id == ReadyDispatchAllocation.ready_line_id)
        .join(ReadyToShip, ReadyToShip.id == ReadyToShipLine.ready_id)
        .where(ReadyDispatchAllocation.dispatch_line_id.in_(tuple(dispatch_line_ids)))
        .order_by(ReadyDispatchAllocation.id))
    return [{'ready_dispatch_allocation_id': int(a.id), 'ready_line_id': int(line.id),
        'ready_id': int(line.ready_id), 'ready_ref': ref, 'purchase_order_id': int(po_id),
        'purchase_order_line_id': int(line.purchase_order_line_id), 'item_id': int(line.item_id),
        'dispatch_line_id': int(a.dispatch_line_id), 'restored_qty': int(a.quantity),
        'ready_date': line.ready_date.isoformat() if line.ready_date else None}
        for a, line, ref, po_id in rows]


def downstream_dispatch_exists(dispatch_id, shipment_id=None):
    from SIERRA_HEALTHCARE.app.modules.damage_reports.models import WarehouseDamageReport
    from SIERRA_HEALTHCARE.app.modules.shortage_reports.models import WarehouseShortageReport
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InboundReceipt
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() == 'life':
        from SIERRA_HEALTHCARE.app.independent.models import LifeReceiptAcknowledgement as Ack
        if db.session.scalar(select(Ack.id).where(Ack.dispatch_id == int(dispatch_id)).limit(1)):
            return True
    flags = []
    for model in (WarehouseReceipt, WarehouseDamageReport, WarehouseShortageReport, InboundReceipt, InventoryReceipt):
        condition = model.dispatch_id == int(dispatch_id)
        if shipment_id is not None:
            condition = or_(condition, model.shipment_id == int(shipment_id))
        flags.append(exists(select(model.id).where(condition)))
    return bool(db.session.scalar(select(or_(*flags))))


def international_delete_state(shipment, actor):
    """Read-only detail affordance; the mutation service repeats every guard."""
    from SIERRA_HEALTHCARE.app.modules.procurement.services import dispatch_delete_eligibility
    if not module_permissions(actor, 'procurement_open_orders').edit:
        return False, 'Procurement Open Orders edit permission is required.'
    progressed = bool(db.session.scalar(select(exists(select(ShipmentActivity.id).where(
        ShipmentActivity.shipment_id == shipment.id,
        ShipmentActivity.new_status.in_(('IN_TRANSIT', 'ARRIVED_AT_PORT', 'CLEARED_FROM_PORT',
            'ARRIVED_AT_WAREHOUSE', 'RECEIVED_IN_WAREHOUSE')))))))
    return dispatch_delete_eligibility(shipment.dispatch, shipment,
        has_later_progression=progressed, has_downstream=downstream_dispatch_exists(shipment.dispatch_id, shipment.id))


def void_local_dispatch(*, dispatch_id, actor, current_password, reason):
    """Void an authorized LOCAL dispatch only before any dependent receipt.

    Local receiving already locks the canonical PO first. This path takes that
    same PO lock and then the Dispatch/lines before checking actual dependencies.
    Local delivery has no fabricated In Transit or port milestone.
    """
    from SIERRA_HEALTHCARE.app.modules.procurement.services import (ProcurementValidationError, DispatchVoidBlockedError,
        dispatch_delete_eligibility, refresh_po_status)
    from SIERRA_HEALTHCARE.app.modules.factory.dispatch import authorized_dispatch_po
    note = str(reason or '').strip()
    if not note or len(note) > 1000:
        raise ProcurementValidationError('Enter a cancellation reason of at most 1,000 characters.')
    if not current_password:
        raise ProcurementValidationError('Current Password is required.')
    try:
        actor = fresh_dispatch_actor(actor, local=True)
        po_id = db.session.scalar(select(PurchaseOrderDispatch.purchase_order_id).where(
            PurchaseOrderDispatch.id == dispatch_id, PurchaseOrderDispatch.transport_mode == 'LOCAL'))
        if po_id is None:
            raise LookupError('Local Factory Dispatch was not found.')
        po = authorized_dispatch_po(actor, po_id, edit=True, lock=True)
        from ..procurement.factory_progress import managed
        if managed(po.id):
            raise DispatchVoidBlockedError("Production stock has already left. Record the discrepancy in Factory → Ready to Dispatch.")
        dispatch = db.session.scalar(select(PurchaseOrderDispatch).where(PurchaseOrderDispatch.id == dispatch_id,
            PurchaseOrderDispatch.purchase_order_id == po.id, PurchaseOrderDispatch.transport_mode == 'LOCAL')
            .with_for_update().execution_options(populate_existing=True))
        if dispatch is None:
            raise LookupError('Local Factory Dispatch was not found.')
        lines = list(db.session.scalars(select(PurchaseOrderDispatchLine).where(
            PurchaseOrderDispatchLine.dispatch_id == dispatch.id).order_by(PurchaseOrderDispatchLine.id)
            .with_for_update().execution_options(populate_existing=True)))
        if not lines or any(int(line.purchase_order_id) != int(po.id) for line in lines):
            raise DispatchVoidBlockedError('Canonical Dispatch PO lineage is incomplete; cancellation is blocked.')
        # Every historical source line must still be inside the actor's actual
        # Supplier/Factory scope; visibility of one eligible PO line is not enough.
        from SIERRA_HEALTHCARE.app.modules.factory.routing import factory_lines_statement
        from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderLine
        allowed = set(db.session.scalars(factory_lines_statement(actor, po_ids=(po.id,))
            .with_only_columns(PurchaseOrderLine.id)))
        if {int(line.purchase_order_line_id) for line in lines} - allowed:
            raise PermissionError('A Dispatch line is outside your authorized Factory scope.')
        if db.session.scalar(select(Shipment.id).where(Shipment.dispatch_id == dispatch.id).limit(1)) is not None:
            raise DispatchVoidBlockedError('This Dispatch has transport history; use the controlled Shipment correction workflow.')
        eligible, blocked = dispatch_delete_eligibility(dispatch, None,
            has_downstream=downstream_dispatch_exists(dispatch.id))
        if not eligible:
            raise DispatchVoidBlockedError(blocked)
        if not verify_current_password(actor, str(current_password)):
            raise ProcurementValidationError('Incorrect password. Please try again.')
        sources = ready_restoration_payload([line.id for line in lines])
        now = utcnow()
        dispatch.is_active = False; dispatch.void_reason = note; dispatch.voided_by = actor.id
        dispatch.voided_at = now; dispatch.updated_by = actor.id; dispatch.updated_at = now
        po.updated_by = actor.id; po.updated_at = now
        refresh_po_status(po)
        add_audit_event(module='factory', action='factory_dispatch_voided',
            summary=f'{dispatch.dispatch_ref}: local Dispatch voided; original Ready balances restored where applicable.',
            entity_type='purchase_order_dispatch', entity_id=dispatch.id, reference=dispatch.dispatch_ref, actor_id=actor.id,
            metadata={'purchase_order_id': int(po.id), 'reason': note,
                'lines': [{'dispatch_line_id': int(line.id), 'purchase_order_line_id': int(line.purchase_order_line_id),
                    'item_id': int(line.item_id), 'quantity': int(line.dispatched_qty)} for line in lines],
                'restored_ready_sources': sources, 'inventory_changed': False})
        db.session.commit()
        return dispatch
    except Exception:
        db.session.rollback()
        raise
