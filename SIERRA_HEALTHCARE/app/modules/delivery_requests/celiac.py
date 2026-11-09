"""Celiac request intake and PO resolution around the existing stock engine.

Sales Orders are the established customer PO/line records in this application.
No Procurement PO, Inventory, offer, hold or booking is fabricated here.
"""
from __future__ import annotations

import unicodedata
from uuid import UUID

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import aliased, joinedload, selectinload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import operations_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.delivery_requests.group_rules import positive_int64
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer,
    DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE,
    REQUEST_TYPE_CELIAC, REQUEST_MODE_ORIGINAL_ONLY, REQUEST_MODE_REPLACEMENT_ALLOWED,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.services import DeliveryRequestValidationError
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.booking_queries import bookable_operations_lines_statement
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine, SalesArea
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import (
    apply_operations_scope, operations_line_scope_predicate, scope_for_user,
)
from SIERRA_HEALTHCARE.app.modules.operations.sales_assignment_policy import scope_allows_operations_line
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType


def celiac_line_predicate(line=OperationsOrderLine):
    """Use canonical PO Type identity, never the historical free-text Type."""
    return line.po_type_id.in_(select(POType.id).where(func.lower(func.btrim(POType.name)) == "celiac"))


def ordinary_po_predicate():
    """A PO with any active Celiac line belongs in the Celiac workflow."""
    other = aliased(OperationsOrderLine)
    return ~exists(select(other.id).where(
        other.operations_order_id == OperationsOrderLine.operations_order_id,
        other.is_active.is_(True), celiac_line_predicate(other),
    ).correlate(OperationsOrderLine))


def authorized_area_statement(user, *, search=""):
    source = select(OperationsOrderLine.id).where(
        OperationsOrderLine.area_id == SalesArea.id,
        OperationsOrderLine.is_active.is_(True), OperationsOrderLine.line_type == "NORMAL",
        celiac_line_predicate(),
    )
    source = apply_operations_scope(source, user)
    stmt = select(SalesArea).where(exists(source.correlate(SalesArea)))
    if str(search or "").strip():
        stmt = stmt.where(SalesArea.name.ilike(f"%{str(search).strip()[:180]}%"))
    return stmt.order_by(func.lower(SalesArea.name), SalesArea.id)


def celiac_request_access_predicate(user):
    """Requester/team ownership plus current area and complete line scope.

    Pending requests have no lines until Warehouse selects a real PO. They must
    remain readable without weakening current Sales Profile/area authorization.
    """
    scope = scope_for_user(user)
    if not scope.restricted:
        return DeliveryRequest.request_type == REQUEST_TYPE_CELIAC
    owner_ids = (int(scope.user_id or 0), *(int(i) for i in scope.direct_report_ids))
    area_source = apply_operations_scope(select(OperationsOrderLine.id).where(
        OperationsOrderLine.area_id == DeliveryRequest.celiac_area_id,
        OperationsOrderLine.is_active.is_(True), celiac_line_predicate(),
    ), user).correlate(DeliveryRequest)
    predicate = operations_line_scope_predicate(user)
    forbidden = select(DeliveryRequestLine.id).join(
        OperationsOrderLine, OperationsOrderLine.id == DeliveryRequestLine.operations_entry_id
    ).where(DeliveryRequestLine.delivery_request_id == DeliveryRequest.id)
    if predicate is not None:
        forbidden = forbidden.where(or_(predicate.is_not(True), OperationsOrderLine.is_active.is_(False)))
    return and_(
        DeliveryRequest.request_type == REQUEST_TYPE_CELIAC,
        DeliveryRequest.requested_by_user_id.in_(owner_ids),
        exists(area_source), ~exists(forbidden.correlate(DeliveryRequest)),
    )


def can_access_celiac_request(user, request_row) -> bool:
    return db.session.scalar(select(DeliveryRequest.id).where(
        DeliveryRequest.id == int(request_row.id), celiac_request_access_predicate(user),
    )) is not None


def eligible_celiac_lines_statement(request_row, *, po_id=None, search=""):
    # The Warehouse acts on the requester's current authorized Sales scope.
    stmt = bookable_operations_lines_statement(str(search or "")[:180], limit=None, user=request_row.requested_by).where(
        OperationsOrderLine.area_id == request_row.celiac_area_id,
        OperationsOrderLine.line_type == "NORMAL", Item.is_active.is_(True),
        celiac_line_predicate(),
    )
    if po_id is not None:
        stmt = stmt.where(OperationsOrderLine.operations_order_id == int(po_id))
    return stmt


def eligible_celiac_pos_statement(request_row, *, search=""):
    stmt = eligible_celiac_lines_statement(request_row).order_by(None).with_only_columns(
        OperationsOrder.id.label("id"), OperationsOrder.external_po_number.label("po_number"),
        OperationsOrder.po_date.label("po_date"), func.count(OperationsOrderLine.id).label("line_count"),
        maintain_column_froms=True,
    ).group_by(OperationsOrder.id, OperationsOrder.external_po_number, OperationsOrder.po_date)
    if str(search or "").strip():
        stmt = stmt.where(OperationsOrder.external_po_number.ilike(f"%{str(search).strip()[:120]}%"))
    return stmt.order_by(OperationsOrder.id.desc())


def _positive(value, label):
    try:
        return positive_int64(value, label)
    except ValueError as exc:
        raise DeliveryRequestValidationError(str(exc)) from exc


def validate_celiac_po_lines(*, po_id, area_id, requested_lines, owner, actor,
                             exclude_request_id=None, original_only=False):
    from .services import _normalize_requested_lines, require_no_active_requests
    wanted = _normalize_requested_lines(requested_lines)
    stmt = apply_operations_scope(select(OperationsOrderLine).where(
        OperationsOrderLine.id.in_(sorted(wanted)), OperationsOrderLine.operations_order_id == int(po_id),
        OperationsOrderLine.area_id == int(area_id), OperationsOrderLine.is_active.is_(True),
        OperationsOrderLine.line_type == 'NORMAL', celiac_line_predicate(),
        operations_cost_visibility_predicate(owner), operations_cost_visibility_predicate(actor)), owner)
    stmt = apply_operations_scope(stmt, actor).order_by(OperationsOrderLine.id).options(
        selectinload(OperationsOrderLine.item), selectinload(OperationsOrderLine.order), selectinload(OperationsOrderLine.po_type))
    entries = list(db.session.scalars(stmt.with_for_update(of=OperationsOrderLine).execution_options(populate_existing=True)))
    if {line.id for line in entries} != set(wanted):
        raise DeliveryRequestValidationError('Select authorized Celiac lines from this PO and the same assigned Area.')
    from SIERRA_HEALTHCARE.app.modules.operations.closure import require_open_lines
    require_open_lines(entries, DeliveryRequestValidationError)
    require_no_active_requests(entries, exclude_request_id=exclude_request_id)
    quantities = tracking_quantity_snapshots_by_line_ids(sorted(wanted))
    for line in entries:
        if line.item is None or not line.item.is_active:
            raise DeliveryRequestValidationError('Every selected PO line requires an active Item Master link.')
        remaining = max(0, quantities[line.id].remaining_qty) if line.id in quantities else 0
        if wanted[line.id] > remaining:
            raise DeliveryRequestValidationError(f'PO Line {line.line_number}: Required Qty exceeds current Remaining Qty ({remaining:,}).')
    if original_only:
        from .stock_validation import require_original_stock
        require_original_stock((line.item, wanted[line.id], f'PO Line {line.line_number}') for line in entries)
    return entries, wanted


def create_celiac_request(*, requested_by_user, area_id, hospital_name, number_of_meals,
                          replacement_allowed, submission_key, remarks=None, po_id=None, requested_lines=None):
    """Create intake once; caller commits its audit and central notifications."""
    order_perm = module_permissions(requested_by_user, "operations_order_tracking")
    req_perm = module_permissions(requested_by_user, "operations_delivery_request")
    if (not getattr(requested_by_user, "is_active", False) or requested_by_user.access_status != 'ACTIVE'
            or not order_perm.view or not (order_perm.edit or req_perm.edit)):
        raise DeliveryRequestValidationError("Your account is not authorized to create Delivery Requests.")
    actor_id = int(requested_by_user.id)
    area_id = _positive(area_id, "Area")
    meals = _positive(number_of_meals, "Number of Meals")
    hospital = unicodedata.normalize("NFC", str(hospital_name or "").strip())
    if not hospital or len(hospital) > 300 or any(unicodedata.category(c) in {"Cc", "Cs"} for c in hospital):
        raise DeliveryRequestValidationError("Hospital Name is required and must be at most 300 characters without control characters.")
    if replacement_allowed not in ("yes", "no"):
        raise DeliveryRequestValidationError("Choose Yes or No for Replacement Allowed.")
    allowed = replacement_allowed == "yes"
    clean_remarks = str(remarks or "").strip() or None
    if clean_remarks and len(clean_remarks) > 2000:
        raise DeliveryRequestValidationError("Remarks must be 2,000 characters or fewer.")
    try:
        key = str(UUID(str(submission_key)))
    except (TypeError, ValueError, AttributeError):
        raise DeliveryRequestValidationError("Reload the Celiac request form before submitting.") from None
    # Serialize retries for this actor. The unique constraint remains the final
    # protection; no second request/audit/notification is created by double-click.
    db.session.execute(select(User.id).where(User.id == actor_id).with_for_update())
    area = db.session.scalar(authorized_area_statement(requested_by_user).where(SalesArea.id == area_id))
    if area is None:
        raise DeliveryRequestValidationError("This Celiac Area is outside your current authorized Sales scope.")
    existing = db.session.scalar(select(DeliveryRequest).where(
        DeliveryRequest.requested_by_user_id == actor_id, DeliveryRequest.celiac_submission_key == key,
    ))
    if existing is not None:
        if (existing.celiac_area_id, existing.hospital_name, existing.number_of_meals, existing.replacement_allowed, existing.remarks) != (area_id, hospital, meals, allowed, clean_remarks):
            raise DeliveryRequestValidationError("This form was already submitted with different values. Open a new Celiac request form.")
        if po_id is not None:
            from .services import _normalize_requested_lines
            if existing.operations_order_id != int(po_id) or {l.operations_entry_id:l.requested_qty for l in existing.lines} != _normalize_requested_lines(requested_lines):
                raise DeliveryRequestValidationError('This form was already submitted with different PO lines or quantities.')
        return existing
    entries, wanted = [], {}
    if po_id is not None:
        po_id = _positive(po_id, 'Purchase Order')
        entries, wanted = validate_celiac_po_lines(po_id=po_id, area_id=area_id, requested_lines=requested_lines,
            owner=requested_by_user, actor=requested_by_user, original_only=not allowed)
    elif requested_lines is not None:
        raise DeliveryRequestValidationError('A canonical Purchase Order is required for selected lines.')
    row = DeliveryRequest(
        request_ref=next_reference("DRQ", date_format="%y%m%d"), request_type=REQUEST_TYPE_CELIAC,
        request_mode=REQUEST_MODE_REPLACEMENT_ALLOWED if allowed else REQUEST_MODE_ORIGINAL_ONLY,
        requested_by_user_id=actor_id, celiac_area_id=area_id, hospital_name=hospital,
        number_of_meals=meals, replacement_allowed=allowed, celiac_submission_key=key,
        status=DELIVERY_REQUEST_PENDING_WAREHOUSE, remarks=clean_remarks,
        source_order_id=None, operations_order_id=po_id,
    )
    db.session.add(row)
    db.session.flush()
    row.lines.extend(DeliveryRequestLine(operations_entry_id=line.id, item_id=line.item_id,
        requested_qty=wanted[line.id], status=DELIVERY_REQUEST_PENDING_WAREHOUSE) for line in entries)
    db.session.flush()
    add_audit_event(module="delivery_requests", action="celiac_delivery_request_created",
        summary=f"Celiac Delivery Request {row.request_ref} created for {area.name}.",
        entity_type="delivery_request", entity_id=row.id, reference=row.request_ref, actor_id=actor_id,
        metadata={"area_id": area_id, "hospital_name": hospital, "number_of_meals": meals,
                  "replacement_allowed": allowed, "requester_user_id": actor_id, "stock_committed": False,
                  "operations_order_id": str(po_id) if po_id else None,
                  "requested_lines": {str(k):str(v) for k,v in wanted.items()}})
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.approval_services import submit_new_request_for_approval
    submit_new_request_for_approval(row, actor_user=requested_by_user)
    db.session.flush()
    return row


def requester_bound_celiac(row):
    from .approval_services import request_fingerprint
    return bool(row.request_type == REQUEST_TYPE_CELIAC and row.lines and row.approval is not None
                and row.approval.request_fingerprint == request_fingerprint(row))


def select_celiac_purchase_order(*, request_id, po_id, requested_lines, actor_user):
    """Resolve one actual Sales PO and exact original lines before stock response."""
    if not getattr(actor_user, "is_active", False) or not module_permissions(actor_user, "warehouse_delivery_requests").edit:
        raise DeliveryRequestValidationError("Warehouse edit permission is required.")
    po_id = _positive(po_id, "Purchase Order")
    if not isinstance(requested_lines, dict) or not requested_lines or len(requested_lines) > 300:
        raise DeliveryRequestValidationError("Select between 1 and 300 actual PO lines and enter their required quantities.")
    wanted = {_positive(k, "PO Line"): _positive(v, "Required Qty") for k, v in requested_lines.items()}
    if len(wanted) != len(requested_lines):
        raise DeliveryRequestValidationError("Select each PO Line only once.")
    row = db.session.scalar(select(DeliveryRequest).where(DeliveryRequest.id == int(request_id))
        .with_for_update().execution_options(populate_existing=True))
    if row is None or not row.is_celiac:
        raise DeliveryRequestValidationError("Celiac Delivery Request not found.")
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.approval_services import assert_warehouse_approved
    assert_warehouse_approved(row)
    if row.status not in {DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE}:
        raise DeliveryRequestValidationError("The PO cannot be changed after a Warehouse response is submitted.")
    if db.session.scalar(select(DeliveryRequestOffer.id).where(DeliveryRequestOffer.delivery_request_id == row.id)) is not None:
        raise DeliveryRequestValidationError("The PO cannot be changed after a Warehouse response is submitted.")
    if db.session.scalar(authorized_area_statement(row.requested_by).where(SalesArea.id == row.celiac_area_id)) is None:
        raise DeliveryRequestValidationError("The requester no longer has authorized Celiac access to this Area.")
    stmt = apply_operations_scope(select(OperationsOrderLine).where(
        OperationsOrderLine.id.in_(sorted(wanted)), OperationsOrderLine.operations_order_id == po_id,
        OperationsOrderLine.area_id == row.celiac_area_id, OperationsOrderLine.is_active.is_(True),
        OperationsOrderLine.line_type == "NORMAL", celiac_line_predicate(), operations_cost_visibility_predicate(actor_user),
    ), row.requested_by).order_by(OperationsOrderLine.id).options(
        selectinload(OperationsOrderLine.item), selectinload(OperationsOrderLine.order),
    ).with_for_update(of=OperationsOrderLine).execution_options(populate_existing=True)
    entries = list(db.session.scalars(stmt))
    if {line.id for line in entries} != set(wanted):
        raise DeliveryRequestValidationError("Select only authorized Celiac lines belonging to the chosen Area and Purchase Order.")
    from .services import require_no_active_requests
    from SIERRA_HEALTHCARE.app.modules.operations.closure import require_open_lines
    require_open_lines(entries, DeliveryRequestValidationError)
    require_no_active_requests(entries, exclude_request_id=row.id)
    quantities = tracking_quantity_snapshots_by_line_ids(wanted)
    for line in entries:
        if line.item is None or not line.item.is_active:
            raise DeliveryRequestValidationError(f"PO Line {line.line_number} has no eligible active Item Master link.")
        available = max(0, quantities[line.id].remaining_qty) if line.id in quantities else 0
        if wanted[line.id] > available:
            raise DeliveryRequestValidationError(f"PO Line {line.line_number}: Required Qty exceeds the current Remaining Qty ({available:,}).")
    before = {int(line.operations_entry_id): int(line.requested_qty) for line in row.lines if line.operations_entry_id}
    if row.operations_order_id == po_id and before == wanted:
        return row
    if requester_bound_celiac(row):
        raise DeliveryRequestValidationError('These PO lines were selected by the requester and approved. Prepare the stock response against those original lines.')
    # Intake has no Item/Qty mapping. Enforce only when Warehouse first resolves
    # actual Celiac quantities; an unchanged historical selection is not invalidated.
    if not row.replacement_allowed:
        from .stock_validation import require_original_stock
        require_original_stock((line.item, wanted[line.id], f"PO Line {line.line_number}") for line in entries)
    old_po = row.operations_order_id
    # Delete only unsubmitted selections. Historical responses are protected by
    # the header lock and offer-history guard above, and never reassigned.
    row.lines.clear()
    db.session.flush()
    row.operations_order_id = po_id
    row.lines.extend(DeliveryRequestLine(operations_entry_id=line.id, source_order_line_id=None,
        item_id=line.item_id, requested_qty=wanted[line.id], status=DELIVERY_REQUEST_PENDING_WAREHOUSE)
        for line in entries)
    db.session.flush()
    add_audit_event(module="delivery_requests", action="celiac_purchase_order_selected",
        summary=f"{row.request_ref}: Warehouse selected PO {entries[0].order.external_po_number}.",
        entity_type="delivery_request", entity_id=row.id, reference=row.request_ref, actor_id=actor_user.id,
        metadata={"area_id": row.celiac_area_id, "previous_operations_order_id": old_po,
                  "operations_order_id": po_id, "previous_lines": before, "requested_lines": wanted,
                  "stock_committed": False})
    return row


def validate_celiac_response_lineage(request_row, lines=None):
    """Recheck canonical linkage and current requester scope under final locks."""
    if not request_row.is_celiac:
        return
    selected = list(lines if lines is not None else request_row.lines)
    if not request_row.operations_order_id or not selected:
        raise DeliveryRequestValidationError("Select the actual Celiac Purchase Order and its items before preparing a stock response.")
    expected = REQUEST_MODE_REPLACEMENT_ALLOWED if request_row.replacement_allowed else REQUEST_MODE_ORIGINAL_ONLY
    if request_row.request_mode != expected:
        raise DeliveryRequestValidationError("The Celiac Replacement Allowed decision is inconsistent.")
    requester_scope = scope_for_user(request_row.requested_by)
    for line in selected:
        entry = line.operations_entry
        if (entry is None or not entry.is_active or entry.operations_order_id != request_row.operations_order_id
                or entry.area_id != request_row.celiac_area_id or line.item_id != entry.item_id
                or entry.po_type is None or str(entry.po_type.name).strip().lower() != "celiac"
                or not scope_allows_operations_line(requester_scope, entry)):
            raise DeliveryRequestValidationError("Celiac PO, Area, item or requester scope changed. Recheck the authorized Purchase Order selection.")
