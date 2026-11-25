"""Authorized, transactional external fulfilment and descriptive penalties.

The caller owns commit/rollback. Inventory, invoices and original ordered
quantities are never modified here. An external fulfilment quantity contributes
once through the shared tracking aggregate, and never through Invoice Quantity.
"""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, localcontext
from hashlib import sha256
import json
import re
from uuid import uuid4

from sqlalchemy import func, select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from .models import OperationsOrder, OperationsOrderLine
from .fulfillment_models import SalesDOEEntry, SalesDOEReversal, SalesPOPenalty, SalesPOPenaltyCorrection
from .fulfillment_aggregates import fulfillment_summaries_by_line_ids, penalty_records_for_lines
from .sales_scope import operations_line_scope_predicate, scope_for_user
from .tracking_quantities import tracking_quantity_snapshots_by_line_ids


class FulfillmentValidationError(ValueError):
    status_code = 400


class FulfillmentConflict(FulfillmentValidationError):
    status_code = 409


class FulfillmentAuthenticationError(FulfillmentValidationError):
    status_code = 401


class FulfillmentNotFound(FulfillmentValidationError):
    status_code = 404


def _require_actor(actor, capability=None):
    from SIERRA_HEALTHCARE.app.independent.database import target, database_identity
    if target() != "healthcare":
        raise PermissionError("Sales PO fulfilment belongs to Sierra Healthcare.")
    if not (getattr(actor, "is_authenticated", False) and getattr(actor, "is_active", False)
            and getattr(actor, "access_status", None) == "ACTIVE"
            and module_permissions(actor, "operations_order_tracking").view):
        raise PermissionError("Sales PO access is required.")
    from flask import has_request_context, session
    if has_request_context() and str(session.get("auth_version", "")) != str(actor.auth_version):
        raise FulfillmentAuthenticationError("Your session has expired. Sign in again before continuing.")
    if capability and not module_permissions(actor, capability).edit:
        raise PermissionError("Your account is not authorized for this Sales PO action.")
    if capability:
        database_identity(db.session.connection(), "healthcare")


def capabilities(actor):
    _require_actor(actor)
    post = module_permissions(actor, "sales_doe_post").edit
    reverse = module_permissions(actor, "sales_doe_reverse").edit
    return {"post_doe": post, "reverse_doe": reverse,
        "manage_penalties": module_permissions(actor, "sales_penalty_manage").edit,
        "view_doe_money": bool(not scope_for_user(actor).restricted or post or reverse)}


def _actor_lock(actor):
    # Serializes stable operation tokens even when two tabs target different POs.
    db.session.execute(select(User.id).where(User.id == actor.id).with_for_update()).scalar_one()


def get_line(actor, line_id, *, lock=False):
    _require_actor(actor)
    if lock:
        from .closure import lock_order_for_line
        lock_order_for_line(line_id)
    stmt = select(OperationsOrderLine).where(OperationsOrderLine.id == line_id)
    scope = operations_line_scope_predicate(actor)
    if scope is not None:
        stmt = stmt.where(scope)
    if lock:
        stmt = stmt.with_for_update(of=OperationsOrderLine).execution_options(populate_existing=True)
    line = db.session.scalar(stmt)
    if line is None:
        raise FulfillmentNotFound("This Sales PO line is unavailable to your account.")
    return line


def _require_open(line):
    if not line.is_active or line.is_cancelled or line.order.is_closed or line.order.po_status != 'Active':
        raise FulfillmentConflict("This PO or line is closed, cancelled or removed. Use the authorized PO workflow before posting DOE.")
    if line.line_type != "NORMAL" or not line.item_id or line.item is None:
        raise FulfillmentValidationError("DOE requires an active normal Sales PO line linked to its canonical Item.")


def _data(payload, allowed):
    if not isinstance(payload, dict) or set(payload) - set(allowed):
        raise FulfillmentValidationError("Submit only the fields provided by this Sales PO action.")
    return payload


def _text(value, label, *, required=False, maximum=2000):
    value = str(value or "").strip()
    if required and not value:
        raise FulfillmentValidationError(f"{label} is required.")
    if len(value) > maximum or any(ord(char) < 32 and char not in "\n\r\t" for char in value):
        raise FulfillmentValidationError(f"{label} must contain valid text of at most {maximum:,} characters.")
    return value or None


def _token(payload):
    token = str(payload.get("submission_token") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", token):
        raise FulfillmentValidationError("Reopen this form before submitting the transaction.")
    return token


def _digest(payload, subject):
    return sha256(json.dumps({"subject": subject, "payload": payload}, sort_keys=True,
        separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def _whole(value):
    if isinstance(value, bool) or len(str(value).strip()) > 19 or not re.fullmatch(r"[0-9]+", str(value).strip()):
        raise FulfillmentValidationError("DOE Quantity must be a positive whole stock unit.")
    quantity = int(str(value).strip())
    if not 0 < quantity <= 9223372036854775807:
        raise FulfillmentValidationError("DOE Quantity is outside the supported positive quantity range.")
    return quantity


def _rate(value):
    if value is None or isinstance(value, bool) or str(value).strip() == "":
        raise FulfillmentValidationError("Enter DOE Unit Price Difference, including 0 when no difference applies.")
    try:
        number = Decimal(str(value).strip())
        if not number.is_finite() or abs(number) > Decimal("999999999999999.999") or number != number.quantize(Decimal("0.001")):
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        raise FulfillmentValidationError("DOE Unit Price Difference must be finite with no more than three decimal places.") from None
    return number.quantize(Decimal("0.001"))


def _date(value, label):
    try:
        return date.fromisoformat(str(value))
    except (ValueError, TypeError):
        raise FulfillmentValidationError(f"Enter a valid {label}.") from None


def _prior(model, actor, token, digest):
    row = db.session.scalar(select(model).where(model.created_by == actor.id, model.submission_token == token))
    if row is not None and row.payload_digest != digest:
        raise FulfillmentConflict("This submission was already used with different values. Reopen the form.")
    return row


def _touch(lines, actor, at):
    orders = {}
    for line in lines:
        line.updated_by = actor.id
        line.updated_at = at
        orders[line.operations_order_id] = line.order
    for order in orders.values():
        order.updated_by = actor.id
        order.updated_at = at


def post_doe(actor, line_id, payload):
    _require_actor(actor, "sales_doe_post")
    payload = _data(payload, {"quantity", "unit_price_difference", "effective_date", "remarks", "submission_token", "updated_at"})
    token = _token(payload); digest = _digest(payload, f"line:{line_id}")
    _actor_lock(actor)
    line = get_line(actor, line_id, lock=True)
    prior = _prior(SalesDOEEntry, actor, token, digest)
    if prior is not None:
        return prior, False
    _require_open(line)
    try:
        expected_update = datetime.fromisoformat(str(payload.get("updated_at") or "").replace("Z", "+00:00"))
        current_update = line.updated_at
        same_version = expected_update.tzinfo is not None and current_update.tzinfo is not None and expected_update == current_update
    except (TypeError, ValueError):
        same_version = False
    if not same_version:
        raise FulfillmentConflict("This PO line changed after it was opened. Refresh its quantities before posting DOE.")
    quantity = _whole(payload.get("quantity"))
    rate = _rate(payload.get("unit_price_difference"))
    effective_date = _date(payload.get("effective_date"), "DOE Date")
    remarks = _text(payload.get("remarks"), "Remarks")
    snap = tracking_quantity_snapshots_by_line_ids([line.id])[int(line.id)]
    # Uninvoiced physical delivery cannot be fulfilled again by another company.
    # Pending requests are claims on the same requirement; use their maximum
    # with an existing Warehouse hold, not their sum (which would count twice).
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.services import active_requested_qty_by_entry
    pending = int(active_requested_qty_by_entry([line.id]).get(line.id, 0))
    protected = max(snap.invoiced_qty + snap.opening_delivered_qty, int(line.delivered or 0)) + snap.doe_qty + snap.booked_qty + max(snap.on_hold_qty, pending)
    capacity = min(snap.remaining_qty, snap.quantity - protected)
    if quantity > capacity:
        raise FulfillmentConflict(f"DOE Quantity exceeds the eligible fulfilment balance of {max(0, capacity):,}. "
            f"Effective invoiced: {snap.invoiced_qty:,}; delivered: {int(line.delivered or 0):,}; "
            f"DOE: {snap.doe_qty:,}; booked: {snap.booked_qty:,}; on hold: {snap.on_hold_qty:,}; "
            f"pending Delivery Requests: {pending:,}. Resolve conflicting commitments through their existing workflows.")
    with localcontext() as context:
        context.prec = 50
        value = (Decimal(quantity) * rate).quantize(Decimal("0.001"))
    at = utcnow()
    row = SalesDOEEntry(doe_reference="DOE-" + uuid4().hex.upper(), operations_order_id=line.operations_order_id,
        operations_order_line_id=line.id, item_id=line.item_id, quantity=quantity, unit_price_difference=rate,
        doe_value=value, effective_date=effective_date, remarks=remarks, submission_token=token,
        payload_digest=digest, created_by=actor.id, created_at=at)
    db.session.add(row); _touch([line], actor, at); db.session.flush()
    add_audit_event(module="operations", action="sales_doe_posted", summary="External fulfilment recorded on the Sales PO line.",
        entity_type="sales_doe_entry", entity_id=row.id, reference=row.doe_reference, actor_id=actor.id,
        metadata={"operations_order_id": line.operations_order_id, "operations_order_line_id": line.id,
            "item_id": line.item_id, "quantity": quantity, "unit_price_difference": str(rate), "doe_value": str(value),
            "effective_date": effective_date.isoformat(), "remarks": remarks, "remaining_before": snap.remaining_qty,
            "remaining_after": snap.remaining_qty - quantity})
    return row, True


def reverse_doe(actor, entry_id, payload):
    _require_actor(actor, "sales_doe_reverse")
    payload = _data(payload, {"reason", "submission_token"})
    token = _token(payload); digest = _digest(payload, f"doe:{entry_id}")
    reason = _text(payload.get("reason"), "Reversal reason", required=True)
    _actor_lock(actor)
    entry = db.session.get(SalesDOEEntry, entry_id)
    if entry is None:
        raise FulfillmentNotFound("DOE transaction was not found.")
    line = get_line(actor, entry.operations_order_line_id, lock=True)
    prior = _prior(SalesDOEReversal, actor, token, digest)
    if prior is not None:
        return prior, entry, False
    existing = db.session.scalar(select(SalesDOEReversal).where(SalesDOEReversal.doe_entry_id == entry.id))
    if existing is not None:
        raise FulfillmentConflict("This DOE transaction has already been reversed. Its authoritative history is unchanged.")
    _require_open(line)
    snap = tracking_quantity_snapshots_by_line_ids([line.id])[int(line.id)]
    if snap.doe_qty < entry.quantity or snap.remaining_qty < 0:
        raise FulfillmentConflict("The line has inconsistent fulfilment or commitment quantities. Review those records before reversing DOE.")
    at = utcnow()
    row = SalesDOEReversal(doe_entry_id=entry.id, reason=reason, submission_token=token,
        payload_digest=digest, created_by=actor.id, created_at=at)
    db.session.add(row); _touch([line], actor, at); db.session.flush()
    add_audit_event(module="operations", action="sales_doe_reversed", summary="External fulfilment reversed with its original record preserved.",
        entity_type="sales_doe_reversal", entity_id=row.id, reference=entry.doe_reference, actor_id=actor.id,
        metadata={"doe_entry_id": entry.id, "operations_order_id": line.operations_order_id,
            "operations_order_line_id": line.id, "quantity": entry.quantity, "reason": reason,
            "remaining_before": snap.remaining_qty, "remaining_after": snap.remaining_qty + entry.quantity})
    return row, entry, True


def _penalty_lines(actor, order_id, line_id=None):
    order = db.session.scalar(select(OperationsOrder).where(OperationsOrder.id == order_id)
        .with_for_update().execution_options(populate_existing=True))
    if order is None:
        raise FulfillmentNotFound("Sales PO was not found.")
    if line_id is not None:
        line = get_line(actor, line_id, lock=True)
        if line.operations_order_id != order.id:
            raise FulfillmentValidationError("The selected line does not belong to this Sales PO.")
        return [line]
    lines = list(db.session.scalars(select(OperationsOrderLine).where(
        OperationsOrderLine.operations_order_id == order.id).order_by(OperationsOrderLine.id)
        .with_for_update().execution_options(populate_existing=True)))
    scope = operations_line_scope_predicate(actor)
    if scope is not None:
        visible = set(db.session.scalars(select(OperationsOrderLine.id).where(
            OperationsOrderLine.operations_order_id == order.id, scope)))
        if any(line.id not in visible for line in lines):
            raise PermissionError("A PO-wide penalty requires access to every line. Record a permitted line-specific penalty instead.")
    if not lines:
        raise FulfillmentValidationError("This PO has no lines to associate with the penalty.")
    return lines


def _penalty_values(payload):
    return {"description": _text(payload.get("description"), "Penalty Description", required=True, maximum=4000),
        "penalty_date": _date(payload.get("penalty_date"), "Penalty Date") if payload.get("penalty_date") not in (None, "") else None,
        "remarks": _text(payload.get("remarks"), "Supporting details")}


def add_penalty(actor, order_id, payload):
    _require_actor(actor, "sales_penalty_manage")
    payload = _data(payload, {"operations_order_line_id", "description", "penalty_date", "remarks", "submission_token"})
    token = _token(payload); digest = _digest(payload, f"order:{order_id}")
    line_id = payload.get("operations_order_line_id")
    if line_id not in (None, ""):
        line_id = _whole(line_id)
    else:
        line_id = None
    _actor_lock(actor)
    lines = _penalty_lines(actor, order_id, line_id)
    prior = _prior(SalesPOPenalty, actor, token, digest)
    if prior is not None:
        return prior, False
    values = _penalty_values(payload); at = utcnow()
    row = SalesPOPenalty(penalty_reference="PEN-" + uuid4().hex.upper(), operations_order_id=order_id,
        operations_order_line_id=line_id, **values, submission_token=token, payload_digest=digest,
        created_by=actor.id, created_at=at)
    db.session.add(row); _touch(lines, actor, at); db.session.flush()
    add_audit_event(module="operations", action="sales_penalty_recorded", summary="Sales PO penalty description recorded.",
        entity_type="sales_po_penalty", entity_id=row.id, reference=row.penalty_reference, actor_id=actor.id,
        metadata={"operations_order_id": order_id, "operations_order_line_id": line_id,
            "description": row.description, "penalty_date": row.penalty_date.isoformat() if row.penalty_date else None, "remarks": row.remarks})
    return row, True


def correct_penalty(actor, penalty_id, payload):
    _require_actor(actor, "sales_penalty_manage")
    payload = _data(payload, {"description", "penalty_date", "remarks", "reason", "submission_token", "expected_version"})
    token = _token(payload); digest = _digest(payload, f"penalty:{penalty_id}")
    _actor_lock(actor)
    penalty = db.session.get(SalesPOPenalty, penalty_id)
    if penalty is None:
        raise FulfillmentNotFound("Penalty record was not found.")
    lines = _penalty_lines(actor, penalty.operations_order_id, penalty.operations_order_line_id)
    prior = _prior(SalesPOPenaltyCorrection, actor, token, digest)
    if prior is not None:
        return prior, penalty, False
    version = int(db.session.scalar(select(func.coalesce(func.max(SalesPOPenaltyCorrection.version), 1))
        .where(SalesPOPenaltyCorrection.penalty_id == penalty.id)))
    if str(payload.get("expected_version")) != str(version):
        raise FulfillmentConflict("This penalty changed. Refresh its history before correcting it.")
    values = _penalty_values(payload)
    reason = _text(payload.get("reason"), "Correction reason", required=True)
    at = utcnow()
    row = SalesPOPenaltyCorrection(penalty_id=penalty.id, version=version + 1, **values, reason=reason,
        submission_token=token, payload_digest=digest, created_by=actor.id, created_at=at)
    db.session.add(row); _touch(lines, actor, at); db.session.flush()
    add_audit_event(module="operations", action="sales_penalty_corrected", summary="Sales PO penalty corrected with prior descriptions preserved.",
        entity_type="sales_po_penalty_correction", entity_id=row.id, reference=penalty.penalty_reference, actor_id=actor.id,
        metadata={"penalty_id": penalty.id, "operations_order_id": penalty.operations_order_id,
            "operations_order_line_id": penalty.operations_order_line_id, "description": row.description,
            "version": row.version, "reason": reason})
    return row, penalty, True


def line_history(actor, line_id):
    line = get_line(actor, line_id)
    perms = capabilities(actor)
    snap = tracking_quantity_snapshots_by_line_ids([line.id])[int(line.id)]
    summary = fulfillment_summaries_by_line_ids([line.id])[int(line.id)]
    entries = list(db.session.execute(select(SalesDOEEntry, SalesDOEReversal)
        .outerjoin(SalesDOEReversal, SalesDOEReversal.doe_entry_id == SalesDOEEntry.id)
        .where(SalesDOEEntry.operations_order_line_id == line.id).order_by(SalesDOEEntry.created_at.desc(), SalesDOEEntry.id.desc())))
    penalties, corrections = penalty_records_for_lines([line.id], [line.operations_order_id])
    money = perms["view_doe_money"]
    def evidence(record):
        return {"id": str(record.id), "description": record.description, "penalty_date": record.penalty_date.isoformat() if record.penalty_date else None,
            "remarks": record.remarks or "", "created_by": str(record.created_by), "created_at": record.created_at.isoformat(),
            "version": getattr(record, "version", 1), "reason": getattr(record, "reason", "")}
    return {"ok": True, "line": {"id": str(line.id), "operations_order_id": str(line.operations_order_id),
        "po_number": line.order.external_po_number, "line_number": line.line_number,
        "item_name": line.item.item_name if line.item else line.product_description,
        "item_code": line.item.item_code if line.item else line.item_code,
        "quantity": snap.quantity, "remaining_qty": snap.remaining_qty, "doe_qty": snap.doe_qty,
        "doe_value": str(summary.doe_value) if money else None,
        "doe_unit_price_difference": str(summary.doe_unit_price_difference) if money and summary.doe_unit_price_difference is not None else None,
        "updated_at": line.updated_at.isoformat(), "is_open": bool(line.is_active and not line.is_cancelled and not line.order.is_closed and line.order.po_status == 'Active' and line.line_type == "NORMAL" and line.item_id)},
        "doe_entries": [{"id": str(entry.id), "doe_reference": entry.doe_reference,
            "quantity": entry.quantity, "unit_price_difference": str(entry.unit_price_difference) if money else None,
            "doe_value": str(entry.doe_value) if money else None, "effective_date": entry.effective_date.isoformat(),
            "remarks": entry.remarks or "", "created_by": str(entry.created_by), "created_at": entry.created_at.isoformat(),
            "status": "REVERSED" if reversal else "POSTED", "reversal": {"id": str(reversal.id), "reason": reversal.reason,
                "created_by": str(reversal.created_by), "created_at": reversal.created_at.isoformat()} if reversal else None} for entry, reversal in entries],
        "penalties": [{**evidence(corrections[penalty.id][-1] if corrections.get(penalty.id) else penalty),
            "id": str(penalty.id), "penalty_reference": penalty.penalty_reference,
            "operations_order_line_id": str(penalty.operations_order_line_id) if penalty.operations_order_line_id else None, "scope": "LINE" if penalty.operations_order_line_id else "PO",
            "history": [evidence(penalty)] + [evidence(row) for row in corrections.get(penalty.id, [])]} for penalty in penalties],
        "permissions": perms}
