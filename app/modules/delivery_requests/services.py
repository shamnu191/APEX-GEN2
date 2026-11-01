from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import case, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from app.core.audit import add_audit_event
from app.core.references import next_reference
from app.extensions import db
from app.modules.notifications.services import emit_permission_event
from app.modules.delivery_requests.models import (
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
from app.modules.items.models import Item
from app.modules.operations.models import OperationsOrderLine
from app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from app.modules.operations.sales_scope import can_access_operations_line


class DeliveryRequestValidationError(ValueError):
    pass


@dataclass(frozen=True)
class DeliveryLineAvailability:
    operations_entry_id: int
    item_id: int
    remaining_qty: int
    active_requested_qty: int
    requestable_qty: int

    @property
    def selectable(self) -> bool:
        return self.requestable_qty > 0

    @property
    def request_state(self) -> str:
        if self.requestable_qty <= 0:
            return "Fully Requested"
        if self.active_requested_qty > 0:
            return "Partially Requested"
        return "Available"


def _normalize_requested_lines(values: dict | None) -> dict[int, int]:
    if not isinstance(values, dict) or not values:
        raise DeliveryRequestValidationError("Select at least one item for delivery.")
    normalized: dict[int, int] = {}
    for raw_line_id, raw_qty in values.items():
        line_text = str(raw_line_id or "").strip()
        qty_text = str(raw_qty or "").strip()
        if not line_text.isdigit():
            raise DeliveryRequestValidationError("Select valid Sales Orders Lines for delivery.")
        if not qty_text.isdigit():
            raise DeliveryRequestValidationError(f"Line {line_text}: Required Qty must be a positive whole number.")
        line_id = int(line_text)
        qty = int(qty_text)
        if line_id <= 0 or qty <= 0:
            raise DeliveryRequestValidationError(f"Line {line_text}: Required Qty must be greater than zero.")
        if line_id in normalized:
            raise DeliveryRequestValidationError("Select each Sales Orders Line only once.")
        normalized[line_id] = qty
    return dict(sorted(normalized.items()))


def active_requested_qty_by_entry(entry_ids: list[int] | tuple[int, ...]) -> dict[int, int]:
    """Informational pending Delivery Request Qty by Operations line.

    This value is NOT a fourth subtraction from Sales Orders Remaining. The
    canonical Remaining formula already consumes only ACTIVE Invoice, ACTIVE
    Booking, and genuine ACTIVE Warehouse On Hold quantities. Once a Warehouse
    proposal is awaiting requester response, its held portion is represented by
    the canonical On Hold aggregate; once accepted, that same quantity moves
    atomically from On Hold to Booking.
    """
    ids = tuple(sorted({int(value) for value in entry_ids if int(value) > 0}))
    if not ids:
        return {}
    offered = (
        select(
            DeliveryRequestOfferLine.delivery_request_line_id.label("request_line_id"),
            func.coalesce(func.sum(DeliveryRequestOfferLine.proposed_qty), 0).label("proposed_qty"),
        )
        .select_from(DeliveryRequestOfferLine)
        .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .where(DeliveryRequestOffer.status.in_(tuple(OFFER_ACTIVE_ALLOCATION_STATUSES)))
        .group_by(DeliveryRequestOfferLine.delivery_request_line_id)
        .subquery("active_drq_offered_qty")
    )
    effective_qty = case(
        (DeliveryRequest.status == DELIVERY_REQUEST_ACCEPTED, 0),
        (
            DeliveryRequest.status == DELIVERY_REQUEST_AWAITING_RESPONSE,
            func.greatest(0, DeliveryRequestLine.requested_qty - func.coalesce(offered.c.proposed_qty, 0)),
        ),
        else_=DeliveryRequestLine.requested_qty,
    )
    rows = db.session.execute(
        select(
            DeliveryRequestLine.operations_entry_id,
            func.coalesce(func.sum(effective_qty), 0),
        )
        .select_from(DeliveryRequestLine)
        .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestLine.delivery_request_id)
        .outerjoin(offered, offered.c.request_line_id == DeliveryRequestLine.id)
        .where(
            DeliveryRequestLine.operations_entry_id.in_(ids),
            DeliveryRequest.status.notin_(tuple(DELIVERY_REQUEST_TERMINAL_STATUSES)),
        )
        .group_by(DeliveryRequestLine.operations_entry_id)
    ).all()
    return {int(entry_id): int(total or 0) for entry_id, total in rows if entry_id is not None}


def delivery_line_availability(lines: list[OperationsOrderLine] | tuple[OperationsOrderLine, ...]) -> list[DeliveryLineAvailability]:
    if not lines:
        return []
    line_ids = [int(line.id) for line in lines]
    active_map = active_requested_qty_by_entry(line_ids)
    tracking_map = tracking_quantity_snapshots_by_line_ids(line_ids)
    result: list[DeliveryLineAvailability] = []
    for line in lines:
        if line.item_id is None:
            continue
        tracking = tracking_map.get(int(line.id))
        remaining_qty = int(tracking.remaining_qty if tracking is not None else int(line.quantity or 0))
        active_qty = max(0, int(active_map.get(int(line.id), 0)))
        # Pending Delivery Request Qty is not a fourth subtraction from Operations
        # Remaining. Only ACTIVE Warehouse holds consume the On Hold component.
        requestable = max(0, int(remaining_qty))
        result.append(DeliveryLineAvailability(
            operations_entry_id=int(line.id),
            item_id=int(line.item_id),
            remaining_qty=int(remaining_qty),
            active_requested_qty=active_qty,
            requestable_qty=requestable,
        ))
    return result


def create_delivery_request(
    *,
    requested_lines: dict,
    requested_by_user,
    remarks: str | None = None,
    po_number: str | None = None,
    request_mode: str | None = None,
) -> DeliveryRequest:
    """Create one global DRQ plus exact requested quantities atomically.

    The Delivery Request header represents one user submission and therefore does
    not carry one authoritative PO. Exact PO/line lineage remains on each
    DeliveryRequestLine through operations_entry_id -> operations_order_id.

    Operations lines are locked in stable BIGINT order. The lock query targets
    only ``operations_order_lines``; Item/Order relationships are loaded with
    select-in queries so PostgreSQL never receives ``FOR UPDATE`` against the
    nullable side of an outer join. Requestable quantity is then recomputed as
    final Operations Remaining (Qty - Invoice - Active Booking - Active On Hold). Pending Delivery Request Qty is not subtracted again.
    """
    try:
        actor_id = int(requested_by_user.id)
    except (TypeError, ValueError, AttributeError):
        raise DeliveryRequestValidationError("Requester is invalid.") from None

    requested = _normalize_requested_lines(requested_lines)
    clean_remarks = str(remarks or "").strip() or None
    if clean_remarks and len(clean_remarks) > 2000:
        raise DeliveryRequestValidationError("Request Remarks must be 2,000 characters or fewer.")
    selected_po = str(po_number or "").strip()
    if not selected_po:
        raise DeliveryRequestValidationError("Select and validate a PO Number first.")
    mode = str(request_mode or REQUEST_MODE_ORIGINAL_ONLY).strip().upper()
    if mode not in {REQUEST_MODE_ORIGINAL_ONLY, REQUEST_MODE_REPLACEMENT_ALLOWED}:
        raise DeliveryRequestValidationError("Request Mode must be Original Item Only or Replacement Allowed.")

    entry_ids = tuple(sorted(requested.keys()))
    locked_lines = list(db.session.execute(
        select(OperationsOrderLine)
        .where(
            OperationsOrderLine.id.in_(entry_ids),
            OperationsOrderLine.is_active.is_(True),
        )
        .options(
            selectinload(OperationsOrderLine.item),
            selectinload(OperationsOrderLine.order),
        )
        .order_by(OperationsOrderLine.id.asc())
        .with_for_update(of=OperationsOrderLine)
    ).scalars())
    if len(locked_lines) != len(entry_ids) or {int(line.id) for line in locked_lines} != set(entry_ids):
        raise DeliveryRequestValidationError("One or more selected Sales Orders Lines no longer exist or are inactive.")

    # PO Type is canonical on the Sales PO lines. A crafted POST must not
    # bypass the ordinary selector and route a Celiac PO through PO Delivery.
    from app.modules.delivery_requests.celiac import celiac_line_predicate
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
        if line.item_id is None or line.item is None:
            raise DeliveryRequestValidationError(f"Line {line.line_number}: Item Master linkage is missing.")
        actual_po = str(line.order.external_po_number if line.order is not None else "").strip()
        if actual_po != selected_po:
            raise DeliveryRequestValidationError(
                f"Line {line.line_number}: this line does not belong to selected PO {selected_po}."
            )

    # Lock exact Operations lines before final validation. Pending Delivery
    # Requests themselves do not reserve Order Remaining; a genuine reservation
    # starts when Warehouse creates the canonical ACTIVE On Hold.
    active_map = active_requested_qty_by_entry(entry_ids)
    tracking_map = tracking_quantity_snapshots_by_line_ids(entry_ids)
    failures: list[str] = []
    payloads: list[tuple[OperationsOrderLine, int]] = []
    for line in locked_lines:
        tracking = tracking_map.get(int(line.id))
        remaining_qty = int(tracking.remaining_qty if tracking is not None else int(line.quantity or 0))
        active_qty = max(0, int(active_map.get(int(line.id), 0)))
        # Pending Delivery Request Qty is not a fourth subtraction from Operations
        # Remaining. Only ACTIVE Warehouse holds consume the On Hold component.
        requestable = max(0, int(remaining_qty))
        required = int(requested[int(line.id)])
        product_name = str(line.item.item_name or line.product_description or "Product")
        if required <= 0:
            failures.append(f"Line {line.line_number} ({product_name}): Required Qty must be greater than zero.")
        elif required > requestable:
            failures.append(
                f"Line {line.line_number} ({product_name}): Required Qty {required:,} exceeds current Requestable Qty {requestable:,}."
            )
        else:
            payloads.append((line, required))
    if failures:
        raise DeliveryRequestValidationError(" ".join(failures))

    # New global requests intentionally have no single header-level PO root.
    # Exact order lineage is derived from every line's operations_entry_id.
    request_row = DeliveryRequest(
        request_ref=next_reference("DRQ", date_format="%y%m%d"),
        source_order_id=None,
        operations_order_id=None,
        requested_by_user_id=actor_id,
        status=DELIVERY_REQUEST_PENDING_WAREHOUSE,
        request_type=REQUEST_TYPE_PO_DELIVERY,
        request_mode=mode,
        remarks=clean_remarks,
    )
    db.session.add(request_row)
    db.session.flush()

    for line, required in payloads:
        db.session.add(DeliveryRequestLine(
            delivery_request_id=int(request_row.id),
            source_order_line_id=None,
            operations_entry_id=int(line.id),
            item_id=int(line.item_id),
            requested_qty=int(required),
            status=DELIVERY_REQUEST_PENDING_WAREHOUSE,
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
            "request_mode": mode,
            "requester_remarks": clean_remarks,
            "operations_entry_ids": [int(line.id) for line, _ in payloads],
            "requested_quantities": {str(int(line.id)): int(qty) for line, qty in payloads},
            "po_numbers": po_numbers,
        },
    )
    # Centralized actionable notification is part of the same transaction as
    # the Delivery Request. Refreshing a page cannot recreate it because the
    # recipient-scoped event key is unique.
    emit_permission_event(
        event_code="DELIVERY_REQUEST_CREATED", permission_key="warehouse_delivery_requests", capability="edit",
        message=f"{request_row.request_ref} requires Warehouse review.",
        source_type="DELIVERY_REQUEST", source_id=int(request_row.id),
        target_action="DELIVERY_WAREHOUSE_REVIEW",
        event_key=f"delivery-request-created:{int(request_row.id)}", reference=request_row.request_ref,
    )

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
    remarks: str | None = None,
) -> DeliveryRequest:
    """Create one no-PO PRIVATE/CASH Delivery Request with normalized Item lines.

    PRIVATE/CASH has no sales-side fulfillment mode.  One DRQ header owns one or
    more canonical DeliveryRequestLine rows.  Item validation is batched and the
    whole header+lines save atomically; no PO, PO Line or Operations Line is
    fabricated.
    """
    try:
        actor_id = int(requested_by_user.id)
    except (TypeError, ValueError, AttributeError):
        raise DeliveryRequestValidationError("Requester is invalid.") from None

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
        if not item_text.isdigit() or int(item_text) <= 0:
            raise DeliveryRequestValidationError(f"Request Item {index}: select a valid active Item.")
        item_id = int(item_text)
        if item_id in seen_item_ids:
            raise DeliveryRequestValidationError("The same Item cannot be added twice to one Private / Cash request.")
        seen_item_ids.add(item_id)
        if not qty_text.isdigit() or int(qty_text) <= 0:
            raise DeliveryRequestValidationError(f"Request Item {index}: Qty must be a positive whole number.")
        normalized.append((item_id, int(qty_text)))

    item_ids = sorted(seen_item_ids)
    locked_items = list(db.session.execute(
        select(Item)
        .where(Item.id.in_(item_ids), Item.is_active.is_(True))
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
        remarks=clean_remarks,
    )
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
            "requested_by_user_id": actor_id,
            "items": line_audit,
            "total_requested_qty": total_qty,
            "purchase_order_id": None,
            "purchase_order_line_id": None,
            "operations_entry_id": None,
            "remarks": clean_remarks,
        },
    )
    item_summary = ", ".join(
        f"{items_by_id[item_id].item_code} ({qty:,})" for item_id, qty in normalized[:4]
    )
    if len(normalized) > 4:
        item_summary += f", +{len(normalized) - 4} more"
    emit_permission_event(
        event_code="DELIVERY_REQUEST_CREATED",
        permission_key="warehouse_delivery_requests",
        capability="edit",
        message=(
            f"{request_row.request_ref} is a PRIVATE / CASH Delivery Request with "
            f"{len(normalized)} Item(s): {item_summary}. Warehouse review is required."
        ),
        source_type="DELIVERY_REQUEST",
        source_id=int(request_row.id),
        target_action="DELIVERY_WAREHOUSE_REVIEW",
        event_key=f"delivery-request-created:{int(request_row.id)}",
        reference=request_row.request_ref,
    )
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
