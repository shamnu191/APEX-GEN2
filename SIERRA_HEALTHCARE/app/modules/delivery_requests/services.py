from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DELIVERY_REQUEST_PENDING,
    DELIVERY_REQUEST_PENDING_WAREHOUSE,
    DELIVERY_REQUEST_AWAITING_RESPONSE,
    DELIVERY_REQUEST_ACCEPTED,
    DELIVERY_REQUEST_TERMINAL_STATUSES,
    REQUEST_MODE_ORIGINAL_ONLY,
    REQUEST_MODE_REPLACEMENT_ALLOWED,
    REQUEST_TYPE_PO_DELIVERY,
    REQUEST_TYPE_PRIVATE,
    DeliveryRequest,
    DeliveryRequestLine,
    DeliveryRequestOffer,
    DeliveryRequestOfferLine,
    OFFER_ACTIVE_ALLOCATION_STATUSES,
)
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from .quantity_eligibility import preparation_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import can_access_operations_line


class DeliveryRequestValidationError(ValueError):
    pass


def explicit_replacement_choice(value) -> bool:
    if value not in ("yes", "no"):
        raise DeliveryRequestValidationError("Choose Yes or No for Replacement Allowed.")
    return value == "yes"


def _authorize_requester(user):
    order = module_permissions(user, 'operations_order_tracking')
    requests = module_permissions(user, 'operations_delivery_request')
    if (not getattr(user, 'is_active', False) or getattr(user, 'access_status', None) != 'ACTIVE'
            or not order.view or not (order.edit or requests.edit)):
        raise DeliveryRequestValidationError('Your account is not authorized to create Delivery Requests.')


@dataclass(frozen=True)
class DeliveryLineAvailability:
    operations_entry_id: int
    item_id: int
    remaining_qty: int
    active_requested_qty: int
    requestable_qty: int
    is_closed: bool = False
    is_cancelled: bool = False

    @property
    def selectable(self) -> bool:
        return not self.is_closed and not self.is_cancelled and self.requestable_qty > 0 and self.active_requested_qty == 0

    @property
    def request_state(self) -> str:
        if self.is_cancelled:
            return "Cancelled"
        if self.is_closed:
            return "Closed"
        if self.active_requested_qty > 0:
            return "Active Delivery Request"
        if self.requestable_qty <= 0:
            return "No Remaining Requirement"
        return "Available"


def _normalize_requested_lines(values: dict | None) -> dict[int, int]:
    if not isinstance(values, dict) or not values or len(values) > 300:
        raise DeliveryRequestValidationError("Select at least one item for delivery.")
    normalized: dict[int, int] = {}
    for raw_line_id, raw_qty in values.items():
        line_text = str(raw_line_id or "").strip()
        qty_text = str(raw_qty or "").strip()
        if not line_text.isdigit():
            raise DeliveryRequestValidationError("Select valid Sales Orders Lines for delivery.")
        if not qty_text.isdigit():
            raise DeliveryRequestValidationError(f"Line {line_text}: Required Quantity must be a positive whole number.")
        line_id = int(line_text)
        qty = int(qty_text)
        if line_id <= 0 or qty <= 0 or line_id > 9223372036854775807 or qty > 9223372036854775807:
            raise DeliveryRequestValidationError(f"Line {line_text}: Required Quantity must be greater than zero.")
        if line_id in normalized:
            raise DeliveryRequestValidationError("Select each Sales Orders Line only once.")
        normalized[line_id] = qty
    return dict(sorted(normalized.items()))


def active_request_predicate():
    """Unprocessed requests, including approval returns and Warehouse revisions.

    Accepted requests have already entered the existing fulfillment path. Their
    bookings/holds/invoices continue to govern Remaining independently.
    """
    from sqlalchemy import and_, exists, or_
    from .coordinator_models import AsnTask, AsnResult
    # A mixed response keeps only its unresolved Direct lines actionable.
    # Include the current cycle so a historical edit cannot block rebooking.
    pending_direct = exists(select(AsnResult.id).join(AsnTask, AsnTask.id == AsnResult.task_id)
        .where(AsnTask.request_id == DeliveryRequest.id,
               AsnTask.cycle == DeliveryRequest.workflow_cycle,
               AsnResult.line_id == DeliveryRequestLine.id,
               AsnResult.action == 'DIRECT', AsnResult.direct_request_id.is_(None))
        .correlate(DeliveryRequest, DeliveryRequestLine))
    return and_(DeliveryRequest.status.notin_(tuple(sorted(
        DELIVERY_REQUEST_TERMINAL_STATUSES | {DELIVERY_REQUEST_ACCEPTED, 'ASN_RESPONDED', 'ASN_DIRECT_SENT', 'ASN_DECLINED'}))),
        or_(DeliveryRequest.status != 'ASN_EDIT_REQUIRED', pending_direct))


def active_requested_qty_by_entry(entry_ids, *, exclude_request_id=None) -> dict[int, int]:
    """Full requested quantities from canonical active lines, without offer joins.

    Informational only: never subtract this metric from Remaining or Inventory.
    A Warehouse proposal does not complete the request or reduce this metric.
    """
    ids = tuple(sorted({int(value) for value in entry_ids if int(value) > 0}))
    if not ids:
        return {}
    stmt = (
        select(
            DeliveryRequestLine.operations_entry_id,
            func.coalesce(func.sum(DeliveryRequestLine.requested_qty), 0),
        )
        .select_from(DeliveryRequestLine)
        .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestLine.delivery_request_id)
        .where(
            DeliveryRequestLine.operations_entry_id.in_(ids),
            active_request_predicate(),
        )
        .group_by(DeliveryRequestLine.operations_entry_id)
    )
    if exclude_request_id is not None:
        stmt = stmt.where(DeliveryRequest.id != int(exclude_request_id))
    rows = db.session.execute(stmt).all()
    return {int(entry_id): int(total or 0) for entry_id, total in rows if entry_id is not None}


def require_no_active_requests(lines, *, exclude_request_id=None):
    """Call only after locking the affected Operations lines in ascending order."""
    active = active_requested_qty_by_entry([line.id for line in lines], exclude_request_id=exclude_request_id)
    blocked = [str(line.line_number) for line in lines if active.get(line.id, 0) > 0]
    if blocked:
        raise DeliveryRequestValidationError(
            'PO Line(s) ' + ', '.join(blocked) + ': an active Delivery Request is still being processed. '
            'Open the existing request or wait until it is processed, cancelled or rejected.')


def active_request_links_by_entry(entry_ids, user):
    """Only disclose request identities the viewer is currently allowed to open."""
    if not entry_ids or not module_permissions(user, 'operations_delivery_request').view:
        return {}
    from .queries import operations_delivery_request_statement
    permitted = operations_delivery_request_statement(user=user).with_only_columns(DeliveryRequest.id).order_by(None)
    rows = db.session.execute(select(DeliveryRequestLine.operations_entry_id, DeliveryRequest.id,
        DeliveryRequest.request_ref).join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestLine.delivery_request_id)
        .where(DeliveryRequestLine.operations_entry_id.in_(entry_ids), active_request_predicate(),
               DeliveryRequest.id.in_(permitted)).order_by(DeliveryRequest.id.desc())).all()
    result = {}
    for entry_id, request_id, reference in rows:
        result.setdefault(int(entry_id), []).append({'id': str(request_id), 'reference': reference})
    return result


def delivery_line_availability(lines: list[OperationsOrderLine] | tuple[OperationsOrderLine, ...], *, snapshots=None) -> list[DeliveryLineAvailability]:
    if not lines:
        return []
    line_ids = [int(line.id) for line in lines]
    active_map = active_requested_qty_by_entry(line_ids)
    tracking_map = snapshots if snapshots is not None else preparation_quantity_snapshots_by_line_ids(line_ids)
    result: list[DeliveryLineAvailability] = []
    for line in lines:
        if line.item_id is None:
            continue
        tracking = tracking_map.get(int(line.id))
        remaining_qty = int(tracking.canonical_bookable_qty if tracking is not None else int(line.quantity or 0))
        active_qty = max(0, int(active_map.get(int(line.id), 0)))
        # Pending Delivery Request Quantity is not a fourth subtraction from Operations
        # Remaining. Only ACTIVE Warehouse holds consume the On Hold component.
        requestable = max(0, int(tracking.bookable_qty if tracking is not None else remaining_qty))
        result.append(DeliveryLineAvailability(
            operations_entry_id=int(line.id),
            item_id=int(line.item_id),
            remaining_qty=int(remaining_qty),
            active_requested_qty=active_qty,
            requestable_qty=0 if line.order.is_closed or line.order.po_status != 'Active' or line.is_cancelled else requestable,
            is_cancelled=line.is_cancelled,
            is_closed=line.order.is_closed or line.order.po_status != 'Active',
        ))
    return result


def create_delivery_request(
    *,
    requested_lines: dict,
    requested_by_user,
    remarks: str | None = None,
    po_number: str | None = None,
    request_mode: str | None = None,
    operations_order_id: int | None = None,
    requested_delivery=None,
    delivery_location=None,
    asn_pos: dict[int, str] | None = None,
    exclude_request_id=None,
    commit=True,
) -> DeliveryRequest:
    """Create one global DRQ plus exact requested quantities atomically.

    The Delivery Request header represents one user submission and therefore does
    not carry one authoritative PO. Exact PO/line lineage remains on each
    DeliveryRequestLine through operations_entry_id -> operations_order_id.

    Operations lines are locked in stable BIGINT order. The lock query targets
    only ``operations_order_lines``; Item/Order relationships are loaded with
    select-in queries so PostgreSQL never receives ``FOR UPDATE`` against the
    nullable side of an outer join. Requestable quantity is then recomputed as
    final Operations Remaining (Quantity - Invoice - Active Booking - Active On Hold). Pending Delivery Request Quantity is not subtracted again.
    """
    try:
        actor_id = int(requested_by_user.id)
    except (TypeError, ValueError, AttributeError):
        raise DeliveryRequestValidationError("Requester is invalid.") from None

    _authorize_requester(requested_by_user)
    from .presentation import clean_delivery_location
    try:
        delivery_location = clean_delivery_location(delivery_location)
    except ValueError as exc:
        raise DeliveryRequestValidationError(str(exc)) from exc
    from .delivery_timing import parse_delivery_window, apply_requested_delivery, requested_delivery_payload
    try:
        timing = parse_delivery_window(requested_delivery)
    except ValueError as exc:
        raise DeliveryRequestValidationError(str(exc)) from exc
    requested = _normalize_requested_lines(requested_lines)
    clean_remarks = str(remarks or "").strip() or None
    if clean_remarks and len(clean_remarks) > 2000:
        raise DeliveryRequestValidationError("Request Remarks must be 2,000 characters or fewer.")
    selected_po = str(po_number or "").strip()
    if asn_pos is None and not selected_po:
        raise DeliveryRequestValidationError("Select and validate a PO Number first.")
    mode = str(request_mode or "").strip().upper()
    if asn_pos is not None:
        if mode != REQUEST_MODE_ORIGINAL_ONLY or set(asn_pos) != set(requested):
            raise DeliveryRequestValidationError("ASN requests require exact PO lines and original items only.")
        from .asn_intake import require_future
        require_future(timing)
    if mode not in {REQUEST_MODE_ORIGINAL_ONLY, REQUEST_MODE_REPLACEMENT_ALLOWED}:
        raise DeliveryRequestValidationError("Choose Yes or No for Replacement Allowed.")

    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import operations_cost_visibility_predicate
    entry_ids = tuple(sorted(requested.keys()))
    from .locking import lock_request_po_scope
    lock_request_po_scope([], extra_line_ids=entry_ids)
    locked_lines = list(db.session.execute(
        select(OperationsOrderLine)
        .where(
            OperationsOrderLine.id.in_(entry_ids),
            OperationsOrderLine.is_active.is_(True),
            OperationsOrderLine.line_type == "NORMAL",
            operations_cost_visibility_predicate(requested_by_user),
        )
        .options(
            selectinload(OperationsOrderLine.item),
            selectinload(OperationsOrderLine.order),
        )
        .order_by(OperationsOrderLine.id.asc())
        .with_for_update(of=OperationsOrderLine).execution_options(populate_existing=True)
    ).scalars())
    if len(locked_lines) != len(entry_ids) or {int(line.id) for line in locked_lines} != set(entry_ids):
        raise DeliveryRequestValidationError("One or more selected Sales Orders Lines no longer exist or are inactive.")

    # PO Type is canonical on the Sales PO lines. A crafted POST must not
    # bypass the ordinary selector and route a Celiac PO through PO Delivery.
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac import celiac_line_predicate
    if db.session.scalar(select(OperationsOrderLine.id).where(
        OperationsOrderLine.operations_order_id.in_({line.operations_order_id for line in locked_lines}),
        OperationsOrderLine.is_active.is_(True), celiac_line_predicate(),
    ).limit(1)) is not None:
        raise DeliveryRequestValidationError("Celiac Purchase Orders must be requested through Delivery Request → Celiac.")

    # Backend scope is authoritative even if IDs were injected into the POST or
    # the user's reporting hierarchy changed after the page was opened.
    for line in locked_lines:
        if not can_access_operations_line(requested_by_user, line):
            raise DeliveryRequestValidationError(
                f"Line {line.line_number}: this Sales Orders Line is outside your authorized Sales scope."
            )
        if line.item_id is None or line.item is None or not line.item.is_active:
            raise DeliveryRequestValidationError(f"Line {line.line_number}: Item Master linkage is missing.")
        actual_po = str(line.order.external_po_number if line.order is not None else "").strip()
        expected_po = asn_pos[line.id] if asn_pos is not None else selected_po
        if not actual_po or actual_po != expected_po or (operations_order_id is not None and line.operations_order_id != operations_order_id):
            raise DeliveryRequestValidationError(
                f"Line {line.line_number}: this line does not belong to selected PO {expected_po}."
            )

    # Lock exact Operations lines before final validation. Pending Delivery
    # Requests themselves do not reserve Order Remaining; a genuine reservation
    # starts when Warehouse creates the canonical ACTIVE On Hold.
    from SIERRA_HEALTHCARE.app.modules.operations.closure import require_open_lines
    require_open_lines(locked_lines, DeliveryRequestValidationError)
    require_no_active_requests(locked_lines, exclude_request_id=exclude_request_id)
    tracking_map = preparation_quantity_snapshots_by_line_ids(entry_ids)
    failures: list[str] = []
    payloads: list[tuple[OperationsOrderLine, int]] = []
    for line in locked_lines:
        tracking = tracking_map.get(int(line.id))
        remaining_qty = int(tracking.bookable_qty if tracking is not None else int(line.quantity or 0))
        # Pending Delivery Request Quantity is not a fourth subtraction from Operations
        # Remaining. Only ACTIVE Warehouse holds consume the On Hold component.
        requestable = max(0, int(remaining_qty))
        required = int(requested[int(line.id)])
        product_name = str(line.item.item_name or line.product_description or "Product")
        if required <= 0:
            failures.append(f"Line {line.line_number} ({product_name}): Required Quantity must be greater than zero.")
        elif required > requestable:
            failures.append(
                f"Line {line.line_number} ({product_name}): Required Quantity {required:,} exceeds current Requestable Quantity {requestable:,}."
            )
        else:
            payloads.append((line, required))
    if failures:
        raise DeliveryRequestValidationError(" ".join(failures))

    # ASN availability is checked at the coordinator's New ASN submission.
    # A previously booked line must not need the same stock free twice.
    if asn_pos is None and mode == REQUEST_MODE_ORIGINAL_ONLY:
        from .stock_validation import require_original_stock
        require_original_stock(
            ((line.item, required, f"PO Line {line.line_number}") for line, required in payloads),
            user=requested_by_user,
        )

    # New global requests intentionally have no single header-level PO root.
    # Exact order lineage is derived from every line's operations_entry_id.
    # Keep ASN intake neutral until its task and lines exist. The coordinator
    # transition owns the pending status, audit and recipient selection.
    initial_status = DELIVERY_REQUEST_PENDING if asn_pos is not None else DELIVERY_REQUEST_PENDING_WAREHOUSE
    request_row = DeliveryRequest(
        request_ref=next_reference("DRQ", date_format="%y%m%d"),
        source_order_id=None,
        operations_order_id=None,
        requested_by_user_id=actor_id,
        status=initial_status,
        request_type=REQUEST_TYPE_PO_DELIVERY,
        request_mode=mode,
        replacement_allowed=mode == REQUEST_MODE_REPLACEMENT_ALLOWED,
        delivery_location=delivery_location,
        remarks=clean_remarks,
    )
    if asn_pos is not None:
        request_row.approval_required = False
    apply_requested_delivery(request_row, timing)
    db.session.add(request_row)
    db.session.flush()

    for line, required in payloads:
        db.session.add(DeliveryRequestLine(
            delivery_request_id=int(request_row.id),
            source_order_line_id=None,
            operations_entry_id=int(line.id),
            item_id=int(line.item_id),
            requested_qty=int(required),
            status=initial_status,
        ))
    db.session.flush()

    po_numbers = []
    for line, _ in payloads:
        po = str(line.order.external_po_number if line.order is not None else "").strip()
        if po and po not in po_numbers:
            po_numbers.append(po)

    add_audit_event(
        module="delivery_requests",
        action="delivery_request_created",
        summary=f"Delivery Request {request_row.request_ref} created for {len(payloads)} Operations Line(s).",
        entity_type="delivery_request",
        entity_id=int(request_row.id),
        reference=request_row.request_ref,
        actor_id=actor_id,
        metadata={
            "delivery_request_id": int(request_row.id),
            "request_ref": request_row.request_ref,
            "requested_by_user_id": actor_id,
            "requested_delivery": requested_delivery_payload(request_row),
            "delivery_location": request_row.delivery_location,
            "request_mode": mode,
            "requester_remarks": clean_remarks,
            "operations_entry_ids": [int(line.id) for line, _ in payloads],
            "requested_quantities": {str(int(line.id)): int(qty) for line, qty in payloads},
            "po_numbers": po_numbers,
        },
    )
    if asn_pos is not None:
        from .coordinator import start_task, submit_requester_asn
        start_task(request_row, requested_by_user)
        submit_requester_asn(request_row, requested_by_user)
    else:
        from .approval_services import submit_new_request_for_approval
        submit_new_request_for_approval(request_row, actor_user=requested_by_user)
    if not commit:
        db.session.flush()
        return request_row

    try:
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise DeliveryRequestValidationError(
            "The Delivery Request conflicted with a concurrent update. Refresh the current quantities and try again."
        ) from exc
    except Exception:
        db.session.rollback()
        raise
    return request_row


def create_private_delivery_request(
    *,
    requested_by_user,
    requested_items,
    replacement_allowed=None,
    remarks: str | None = None,
    requested_delivery=None,
    delivery_location=None,
) -> DeliveryRequest:
    """Create one no-PO PRIVATE/CASH Delivery Request with normalized Item lines.

    PRIVATE/CASH has no PO fulfillment mode; its explicit replacement choice is
    stored separately without changing historical records. One DRQ header owns one or
    more canonical DeliveryRequestLine rows.  Item validation is batched and the
    whole header+lines save atomically; no PO, PO Line or Operations Line is
    fabricated.
    """
    try:
        actor_id = int(requested_by_user.id)
    except (TypeError, ValueError, AttributeError):
        raise DeliveryRequestValidationError("Requester is invalid.") from None

    _authorize_requester(requested_by_user)
    from .presentation import clean_delivery_location
    try:
        delivery_location = clean_delivery_location(delivery_location)
    except ValueError as exc:
        raise DeliveryRequestValidationError(str(exc)) from exc
    from .delivery_timing import parse_delivery_window, apply_requested_delivery, requested_delivery_payload
    try:
        timing = parse_delivery_window(requested_delivery)
    except ValueError as exc:
        raise DeliveryRequestValidationError(str(exc)) from exc
    allow_replacement = explicit_replacement_choice(replacement_allowed)
    if not isinstance(requested_items, list) or not requested_items:
        raise DeliveryRequestValidationError("Add at least one Item to the Private / Cash request.")
    if len(requested_items) > 100:
        raise DeliveryRequestValidationError("A Private / Cash request may contain at most 100 Items.")

    normalized: list[tuple[int, int]] = []
    seen_item_ids: set[int] = set()
    for index, row in enumerate(requested_items, start=1):
        if not isinstance(row, dict):
            raise DeliveryRequestValidationError(f"Request Item {index} is invalid.")
        item_text = str(row.get("item_id") or "").strip()
        qty_text = str(row.get("quantity") or row.get("requested_qty") or "").strip()
        if not item_text.isdigit() or not 0 < int(item_text) <= 9223372036854775807:
            raise DeliveryRequestValidationError(f"Request Item {index}: select a valid active Item.")
        item_id = int(item_text)
        if item_id in seen_item_ids:
            raise DeliveryRequestValidationError("The same Item cannot be added twice to one Private / Cash request.")
        seen_item_ids.add(item_id)
        if not qty_text.isdigit() or not 0 < int(qty_text) <= 9223372036854775807:
            raise DeliveryRequestValidationError(f"Request Item {index}: Quantity must be a positive whole number.")
        normalized.append((item_id, int(qty_text)))

    item_ids = sorted(seen_item_ids)
    locked_items = list(db.session.execute(
        select(Item)
        .where(Item.id.in_(item_ids), Item.is_active.is_(True), item_cost_visibility_predicate(requested_by_user))
        .order_by(Item.id.asc())
        .with_for_update(of=Item)
    ).scalars())
    items_by_id = {int(item.id): item for item in locked_items}
    if set(items_by_id) != set(item_ids):
        raise DeliveryRequestValidationError("One or more selected Items are missing or inactive in Item Master.")

    clean_remarks = str(remarks or "").strip() or None
    if clean_remarks and len(clean_remarks) > 2000:
        raise DeliveryRequestValidationError("Request Remarks must be 2,000 characters or fewer.")

    request_row = DeliveryRequest(
        request_ref=next_reference("DRQ", date_format="%y%m%d"),
        source_order_id=None,
        operations_order_id=None,
        requested_by_user_id=actor_id,
        status=DELIVERY_REQUEST_PENDING_WAREHOUSE,
        request_type=REQUEST_TYPE_PRIVATE,
        request_mode=None,
        replacement_allowed=allow_replacement,
        delivery_location=delivery_location,
        remarks=clean_remarks,
    )
    apply_requested_delivery(request_row, timing)
    db.session.add(request_row)
    db.session.flush()

    for item_id, qty in normalized:
        db.session.add(DeliveryRequestLine(
            delivery_request_id=int(request_row.id),
            source_order_line_id=None,
            operations_entry_id=None,
            item_id=item_id,
            requested_qty=qty,
            status=DELIVERY_REQUEST_PENDING_WAREHOUSE,
        ))
    db.session.flush()

    total_qty = sum(qty for _item_id, qty in normalized)
    line_audit = [
        {
            "item_id": item_id,
            "item_code": items_by_id[item_id].item_code,
            "item_name": items_by_id[item_id].item_name,
            "requested_qty": qty,
        }
        for item_id, qty in normalized
    ]
    add_audit_event(
        module="delivery_requests",
        action="private_delivery_request_created",
        summary=(
            f"Private / Cash Delivery Request {request_row.request_ref} created with "
            f"{len(normalized)} Item(s); {total_qty:,} pcs total."
        ),
        entity_type="delivery_request",
        entity_id=int(request_row.id),
        reference=request_row.request_ref,
        actor_id=actor_id,
        metadata={
            "delivery_request_id": int(request_row.id),
            "request_type": REQUEST_TYPE_PRIVATE,
            "request_mode": None,
            "replacement_allowed": allow_replacement,
            "requested_by_user_id": actor_id,
            "requested_delivery": requested_delivery_payload(request_row),
            "delivery_location": request_row.delivery_location,
            "items": line_audit,
            "total_requested_qty": total_qty,
            "purchase_order_id": None,
            "purchase_order_line_id": None,
            "operations_entry_id": None,
            "remarks": clean_remarks,
        },
    )
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.approval_services import submit_new_request_for_approval
    submit_new_request_for_approval(request_row, actor_user=requested_by_user)
    try:
        db.session.commit()
    except IntegrityError as exc:
        db.session.rollback()
        raise DeliveryRequestValidationError(
            "The Private / Cash Delivery Request conflicted with a concurrent update. Please try again."
        ) from exc
    except Exception:
        db.session.rollback()
        raise
    return request_row
