"""Stateless Stock Response preparation over the existing fulfillment services.

Reads never stage a request, PO, response, date or inventory commitment. The
signed context contains only a fingerprint of authoritative records. Final Send
translates the temporary selections to the established response contract in the
same transaction as Celiac PO resolution and canonical stock validation.
"""
from __future__ import annotations

from hashlib import sha256
import json

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import func, or_, select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.models import AuditEvent
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.transfer_out.queries import _active_source_statement

from .delivery_timing import requested_delivery_payload
from .request_quantities import response_requested_quantity
from .group_rules import MAX_BIGINT, positive_int64
from .models import (
    DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_REVISION,
    DeliveryRequest, current_cycle_offer, retained_offer_edit_id, REQUEST_TYPE_PO_DELIVERY,
)
from .offer_services import DeliveryRequestOfferError, _offer_with_relations, create_warehouse_offer
from .queries import delivery_request_by_id_statement
from .stock_response_contract import response_version, submission_identity

WORKFLOW = "STOCK_RESPONSE_V3"
NOT_SELECTED = "Not selected for this Warehouse response."
EDITABLE = {DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_REVISION}


def _error(message, *, status=400):
    return DeliveryRequestOfferError(message, status_code=status)


def _rows(value, label, *, maximum=2000, required=False):
    if (not isinstance(value, list) or len(value) > maximum
            or any(not isinstance(row, dict) for row in value) or (required and not value)):
        raise _error(f"{label} is invalid. Select actual requested items and stock again.")
    return value


def _quantity(value, label, *, zero=False):
    if zero and str(value) == "0":
        return 0
    try:
        return positive_int64(value, label)
    except ValueError as exc:
        raise _error(str(exc)) from exc


def _authorized_request(request_id, actor, *, lock=False, editable=True, extra_po_id=None):
    from SIERRA_HEALTHCARE.app.independent.database import target
    permissions = module_permissions(actor, "warehouse_delivery_requests")
    if (target() != "healthcare" or not getattr(actor, "is_active", False)
            or actor.access_status != "ACTIVE" or not permissions.view or not permissions.edit):
        raise _error("Warehouse edit permission is required.", status=403)
    if lock:
        from .schedule_lifecycle import lock_schedule_sources
        lock_schedule_sources(request_id)
        from .locking import lock_request_po_scope
        lock_request_po_scope(request_id, extra_po_ids=[extra_po_id] if extra_po_id is not None else [])
        # One header serializes all final submissions, including an unbound
        # Celiac request whose canonical requested lines do not yet exist.
        db.session.scalar(select(DeliveryRequest.id).where(DeliveryRequest.id == int(request_id)).with_for_update())
    row = db.session.execute(delivery_request_by_id_statement(request_id, user=actor)).scalar_one_or_none()
    if row is None:
        raise _error("Delivery Request not found or not authorized.", status=404)
    from .approval_services import assert_warehouse_approved
    from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle, RETURNED_MESSAGE
    try:
        assert_warehouse_approved(row)
    except ValueError as exc:
        raise _error(str(exc), status=409) from exc
    if lifecycle.request_returned(row):
        raise _error(RETURNED_MESSAGE, status=409)
    if editable and (row.status not in EDITABLE or (current_cycle_offer(row) is not None and row.status != DELIVERY_REQUEST_REVISION)):
        raise _error("This Delivery Request no longer accepts a Warehouse stock response.", status=409)
    return row


def _remaining_snapshots(row, entry_ids):
    """Use the existing Sales PO formula and its request-aware booking guard."""
    if row.celiac_note_id:
        from types import SimpleNamespace
        from ..celiac_notes.intake import limits
        totals,_=limits(row)
        return {i: SimpleNamespace(remaining_qty=totals[i]['remaining'],bookable_qty=totals[i]['available'],
            note_booked=totals[i]['booked']) for i in entry_ids}
    from .quantity_eligibility import preparation_quantity_snapshots_by_line_ids
    return preparation_quantity_snapshots_by_line_ids(entry_ids,
        celiac_request_id=row.id if row.is_celiac else None, exclude_offer_id=retained_offer_edit_id(row))


def _line_data(line, quantities, credits=None):
    entry = line.operations_entry
    item = line.item
    snapshot = quantities.get(int(entry.id)) if entry is not None else None
    credit = (credits or {}).get(int(line.id), 0)
    return {"key": f"request:{line.id}", "id": str(line.id), "request_line_id": str(line.id),
        "operations_line_id": str(entry.id) if entry else None,
        "operations_order_id": str(entry.operations_order_id) if entry else None,
        "item_id": str(line.item_id), "item_name": item.item_name, "item_code": item.item_code,
        "nupco_code": item.nupco_code or "", "requested_qty": str(response_requested_quantity(line)), "original_requested_qty": str(line.requested_qty),
        "note_booked": str(snapshot.note_booked) if hasattr(snapshot,'note_booked') else None,
        "remaining_qty": str(snapshot.remaining_qty) if snapshot is not None else ("0" if entry is not None else None),
        "remaining_eligible_qty": str(max(0, snapshot.bookable_qty + credit)) if snapshot is not None else ("0" if entry is not None else None),
        "po_number": entry.order.external_po_number if entry else "",
        "line_number": entry.line_number if entry else "",
        "denomination_id": str(line.celiac_denomination_id) if line.celiac_denomination_id else None,
        "denomination": str(line.celiac_denomination) if line.celiac_denomination is not None else None,
        "denomination_version": line.celiac_denomination_version}


def _saved_context_lines(row):
    quantities = _remaining_snapshots(row, {line.operations_entry_id for line in row.lines if line.operations_entry_id})
    from .reopening_connections import reopening_invoice_credit
    credits = reopening_invoice_credit(row)
    return [_line_data(line, quantities, credits) for line in row.lines if response_requested_quantity(line) > 0]


def _context_lines(row, actor, po_id=None):
    # An existing requested-line identity is business history, including an
    # earlier approved PO selection. Opening this editor never replaces it.
    if row.delivery_source=='NOTE' and not row.celiac_note_id:
        raise _error('Select the Delivery Note before preparing stock.',status=409)
    po_locked = bool(row.is_celiac and row.lines)
    selected = None
    if not row.is_celiac:
        if po_id not in (None, ""):
            raise _error("This request already contains its actual requested PO lines.")
        return _saved_context_lines(row), selected, False
    if po_locked:
        if po_id not in (None, "") and _quantity(po_id, "Celiac PO") != int(row.operations_order_id or 0):
            raise _error("The original requested PO lines are fixed. Requester correction is required before changing them.", status=409)
        from .celiac_selection import label
        if row.celiac_hospital_id and not row.celiac_note_id:
            from .celiac_quantities import _source_lines
            source = _source_lines(row, row.operations_order_id, actor, lock=False,
                                   entry_ids=[line.operations_entry_id for line in row.lines])
            if {(entry.id, entry.item_id) for entry in source} != {
                    (line.operations_entry_id, line.item_id) for line in row.lines}:
                raise _error("The approved PO selection changed or closed. Return this request for correction before preparing stock.", status=409)
        selected = {"id": str(row.operations_order_id),
                    "po_number": label(row.operations_order.external_po_number, row.celiac_internal_po)}
        if row.celiac_note_id:
            selected['po_number'] += ' · Delivery Note ' + row.celiac_note_reference
        return _saved_context_lines(row), selected, True
    if po_id in (None, ""):
        return [], None, False
    from .celiac import _require_complete_celiac_plan
    from .celiac_quantities import celiac_po_plan
    plan = celiac_po_plan(row, _quantity(po_id, "Celiac PO"), actor_user=actor, include_stock=False)
    _require_complete_celiac_plan(plan)
    required = [value for value in plan if value["is_required"]]
    lines = [{"key": f"po:{value['id']}", "operations_line_id": value["id"],
        "operations_order_id": str(value["entry"].operations_order_id),
        **{field: value.get(field) for field in ("item_id", "item_name", "item_code", "nupco_code", "requested_qty", "remaining_qty", "remaining_eligible_qty",
            "po_number", "line_number", "denomination_id", "denomination", "denomination_version")}}
        for value in required]
    selected = {"id": str(po_id), "po_number": required[0]["po_number"]}
    return lines, selected, False


def _identity(row, lines, selected, actor):
    content = {"request": str(row.id), "actor": str(actor.id), "workspace": "healthcare",
        "type": row.request_type, "mode": row.request_mode, "replacement": row.effective_replacement_allowed,
        "requester": str(row.requested_by_user_id), "area": row.celiac_area_id,
        "breads": row.number_of_breads, "meals": row.number_of_meals, "box": row.box_size,
        "snapshot": row.celiac_calculation_snapshot, "cycle": int(row.workflow_cycle),
        "version": int(current_cycle_offer(row).version) if current_cycle_offer(row) else 0,
        "timing": requested_delivery_payload(row), "po": selected["id"] if selected else None,
        "lines": [{field: value.get(field) for field in ("key", "item_id", "operations_line_id", "operations_order_id",
            "requested_qty", "denomination_id", "denomination", "denomination_version")} for value in lines]}
    return sha256(json.dumps(content, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")).hexdigest()


def _serializer():
    return URLSafeTimedSerializer(business_signing_key(), salt="warehouse-response-preparation-v3")


def preparation_data(request_id, actor, *, po_id=None, _request_row=None):
    """Fresh original request and optional read-only Celiac PO calculation."""
    with db.session.no_autoflush:
        row = _request_row if _request_row is not None else _authorized_request(request_id, actor)
        if int(row.id) != int(request_id):
            raise _error("The authorized request context changed.", status=409)
        lines, selected, po_locked = _context_lines(row, actor, po_id)
        offer = current_cycle_offer(row)
        entries = [line.operations_entry for line in row.lines if line.operations_entry is not None]
        areas = list(dict.fromkeys(str(entry.area or "").strip() for entry in entries if entry.area))
        from .presentation import destination_context
        destination = destination_context(row)
        pos = list(dict.fromkeys(value["po_number"] for value in lines if value.get("po_number")))
        from .response_policy import original_requester_identity
        result = {"ok": True, "request": {"id": str(row.id), "reference": row.request_ref,
            "type": row.request_type, "type_label": row.request_type_label,
            "status": row.status, "status_label": row.warehouse_status_label,
            "requester": original_requester_identity(row)["name"],
            "area": row.celiac_area_name if row.is_celiac else ", ".join(areas),
            "facility_name": destination["hospital_destination"],
            "hospital": destination["hospital_destination"],
            "delivery_location": destination["delivery_location"] if destination["delivery_location_recorded"] else None,
            "destination": destination["delivery_location"] if destination["delivery_location_recorded"] else destination["hospital_destination"],
            "remarks": row.remarks or "", "po_number": ", ".join(pos),
            "number_of_breads": str(row.number_of_breads) if row.number_of_breads is not None else None,
            "number_of_meals": str(row.number_of_meals) if row.number_of_meals is not None else None,
            "box_size": row.box_size, "box_size_label": row.box_size_label},
            "lines": lines, "allowed": bool(row.effective_replacement_allowed),
            "group_allowed": bool(row.effective_replacement_allowed and not row.is_private),
            "requested_timing": requested_delivery_payload(row), "version": int(offer.version) if offer else 0,
            "workflow_cycle": int(row.workflow_cycle), "selected_po": selected, "po_locked": po_locked,
            "requires_po": bool(row.is_celiac and not lines),
            "context_token": _serializer().dumps({"identity": _identity(row, lines, selected, actor)})}
        return result


def preparation_stock(request_id, actor, *, line_keys, method, po_id=None, search="", warehouse_id=None, page=1, item_id=None, items_only=False):
    """Paginated canonical available stock, with current request restrictions."""
    with db.session.no_autoflush:
        row = _authorized_request(request_id, actor)
        lines, _selected, _locked = _context_lines(row, actor, po_id)
        keys = [value for value in str(line_keys or "").split(",") if value]
        by_key = {value["key"]: value for value in lines}
        if not keys or len(keys) > 2000 or len(set(keys)) != len(keys) or any(key not in by_key for key in keys):
            raise _error("Select actual requested items before choosing stock.")
        if method not in {"original", "replacement", "alternative", "mixed"}:
            raise _error("Select a valid supply option.")
        if not row.effective_replacement_allowed and (method != "original" or len(keys) != 1):
            raise _error("This original request permits individual original stock only.", status=403)
        if row.is_private and len(keys) != 1:
            raise _error("Private / Cash requests use the existing individual-item replacement workflow.")
        selected_lines = [by_key[key] for key in keys]
        if len({value["operations_order_id"] for value in selected_lines}) > 1:
            raise _error("A replacement group cannot contain unrelated POs.")
        original_items = {int(value["item_id"]) for value in selected_lines}
        # The standard PO item-first editor scopes the canonical balance calculation
        # before reading positions. Legacy original/private/Celiac callers are unchanged.
        from ..items.stock_match import resolve
        from ..transfer_out.queries import product_source_scope
        members = resolve(original_items) if not row.is_private else {i:{i} for i in original_items}
        eligible = set().union(*members.values())
        item_scope = sorted(eligible) if method == "original" else None
        if row.request_type == REQUEST_TYPE_PO_DELIVERY and method == "replacement" and not items_only and item_id in (None, ""):
            raise _error("Select a replacement item before loading its stock. Reopen the response if needed.")
        if items_only or item_id not in (None, ""):
            if row.request_type != REQUEST_TYPE_PO_DELIVERY or method != "replacement":
                raise _error("Item-first stock selection is only for standard PO replacement.", status=403)
            if items_only:
                if item_id not in (None, ""):
                    raise _error("Search for an item or select one item, not both.")
                query = str(search or "").strip()[:180]
                if not query:
                    return {"ok": True, "items": [], "total": 0, "page": 1, "pages": 1}
                text = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                pattern = f"%{text}%"
                item_scope = select(Item.id).where(Item.is_active.is_(True),
                    item_cost_visibility_predicate(actor), item_cost_visibility_predicate(row.requested_by),
                    or_(*(column.ilike(pattern, escape="\\") for column in
                        (Item.item_name, Item.item_code, Item.nupco_code))))
                # The existing canonical availability service is the only source of
                # eligibility. Group the matched items, never return their batches.
                active = product_source_scope(_active_source_statement(today=business_today(),
                    exclude_offer_id=retained_offer_edit_id(row), item_ids=item_scope), actor).subquery()
                results = select(active.c.item_id, active.c.base_name.label("item_name"), active.c.base_code.label("item_code"),
                    active.c.nupco_code, func.sum(active.c.available_qty).label("available_qty"),
                    func.count().over().label("total_count")).group_by(active.c.item_id,
                    active.c.base_name, active.c.base_code, active.c.nupco_code)
                try:
                    page = max(1, min(MAX_BIGINT // 10, int(page or 1)))
                except (ValueError, TypeError):
                    raise _error("The item search page is invalid.") from None
                def get_page(number):
                    return list(db.session.execute(results.order_by(active.c.base_name,
                        active.c.base_code, active.c.item_id).limit(10).offset((number - 1) * 10)))
                values = get_page(page)
                if not values and page > 1:
                    page = 1
                    values = get_page(page)
                total = int(values[0].total_count) if values else 0
                return {"ok": True, "items": [{"item_id": str(value.item_id),
                    "item_name": value.item_name, "item_code": value.item_code,
                    "nupco_code": value.nupco_code or "", "available_qty": str(value.available_qty)}
                    for value in values], "total": total, "page": page, "pages": max(1, (total + 9) // 10)}
            item_scope = [_quantity(item_id, "Replacement Item")]
        stmt = _active_source_statement(today=business_today(), exclude_offer_id=retained_offer_edit_id(row), item_ids=item_scope).add_columns(
            Location.warehouse_id.label("warehouse_id"), Item.stock_uom.label("source_unit"))
        stmt = product_source_scope(stmt, actor)
        if item_scope is not None:
            stmt = stmt.where(Item.id.in_(item_scope))
        stmt = stmt.where(item_cost_visibility_predicate(actor), item_cost_visibility_predicate(row.requested_by))
        if row.is_celiac:
            from .celiac import celiac_tender_item_predicate
            stmt = stmt.where(celiac_tender_item_predicate())
        if method == "original":
            stmt = stmt.where(Item.id.in_(eligible))
        elif method == "alternative":
            stmt = stmt.where(Item.id.not_in(eligible))
        if str(search or "").strip():
            text = str(search).strip()[:180].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{text}%"
            stmt = stmt.where(or_(*(column.ilike(pattern, escape="\\") for column in
                (Item.item_name, Item.item_code, Item.nupco_code, InventoryReceipt.batch, stmt.selected_columns.item_name, stmt.selected_columns.item_code))))
        # Aggregate only warehouse identities; do not retrieve the inventory
        # register to populate one current stock-selection screen.
        warehouse_source = stmt.order_by(None).subquery("response_stock_warehouses")
        warehouses = [{"id": str(value.warehouse_id), "label": value.warehouse_code}
            for value in db.session.execute(select(warehouse_source.c.warehouse_id, warehouse_source.c.warehouse_code)
                .where(warehouse_source.c.warehouse_id.is_not(None)).distinct()
                .order_by(warehouse_source.c.warehouse_code, warehouse_source.c.warehouse_id))]
        if warehouse_id not in (None, ""):
            stmt = stmt.where(Location.warehouse_id == _quantity(warehouse_id, "Warehouse"))
        count_source = stmt.order_by(None).subquery()
        total_qty = None
        if item_scope is not None:
            count_row = db.session.execute(select(func.count(), func.coalesce(func.sum(count_source.c.available_qty), 0))
                .select_from(count_source)).one()
            total, total_qty = int(count_row[0]), str(count_row[1])
        else:
            total = int(db.session.scalar(select(func.count()).select_from(count_source)) or 0)
        pages = max(1, (total + 14) // 15)
        try:
            page = max(1, min(pages, int(page or 1)))
        except (TypeError, ValueError):
            raise _error("The stock page is invalid.") from None
        values = db.session.execute(stmt.order_by(InventoryReceipt.exp_date, InventoryReceipt.mfg_date,
            InventoryReceipt.id, stmt.selected_columns.allocation_id).limit(15).offset((page - 1) * 15)).mappings()
        # The allocation ID belongs to the shared balance subquery. Order by its
        # selected alias rather than introducing another inventory position join.
        result = []
        for value in values:
            result.append({"allocation_id": str(value["allocation_id"]), "inventory_id": str(value["inventory_id"]),
                "item_id": str(value["item_id"]), "uom": "PCS" if value["source_unit"] == "H87" else value["source_unit"],
                "eligible_item_ids": [str(i) for i in sorted(members) if value["item_id"] in members[i]],
                "flavour":value.get("flavour"), "item_name": value["item_name"], "item_code": value["item_code"],
                "nupco_code": value["nupco_code"] or "", "batch": value["batch"],
                "mfg_date": value["mfg_date"].isoformat() if value["mfg_date"] else None,
                "exp_date": value["exp_date"].isoformat() if value["exp_date"] else None,
                "warehouse_id": str(value["warehouse_id"]) if value["warehouse_id"] else None,
                "warehouse": value["warehouse_code"], "location_id": str(value["location_id"]),
                "location": format_location_display(value["warehouse_code"], value["rack"], value["level"],
                    location_kind=value["location_kind"], aisle_name=value["aisle_name"]),
                "available_qty": str(value["available_qty"])})
        return {"ok": True, "rows": result, "items": result, "page": page, "pages": pages, "total": total, "warehouses": warehouses,
            **({"total_qty": total_qty} if total_qty is not None else {})}


def _canonical_payload(payload, row, context_lines, canonical_lines, *, line_order=None):
    """Compile temporary plans; canonical services still own all commitments."""
    plans = _rows(payload.get("plans"), "Stock response plans", required=True)
    by_key = {value["key"]: value for value in context_lines}
    actual = {f"request:{line.id}": line for line in canonical_lines}
    actual.update({f"po:{line.operations_entry_id}": line for line in canonical_lines if line.operations_entry_id})
    # Re-read after any Celiac PO lock/selection. A displayed or client-provided
    # balance cannot authorize a stale target or physical original allocation.
    quantities = _remaining_snapshots(row, {line.operations_entry_id for line in canonical_lines if line.operations_entry_id})
    from .reopening_connections import reopening_invoice_credit
    reopened_credit = reopening_invoice_credit(row)
    raw_stocks = [stock for plan in plans for stock in _rows(plan.get("stocks", []), "Selected stock", maximum=4000)]
    if len(raw_stocks) > 10000:
        raise _error("This response contains too many selected stock positions.")
    source_ids = {_quantity(stock.get("allocation_id"), "Batch / Location selection") for stock in raw_stocks}
    sources = {int(value.id): value for value in db.session.execute(select(
        InventoryReceiptLocation.id, InventoryReceiptLocation.receipt_id, InventoryReceiptLocation.location_id,
        InventoryReceipt.item_id, InventoryReceipt.exp_date, InventoryReceipt.mfg_date,
    ).join(InventoryReceipt, InventoryReceipt.id == InventoryReceiptLocation.receipt_id)
        .where(InventoryReceiptLocation.id.in_(source_ids)))} if source_ids else {}
    from ..items.stock_match import resolve
    owners = {int(line.item_id) for line in canonical_lines}
    members = resolve(owners) if not row.is_private else {i:{i} for i in owners}
    normalized = {"workflow": "STOCK_RESPONSE_V2", "submission_key": payload["submission_key"],
        "version": payload.get("version", 0), "workflow_cycle": payload.get("workflow_cycle", 1),
        "delivery_confirmation": payload.get("delivery_timing"), "warehouse_reply_remarks": payload.get("warehouse_reply_remarks"),
        "original_stock": [], "groups": [], "unable": [], "preparation": []}
    used, private_decisions = set(), []
    for plan in plans:
        originals = _rows(plan.get("originals"), "Requested plan items", required=True)
        if (len(originals) > 1 and (row.is_private or not row.effective_replacement_allowed)):
            raise _error("This original request does not authorize group replacement.", status=403)
        method = plan.get("method")
        if not isinstance(method, str) or method not in {"original", "replacement", "alternative", "mixed", "unable"}:
            raise _error("Select a valid supply option.")
        item_targets = None
        if "required_stock_qty" in plan or "replacement_item_targets" in plan:
            if method != "replacement" or row.request_type != REQUEST_TYPE_PO_DELIVERY:
                raise _error("A replacement stock target is valid only for an ordinary PO replacement selection.")
            if "required_stock_qty" in plan:
                _quantity(plan["required_stock_qty"], "Required replacement quantity")
            if "replacement_item_targets" in plan:
                item_targets = {}
                for target in _rows(plan["replacement_item_targets"], "Replacement item targets", maximum=200, required=True):
                    iid = _quantity(target.get("item_id"), "Replacement Item")
                    if iid in item_targets:
                        raise _error("Combine repeated replacement item targets into one row.")
                    item_targets[iid] = _quantity(target.get("required_qty"), "Required item quantity")
        if not row.effective_replacement_allowed and method not in {"original", "unable"}:
            raise _error("Replacement is not allowed by the original Sales request.", status=403)
        selected = []
        for original in originals:
            key = original.get("key")
            if not isinstance(key, str) or key not in by_key or key not in actual or key in used:
                raise _error("Each prepared requested item must uniquely belong to this Delivery Request.")
            used.add(key)
            line = actual[key]
            requested = response_requested_quantity(line)
            target = (_quantity(original.get("qty_to_cover"), "Qty to Cover")
                if row.effective_replacement_allowed else requested)
            if not row.effective_replacement_allowed and original.get("qty_to_cover") not in (None, "", requested, str(requested)):
                raise _error("Original Only coverage is calculated from actual original stock.")
            if target > requested:
                raise _error("Qty to Cover cannot exceed Requested Qty.")
            snapshot = quantities.get(int(line.operations_entry_id)) if line.operations_entry_id else None
            eligible = max(0, snapshot.bookable_qty + reopened_credit.get(int(line.id), 0)) if snapshot is not None else (0 if line.operations_entry_id else requested)
            limit = min(target, eligible)
            if method != "unable" and row.effective_replacement_allowed and target > eligible:
                raise _error(f"{line.item.item_name}: Qty to Cover {target:,} exceeds the current Remaining Eligible Quantity {eligible:,}.", status=409)
            selected.append({"line": line, "key": key, "target": target, "limit": limit, "covered": original.get("covered_qty")})
            normalized["preparation"].append({"request_line_id": line.id, "quantity": target})
        # Final Send uses permanent requested-line IDs. An unbound Celiac PDF
        # has only actual PO-line IDs; its server-supplied plan order mirrors
        # the requested-line insertion order without manufacturing those IDs.
        selected.sort(key=lambda value: (line_order or {}).get(int(value["line"].id), int(value["line"].id)))
        if len({value["line"].operations_entry.operations_order_id for value in selected if value["line"].operations_entry}) > 1:
            raise _error("A replacement group cannot contain unrelated POs.")
        stocks = _rows(plan.get("stocks", []), "Selected stock", maximum=4000)
        if method == "unable":
            reason = str(plan.get("reason") or "").strip()
            if not reason or len(reason) > 2000:
                raise _error("Unable to Supply requires a reason of up to 2,000 characters.")
            if stocks or any(_quantity(value["covered"], "Covered Qty", zero=True) for value in selected):
                raise _error("Unable to Supply cannot contain stock or positive coverage.")
            normalized["unable"].extend({"request_line_id": value["line"].id, "unable_remark": reason} for value in selected)
            continue
        if not stocks:
            raise _error("Select eligible stock before adding a response.")
        products, seen = {}, set()
        for stock in stocks:
            aid = _quantity(stock.get("allocation_id"), "Batch / Location selection")
            iid = _quantity(stock.get("item_id"), "Stock Item")
            qty = _quantity(stock.get("quantity"), "Delivery Qty")
            if aid in seen:
                raise _error("Select each physical stock position once within a prepared response.")
            seen.add(aid)
            source = sources.get(aid)
            if source is None or int(source.item_id) != iid:
                raise _error("The selected Item does not match its actual stock position.", status=409)
            for field, actual_id in (("inventory_id", source.receipt_id), ("location_id", source.location_id)):
                if _quantity(stock.get(field), field.replace("_", " ")) != int(actual_id):
                    raise _error("The selected Batch / Location identity changed. Select its current stock again.", status=409)
            products.setdefault(iid, []).append({"allocation_id": aid, "quantity": qty,
                "inventory_id": int(source.receipt_id), "location_id": int(source.location_id)})
        if item_targets is not None:
            if set(item_targets) != set(products):
                raise _error("Each selected replacement item must have its own required quantity.")
            if any(sum(value["quantity"] for value in values) > item_targets[iid]
                   for iid, values in products.items()):
                raise _error("Selected replacement stock exceeds its item's required quantity.")
        # Optional target belongs only to the new ordinary PO replacement picker.
        # Existing partial supply and original coverage remain authoritative.
        if "required_stock_qty" in plan:
            required_stock_qty = _quantity(plan["required_stock_qty"], "Required replacement quantity")
            selected_stock_qty = sum(value["quantity"] for values in products.values() for value in values)
            if selected_stock_qty > required_stock_qty:
                raise _error("Selected replacement stock exceeds the required replacement quantity.")
            for selected_line in selected:
                for saved_selection in normalized["preparation"]:
                    if saved_selection["request_line_id"] == selected_line["line"].id:
                        saved_selection["required_stock_qty"] = required_stock_qty
        original_items = {int(value["line"].item_id) for value in selected}
        eligible = set().union(*(members[i] for i in original_items))
        original_products = set(products) & eligible
        alternatives = set(products) - eligible
        if method == "original" and alternatives:
            raise _error("Select stock with the same product name and a compatible stock unit.", status=403)
        if method == "alternative" and original_products:
            raise _error("Alternative Item must use eligible items distinct from the selected originals.")
        if method == "mixed" and (not original_products or not alternatives):
            raise _error("Original + Alternative requires both original and alternative stock.")
        if method == "alternative" and not alternatives:
            raise _error("Select at least one eligible alternative product.")
        if method == "replacement":
            # The explicit method owns quantity semantics, including original-only
            # physical stock. Every product belongs to the shared physical pool;
            # original coverage is the already specified Qty to Cover.
            if sum(value["quantity"] for values in products.values() for value in values) > MAX_BIGINT:
                raise _error("The selected physical quantity exceeds the supported range.")
            for value in selected:
                supplied = value["covered"]
                if supplied not in (None, "", value["target"], str(value["target"])):
                    raise _error("Replacement Covered Qty must equal the specified Qty to Cover.")
            children = [{"item_id": iid, "physical_qty": sum(value["quantity"] for value in values),
                "allocations": values} for iid, values in sorted(products.items())]
            if row.is_private:
                private_decisions.append({"request_line_id": selected[0]["line"].id,
                    "original_qty_consumed": selected[0]["target"], "preparation_method": "REPLACEMENT",
                    "fulfillments": children})
            else:
                normalized["groups"].append({"mapping_mode": "COLLECTIVE",
                    "preparation_method": "REPLACEMENT", "coverage_includes_original": True,
                    "originals": [{"request_line_id": value["line"].id, "qty_to_satisfy": value["target"]} for value in selected],
                    "items": [{"item_id": child["item_id"], "quantity": child["physical_qty"],
                        "allocations": child["allocations"]} for child in children]})
            continue
        # Share a mutable FEFO queue within this plan. A physical allocation
        # can contribute to several lines but cannot be spent twice.
        owner_pool = {i:min(members[i] & original_items, default=i) for i in original_items}
        target = {source:owner_pool[i] for i in original_items for source in members[i]}
        pools = {}
        for iid in original_products:
            pools.setdefault(target[iid], []).extend(dict(v) for v in products[iid])
        for values in pools.values():
            values.sort(key=lambda v: (str(sources[v['allocation_id']].exp_date or '9999'),
                str(sources[v['allocation_id']].mfg_date or '9999'), int(v['allocation_id'])))
        direct, covered = {}, {}
        for value in selected:
            line, limit = value["line"], value["limit"]
            allocations, remaining = [], limit
            for source in pools.get(owner_pool[int(line.item_id)], []):
                take = min(remaining, source["quantity"])
                if take:
                    allocations.append({**source, "quantity": take})
                    source["quantity"] -= take
                    remaining -= take
            exact = limit - remaining
            if exact:
                direct[int(line.id)] = {"request_line_id": line.id, "item_id": line.item_id, "allocations": allocations, "preparation_method": "ORIGINAL" if method == "original" else None}
            amount = exact if method == "original" else _quantity(value["covered"], "Covered Qty")
            if amount > limit or amount < exact:
                raise _error("Covered Qty must remain between supplied original stock and the permitted Qty to Cover / Remaining PO quantity.")
            if method == "original" and value["covered"] not in (None, "", amount, str(amount)):
                raise _error("Original Covered Qty is calculated from the actual selected batches.")
            covered[int(line.id)] = amount
        if any(source["quantity"] for values in pools.values() for source in values):
            raise _error("Combined original stock exceeds Qty to Cover, Requested Qty or Remaining Eligible PO Quantity.")
        if row.is_private:
            # Preserve the existing Private/Cash quantity rule and its actual
            # customer workflow; never invent PO-linked group records.
            line = selected[0]["line"]
            total = sum(value["quantity"] for values in products.values() for value in values)
            if covered[line.id] != total:
                raise _error("Private / Cash physical stock Quantity must equal the fulfilled request Quantity.")
            private_decisions.append({"request_line_id": line.id, "original_qty_consumed": total,
                "preparation_method": "ORIGINAL" if method == "original" else None,
                "fulfillments": [{"item_id": iid, "physical_qty": sum(value["quantity"] for value in values),
                    "allocations": values} for iid, values in sorted(products.items())]})
        elif method == "original":
            normalized["original_stock"].extend(direct.values())
            for value in selected:
                if not covered[value["line"].id]:
                    normalized["unable"].append({"request_line_id": value["line"].id, "unable_remark": NOT_SELECTED})
        else:
            normalized["original_stock"].extend(direct.values())
            normalized["groups"].append({"mapping_mode": "COLLECTIVE", "coverage_includes_original": True,
                "originals": [{"request_line_id": value["line"].id, "qty_to_satisfy": covered[value["line"].id]} for value in selected],
                "items": [{"item_id": iid, "quantity": sum(value["quantity"] for value in products[iid]),
                    "allocations": products[iid]} for iid in sorted(alternatives)]})
    normalized["unable"].extend({"request_line_id": actual[value["key"]].id, "unable_remark": NOT_SELECTED}
        for value in context_lines if value["key"] not in used)
    if row.is_private:
        normalized.pop("workflow")
        normalized["lines"] = private_decisions + [{**value, "disposition": "UNABLE_TO_SUPPLY"} for value in normalized["unable"]]
        normalized.pop("unable")
        normalized.pop("original_stock")
        normalized.pop("groups")
    return normalized


def _validated_context(row, payload, actor):
    """Recheck the signed, read-only preparation against its canonical records."""
    lines, selected, po_locked = _context_lines(row, actor, payload.get("celiac_po_id"))
    if not lines:
        raise _error("Select the applicable Celiac Tender PO before preparing its requested items.")
    raw_token = payload.get("context_token")
    if not isinstance(raw_token, str) or len(raw_token) > 4096:
        raise _error("Restart preparation from the original request before continuing.", status=409)
    try:
        token = _serializer().loads(raw_token, max_age=86400)
    except (BadSignature, SignatureExpired, TypeError):
        raise _error("The request preparation context expired or changed. Restart from the original request.", status=409) from None
    if not isinstance(token, dict) or token.get("identity") != _identity(row, lines, selected, actor):
        raise _error("The original request or selected PO quantities changed. Restart preparation to review the current values.", status=409)
    return lines, selected, po_locked


def preparation_summary_context(request_id, payload, actor):
    """Authorize a current unsubmitted summary without entering the Send path."""
    if not isinstance(payload, dict) or payload.get("workflow") != WORKFLOW:
        raise _error("This stock response format is not supported.")
    if any(field in payload for field in ("request_type", "request_mode", "replacement_allowed", "allowed", "type", "group_allowed")):
        raise _error("Request type and Replacement Allowed are fixed by the original Sales request.", status=403)
    if payload.get("request_id") not in (None, request_id, str(request_id)):
        raise _error("The selected stock belongs to a different Delivery Request.")
    row = _authorized_request(request_id, actor)
    if type(payload.get("workflow_cycle", 1)) is not int or payload.get("workflow_cycle", 1) != int(row.workflow_cycle):
        raise _error("This request was reopened. Restart preparation for its current workflow cycle.", status=409)
    offer = current_cycle_offer(row)
    if response_version(payload) != int(offer.version if offer else 0):
        raise _error("The Warehouse response changed. Restart preparation before downloading its summary.", status=409)
    lines, selected, po_locked = _validated_context(row, payload, actor)
    return row, lines, selected, po_locked


def validate_replacement_preparation(request_id, payload, actor):
    """Validate an explicit PO Add to Response without creating a reservation.

    The existing compiler retains original coverage and exact stock identities.
    Availability is read from the same bounded canonical source used by the
    picker and final fulfillment service, including Celiac Holding exclusions.
    Final submission still owns locking, commitments and the transaction.
    """
    from .stock_response_contract import stock_entries

    with db.session.no_autoflush:
        row, context_lines, _selected, _locked = preparation_summary_context(request_id, payload, actor)
        if row.request_type != REQUEST_TYPE_PO_DELIVERY or not row.effective_replacement_allowed:
            raise _error("This stock check is only for authorized standard PO replacement responses.", status=403)
        plans = _rows(payload.get("plans"), "Stock response plans", required=True)
        current_key = payload.get("current_plan_key")
        current = [plan for plan in plans if plan.get("key") == current_key]
        if (not isinstance(current_key, str) or len(current) != 1
                or current[0].get("method") != "replacement"
                or not current[0].get("replacement_item_targets")):
            raise _error("Select the replacement item and its required quantity before adding stock.")
        canonical = _canonical_payload({**payload, "submission_key": None}, row, context_lines, list(row.lines))
        quantities = {}
        for _originals, _item_id, allocations in stock_entries(canonical):
            for allocation in allocations:
                identity = int(allocation["allocation_id"])
                quantities[identity] = quantities.get(identity, 0) + int(allocation["quantity"])
        if not quantities:
            raise _error("Select positive replacement stock quantities before adding them.")
        statement = _active_source_statement(today=business_today(),
            exclude_offer_id=retained_offer_edit_id(row), allocation_ids=tuple(quantities)).where(
                item_cost_visibility_predicate(actor), item_cost_visibility_predicate(row.requested_by))
        available = {int(value["allocation_id"]): value for value in db.session.execute(statement).mappings()}
        for identity, quantity in quantities.items():
            source = available.get(identity)
            if source is None:
                raise _error("A selected Batch / Location is no longer eligible or available. Reload its stock and correct the selection.", status=409)
            balance = max(0, int(source["available_qty"] or 0))
            if quantity > balance:
                raise _error(f'{source["item_name"]} · Batch {source["batch"]}: '
                    f'selected {quantity:,}; current Available Qty {balance:,}. Reload stock and correct the selection.', status=409)
        return {"ok": True, "stocks": [{"allocation_id": str(identity),
            "available_qty": str(available[identity]["available_qty"])} for identity in sorted(quantities)]}


def submit_preparation(request_id, payload, actor):
    """Only final Send enters this mutation path; caller owns commit/rollback."""
    if not isinstance(payload, dict) or payload.get("workflow") != WORKFLOW:
        raise _error("This stock response format is not supported.")
    if any(field in payload for field in ("request_type", "request_mode", "replacement_allowed", "allowed", "type", "group_allowed")):
        raise _error("Request type and Replacement Allowed are fixed by the original Sales request.", status=403)
    if payload.get("request_id") not in (None, request_id, str(request_id)):
        raise _error("The selected stock belongs to a different Delivery Request.")
    try:
        key, fingerprint = submission_identity(payload)
        response_version(payload)
    except ValueError as exc:
        raise _error(str(exc)) from exc
    if not key:
        raise _error("The response submission identity is required.")
    method = payload.get('response_method', 'DIRECT')
    if method not in ('DIRECT', 'ASN') or (method == 'DIRECT' and 'asn' in payload):
        raise _error("Choose a single response method.")
    if method == 'ASN':
        raise _error("Use Submit to forward this request to ASN Booking Request.", status=409)
    selected_po_id = payload.get("celiac_po_id")
    if selected_po_id not in (None, ""):
        selected_po_id = _quantity(selected_po_id, "Purchase Order")
    row = _authorized_request(request_id, actor, lock=True, editable=False, extra_po_id=selected_po_id)
    if type(payload.get("workflow_cycle", 1)) is not int or payload.get("workflow_cycle", 1) != int(row.workflow_cycle):
        raise _error("This request was reopened. Restart preparation for its current workflow cycle.", status=409)
    previous = db.session.scalar(select(AuditEvent).where(AuditEvent.module == "delivery_requests",
        AuditEvent.action == "warehouse_preparation_submitted", AuditEvent.entity_type == "delivery_request",
        AuditEvent.entity_id == row.id, AuditEvent.actor_id == actor.id,
        AuditEvent.event_metadata["submission_key"].astext == key).order_by(AuditEvent.id.desc()).limit(1))
    if previous is not None:
        metadata = previous.event_metadata or {}
        if metadata.get("submission_fingerprint") != fingerprint:
            raise _error("This submission identity was already used for a different response.", status=409)
        offer = _offer_with_relations(int(metadata["offer_id"]), lock=False)
        offer._submission_replayed = True
        return offer
    if row.status not in EDITABLE or (current_cycle_offer(row) is not None and row.status != DELIVERY_REQUEST_REVISION):
        raise _error("This Delivery Request no longer accepts a Warehouse stock response.", status=409)
    lines, selected, po_locked = _validated_context(row, payload, actor)
    if row.is_celiac and not po_locked:
        from .celiac import select_celiac_purchase_order
        # Bind the full immutable requirement; the locked offer service checks
        # exclusivity only for its actual positive prepared coverage below.
        row = select_celiac_purchase_order(request_id=row.id, po_id=selected["id"],
            requested_lines={value["operations_line_id"]: value["requested_qty"] for value in lines}, actor_user=actor,
            _defer_prepared_line_check=True)
    canonical = _canonical_payload(payload, row, lines, list(row.lines))
    offer = create_warehouse_offer(request_id=row.id, payload=canonical, actor_id=int(actor.id))
    add_audit_event(module="delivery_requests", action="warehouse_preparation_submitted",
        summary=f"{row.request_ref}: Warehouse submitted its complete Stock Response.",
        entity_type="delivery_request", entity_id=row.id, reference=row.request_ref, actor_id=actor.id,
        metadata={"submission_key": key, "submission_fingerprint": fingerprint,
            "offer_id": str(offer.id), "version": offer.version, "workflow_cycle": int(row.workflow_cycle),
            "preparation_persisted": False, "response_method": method,
            "replacement_stock_targets": [{"request_line_ids": [str(value.get("key")).split(":", 1)[-1] for value in plan.get("originals", [])],
                **({"required_stock_qty": str(plan["required_stock_qty"])} if "required_stock_qty" in plan else {}),
                **({"replacement_item_targets": plan["replacement_item_targets"]} if "replacement_item_targets" in plan else {})}
                for plan in (payload.get("plans") or [])
                if "required_stock_qty" in plan or "replacement_item_targets" in plan]})
    return offer
