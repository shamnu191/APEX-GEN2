"""Reviewed domain adapters. Unsupported stock/accounting operations fail closed.

The adapters call existing canonical services. There is no dynamic table lookup,
setattr loop, SQL editor, history deletion or generic snapshot application.
"""
from __future__ import annotations
from datetime import date
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import selectinload, lazyload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import AuditEvent
from .models import AdminActionReversal as Reversal
from .policy import (Assessment, ReversalError, ReversalConflict, canonical_hash,
                     event_handler, field_plan, recorded_changes, unsupported)


def effective_later_events(event, limit=12):
    """Original actions only: skip successfully reverted actions and compensations.

    This is target-scoped; another record's work cannot block or be overwritten.
    A later new original write with the same values still blocks an older edit.
    """
    consumed = exists(select(Reversal.id).where(or_(
        Reversal.original_event_id == AuditEvent.id,
        Reversal.compensation_event_id == AuditEvent.id)))
    return list(db.session.scalars(select(AuditEvent).options(lazyload('*')).where(
        AuditEvent.entity_type == event.entity_type, AuditEvent.entity_id == event.entity_id,
        AuditEvent.id > event.id, AuditEvent.module != 'admin_reversals', ~consumed,
        ~AuditEvent.action.in_(('view','viewed','search','list','export','exported','download','downloaded')),
    ).order_by(AuditEvent.id.desc()).limit(limit)))


def dependency_rows(events):
    return [{'audit_id': str(e.id), 'reference': e.reference or 'Recorded action',
             'summary': e.summary, 'action': e.action} for e in events]


def later_block(event):
    rows = effective_later_events(event)
    if rows:
        return Assessment('blocked', 'A later effective action exists on this record. Review the listed action first; unrelated work will not be overwritten.',
                          handler=event_handler(event), dependencies=dependency_rows(rows))
    return None


def _po_type(event, *, lock=False):
    from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
    statement = select(POType).where(POType.id == event.entity_id)
    if lock:
        statement = statement.with_for_update(of=POType).execution_options(populate_existing=True)
    row = db.session.scalar(statement)
    if row is None:
        return Assessment('history_unavailable', 'The original PO Type record is unavailable. No replacement will be created.')
    changes = recorded_changes(event)
    block = later_block(event)
    if block:
        return block
    current = {'name': row.name, 'background_color': row.background_color, 'is_active': row.is_active}
    proposed, display = field_plan(changes, current)
    if len(proposed['name']) > 64:
        return Assessment('blocked','The earlier name exceeds the existing Audit reference capacity. A reviewed PO Type correction is required; this tool will not truncate its name or history.',handler='PO_TYPE_EDIT',changes=display,correction_endpoint='po_types.list_types')
    # The normal unique constraint and canonical validation are rechecked at commit.
    collision = db.session.scalar(select(POType.id).where(
        POType.id != row.id, func.lower(POType.name) == proposed['name'].lower()).limit(1))
    if collision is not None:
        return Assessment('blocked', 'The earlier PO Type name is now used by another master record. Resolve that name conflict in PO Type Master first.',
                          handler='PO_TYPE_EDIT', changes=display, correction_endpoint='po_types.list_types')
    return Assessment('can_revert', 'Restore this recorded PO Type edit through the canonical PO Type service. Linked rows keep the same master ID.',
        handler='PO_TYPE_EDIT', changes=display,
        effects=['No Inventory, pricing, Invoice values or order quantities change.',
                 'Linked Sales Orders and Invoice rows will show the restored master name/color.',
                 'Historical assignments remain linked if the Type becomes inactive; new assignments follow the normal active-Type rule.',
                 'Sent emails and prior notifications remain recorded. This handler does not send or replay email.'],
        correction_endpoint='po_types.list_types', target=row, proposed=proposed,
        guard={'target_id':str(row.id), 'version':row.updated_at.isoformat(), 'current':current})


def _order_etd(event, *, lock=False):
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderDispatch, PurchaseOrderDispatchLine, PO_STATUS_CANCELLED
    stmt = select(PurchaseOrder).options(lazyload('*')).where(PurchaseOrder.id == event.entity_id)
    if lock:
        stmt = stmt.with_for_update(of=PurchaseOrder).execution_options(populate_existing=True)
    po = db.session.scalar(stmt)
    if po is None:
        return Assessment('history_unavailable', 'The linked Purchase Order is unavailable.')
    changes = recorded_changes(event)
    block = later_block(event)
    if block:
        return block
    current = {'planned_etd': po.planned_etd.isoformat() if po.planned_etd else None}
    proposed, display = field_plan(changes, current)
    if po.status == PO_STATUS_CANCELLED:
        return Assessment('blocked','A cancelled Purchase Order cannot have its plan reversed here.',handler='ORDER_ETD_EDIT',changes=display)
    # Intentionally conservative: any dispatch lineage requires normal correction,
    # rather than implying downstream shipment/receipt activity has been rewound.
    dispatches = list(db.session.scalars(select(PurchaseOrderDispatch).options(lazyload('*'))
                      .where(or_(PurchaseOrderDispatch.purchase_order_id == po.id, exists(select(PurchaseOrderDispatchLine.id).where(PurchaseOrderDispatchLine.dispatch_id == PurchaseOrderDispatch.id, PurchaseOrderDispatchLine.purchase_order_id == po.id))))
                      .order_by(PurchaseOrderDispatch.id).limit(12)))
    if dispatches:
        return Assessment('blocked', 'This order has Dispatch lineage. Use the existing order-level Edit ETD correction after reviewing Shipment/Receipt activity; this tool will not rewind that activity.',
            handler='ORDER_ETD_EDIT', changes=display, correction_endpoint='procurement.open_orders',
            dependencies=[{'reference': getattr(d,'dispatch_ref',None) or f'Dispatch #{d.id}',
                           'record_id':str(d.id), 'summary':'Existing Dispatch linked by Purchase Order ID.'} for d in dispatches])
    return Assessment('can_revert','Restore the recorded order-level Planned ETD before dispatch. Shipment ETD and Supplier Response ETD remain separate.',
        handler='ORDER_ETD_EDIT', changes=display, target=po, proposed=proposed,
        effects=['No PO quantities, shipment status, stock, bookings or invoice totals change.',
                 'If the explicit plan is restored to Not Set, the existing labelled Supplier Response fallback may appear.',
                 'Previously sent emails/documents remain sent and are not recalled or resent.'],
        correction_endpoint='procurement.open_orders',
        guard={'target_id':str(po.id), 'version':po.updated_at.isoformat(), 'status':po.status, 'current':current, 'dispatches':[]})


def _unused_holding(event, *, lock=False):
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import (
        WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line,
        WarehouseStockHoldingPosition as Position, WarehouseHoldingAction as Action,
        WarehouseStockHoldingTransfer as TransferLink)
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.queries import current_line_balances
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut
    from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
    stmt = select(Holding).options(lazyload('*')).where(Holding.id == event.entity_id)
    if lock:
        stmt = stmt.with_for_update(of=Holding).execution_options(populate_existing=True)
    holding = db.session.scalar(stmt)
    if holding is None:
        return Assessment('history_unavailable','The Holding record is unavailable; no reservation will be invented.')
    data = event.event_metadata or {}
    action_id = data.get('action_id')
    if isinstance(action_id, bool) or not isinstance(action_id, int) or action_id <= 0:
        return Assessment('history_unavailable','History unavailable for safe reversal: this Holding predates verified normalized Create action lineage.',correction_endpoint='warehouse_stock_holdings.list_holdings')
    create = db.session.scalar(select(Action).options(lazyload('*')).where(
        Action.id == action_id, Action.holding_id == holding.id, Action.kind == 'CREATE'))
    if create is None or create.actor_id != event.actor_id:
        return Assessment('history_unavailable','The recorded Create action does not match this Holding and original actor.')
    # All normalized later activities count, even if an earlier schema did not
    # also emit a general AuditEvent for them.
    activities = list(db.session.scalars(select(Action).options(lazyload('*')).where(
        Action.holding_id == holding.id, Action.id != create.id).order_by(Action.id).limit(12)))
    transfers = list(db.session.execute(select(TransferLink.transfer_out_id,TransferLink.quantity,TransferOut.transfer_ref)
                     .join(Line, Line.id == TransferLink.holding_line_id).join(TransferOut,TransferOut.id==TransferLink.transfer_out_id)
                     .where(Line.holding_id == holding.id).limit(12)))
    if activities or transfers or holding.status != 'ACTIVE':
        dependencies=[{'reference':holding.holding_ref,'action':a.kind,'record_id':str(a.id),
                       'summary':f'{a.kind.title()} action already affects this reservation.',
                       'transfer_id':str(a.transfer_out_id) if a.transfer_out_id else None} for a in activities]
        dependencies.extend({'reference':t.transfer_ref,'transfer_id':str(t.transfer_out_id),
                             'summary':f'{t.quantity} units have Transfer Out lineage; shipped goods are not automatically returned.'} for t in transfers)
        return Assessment('blocked','This is not an unused Holding. Later release, cancellation or Transfer Out activity must be resolved through its existing correction workflow first.',handler='UNUSED_HOLDING_CREATE',dependencies=dependencies,correction_endpoint='warehouse_stock_holdings.list_holdings')
    if lock:
        # Identical header -> stock-position -> line locking order as normal
        # Holding writes. Relocation shares the physical-position locks.
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.services import _locked_holding
        holding, _, _ = _locked_holding(holding.id)
    balances = current_line_balances(holding.id)
    if not balances or any(int(b['original']) != int(b['remaining']) or int(b['released']) or int(b['transferred']) or int(b['cancelled']) for b in balances.values()):
        return Assessment('blocked','Current reservation quantities do not describe an unused original Holding. No balance correction or backfill is permitted here.',handler='UNUSED_HOLDING_CREATE',correction_endpoint='warehouse_stock_holdings.list_holdings')
    # Batch/item/position details are one joined query, not one lookup per line.
    rows = list(db.session.execute(select(Position.id,Position.holding_line_id,Position.inventory_allocation_id,
        Position.location_id,Position.allocated_qty,Item.item_code,Item.item_name,InventoryReceipt.batch,
        Location.location_kind,Location.aisle_name,Location.rack,Location.level,Warehouse.warehouse_code)
        .join(Line,Line.id==Position.holding_line_id).join(Item,Item.id==Line.item_id)
        .join(InventoryReceipt,InventoryReceipt.id==Position.inventory_receipt_id)
        .join(Location,Location.id==Position.location_id).join(Warehouse,Warehouse.id==Location.warehouse_id)
        .where(Line.holding_id==holding.id,Position.allocated_qty>0).order_by(Position.id)))
    if not rows:
        return Assessment('history_unavailable','No current canonical Holding positions are available.')
    from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import validate_return_location
    source_ids = list(db.session.execute(select(Position.return_location_id, Line.original_location_id, Position.physical_moved_at)
        .join(Line, Line.id == Position.holding_line_id).where(Line.holding_id == holding.id, Position.allocated_qty > 0)))
    if holding.reservation_mode != 'IN_PLACE' and any(r.physical_moved_at is None for r in source_ids):
        return Assessment('blocked','Reconcile this legacy Holding before using Admin reversal.', correction_endpoint='warehouse_stock_holdings.list_holdings')
    ids = {int(r.return_location_id or r.original_location_id) for r in source_ids}
    destinations = {int(l.id): l for l in db.session.scalars(select(Location).where(Location.id.in_(ids)).options(selectinload(Location.warehouse)))}
    try:
        for lid in (ids if holding.reservation_mode != 'IN_PLACE' else ()):
            validate_return_location(destinations.get(lid), holding.warehouse_id)
    except ValueError:
        return Assessment('blocked','An original destination is unavailable. Use Holding cancellation and select an approved return destination.', correction_endpoint='warehouse_stock_holdings.list_holdings')
    total=sum(int(r.allocated_qty) for r in rows)
    if total != sum(int(b['original']) for b in balances.values()):
        return Assessment('blocked','Holding lines and current positions do not reconcile; use existing review controls.')
    display=[]
    for r in rows:
        loc=format_location_display(r.warehouse_code,r.rack,r.level,location_kind=r.location_kind,aisle_name=r.aisle_name)
        display.append({'label':f'{r.item_code} · {r.item_name} / {r.batch} · {loc}',
                        'before':'No Warehouse reservation','after':str(r.allocated_qty),
                        'current':str(r.allocated_qty),'proposed':'0', 'line_id':str(r.holding_line_id)})
    return Assessment('can_revert','Cancel the entire unused Holding through the canonical cancellation service. Remaining held stock moves back to its validated source destinations; Warehouse On Hand stays unchanged.',
        handler='UNUSED_HOLDING_CREATE',changes=display,target=holding,
        proposed={'status':'CANCELLED','warehouse_held':0},
        effects=[f'Warehouse Held decreases by {total:,}; the Holding keeps its original header, lines and history.',
                 'Holding Area decreases and approved original shelves increase equally. Batches, Operations On Hold and Pending Allocation are unchanged.',
                 'Eligible Available may increase by the released amount, subject to current expiry/SFDA/other restrictions.',
                 'Sent communications are not recalled. No receipt, return, shipment or duplicate created email is generated.'],
        correction_endpoint='warehouse_stock_holdings.list_holdings',
        guard={'target_id':str(holding.id),'status':holding.status,'create_action_id':str(create.id),
               'warehouse_id':str(holding.warehouse_id),
               'positions':[[str(r.id),str(r.holding_line_id),str(r.inventory_allocation_id),str(r.location_id),int(r.allocated_qty)] for r in rows],
               'warehouse_held':total})


HANDLERS = {'PO_TYPE_EDIT':_po_type,'ORDER_ETD_EDIT':_order_etd,'UNUSED_HOLDING_CREATE':_unused_holding}


def assess(event, *, lock=False):
    existing=db.session.scalar(select(Reversal).where(Reversal.original_event_id==event.id))
    if existing:
        return Assessment('already_reverted','This original action already has a committed Admin reversal. Its original history is intact.',
            dependencies=[{'audit_id':str(existing.reversal_event_id),'reference':f'Reversal #{existing.id}', 'summary':existing.reason}])
    compensation=db.session.scalar(select(Reversal.id).where(or_(
        Reversal.compensation_event_id==event.id,Reversal.reversal_event_id==event.id)))
    if compensation:
        return Assessment('not_reversible','This is a linked compensation/reversal record, not another original action to toggle. Select the previous effective original action instead.')
    key=event_handler(event)
    if key is None:
        from .dependencies import correction_assessment
        return correction_assessment(event)
    try:
        if not event.entity_id or int(event.entity_id)<=0:
            return Assessment('history_unavailable','The action lacks a canonical affected record ID.')
        result=HANDLERS[key](event,lock=lock)
    except ReversalConflict as exc:
        return Assessment('blocked',str(exc),handler=key)
    except (ValueError,TypeError,KeyError) as exc:
        # Validation errors only; DB exceptions are intentionally not concealed.
        return Assessment('history_unavailable',str(exc) if isinstance(exc,ReversalError) else 'History unavailable for safe reversal: invalid or incomplete domain evidence.',handler=key)
    result.guard={'handler':key,'version':1,'original_event_id':str(event.id),
                  'original_evidence':canonical_hash(event.event_metadata or {}), **result.guard}
    return result


def apply(event, assessment, *, actor_id, reason, nonce):
    """Only callable after assess(lock=True), signed impact match and reauthentication."""
    if assessment.state!='can_revert':
        raise ReversalError('A validated current preview is required.')
    # Capture this target's latest audit identity before the domain operation.
    # A service that fails to append NEW evidence must not reuse old history.
    watermark = db.session.scalar(select(AuditEvent.id).where(
        AuditEvent.module==event.module, AuditEvent.entity_type==event.entity_type,
        AuditEvent.entity_id==event.entity_id).order_by(AuditEvent.id.desc()).limit(1)) or event.id
    if assessment.handler=='PO_TYPE_EDIT':
        from SIERRA_HEALTHCARE.app.modules.po_types.services import save_type
        row=assessment.target
        save_type(actor_id=actor_id,row_id=row.id,can_edit=True,can_status=True,commit=False,
                  payload={**assessment.proposed,'reason':reason,'version':row.updated_at.isoformat()})
        action='po_type_updated'
    elif assessment.handler=='ORDER_ETD_EDIT':
        from SIERRA_HEALTHCARE.app.modules.procurement.order_etd import update_order_planned_etd
        row=assessment.target
        update_order_planned_etd(po_id=row.id,actor_id=actor_id,planned_etd=assessment.proposed['planned_etd'],
                                expected_planned_etd=row.planned_etd,remarks=reason,commit=False)
        action='purchase_order_planned_etd_updated'
    elif assessment.handler=='UNUSED_HOLDING_CREATE':
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.services import cancel_holding
        cancel_holding(holding_id=event.entity_id,actor_id=actor_id,reason=reason,idempotency_key=nonce,commit=False)
        action='cancel'
    else:
        raise ReversalError('No registered reversal handler is available.')
    db.session.flush()
    # The parent locks serialize the canonical domain write and its audit. The
    # newly emitted domain audit is linked so it is never treated as an original
    # action for subsequent step-back operations.
    compensation=db.session.scalar(select(AuditEvent.id).where(
        AuditEvent.id>watermark,AuditEvent.module==event.module,AuditEvent.action==action,
        AuditEvent.entity_type==event.entity_type,AuditEvent.entity_id==event.entity_id,
        AuditEvent.actor_id==actor_id).order_by(AuditEvent.id.desc()).limit(1))
    if compensation is None:
        raise ReversalError('The canonical service did not record a compensating audit event. The reversal was rolled back.')
    return compensation
