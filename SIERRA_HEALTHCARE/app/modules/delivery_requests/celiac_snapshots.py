"""Applied Celiac denominations, captured before Warehouse chooses a Sales PO.

The embedded calculation belongs to the permanent DRQ identity. Its source
values never follow later master edits. Existing approval and reopening audit
records retain each previous complete version when an authorized count changes.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace

from sqlalchemy import select

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.celiac_denominations.rules import (
    BOX_TYPES, CANONICAL_UOM, MAX_QUANTITY, box_type, requested_quantity,
)
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from .services import DeliveryRequestValidationError

CATEGORY_LABELS = {"BREAD": "Bread", "MEALS": "Meals"}
DENOMINATION_MASTER_SCOPE = "CELIAC_DENOMINATION_MASTER"


def _count(value, label):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise DeliveryRequestValidationError(f"{label} must be a non-negative whole number.")
    text = str(value).strip()
    if not text or not text.isascii() or not text.isdigit() or len(text) > 19:
        raise DeliveryRequestValidationError(f"{label} must be a non-negative whole number.")
    number = int(text)
    if number > MAX_QUANTITY:
        raise DeliveryRequestValidationError(f"{label} exceeds the supported quantity range.")
    return number


def request_counts(number_of_breads, number_of_meals, *, legacy=False):
    breads = None if legacy and number_of_breads is None else _count(number_of_breads, "Number of Breads")
    meals = _count(number_of_meals, "Number of Meals")
    if (breads or 0) == 0 and meals == 0:
        raise DeliveryRequestValidationError("Enter a positive Number of Breads or Number of Meals; both cannot be zero.")
    return breads, meals


def _box_record(row):
    if row is None:
        return None
    return {"id": str(row.id), "reference": row.denomination_ref, "version": int(row.version),
            "denomination": str(row.denomination) if row.denomination is not None else None,
            "is_required": bool(row.is_required), "unit_of_measure": row.unit_of_measure}


def calculate_snapshot(source, *, number_of_breads, number_of_meals, selected_box,
                       next_version=False):
    """Calculate only from the supplied saved source; never read master data."""
    try:
        selected_box = box_type(selected_box)
    except ValueError as exc:
        raise DeliveryRequestValidationError(str(exc)) from exc
    breads, meals = request_counts(number_of_breads, number_of_meals)
    if not isinstance(source, dict) or source.get("schema_version") != 1 or not isinstance(source.get("items"), list):
        raise DeliveryRequestValidationError("The saved Celiac denomination calculation is unavailable. Review the original request before changing its quantities.")
    result = deepcopy(source)
    result.update(box_size=selected_box, number_of_breads=str(breads), number_of_meals=str(meals))
    if next_version:
        result["snapshot_version"] = int(source.get("snapshot_version", 1)) + 1
    totals = {"BREAD": 0, "MEALS": 0}
    errors = []
    identities = set()
    for item in result["items"]:
        try:
            identity = int(item["item_id"])
        except (TypeError, ValueError, KeyError):
            raise DeliveryRequestValidationError("The saved Celiac Item identity is invalid.") from None
        if identity <= 0 or identity in identities:
            raise DeliveryRequestValidationError("Each Celiac calculation Item must have one unique canonical identity.")
        identities.add(identity)
        label = str(item.get("item_name") or item.get("item_code") or identity)
        prior_errors=len(errors)
        category = item.get("item_category")
        applied = item.get("boxes", {}).get(selected_box)
        multiplier = breads if category == "BREAD" else meals if category == "MEALS" else None
        denomination = applied.get("denomination") if isinstance(applied, dict) else None
        amount = 0
        if category not in CATEGORY_LABELS:
            # A zero denomination cannot affect this box. Every other unknown
            # category is ambiguous and must be explicitly configured first.
            if denomination is None or str(denomination).strip("0."):
                errors.append(f"{label}: choose Bread or Meals in Celiac Denomination.")
        elif multiplier:
            if applied is None or denomination is None:
                errors.append(f"{label}: {BOX_TYPES[selected_box]} denomination is not configured.")
            else:
                try:
                    amount = requested_quantity(denomination, multiplier,
                        is_required=bool(applied["is_required"]), unit_of_measure=applied["unit_of_measure"])
                except (ValueError, KeyError) as exc:
                    errors.append(f"{label}: {exc}")
        if source.get('defer_note_scope'):
            # An unrelated hospital or PO must not prevent the request. Only the
            # selected note's assortment can be validated by Warehouse.
            item['configuration_error']=' '.join(errors[prior_errors:])
            del errors[prior_errors:]
        # A zero category count creates no actionable requirement, even when
        # the other box or unused category is not configured yet.
        item.update(applied_denomination=denomination, requested_qty=str(amount),
                    box_size=selected_box, number_of_breads=str(breads), number_of_meals=str(meals))
        if category in totals:
            totals[category] += amount
    for category, count in (("BREAD", breads), ("MEALS", meals)):
        if not source.get('defer_note_scope') and count > 0 and totals[category] == 0:
            errors.append(f"Number of {'Breads' if category == 'BREAD' else 'Meals'} is positive, but no applicable {CATEGORY_LABELS[category]} item has a non-zero {BOX_TYPES[selected_box]} denomination.")
    if errors:
        raise DeliveryRequestValidationError("Celiac denomination configuration needs correction. " + " ".join(errors[:12]) +
            (f" {len(errors)-12} additional item(s) need correction." if len(errors) > 12 else ""))
    return result


def capture_submission_snapshot(*, owner, area_id, number_of_breads, number_of_meals, selected_box,
                                selected_item_ids=None, defer_note_scope=False):
    """Freeze denominations for the selected PO, or all items for bridge intake.

    The request service authorizes its owner and selected Area before calling
    this function. Denominations are an Item master configuration, not an Area
    or an available-PO configuration. Use the same canonical Celiac Tender Item
    set as the denomination editor, including its Item visibility policy.
    Warehouse separately validates the actual PO, its lines and remaining Qty.
    """
    from SIERRA_HEALTHCARE.app.modules.celiac_denominations.services import (
        celiac_items_statement, configurations_by_item, denominations_by_item,
        require_healthcare,
    )
    require_healthcare()
    # Master saves take these same canonical Item locks in the same order.
    # This keeps category and both box versions from different saves mixing.
    stmt = celiac_items_statement(actor_user=owner)
    if selected_item_ids is not None:
        stmt = stmt.where(Item.id.in_(selected_item_ids))
    items = list(db.session.scalars(stmt.order_by(None)
        .order_by(Item.id).with_for_update(of=Item).execution_options(populate_existing=True)))
    configs = configurations_by_item([item.id for item in items])
    boxes = {box: denominations_by_item([item.id for item in items], box) for box in BOX_TYPES}
    source = {"schema_version": 1, "snapshot_version": 1,
              "requirement_scope": DENOMINATION_MASTER_SCOPE if selected_item_ids is None else "SELECTED_SALES_PO", "area_id": str(area_id),
              "captured_at": utcnow().isoformat(), "items": []}
    if defer_note_scope:
        source['defer_note_scope']=True
    for item in items:
        config = configs.get(item.id)
        source["items"].append({"item_id": str(item.id), "item_code": item.item_code,
            "nupco_code": item.nupco_code or "", "item_name": item.item_name,
            "item_category": config.category if config is not None else None,
            "configuration_id": str(config.id) if config is not None else None,
            "configuration_ref": config.configuration_ref if config is not None else None,
            "configuration_version": int(config.version) if config is not None else None,
            "boxes": {box: _box_record(values.get(item.id)) for box, values in boxes.items()}})
    return calculate_snapshot(source, number_of_breads=number_of_breads,
                              number_of_meals=number_of_meals, selected_box=selected_box)


def snapshot_items(request_row):
    value = getattr(request_row, "celiac_calculation_snapshot", None)
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        return {}
    return {int(item["item_id"]): item for item in value.get("items", [])}


def celiac_snapshot_rows(request_row):
    """Positive non-Warehouse display rows with permanent Item identities."""
    source = getattr(request_row, "celiac_calculation_snapshot", None)
    if not isinstance(source, dict):
        return []
    return [{**item, "item_category_label": CATEGORY_LABELS.get(item.get("item_category"), "Not selected"),
             "denomination": item.get("applied_denomination"), "unit_of_measure": CANONICAL_UOM}
            for item in source.get("items", []) if int(item.get("requested_qty") or 0) > 0]


def snapshot_errors(request_row):
    snapshot = getattr(request_row, "celiac_calculation_snapshot", None)
    if snapshot is None:
        return []
    try:
        if str(snapshot.get("area_id")) != str(request_row.celiac_area_id):
            raise DeliveryRequestValidationError("The saved Area does not match the applied Celiac calculation.")
        if (str(snapshot.get("number_of_breads")), str(snapshot.get("number_of_meals")), snapshot.get("box_size")) != (
                str(request_row.number_of_breads), str(request_row.number_of_meals), request_row.box_size):
            raise DeliveryRequestValidationError("The saved Bread, Meals or Box Size values do not match the reviewed Celiac calculation.")
        recalculated = calculate_snapshot(snapshot, number_of_breads=request_row.number_of_breads,
            number_of_meals=request_row.number_of_meals, selected_box=request_row.box_size)
        if recalculated != snapshot:
            raise DeliveryRequestValidationError("The stored Celiac quantities do not match the applied denomination snapshot.")
    except (DeliveryRequestValidationError, ValueError, TypeError, KeyError) as exc:
        return [str(exc)]
    return []


def calculation_digest(snapshot):
    return sha256(json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()


def correction_calculation(row, *, area_id, number_of_breads, number_of_meals, selected_box):
    """Review count changes against the original applied denomination version."""
    changed = (int(area_id), number_of_breads, number_of_meals, selected_box) != (
        int(row.celiac_area_id), row.number_of_breads, row.number_of_meals, row.box_size)
    source = row.celiac_calculation_snapshot
    if not changed:
        return source, False
    if source is None:
        # Existing meals-only requests do not acquire a fabricated category or
        # Bread count. Only an explicitly reviewed meals change can use their
        # original per-line denomination values where that history exists.
        if number_of_breads is not None or area_id != row.celiac_area_id or selected_box != row.box_size or not row.lines:
            raise DeliveryRequestValidationError("This historical request has no recorded Bread categories or complete box configuration. Keep its original Bread information and box/Area, or create a new Celiac request with an explicit Bread and Meals choice.")
        rows = []
        for line in row.lines:
            if line.celiac_denomination is None or line.celiac_denomination_id is None:
                raise DeliveryRequestValidationError("This historical request has no applied denomination for one or more lines. Its original quantities must be retained; create a new request for revised quantities.")
            try:
                amount = requested_quantity(line.celiac_denomination, number_of_meals,
                                            unit_of_measure=line.celiac_uom or CANONICAL_UOM)
            except ValueError as exc:
                raise DeliveryRequestValidationError(str(exc)) from exc
            if amount <= 0:
                raise DeliveryRequestValidationError("A historical meals-only request must retain a positive Number of Meals.")
            rows.append({"id": str(line.id), "item_id": str(line.item_id), "item_code": line.item.item_code,
                "nupco_code": line.item.nupco_code or "", "item_name": line.item.item_name,
                "item_category": None, "item_category_label": "Legacy meals", "denomination": str(line.celiac_denomination),
                "denomination_id": str(line.celiac_denomination_id), "denomination_version": line.celiac_denomination_version,
                "requested_qty": str(amount)})
        return {"schema_version": 0, "legacy_meals_review": True, "area_id": str(area_id),
                "box_size": selected_box, "number_of_breads": None, "number_of_meals": str(number_of_meals), "items": rows}, True
    reviewed = calculate_snapshot(source, number_of_breads=number_of_breads,
                                  number_of_meals=number_of_meals, selected_box=selected_box, next_version=True)
    reviewed["area_id"] = str(area_id)
    # _validate_celiac_values authorizes both owner and actor for the Area.
    # The saved configuration remains a reference; future Warehouse selection
    # determines its applicable Item subset, including for older snapshots.
    return reviewed, True


def _confirmation_serializer():
    from itsdangerous import URLSafeTimedSerializer
    from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key
    return URLSafeTimedSerializer(business_signing_key(), salt="celiac-calculation-review-0256")


def _confirmation_values(row, actor_user, calculation, *, before_snapshot=None):
    from .approval_services import request_fingerprint
    return {"request_id": str(row.id), "actor_id": str(actor_user.id),
        "approval_version": int(row.approval.version), "fingerprint": calculation_digest(before_snapshot) if before_snapshot is not None else request_fingerprint(row),
        "calculation": calculation_digest(calculation)}


def verify_correction_confirmation(row, actor_user, token, calculation, *, before_snapshot=None):
    from itsdangerous import BadData
    try:
        value = _confirmation_serializer().loads(str(token or ""), max_age=1800)
    except BadData:
        raise DeliveryRequestValidationError("Review and confirm the calculated Celiac quantities before saving these changes.") from None
    if value != _confirmation_values(row, actor_user, calculation, before_snapshot=before_snapshot):
        raise DeliveryRequestValidationError("The Celiac quantity review is out of date or the values changed. Review the calculation again before saving.")


def preview_celiac_correction(*, request_id, actor_user, expected_version, payload, requester=False):
    """Permission-scoped, read-only preview for existing original-request edits."""
    from .approval_services import (get_approval_request, approval_permissions, requester_edit_allowed,
        ApprovalPermissionError, ApprovalConflict, _fresh, _require_uncommitted, _validate_celiac_values)
    from .models import DeliveryRequestOffer, DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_RETURNED
    if not isinstance(payload, dict):
        raise DeliveryRequestValidationError("Submit valid request fields.")
    if not requester and not approval_permissions(actor_user)["edit"]:
        raise ApprovalPermissionError("Edit Request permission is required.")
    row = get_approval_request(request_id, user=actor_user, lock=True)
    if not row.is_celiac:
        raise DeliveryRequestValidationError("This calculation review applies only to Celiac requests.")
    if requester and not requester_edit_allowed(actor_user, row):
        raise ApprovalPermissionError("Only the original requester may edit this returned request.")
    _fresh(row, expected_version)
    _require_uncommitted(row)
    if row.approval.status not in ("PENDING", "RETURNED") or row.status not in (DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_RETURNED):
        raise ApprovalConflict("Only a pending or returned original request can be edited.")
    area, breads, meals, hospital, replacement, selected_box = _validate_celiac_values(row, actor_user, payload, validate_lines=False)
    calculation, changed = correction_calculation(row, area_id=area, number_of_breads=breads,
        number_of_meals=meals, selected_box=selected_box)
    if changed and row.workflow_cycle > 1 and db.session.scalar(select(DeliveryRequestOffer.id)
            .where(DeliveryRequestOffer.delivery_request_id == row.id).limit(1)) is not None:
        raise DeliveryRequestValidationError("Earlier Celiac response history fixes the original Area, Bread and Meals counts and box choice. Historical response lines cannot be reassigned by an original-request edit.")
    if not changed:
        return {"required": False, "token": None, "rows": [], "message": "The saved Celiac quantities are unchanged."}
    if calculation.get("legacy_meals_review"):
        rows = calculation["items"]
        message = "Review the revised meal quantities using this historical request's original applied denominations. Historical Bread quantities remain unrecorded."
    else:
        rows = celiac_snapshot_rows(SimpleNamespace(celiac_calculation_snapshot=calculation))
        if row.operations_order_id and area == row.celiac_area_id:
            from .celiac import eligible_celiac_lines_statement
            po_items = {entry.item_id for entry in db.session.scalars(eligible_celiac_lines_statement(row, po_id=row.operations_order_id)).unique()}
            rows = [item for item in rows if int(item["item_id"]) in po_items]
            message = "Review the calculated quantities for this request's selected PO before saving. This uses the original submitted denomination values; later master changes are not applied."
        else:
            message = "Review these reference calculations from the saved denomination configuration before saving. Warehouse will select an eligible PO; only its applicable matching Items will be requested. Original submitted denomination values are retained; later master changes are not applied."
    return {"required": True, "token": _confirmation_serializer().dumps(_confirmation_values(row, actor_user, calculation)),
        "rows": rows, "box_size": selected_box, "number_of_breads": str(breads) if breads is not None else None,
        "number_of_meals": str(meals), "message": message}
