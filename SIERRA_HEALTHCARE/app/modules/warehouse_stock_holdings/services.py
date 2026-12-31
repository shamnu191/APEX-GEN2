"""Atomic physical Holding lifecycle using canonical Inventory and StockActivity.

All ownership, stock, movements, transfer linkage and audit share one transaction.
Historical reservation-only holdings must be explicitly reconciled before use.
"""
from collections import defaultdict
import hashlib
import json

from sqlalchemy import func, select
from sqlalchemy.orm import lazyload, joinedload, selectinload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User, UserModulePermission
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceiptLocation, StockActivity
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import (lock_inventory_receipts, ensure_holding_location,
    validate_return_location, post_internal_movement)
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_HOLDING
from SIERRA_HEALTHCARE.app.modules.transfer_out.services import _load_and_lock_sources, confirm_transfer_out
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .accounting import HoldingError, whole, required_text, request_token, holding_status, plan_consumption
from .models import (
    ACTIVE_STATUSES, WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line,
    WarehouseStockHoldingPosition as Position, WarehouseStockHoldingTransfer as TransferLink,
    WarehouseHoldingAction as Action, WarehouseHoldingActionLine as ActionLine,
)
from .queries import current_line_balances


def exact_transfer_allowed(user):
    """Do not let the legacy Transfer Return alias grant Transfer OUT."""
    from SIERRA_HEALTHCARE.app.federation import WORKSPACE
    from apex_runtime.submodule_access import exact_activity_permissions
    return exact_activity_permissions(user, WORKSPACE, 'transfer_out')['edit']


def _authorize(actor_id, kind, *, permission_scope="warehouse", holding_id=None):
    actor_id = whole(actor_id, "User")
    user = db.session.get(User, actor_id)
    if permission_scope not in {"warehouse", "operations"}:
        raise PermissionError("Unknown Holding permission scope.")
    if permission_scope == "operations":
        from SIERRA_HEALTHCARE.app.independent.database import target
        if target() != "healthcare":
            raise PermissionError("Operations Stock Holding is available only in Sierra Healthcare.")
        if holding_id is not None:
            from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.services import require_origin
            require_origin(holding_id)
    view_key = "operations_stock_holdings" if permission_scope == "operations" else "warehouse_stock_holdings"
    if not user or not user.is_active or not module_permissions(user, view_key).view:
        raise PermissionError("Stock Holding view permission is required.")
    key = f"{permission_scope}_holding_{kind.lower()}"
    if not module_permissions(user, key).edit or (kind == "TRANSFER" and not exact_transfer_allowed(user)):
        raise PermissionError("You do not have permission for this Holding action.")
    return actor_id


def _request(actor_id, token, kind, payload):
    """Serialize retries *before* checking history, even for first-time Create."""
    token = request_token(token)
    digest = hashlib.sha256(json.dumps({"kind": kind, **payload}, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    lock = int.from_bytes(hashlib.sha256(f"apex-whh:{actor_id}:{token}".encode()).digest()[:8], "big", signed=True)
    db.session.execute(select(func.pg_advisory_xact_lock(lock)))
    previous = db.session.scalar(select(Action).where(Action.actor_id == actor_id, Action.idempotency_key == token))
    if previous and (previous.kind != kind or previous.request_hash != digest):
        raise HoldingError("This request identity was already used with different quantities. Refresh before submitting another action.")
    return token, digest, previous



def request_definitely_not_applied(actor_id, idempotency_key):
    """A failed HTTP request can safely be edited only after retry serialization.

    Middleware errors and uncertain responses do not have this acknowledgement;
    their browser identity is retained across reloads until replay is resolved.
    """
    try:
        token = request_token(idempotency_key)
        lock = int.from_bytes(hashlib.sha256(f"apex-whh:{actor_id}:{token}".encode()).digest()[:8], "big", signed=True)
        db.session.execute(select(func.pg_advisory_xact_lock(lock)))
        found = db.session.scalar(select(Action.id).where(Action.actor_id == actor_id, Action.idempotency_key == token))
        return found is None
    except Exception:
        return False
    finally:
        db.session.rollback()


def _result(action, *, replay=False):
    holding = db.session.get(Holding, action.holding_id)
    return {"holding_id": str(action.holding_id), "holding_ref": holding.display_reference,
            "action_id": str(action.id), "kind": action.kind, "replayed": replay,
            "transfer_id": str(action.transfer_out_id) if action.transfer_out_id else None}


def _audit(holding, action, changes):
    add_audit_event(module="warehouse_stock_holdings", action=action.kind.lower(),
                    entity_type="WarehouseStockHolding", entity_id=holding.id, reference=holding.holding_ref,
                    actor_id=action.actor_id, summary=f"{holding.holding_ref}: {action.kind.lower()} stock holding action.",
                    metadata={"action_id": action.id, "reason": action.reason, "held_for": holding.held_for,
                              "purpose": holding.purpose, "reservation_mode": holding.reservation_mode,
                              "warehouse_id": holding.warehouse_id, "transfer_out_id": action.transfer_out_id,
                              "lines": changes})


def _finish(action, commit, replay=False):
    result = _result(action, replay=replay)
    db.session.commit() if commit else db.session.flush()
    return result


def _new_action(holding, actor, kind, token, digest, reason, transfer_id=None):
    action = Action(holding_id=holding.id, actor_id=actor, kind=kind, idempotency_key=token,
                    request_hash=digest, reason=reason, transfer_out_id=transfer_id)
    db.session.add(action)
    db.session.flush()
    return action


def _validate_reconciliation(holding_id):
    rows = current_line_balances(holding_id)
    if not rows:
        raise HoldingError("Holding has no canonical stock lines.")
    for row in rows.values():
        holding_status(**{key: int(row[key]) for key in ("original", "released", "transferred", "cancelled", "remaining")})
    return rows


def _locked_holding(holding_id, *, allow_legacy=False):
    holding = db.session.scalar(select(Holding).options(lazyload("*")).where(Holding.id == holding_id)
                                .with_for_update(of=Holding).execution_options(populate_existing=True))
    if not holding:
        raise HoldingError("Holding was not found.")
    if holding.status not in ACTIVE_STATUSES:
        raise HoldingError("This Holding has no active reservation.")
    ids = tuple(sorted(set(db.session.scalars(select(Position.inventory_allocation_id)
                    .join(Line, Line.id == Position.holding_line_id)
                    .where(Line.holding_id == holding.id, Position.allocated_qty > 0)))))
    if not ids:
        raise HoldingError("This Holding has already been fully released, transferred or cancelled.")
    receipt_ids = tuple(db.session.scalars(select(InventoryReceiptLocation.receipt_id)
                          .where(InventoryReceiptLocation.id.in_(ids)).distinct()))
    _, locked_allocations = lock_inventory_receipts(receipt_ids)
    if not set(ids).issubset(locked_allocations):
        raise HoldingError("A reserved Inventory position no longer exists.")
    lines = list(db.session.scalars(select(Line).where(Line.holding_id == holding.id).order_by(Line.id)
                                  .with_for_update(of=Line).execution_options(populate_existing=True)))
    positions = list(db.session.scalars(select(Position).join(Line, Line.id == Position.holding_line_id)
                    .where(Line.holding_id == holding.id).order_by(Position.id)
                    .with_for_update(of=Position).execution_options(populate_existing=True)))
    if {p.inventory_allocation_id for p in positions if p.allocated_qty > 0} - set(ids):
        raise HoldingError("Stock moved while loading. Refresh and retry with the same request identity.")
    _validate_reconciliation(holding.id)
    if not allow_legacy:
        _validate_physical_positions(holding, positions, locked_allocations)
    return holding, {int(line.id): line for line in lines}, positions


def _validate_physical_positions(holding, positions, allocations=None):
    active = [p for p in positions if p.allocated_qty > 0]
    in_place = holding.reservation_mode == 'IN_PLACE'
    if in_place and holding.purpose != 'CELIAC':
        from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.services import require_origin
        require_origin(holding.id)
    if in_place:
        if any(p.physical_moved_at is not None or p.movement_activity_id is not None for p in active):
            raise HoldingError('An in-place reservation cannot claim a physical Holding Area movement.')
    elif any(p.physical_moved_at is None or p.movement_activity_id is None for p in active):
        raise HoldingError("This legacy Holding requires Admin physical-stock reconciliation before Release, Cancel or Transfer. No stock was changed.")
    ids = {int(p.inventory_allocation_id) for p in active}
    if not ids:
        return
    if allocations is None:
        allocations = {int(a.id): a for a in db.session.scalars(select(InventoryReceiptLocation)
            .where(InventoryReceiptLocation.id.in_(ids)).options(joinedload(InventoryReceiptLocation.location)))}
    for p in active:
        a = allocations.get(int(p.inventory_allocation_id))
        if (not a or int(a.receipt_id) != int(p.inventory_receipt_id) or int(a.location_id) != int(p.location_id)
            or (a.location.location_kind not in {'PHYSICAL', 'AISLE'} or a.location.is_system if in_place
                else a.location.location_kind != LOCATION_KIND_HOLDING or not a.location.is_system)
            or int(a.location.warehouse_id or 0) != int(holding.warehouse_id)):
            raise HoldingError("Holding position lineage is inconsistent. Admin review is required.")
    balances = inventory_location_balance_subquery("validate_physical_holding", allocation_ids=tuple(ids))
    for b in db.session.execute(select(balances.c.raw_remaining_qty, balances.c.warehouse_held_qty, balances.c.unavailable_shelf_qty,
            balances.c.allocated_qty).where(balances.c.allocation_id.in_(ids))):
        if int(b.raw_remaining_qty or 0) < int(b.warehouse_held_qty or 0) + int(b.allocated_qty or 0) + int(b.unavailable_shelf_qty):
            raise HoldingError("Physical stock at the reserved location is below its commitments. Admin review is required.")


def _move_metadata(holding, line, kind, position=None):
    return {"movement_type": "WAREHOUSE_HOLDING", "holding_action": kind,
            "holding_id": int(holding.id), "holding_ref": holding.holding_ref,
            "holding_line_id": int(line.id), "holding_position_id": int(position.id) if position else None,
            "original_allocation_id": int(line.original_allocation_id),
            "original_location_id": int(line.original_location_id)}


def create_holding(*, actor_id, warehouse_id, held_for, remarks, lines, idempotency_key, commit=True,
                   permission_scope="warehouse", required_items=None, holding_purpose="GENERAL"):
    try:
        if holding_purpose not in {'GENERAL', 'CELIAC'} or (holding_purpose == 'CELIAC' and permission_scope != 'warehouse'):
            raise HoldingError('Select a supported Holding purpose.')
        if holding_purpose == 'CELIAC':
            from SIERRA_HEALTHCARE.app.independent.database import target
            if target() != 'healthcare':
                raise PermissionError('Celiac Holding is available only in Sierra Healthcare.')
        actor = _authorize(actor_id, "CREATE", permission_scope=permission_scope)
        wid = whole(warehouse_id, "Warehouse")
        recipient = required_text(held_for, "Held For", 255)
        reason = required_text(remarks, "Remarks")
        if not isinstance(lines, list) or not 1 <= len(lines) <= 500:
            raise HoldingError("Add between 1 and 500 Inventory positions.")
        combined = defaultdict(int)
        for row in lines:
            if not isinstance(row, dict):
                raise HoldingError("Invalid Holding line.")
            aid = whole(row.get("allocation_id"), "Inventory position")
            combined[aid] += whole(row.get("quantity"), "Hold Quantity")
            whole(combined[aid], "Combined Hold Quantity")
        payload = {"warehouse_id": wid, "held_for": recipient, "reason": reason, "lines": sorted(combined.items())}
        if holding_purpose == 'CELIAC':
            payload['holding_purpose'] = 'CELIAC'
        if permission_scope == "operations":
            from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.rules import normalize_draft
            targets, entries = normalize_draft(required_items, lines)
            payload.update(origin="operations", required_items=sorted(targets.items()),
                           identities=[entries[key] for key in sorted(entries)])
        elif holding_purpose == 'CELIAC' and required_items is not None:
            from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.rules import normalize_draft
            if not isinstance(required_items, list) or any(not isinstance(item, dict) for item in required_items):
                raise HoldingError('Prepare valid Item quantities before saving Celiac Holding.')
            targets, entries = normalize_draft([
                {'item_id': item.get('item_id'), 'required_qty': item.get('quantity')}
                for item in required_items], lines)
            selected = defaultdict(int)
            for entry in entries.values():
                selected[entry['item_id']] += entry['quantity']
            if dict(selected) != targets:
                raise HoldingError('Each Item must have its full required holding quantity selected before saving.')
            payload.update(required_items=sorted(targets.items()),
                identities=[entries[key] for key in sorted(entries)])
        elif required_items is not None:
            raise HoldingError("Item targets belong to an item-based stock Holding workflow.")
        token, digest, previous = _request(actor, idempotency_key, "CREATE", payload)
        if previous:
            return _finish(previous, commit, replay=True)
        if permission_scope == 'warehouse' and holding_purpose != 'CELIAC':
            raise HoldingError('New Warehouse Holding requires an active booking and its exact physical allocations. Select the booking before preparing Holding.')
        warehouse = db.session.get(Warehouse, wid)
        if not warehouse or not warehouse.is_active:
            raise HoldingError("Select an active Warehouse.")
        if permission_scope == "operations":
            from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.queries import lock_fefo_sources
            from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.services import validate_selection
            lock_fefo_sources(wid, tuple(targets), tuple(combined))
            validate_selection(wid, targets, entries, complete=True)
        # Canonical source validation includes expiry, SFDA, flags and commitments.
        sources = _load_and_lock_sources(sorted(combined.items()), transfer_date=business_today())
        if holding_purpose == 'CELIAC':
            from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
            from SIERRA_HEALTHCARE.app.modules.items.models import Item
            item_ids = {int(row.stock_source.receipt.item_id) for row in sources}
            allowed_items = set(db.session.scalars(select(Item.id).where(Item.id.in_(item_ids),
                item_cost_visibility_predicate(db.session.get(User, actor)))))
            if item_ids != allowed_items:
                raise PermissionError('You do not have permission to reserve one of the selected items.')
            if required_items is not None:
                for normalized in sources:
                    source = normalized.stock_source
                    entry = entries.get(int(source.id))
                    if entry is None or any(entry[key] != actual for key, actual in (
                            ('item_id', int(source.receipt.item_id)), ('inventory_id', int(source.receipt_id)),
                            ('location_id', int(source.location_id)), ('quantity', int(normalized.quantity)))):
                        raise HoldingError(f'Inventory allocation {source.id} no longer matches the selected Item, batch, location or quantity. Review that stock position.')
        if any(int(row.stock_source.location.warehouse_id or 0) != wid for row in sources):
            raise HoldingError("Every selected stock position must belong to this Warehouse.")
        if any(row.stock_source.location.location_kind not in {"PHYSICAL", "AISLE"} for row in sources):
            raise HoldingError("Select stock from a physical shelf/root or an approved storage aisle.")
        for row in sources:
            validate_return_location(row.stock_source.location, wid)
        in_place = permission_scope == 'operations' or holding_purpose == 'CELIAC'
        holding_location = None if in_place else ensure_holding_location(wid, actor)
        holding = Holding(holding_ref=next_serial_reference("OH" if permission_scope == "operations" else "WHH"), warehouse_id=wid, held_for=recipient,
                          remarks=reason, created_by=actor, status="ACTIVE",
                          reservation_mode='IN_PLACE' if in_place else 'PHYSICAL', purpose=holding_purpose)
        db.session.add(holding); db.session.flush()
        if permission_scope == "operations":
            from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.models import OperationsStockHoldingOrigin
            db.session.add(OperationsStockHoldingOrigin(holding_id=holding.id,
                required_items={str(iid): str(qty) for iid, qty in targets.items()}))
        added = []
        for normalized in sources:
            source = normalized.stock_source
            line = Line(holding_id=holding.id, item_id=source.receipt.item_id, inventory_receipt_id=source.receipt_id,
                        original_allocation_id=source.id, original_location_id=source.location_id,
                        held_qty=normalized.quantity, transferred_qty=0)
            added.append(line)
        db.session.add_all(added); db.session.flush()
        positions = []
        for line, normalized in zip(added, sources):
            target, activity = normalized.stock_source, None
            if not in_place:
                target, activity = post_internal_movement(source=normalized.stock_source,
                    destination=holding_location, quantity=int(line.held_qty), actor_id=actor,
                    reason=reason, metadata=_move_metadata(holding, line, "CREATE"))
            pos = Position(holding_line_id=line.id, inventory_receipt_id=line.inventory_receipt_id,
                inventory_allocation_id=target.id, location_id=target.location_id, allocated_qty=line.held_qty,
                physical_moved_at=utcnow() if activity else None, movement_activity_id=activity.id if activity else None,
                return_location_id=line.original_location_id)
            positions.append(pos)
            db.session.add(pos)
        db.session.flush()
        _validate_physical_positions(holding, positions)
        _validate_reconciliation(holding.id)
        action = _new_action(holding, actor, "CREATE", token, digest, reason)
        _audit(holding, action, [{"holding_line_id": line.id, "item_id": line.item_id,
                                "inventory_allocation_id": line.original_allocation_id,
                                "location_id": line.original_location_id, "quantity": line.held_qty,
                                **({"holding_position_id": position.id,
                                    "inventory_receipt_id": line.inventory_receipt_id,
                                    "batch_number": source.stock_source.receipt.batch,
                                    "mfg_date": source.stock_source.receipt.mfg_date.isoformat(),
                                    "exp_date": source.stock_source.receipt.exp_date.isoformat()}
                                   if holding_purpose == 'CELIAC' else {})}
                                for line, position, source in zip(added, positions, sources)])
        return _finish(action, commit)
    except Exception:
        db.session.rollback()
        raise


def mutate_holding(*, holding_id, actor_id, kind, lines=None, reason, idempotency_key, transfer_date=None, return_locations=None, commit=True, permission_scope="warehouse", delivery_payload=None, reviewed=None):
    """RELEASE/CANCEL move stock back; TRANSFER consumes actual Holding stock."""
    try:
        existing = db.session.get(Holding, whole(holding_id, 'Holding'))
        if existing is not None and existing.reservation_mode == 'BOOKED':
            if permission_scope != 'warehouse' or kind != 'RELEASE':
                raise HoldingError('Booked stock uses its original booking Transfer Out, or Return to Storage. Holding does not cancel the booking.')
            from .booked import return_booked_holding
            rows = [dict(row, return_location_id=row.get('return_location_id') or
                (return_locations or {}).get(str(row.get('position_id'))) or
                (return_locations or {}).get(row.get('position_id'))) for row in (lines or [])]
            return return_booked_holding(actor_id=actor_id, holding_id=holding_id, lines=rows,
                reason=reason, idempotency_key=idempotency_key, commit=commit)
        if kind not in {"RELEASE", "CANCEL", "TRANSFER"}:
            raise HoldingError("Unsupported Holding action.")
        actor = _authorize(actor_id, kind, permission_scope=permission_scope, holding_id=holding_id)
        hid = whole(holding_id, "Holding")
        reason = required_text(reason, "Release reason" if kind == "RELEASE" else "Cancellation reason" if kind == "CANCEL" else "Transfer remarks")
        raw = lines if lines is not None else []
        if not isinstance(raw, list) or len(raw) > 1000 or any(not isinstance(row, dict) for row in raw):
            raise HoldingError("Invalid Holding quantity rows.")
        # Canonical request signature makes order/type variations on a retry
        # equivalent, but any changed positive quantity is rejected.
        canonical = []
        for row in raw:
            qty = whole(row.get("quantity"), allow_zero=True)
            if qty:
                canonical.append({"holding_line_id": whole(row.get("holding_line_id"), "Holding line"),
                                  "position_id": whole(row["position_id"], "Position") if row.get("position_id") not in (None, "") else None,
                                  "quantity": qty})
        canonical.sort(key=lambda r: (r["holding_line_id"], r["position_id"] or 0, r["quantity"]))
        if return_locations is None:
            return_locations = {}
        if not isinstance(return_locations, dict) or len(return_locations) > 1000:
            raise HoldingError("Invalid return destinations.")
        destinations = {whole(k, "Holding position"): whole(v, "Return Location") for k, v in return_locations.items()}
        if kind == "TRANSFER" and destinations:
            raise HoldingError("Transfer Out does not accept return destinations.")
        token, digest, previous = _request(actor, idempotency_key, kind, {
            "holding_id": hid, "lines": canonical if kind != "CANCEL" else [], "reason": reason,
            "return_locations": sorted(destinations.items()),
            "transfer_date": str(transfer_date or "") if kind == "TRANSFER" else "",
            **({"delivery_payload": delivery_payload} if delivery_payload is not None else {})})
        if previous:
            return _finish(previous, commit, replay=True)
        if kind == "TRANSFER" and not isinstance(delivery_payload, dict):
            raise HoldingError("Connect an Invoice or Delivery Note through Customer Delivery before transferring held stock.")
        holding, business_lines, positions = _locked_holding(hid)
        if holding.purpose == 'CELIAC' and kind == 'TRANSFER':
            raise HoldingError('Celiac Holding is reserved for accepted Celiac Delivery Requests. Release unused stock before an unrelated delivery.')
        in_place = holding.reservation_mode == 'IN_PLACE'
        if in_place and destinations:
            raise HoldingError('In-place release keeps the current physical location; no return destination is permitted.')
        plan = plan_consumption(canonical, positions, cancel_all=kind == "CANCEL")
        if holding.purpose == 'CELIAC':
            from .celiac import assert_release_available
            if not in_place or any(row['position_id'] is None for row in canonical):
                raise HoldingError('Select exact Celiac Holding positions for logical release.')
            assert_release_available(plan, positions, reviewed)
        by_id = {int(p.id): p for p in positions}
        if set(destinations) - {int(s.position_id) for s in plan}:
            raise HoldingError("A return destination does not belong to the selected Holding quantities.")
        destination_rows = {}
        source_rows = {}
        if kind != "TRANSFER" and not in_place:
            target_ids = {int(destinations.get(int(p.id)) or p.return_location_id or business_lines[p.holding_line_id].original_location_id)
                          for p in positions if int(p.id) in {int(step.position_id) for step in plan}}
            destination_rows = {int(l.id): l for l in db.session.scalars(select(Location)
                .where(Location.id.in_(target_ids)).order_by(Location.id).options(selectinload(Location.warehouse))
                .with_for_update(read=True, of=Location).execution_options(populate_existing=True))}
            for target_id in target_ids:
                validate_return_location(destination_rows.get(target_id), holding.warehouse_id)
            source_rows = {int(a.id): a for a in db.session.scalars(select(InventoryReceiptLocation)
                .where(InventoryReceiptLocation.id.in_({p.inventory_allocation_id for p in positions}))
                .options(joinedload(InventoryReceiptLocation.location), joinedload(InventoryReceiptLocation.receipt)))}
        source_totals = defaultdict(int)
        links = defaultdict(int)
        changes = []
        for step in plan:
            pos = by_id[step.position_id]
            movement = target = None
            if kind != "TRANSFER" and not in_place:
                destination_id = int(destinations.get(int(pos.id)) or pos.return_location_id or business_lines[step.line_id].original_location_id)
                target, movement = post_internal_movement(source=source_rows[int(pos.inventory_allocation_id)],
                    destination=destination_rows[destination_id], quantity=step.quantity, actor_id=actor, reason=reason,
                    metadata=_move_metadata(holding, business_lines[step.line_id], kind, pos))
            pos.allocated_qty -= step.quantity
            if kind == "TRANSFER":
                business_lines[step.line_id].transferred_qty += step.quantity
                source_totals[int(pos.inventory_allocation_id)] += step.quantity
                links[(step.line_id, int(pos.inventory_allocation_id))] += step.quantity
            changes.append({"holding_line_id": step.line_id, "holding_position_id": pos.id,
                            "item_id": business_lines[step.line_id].item_id, "inventory_receipt_id": pos.inventory_receipt_id,
                            "inventory_allocation_id": pos.inventory_allocation_id, "location_id": pos.location_id,
                            "quantity": step.quantity, "held_before_qty": step.before_line_qty, "held_after_qty": step.after_line_qty,
                            "movement_activity_id": movement.id if movement else None,
                            "destination_allocation_id": target.id if target else None,
                            "destination_location_id": target.location_id if target else None})
        db.session.flush()
        transfer = None
        if kind == "TRANSFER":
            # Release ONLY this action's own reservation while the source rows
            # remain locked. Both changes roll back if canonical TRO rejects.
            from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import confirm_delivery
            from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut
            delivery_result = confirm_delivery(db.session.get(User, actor), delivery_payload, commit=False,
                _holding_sources=None if in_place else dict(source_totals),
                _physical_lines=dict(source_totals), _holding_internal=True)
            transfer_ids = delivery_result.get("transfer_ids") or []
            if len(transfer_ids) != 1:
                raise HoldingError("A Holding delivery must create one linked Transfer Out transaction.")
            transfer = db.session.get(TransferOut, int(transfer_ids[0]))
            if transfer is None:
                raise HoldingError("The source-connected Holding Transfer Out could not be reloaded.")
            physical = {int(row.inventory_receipt_location_id): row for row in transfer.lines}
            db.session.add_all([TransferLink(holding_line_id=lid, transfer_out_id=transfer.id,
                transfer_out_line_id=physical[aid].id, inventory_allocation_id=aid, quantity=qty)
                for (lid, aid), qty in links.items()])
            # Preserve 0090 storage states. The complete lifecycle is derived
            # from original / released / transferred / cancelled / remaining.
            holding.status = "PARTIALLY TRANSFERRED" if any(p.allocated_qty > 0 for p in positions) else "TRANSFERRED OUT"
        elif kind == "CANCEL":
            holding.status = "CANCELLED"
            holding.cancelled_by, holding.cancelled_at, holding.cancel_reason = actor, utcnow(), reason
        action = _new_action(holding, actor, kind, token, digest, reason, transfer.id if transfer else None)
        db.session.add_all([ActionLine(action_id=action.id, **{k: v for k, v in row.items() if k != "item_id"}) for row in changes])
        db.session.flush()
        _validate_reconciliation(hid)
        _validate_physical_positions(holding, positions)
        _audit(holding, action, changes)
        return _finish(action, commit)
    except Exception:
        db.session.rollback()
        raise


def release_holding(**kwargs):
    return mutate_holding(kind="RELEASE", **kwargs)


def release_items_for_inventory_removal(*, holding_id, item_ids, actor_id, removal_run):
    """Release selected ownership for immediate removal in the caller's transaction.

The physical stock stays at its actual source location until the composing
canonical removal records the outgoing adjustment there. This avoids inventing
a return-to-shelf movement or requiring an obsolete return shelf to be active.
No commit occurs here. The caller must remove the units and verify zero before
committing; the RUNNING, administrator-owned run is required as authority.
"""
    from uuid import UUID, uuid5
    from SIERRA_HEALTHCARE.app.modules.admin_inventory_removal.models import AdminInventoryRemovalRun
    actor = _authorize(actor_id, "RELEASE")
    user = db.session.get(User, actor)
    if (not user.is_admin or not isinstance(removal_run, AdminInventoryRemovalRun)
            or removal_run.status != "RUNNING" or removal_run.actor_id != actor
            or removal_run.workspace != "healthcare"):
        raise PermissionError("A current central administrator item-removal transaction is required.")
    selected = {int(value) for value in item_ids}
    holding, business_lines, positions = _locked_holding(int(holding_id), allow_legacy=True)
    selected_positions = [p for p in positions if business_lines[p.holding_line_id].item_id in selected and p.allocated_qty > 0]
    if not selected_positions:
        return None
    reason = f"{removal_run.removal_ref}: {removal_run.remarks}"
    token = str(uuid5(UUID(removal_run.request_key), "holding:" + str(holding.id)))
    _, digest, previous = _request(actor, token, "RELEASE", {"removal_run_id": removal_run.id,
        "holding_id": holding.id, "items": sorted(selected), "reason": reason})
    if previous:
        return _result(previous, replay=True)
    plan = plan_consumption([{"holding_line_id": p.holding_line_id, "position_id": p.id,
                              "quantity": int(p.allocated_qty)} for p in selected_positions], positions)
    by_id = {p.id: p for p in positions}
    changes = []
    for step in plan:
        position = by_id[step.position_id]
        position.allocated_qty -= step.quantity
        changes.append({"holding_line_id": step.line_id, "holding_position_id": position.id,
            "inventory_receipt_id": position.inventory_receipt_id,
            "inventory_allocation_id": position.inventory_allocation_id, "location_id": position.location_id,
            "quantity": step.quantity, "held_before_qty": step.before_line_qty, "held_after_qty": step.after_line_qty})
    action = _new_action(holding, actor, "RELEASE", token, digest, reason)
    db.session.add_all([ActionLine(action_id=action.id, **row) for row in changes])
    db.session.flush()
    _validate_reconciliation(holding.id)
    _audit(holding, action, changes)
    return _result(action)


def cancel_holding(**kwargs):
    return mutate_holding(kind="CANCEL", **kwargs)


def transfer_holding(**kwargs):
    return mutate_holding(kind="TRANSFER", **kwargs)
