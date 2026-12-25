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
    from SIERRA_HEALTHCARE.app.modules.po_types.services import celiac_po_type_ids_statement
    return line.po_type_id.in_(celiac_po_type_ids_statement())


def celiac_tender_item_predicate(item=Item):
    """Canonical Celiac membership for new proposed/replacement Item choices."""
    return exists(select(OperationsOrderLine.id).where(
        OperationsOrderLine.item_id == item.id, celiac_line_predicate(),
    ).correlate(item))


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
    """All authorized open Celiac lines, including zero remaining and no stock."""
    from SIERRA_HEALTHCARE.app.modules.operations.line_ordering import po_line_ordering
    stmt = select(OperationsOrderLine).join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id).outerjoin(
        Item, Item.id == OperationsOrderLine.item_id).where(
        OperationsOrderLine.area_id == request_row.celiac_area_id,
        OperationsOrderLine.line_type == "NORMAL", OperationsOrderLine.is_active.is_(True),
        OperationsOrderLine.is_cancelled.is_(False), OperationsOrder.is_closed.is_(False), OperationsOrder.po_status == 'Active',
        celiac_line_predicate(), operations_cost_visibility_predicate(request_row.requested_by))
    stmt = apply_operations_scope(stmt, request_row.requested_by).options(
        joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item))
    internal_po = getattr(request_row, 'celiac_internal_po', None)
    if internal_po is not None:
        from .celiac_selection import internal_ref
        stmt = stmt.where(internal_ref() == internal_po)
        if getattr(request_row, 'id', None) is not None:
            from .models import CeliacRequestPOLine as Member
            stmt = stmt.where(exists(select(Member.id).where(
                Member.delivery_request_id == request_row.id,
                Member.operations_entry_id == OperationsOrderLine.id,
                Member.item_id == OperationsOrderLine.item_id).correlate(OperationsOrderLine)))
    if po_id is not None:
        stmt = stmt.where(OperationsOrderLine.operations_order_id == int(po_id))
    if str(search or "").strip():
        pattern = f"%{str(search).strip()[:180]}%"
        stmt = stmt.where(or_(OperationsOrderLine.line_number.ilike(pattern), Item.item_code.ilike(pattern),
                             (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_name.ilike(pattern)))
    return stmt.order_by(*po_line_ordering())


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
                             exclude_request_id=None, original_only=False, box_size=None, number_of_meals=None,
                             number_of_breads=None, calculation_snapshot=None, request_row=None):
    """Compatibility boundary for approved request editing: server-derived only.

    ``original_only`` remains accepted for older callers, but physical shortage
    is handled in Warehouse preparation and never blocks Celiac PO eligibility.
    """
    from types import SimpleNamespace
    plan = celiac_po_plan(SimpleNamespace(id=exclude_request_id, requested_by=owner, celiac_area_id=area_id,
        box_size=box_size, number_of_meals=number_of_meals, number_of_breads=number_of_breads,
        celiac_calculation_snapshot=calculation_snapshot, lines=list(getattr(request_row, "lines", []))), po_id, actor, lock=True)
    entries, wanted = _require_complete_celiac_plan(plan, requested_lines)
    return entries, wanted


def create_celiac_request(*, requested_by_user, area_id, hospital_name, number_of_meals,
                          replacement_allowed, submission_key, number_of_breads=None, box_size=None, remarks=None, po_id=None, requested_lines=None,
                          requested_delivery=None, delivery_location=None, hospital_id=None, po_choice=None, delivery_source=None):
    """Create intake once; caller commits its audit and central notifications."""
    order_perm = module_permissions(requested_by_user, "operations_order_tracking")
    req_perm = module_permissions(requested_by_user, "operations_delivery_request")
    if (not getattr(requested_by_user, "is_active", False) or requested_by_user.access_status != 'ACTIVE'
            or not order_perm.view or not (order_perm.edit or req_perm.edit)):
        raise DeliveryRequestValidationError("Your account is not authorized to create Delivery Requests.")
    from SIERRA_HEALTHCARE.app.modules.celiac_denominations.rules import box_type
    from SIERRA_HEALTHCARE.app.modules.celiac_denominations.services import require_healthcare
    require_healthcare()
    try:
        box_size = box_type(box_size)
    except ValueError as exc:
        raise DeliveryRequestValidationError(str(exc)) from exc
    from .delivery_timing import parse_delivery_window, apply_requested_delivery, requested_delivery_payload
    from .presentation import clean_delivery_location
    try:
        timing = parse_delivery_window(requested_delivery)
        delivery_location = clean_delivery_location(delivery_location)
    except ValueError as exc:
        raise DeliveryRequestValidationError(str(exc)) from exc
    actor_id = int(requested_by_user.id)
    area_id = _positive(area_id, "Area")
    from .celiac_snapshots import request_counts, capture_submission_snapshot
    breads, meals = request_counts(number_of_breads, number_of_meals)
    from apex_runtime.overlap import stage
    if delivery_source not in ('INVOICE','NOTE'):
        raise DeliveryRequestValidationError('Select Invoice or Delivery Note before choosing a delivery date.')
    if delivery_source=='NOTE':
        if po_id or po_choice or requested_lines:
            raise DeliveryRequestValidationError('Warehouse selects the Delivery Note and its PO after approval.')
        po_id=None
    choice = None
    if stage() != 'bridge':
        from .celiac_selection import hospital_for, read_choice, lock_selection
        hospital_id = _positive(hospital_id, 'Hospital')
        if delivery_source=='INVOICE':
            po_id = _positive(po_id, 'Sales PO')
            choice = read_choice(requested_by_user, po_choice, hospital_id, area_id, po_id)
        mapped = hospital_for(requested_by_user, hospital_id, lock=True)
        if mapped.area_id != area_id or hospital_name != mapped.name:
            raise DeliveryRequestValidationError('Choose the hospital and its Sales PO again. The mapping changed.')
        hospital_name = mapped.name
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
        if existing.delivery_source != delivery_source or existing.celiac_hospital_id!=hospital_id:
            raise DeliveryRequestValidationError('This request already has a different source or hospital.')
        if (existing.requested_delivery_mode, existing.requested_delivery_from, existing.requested_delivery_to) != (timing["mode"], timing["from"], timing["to"]):
            raise DeliveryRequestValidationError("This form was already submitted with different delivery timing. Open a new Celiac request form.")
        if (existing.celiac_area_id, existing.hospital_name, existing.number_of_breads, existing.number_of_meals, existing.box_size, existing.replacement_allowed, existing.remarks, existing.delivery_location) != (area_id, hospital, breads, meals, box_size, allowed, clean_remarks, delivery_location):
            raise DeliveryRequestValidationError("This form was already submitted with different values. Open a new Celiac request form.")
        if choice:
            if (existing.operations_order_id, existing.celiac_hospital_id, existing.celiac_internal_po) != (
                    po_id, hospital_id, choice['internal']):
                raise DeliveryRequestValidationError('This form was already submitted with a different hospital or Sales PO.')
        elif po_id is not None:
            from .services import _normalize_requested_lines
            if existing.operations_order_id != int(po_id) or {l.operations_entry_id:l.requested_qty for l in existing.lines} != _normalize_requested_lines(requested_lines):
                raise DeliveryRequestValidationError('This form was already submitted with different PO lines or quantities.')
        return existing
    members = lock_selection(requested_by_user, mapped, choice) if choice else None
    calculation = capture_submission_snapshot(owner=requested_by_user, area_id=area_id,
        number_of_breads=breads, number_of_meals=meals, selected_box=box_size,
        selected_item_ids={line.item_id for line in members} if members else None,
        defer_note_scope=delivery_source=='NOTE')
    calculation.update(source=delivery_source)
    if choice:
        calculation.update(hospital_id=str(hospital_id), sales_po_id=str(po_id),
            internal_po=choice['internal'], membership_digest=choice['fingerprint'])
    entries, wanted, plan = [], {}, []
    if po_id is not None:
        from types import SimpleNamespace
        po_id = _positive(po_id, 'Purchase Order')
        intake = SimpleNamespace(requested_by=requested_by_user, celiac_area_id=area_id,
                                 box_size=box_size, number_of_meals=meals, number_of_breads=breads,
                                 celiac_calculation_snapshot=calculation, lines=[])
        plan = celiac_po_plan(intake, po_id, requested_by_user, lock=True, include_stock=False,
                              _locked_members=members)
        entries, wanted = _require_complete_celiac_plan(plan, requested_lines)
    elif requested_lines is not None:
        raise DeliveryRequestValidationError('A canonical Purchase Order is required for selected lines.')
    row = DeliveryRequest(
        request_ref=next_reference("DRQ", date_format="%y%m%d"), request_type=REQUEST_TYPE_CELIAC,
        request_mode=REQUEST_MODE_REPLACEMENT_ALLOWED if allowed else REQUEST_MODE_ORIGINAL_ONLY,
        requested_by_user_id=actor_id, celiac_area_id=area_id, hospital_name=hospital,
        number_of_meals=meals, number_of_breads=breads, celiac_calculation_snapshot=calculation,
        box_size=box_size, replacement_allowed=allowed, celiac_submission_key=key,
        status=DELIVERY_REQUEST_PENDING_WAREHOUSE, remarks=clean_remarks, delivery_location=delivery_location,
        source_order_id=None, operations_order_id=po_id,
    )
    if delivery_source=='NOTE':
        row.celiac_hospital_id=hospital_id
    if choice:
        row.celiac_hospital_id, row.celiac_internal_po = hospital_id, choice['internal']
    apply_requested_delivery(row, timing)
    db.session.add(row)
    db.session.flush()
    if members:
        from .models import CeliacRequestPOLine
        db.session.add_all(CeliacRequestPOLine(delivery_request_id=row.id, operations_entry_id=entry.id,
                                               item_id=entry.item_id) for entry in members)
    plan_by_id = {int(value["id"]): value for value in plan}
    row.lines.extend(DeliveryRequestLine(operations_entry_id=line.id, item_id=line.item_id,
        requested_qty=wanted[line.id], status=DELIVERY_REQUEST_PENDING_WAREHOUSE,
        **_denomination_snapshot(plan_by_id[line.id])) for line in entries)
    db.session.flush()
    add_audit_event(module="delivery_requests", action="celiac_delivery_request_created",
        summary=f"Celiac Delivery Request {row.request_ref} created for {area.name}.",
        entity_type="delivery_request", entity_id=row.id, reference=row.request_ref, actor_id=actor_id,
        metadata={"requested_delivery": requested_delivery_payload(row), "delivery_location": row.delivery_location, "area_id": area_id, "hospital_name": hospital, "number_of_breads": breads, "number_of_meals": meals, "box_size": box_size,
                  "celiac_calculation_snapshot": calculation,
                  "replacement_allowed": allowed, "requester_user_id": actor_id, "stock_committed": False,
                  "operations_order_id": str(po_id) if po_id else None,
                  "requested_lines": {str(k):str(v) for k,v in wanted.items()}})
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.approval_services import submit_new_request_for_approval
    submit_new_request_for_approval(row, actor_user=requested_by_user)
    db.session.flush()
    return row


def requester_bound_celiac(row):
    """Whether the approved original request already chose its PO lines.

    Warehouse may refresh a denomination version without changing an approved
    quantity. That refresh changes the current fingerprint, but cannot erase
    the original approval's immutable PO-line selection.
    """
    if getattr(row, 'celiac_hospital_id', None):
        return True
    if row.request_type != REQUEST_TYPE_CELIAC or row.approval is None:
        return False
    from SIERRA_HEALTHCARE.app.core.models import AuditEvent
    from .approval_models import DeliveryRequestApprovalEvent
    evidence = db.session.scalar(select(AuditEvent.event_metadata).join(
        DeliveryRequestApprovalEvent, DeliveryRequestApprovalEvent.audit_event_id == AuditEvent.id
    ).where(DeliveryRequestApprovalEvent.approval_id == row.approval.id,
            DeliveryRequestApprovalEvent.action == "APPROVED")
        .order_by(DeliveryRequestApprovalEvent.version.desc()).limit(1))
    snapshot = evidence.get("after") if isinstance(evidence, dict) else None
    if isinstance(snapshot, dict) and isinstance(snapshot.get("lines"), list):
        return bool(snapshot["lines"])
    # Missing historical evidence must not turn an existing bound request into
    # an unrestricted Warehouse PO selection.
    return bool(row.lines)


class CeliacPlanningError(DeliveryRequestValidationError):
    def __init__(self, message, line_errors):
        super().__init__(message)
        self.line_errors = line_errors


def _require_complete_celiac_plan(plan, requested_lines=None):
    errors = [{"po_line_id": row["id"], "error": row["error"], "requested_qty": row["requested_qty"],
               "remaining_eligible_qty": row["remaining_eligible_qty"]} for row in plan if row["error"]]
    if errors:
        raise CeliacPlanningError(f"{len(errors)} requested item(s) need correction. " + " ".join(
            f"PO Line {next(row['line_number'] for row in plan if row['id'] == error['po_line_id'])}: {error['error']}"
            for error in errors), errors)
    required = [row for row in plan if row["is_required"]]
    excess = [row for row in required if int(row['requested_qty']) > int(row['remaining_eligible_qty'])]
    if excess:
        problems = []
        for row in excess:
            message = (f"{row['item_name']} (PO line {row['line_number']}): "
                       f"{int(row['remaining_eligible_qty']):,} available, {int(row['requested_qty']):,} requested.")
            problems.append(dict(po_line_id=row['id'], error=message, requested_qty=row['requested_qty'],
                                 remaining_eligible_qty=row['remaining_eligible_qty']))
        raise CeliacPlanningError(' '.join(error['error'] for error in problems), problems)
    if not required:
        raise DeliveryRequestValidationError("This PO has no required Celiac items for the selected box.")
    if len(required) > 2000:
        raise DeliveryRequestValidationError(
            f"This PO contains {len(required):,} required item lines. One stock response supports at most 2,000 required lines; "
            "the complete PO remains visible, but this request cannot be created until the business scope is corrected.")
    wanted = {int(row["id"]): int(row["requested_qty"]) for row in required}
    if requested_lines is not None:
        if not isinstance(requested_lines, dict):
            raise DeliveryRequestValidationError("Refresh the complete Celiac PO selection.")
        submitted = {_positive(k, "PO Line"): _positive(v, "Requested Quantity") for k, v in requested_lines.items()}
        if len(submitted) != len(requested_lines) or submitted != wanted:
            raise DeliveryRequestValidationError("Requested quantities or required PO lines changed. Reload every PO line; manually overridden or omitted quantities are not accepted.")
    return [row["entry"] for row in required], wanted


def _denomination_snapshot(plan_row):
    from decimal import Decimal
    return {"celiac_denomination_id": int(plan_row["denomination_id"]) if plan_row.get("denomination_id") else None,
            "celiac_denomination": Decimal(plan_row["denomination"]) if plan_row.get("denomination") is not None else None,
            "celiac_denomination_version": plan_row["denomination_version"],
            "celiac_uom": plan_row["unit_of_measure"],
            "celiac_item_category": plan_row.get("item_category"),
            "celiac_number_of_breads": plan_row.get("number_of_breads"),
            "celiac_number_of_meals": plan_row.get("number_of_meals")}


def apply_celiac_plan(request_row, plan):
    """Apply an already validated/locked plan to unsent canonical request lines.

    Approval/selection callers own permissions, header locks and the transaction.
    This helper never changes Box Size or meals and never touches stock.
    """
    entries, wanted = _require_complete_celiac_plan(plan)
    previous = {int(line.operations_entry_id): line for line in request_row.lines if line.operations_entry_id}
    plans = {int(row["id"]): row for row in plan}
    selected = []
    for entry in entries:
        line = previous.get(entry.id)
        if line is None:
            line = DeliveryRequestLine(operations_entry_id=entry.id, item_id=entry.item_id, status=request_row.status)
        elif line.item_id != entry.item_id:
            raise DeliveryRequestValidationError("The canonical requested Item changed. Review the original request before proceeding.")
        line.requested_qty = wanted[entry.id]
        for field, value in _denomination_snapshot(plans[entry.id]).items():
            setattr(line, field, value)
        selected.append(line)
    request_row.lines[:] = selected
    return selected


def select_celiac_purchase_order(*, request_id, po_id, requested_lines=None, actor_user,
                                _defer_prepared_line_check=False):
    """Resolve every required line from the saved box and meal count, atomically."""
    from SIERRA_HEALTHCARE.app.modules.celiac_denominations.services import require_healthcare
    require_healthcare()
    if (not getattr(actor_user, "is_active", False) or actor_user.access_status != "ACTIVE"
            or not module_permissions(actor_user, "warehouse_delivery_requests").edit):
        raise DeliveryRequestValidationError("Warehouse edit permission is required.")
    po_id = _positive(po_id, "Purchase Order")
    from .locking import lock_request_po_scope
    lock_request_po_scope(request_id, extra_po_ids=[po_id])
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
    if row.delivery_source=='NOTE':
        raise DeliveryRequestValidationError('The invoice lines on a Celiac Delivery Note cannot be reassigned.')
    plan = celiac_po_plan(row, po_id, actor_user, lock=True)
    entries, wanted = _require_complete_celiac_plan(plan, requested_lines)
    before = {int(line.operations_entry_id): int(line.requested_qty) for line in row.lines if line.operations_entry_id}
    if requester_bound_celiac(row) and (row.operations_order_id != po_id or before != wanted):
        raise DeliveryRequestValidationError('These original PO lines were approved. Requester correction and approval are required before changing them.')
    old_po = row.operations_order_id
    plan_by_id = {int(value["id"]): value for value in plan}
    before_snapshots = {str(line.operations_entry_id): {"version": line.celiac_denomination_version,
                        "denomination": str(line.celiac_denomination) if line.celiac_denomination is not None else None} for line in row.lines}
    # Keep canonical DRQ Line IDs when the PO identity is unchanged so local
    # per-line drafts are never reassigned to another item by a refresh.
    previous_lines = {int(line.operations_entry_id): line for line in row.lines if line.operations_entry_id}
    row.lines[:] = [line for line in row.lines if line.operations_entry_id in wanted]
    row.operations_order_id = po_id
    changed = before != wanted or old_po != po_id
    for entry in entries:
        line = previous_lines.get(entry.id)
        if line is None:
            line = DeliveryRequestLine(operations_entry_id=entry.id, source_order_line_id=None,
                item_id=entry.item_id, requested_qty=wanted[entry.id], status=DELIVERY_REQUEST_PENDING_WAREHOUSE)
            row.lines.append(line)
            changed = True
        if line.item_id != entry.item_id:
            raise DeliveryRequestValidationError("The canonical PO Item changed. Requester correction is required.")
        line.requested_qty = wanted[entry.id]
        for field, value in _denomination_snapshot(plan_by_id[entry.id]).items():
            changed = changed or getattr(line, field) != value
            setattr(line, field, value)
    db.session.flush()
    if changed:
        add_audit_event(module="delivery_requests", action="celiac_purchase_order_selected",
            summary=f"{row.request_ref}: Warehouse selected PO {entries[0].order.external_po_number}.",
            entity_type="delivery_request", entity_id=row.id, reference=row.request_ref, actor_id=actor_user.id,
            metadata={"area_id": row.celiac_area_id, "previous_operations_order_id": old_po,
                "operations_order_id": po_id, "box_size": row.box_size, "number_of_breads": row.number_of_breads, "number_of_meals": row.number_of_meals,
                "previous_lines": before, "requested_lines": wanted, "previous_denominations": before_snapshots,
                "applied_denominations": [{"po_line_id": value["id"], "item_id": value["item_id"],
                    "denomination": value["denomination"], "version": value["denomination_version"],
                    "unit_of_measure": value["unit_of_measure"], "is_required": value["is_required"]} for value in plan],
                "stock_committed": False})
    return row


def validate_celiac_response_lineage(request_row, lines=None, *, validate_quantities=True, actor_user=None):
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
    from SIERRA_HEALTHCARE.app.modules.po_types.services import is_celiac_po_type
    for line in selected:
        entry = line.operations_entry
        if (entry is None or not entry.is_active or entry.operations_order_id != request_row.operations_order_id
                or entry.area_id != request_row.celiac_area_id or line.item_id != entry.item_id
                or not is_celiac_po_type(entry.po_type)
                or not scope_allows_operations_line(requester_scope, entry)):
            raise DeliveryRequestValidationError("Celiac PO, Area, item or requester scope changed. Recheck the authorized Purchase Order selection.")

    if validate_quantities:
        validation = celiac_request_validation(request_row, actor_user=actor_user, lock=True, lines=selected)
        errors = [value for value in validation.values() if value["error"]]
        if errors:
            raise CeliacPlanningError(f"{len(errors)} requested item(s) need correction. " + " ".join(value["error"] for value in errors), errors)


from .celiac_quantities import celiac_po_plan, celiac_request_validation, celiac_response_validation
