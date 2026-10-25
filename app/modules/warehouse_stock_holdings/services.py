"""Atomic reservations and durable partial release; no independent stock engine.

Physical mutation is delegated ONLY to canonical confirm_transfer_out.
CREATE/RELEASE/CANCEL never call Inventory/receiving/placement/return posting.
The public methods own commit/rollback, like the existing ERP services.
"""
from collections import defaultdict
import hashlib
import json

from sqlalchemy import func, select
from sqlalchemy.orm import lazyload

from app.core.audit import add_audit_event
from app.core.models import User, UserModulePermission
from app.core.references import next_serial_reference
from app.core.security import module_permissions
from app.core.timezone import business_today, utcnow
from app.extensions import db
from app.modules.inventory.models import InventoryReceiptLocation
from app.modules.transfer_out.services import _load_and_lock_sources, confirm_transfer_out
from app.modules.warehouses.models import Warehouse
from .accounting import HoldingError, whole, required_text, request_token, holding_status, plan_consumption
from .models import (
    ACTIVE_STATUSES, WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line,
    WarehouseStockHoldingPosition as Position, WarehouseStockHoldingTransfer as TransferLink,
    WarehouseHoldingAction as Action, WarehouseHoldingActionLine as ActionLine,
)
from .queries import current_line_balances


def exact_transfer_allowed(user):
    """Do not let the legacy Transfer Return alias grant Transfer OUT."""
    if not getattr(user, "is_active", False):
        return False
    if getattr(user, "is_admin", False):
        return True
    return bool(db.session.scalar(select(UserModulePermission.can_edit).where(
        UserModulePermission.user_id == user.id, UserModulePermission.permission_key == "transfer_out")))


def _authorize(actor_id, kind):
    actor_id = whole(actor_id, "User")
    user = db.session.get(User, actor_id)
    if not user or not user.is_active or not module_permissions(user, "warehouse_stock_holdings").view:
        raise PermissionError("Warehouse Holding view permission is required.")
    key = {"CREATE": "warehouse_holding_create", "RELEASE": "warehouse_holding_release",
           "CANCEL": "warehouse_holding_cancel", "TRANSFER": "warehouse_holding_transfer"}[kind]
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
    return {"holding_id": str(action.holding_id), "holding_ref": holding.holding_ref,
            "action_id": str(action.id), "kind": action.kind, "replayed": replay,
            "transfer_id": str(action.transfer_out_id) if action.transfer_out_id else None}


def _audit(holding, action, changes):
    add_audit_event(module="warehouse_stock_holdings", action=action.kind.lower(),
                    entity_type="WarehouseStockHolding", entity_id=holding.id, reference=holding.holding_ref,
                    actor_id=action.actor_id, summary=f"{holding.holding_ref}: {action.kind.lower()} reservation action.",
                    metadata={"action_id": action.id, "reason": action.reason, "held_for": holding.held_for,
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


def _locked_holding(holding_id):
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
    # Match consuming workflows' ordered position locks; do not lock nullable
    # eager joins. Relocation does not lock Holding headers or action records.
    locked_ids = tuple(db.session.scalars(select(InventoryReceiptLocation.id)
                       .where(InventoryReceiptLocation.id.in_(ids)).order_by(InventoryReceiptLocation.id).with_for_update()))
    if set(locked_ids) != set(ids):
        raise HoldingError("A reserved Inventory position no longer exists.")
    lines = list(db.session.scalars(select(Line).where(Line.holding_id == holding.id).order_by(Line.id)
                                  .with_for_update(of=Line).execution_options(populate_existing=True)))
    positions = list(db.session.scalars(select(Position).join(Line, Line.id == Position.holding_line_id)
                    .where(Line.holding_id == holding.id).order_by(Position.id)
                    .with_for_update(of=Position).execution_options(populate_existing=True)))
    if {p.inventory_allocation_id for p in positions if p.allocated_qty > 0} - set(ids):
        raise HoldingError("Stock moved while loading. Refresh and retry with the same request identity.")
    _validate_reconciliation(holding.id)
    return holding, {int(line.id): line for line in lines}, positions


def create_holding(*, actor_id, warehouse_id, held_for, remarks, lines, idempotency_key, commit=True):
    try:
        actor = _authorize(actor_id, "CREATE")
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
            combined[aid] += whole(row.get("quantity"), "Hold Qty")
            whole(combined[aid], "Combined Hold Qty")
        token, digest, previous = _request(actor, idempotency_key, "CREATE", {
            "warehouse_id": wid, "held_for": recipient, "reason": reason, "lines": sorted(combined.items())})
        if previous:
            return _finish(previous, commit, replay=True)
        warehouse = db.session.get(Warehouse, wid)
        if not warehouse or not warehouse.is_active:
            raise HoldingError("Select an active Warehouse.")
        # Canonical source validation includes expiry, SFDA, flags, other
        # commitments and actual locked stock; no receipt/posting service runs.
        sources = _load_and_lock_sources(sorted(combined.items()), transfer_date=business_today())
        if any(int(row.stock_source.location.warehouse_id or 0) != wid for row in sources):
            raise HoldingError("Every selected stock position must belong to this Warehouse.")
        holding = Holding(holding_ref=next_serial_reference("WHH"), warehouse_id=wid, held_for=recipient,
                          remarks=reason, created_by=actor, status="ACTIVE")
        db.session.add(holding); db.session.flush()
        added = []
        for normalized in sources:
            source = normalized.stock_source
            line = Line(holding_id=holding.id, item_id=source.receipt.item_id, inventory_receipt_id=source.receipt_id,
                        original_allocation_id=source.id, original_location_id=source.location_id,
                        held_qty=normalized.quantity, transferred_qty=0)
            added.append(line)
        db.session.add_all(added); db.session.flush()
        db.session.add_all([Position(holding_line_id=line.id, inventory_receipt_id=line.inventory_receipt_id,
                                    inventory_allocation_id=line.original_allocation_id,
                                    location_id=line.original_location_id, allocated_qty=line.held_qty) for line in added])
        db.session.flush()
        _validate_reconciliation(holding.id)
        action = _new_action(holding, actor, "CREATE", token, digest, reason)
        _audit(holding, action, [{"holding_line_id": line.id, "item_id": line.item_id,
                                "inventory_allocation_id": line.original_allocation_id,
                                "location_id": line.original_location_id, "quantity": line.held_qty} for line in added])
        return _finish(action, commit)
    except Exception:
        db.session.rollback()
        raise


def mutate_holding(*, holding_id, actor_id, kind, lines=None, reason, idempotency_key, transfer_date=None, commit=True):
    """RELEASE and CANCEL remove reservation only; TRANSFER uses canonical TRO."""
    try:
        if kind not in {"RELEASE", "CANCEL", "TRANSFER"}:
            raise HoldingError("Unsupported Holding action.")
        actor = _authorize(actor_id, kind)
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
        token, digest, previous = _request(actor, idempotency_key, kind, {
            "holding_id": hid, "lines": canonical if kind != "CANCEL" else [], "reason": reason,
            "transfer_date": str(transfer_date or "") if kind == "TRANSFER" else ""})
        if previous:
            return _finish(previous, commit, replay=True)
        holding, business_lines, positions = _locked_holding(hid)
        plan = plan_consumption(canonical, positions, cancel_all=kind == "CANCEL")
        by_id = {int(p.id): p for p in positions}
        source_totals = defaultdict(int)
        links = defaultdict(int)
        changes = []
        for step in plan:
            pos = by_id[step.position_id]
            pos.allocated_qty -= step.quantity
            if kind == "TRANSFER":
                business_lines[step.line_id].transferred_qty += step.quantity
                source_totals[int(pos.inventory_allocation_id)] += step.quantity
                links[(step.line_id, int(pos.inventory_allocation_id))] += step.quantity
            changes.append({"holding_line_id": step.line_id, "holding_position_id": pos.id,
                            "item_id": business_lines[step.line_id].item_id, "inventory_receipt_id": pos.inventory_receipt_id,
                            "inventory_allocation_id": pos.inventory_allocation_id, "location_id": pos.location_id,
                            "quantity": step.quantity, "held_before_qty": step.before_line_qty, "held_after_qty": step.after_line_qty})
        db.session.flush()
        transfer = None
        if kind == "TRANSFER":
            # Release ONLY this action's own reservation while the source rows
            # remain locked. Both changes roll back if canonical TRO rejects.
            transfer = confirm_transfer_out(actor_id=actor, destination_type="Hospital" if holding.hospital_id else "Other",
                destination_name=holding.held_for, external_reference=holding.holding_ref,
                transfer_date=transfer_date or business_today(), remarks=reason,
                lines=[{"allocation_id": aid, "quantity": qty} for aid, qty in sorted(source_totals.items())],
                source_type="Other", source_record_id=holding.id, commit=False)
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
        _audit(holding, action, changes)
        return _finish(action, commit)
    except Exception:
        db.session.rollback()
        raise


def release_holding(**kwargs):
    return mutate_holding(kind="RELEASE", **kwargs)


def cancel_holding(**kwargs):
    return mutate_holding(kind="CANCEL", **kwargs)


def transfer_holding(**kwargs):
    return mutate_holding(kind="TRANSFER", **kwargs)
