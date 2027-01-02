from __future__ import annotations
from collections import defaultdict

from dataclasses import dataclass
from datetime import date
from typing import Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import joinedload, selectinload
from sqlalchemy.exc import IntegrityError

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.booking_quantities import (
    OperationsQuantityError,
    apply_booking,
    canonical_quantities,
    deliver_booking as apply_delivery_quantity,
    release_booking,
    sync_operations_quantities,
)
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, STOCK_ISSUE_ACTIVE
from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.notifications.services import emit_permission_event
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import can_access_operations_line
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.delivery_requests.quantity_eligibility import pending_celiac_by_entry
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsBatchAllocation, OperationsBatchAllocationLine, OperationsBooking, OperationsBookingHeader, OperationsOrderLine,
)
from SIERRA_HEALTHCARE.app.modules.transfer_out.services import TransferOutValidationError, confirm_transfer_out


class BookingValidationError(ValueError):
    pass


def _positive_int(value, label: str) -> int:
    text = str(value or "").replace(",", "").strip()
    if not text or not text.isdigit():
        raise BookingValidationError(f"{label} must be a positive whole number.")
    number = int(text)
    if number <= 0:
        raise BookingValidationError(f"{label} must be greater than zero.")
    return number


def _remarks(value, *, label: str = "Remarks") -> str:
    text = " ".join(str(value or "").strip().split())
    if not text:
        raise BookingValidationError(f"{label} is required.")
    if len(text) > 2000:
        raise BookingValidationError(f"{label} must be 2000 characters or fewer.")
    return text


def _optional_remarks(value, *, label: str = "Remarks") -> str:
    text = " ".join(str(value or "").strip().split())
    if len(text) > 2000:
        raise BookingValidationError(f"{label} must be 2000 characters or fewer.")
    return text


def _optional_date(value, *, label: str = "Delivery Date") -> date | None:
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise BookingValidationError(f"{label} is invalid.") from None


def _active_batch_allocations(booking_id: int, *, lock: bool = False) -> list[OperationsBatchAllocation]:
    """Return all ACTIVE physical Item groups for one Booking in stable ID order."""
    if lock:
        stmt = (
            select(OperationsBatchAllocation)
            .where(
                OperationsBatchAllocation.operations_booking_id == int(booking_id),
                OperationsBatchAllocation.status == "ACTIVE",
            )
            .order_by(OperationsBatchAllocation.id.asc())
            .with_for_update()
        )
        rows = list(db.session.execute(stmt).scalars())
        # Relationship reads happen after allocation-row locks; exact Inventory
        # source locks are acquired separately by the caller in deterministic order.
        for row in rows:
            _ = list(row.lines)
        return rows

    stmt = (
        select(OperationsBatchAllocation)
        .where(
            OperationsBatchAllocation.operations_booking_id == int(booking_id),
            OperationsBatchAllocation.status == "ACTIVE",
        )
        .order_by(OperationsBatchAllocation.id.asc())
        .options(
            joinedload(OperationsBatchAllocation.lines).joinedload(OperationsBatchAllocationLine.inventory_receipt).joinedload(InventoryReceipt.item),
            joinedload(OperationsBatchAllocation.lines).joinedload(OperationsBatchAllocationLine.inventory_allocation).joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse),
            joinedload(OperationsBatchAllocation.creator),
            joinedload(OperationsBatchAllocation.releaser),
            joinedload(OperationsBatchAllocation.consumed_transfer_out),
            joinedload(OperationsBatchAllocation.item),
        )
    )
    return list(db.session.execute(stmt).unique().scalars())


def _active_batch_allocation(booking_id: int, *, lock: bool = False):
    """Backward-compatible first ACTIVE group for legacy single-item flows."""
    rows = _active_batch_allocations(booking_id, lock=lock)
    return rows[0] if rows else None

def _parse_allocation_lines(lines: Iterable[dict]) -> list[tuple[int, int]]:
    parsed: list[tuple[int, int]] = []
    seen: set[int] = set()
    for index, row in enumerate(list(lines or []), start=1):
        try:
            source_id = int(row.get("allocation_id"))
        except (TypeError, ValueError):
            raise BookingValidationError(f"Allocation line {index}: select a valid Batch / Location.") from None
        qty = _positive_int(row.get("quantity"), f"Allocation line {index} Quantity")
        if source_id <= 0 or source_id in seen:
            raise BookingValidationError("The same Batch / Location cannot be allocated twice.")
        seen.add(source_id)
        parsed.append((source_id, qty))
    if not parsed:
        raise BookingValidationError("Select at least one Batch / Location to allocate.")
    return parsed


def _fulfillment_identity(row: dict, *, index: int) -> tuple[str, int | None, list[tuple[int, int]]]:
    mode = str(row.get("fulfillment_mode") or "NORMAL").strip().upper()
    if mode not in {"NORMAL", "REPLACEMENT"}:
        raise BookingValidationError(f"Booking line {index}: Delivery Type must be Normal or Replacement.")
    allocation_raw = row.get("allocation_lines") or []
    parsed_allocation = _parse_allocation_lines(allocation_raw) if allocation_raw else []
    replacement_item_id = None
    if mode == "REPLACEMENT":
        try:
            replacement_item_id = int(row.get("replacement_item_id"))
        except (TypeError, ValueError):
            raise BookingValidationError(f"Booking line {index}: select a valid Replacement Delivery Item.") from None
        if replacement_item_id <= 0:
            raise BookingValidationError(f"Booking line {index}: select a valid Replacement Delivery Item.")
        if not parsed_allocation:
            raise BookingValidationError(f"Booking line {index}: Replacement requires exact Batch Allocation before saving.")
    elif row.get("replacement_item_id") not in (None, "", 0, "0"):
        raise BookingValidationError(f"Booking line {index}: Normal delivery cannot store a Replacement Item.")
    return mode, replacement_item_id, parsed_allocation


def _line_context(line: OperationsOrderLine) -> dict:
    item = line.item
    return {
        "operations_id": int(line.id),
        "po_number": line.order.external_po_number,
        "line_number": line.line_number,
        "item_id": int(line.item_id) if line.item_id else None,
        "nupco_code": item.nupco_code if item else "",
        "item_code": item.item_code if item else (line.item_code or ""),
        "product_name": item.item_name if item else (line.product_description or ""),
        "area": line.area or "",
        "type": line.type or "",
    }


def _load_locked_line(entry_id: int, *, require_open=True, require_descriptive_fields=True) -> OperationsOrderLine:
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import _lock_po_lines
    _lock_po_lines([entry_id])
    line = db.session.execute(
        select(OperationsOrderLine).where(OperationsOrderLine.id == int(entry_id)).with_for_update()
    ).scalar_one_or_none()
    return validate_booking_line(line, require_open=require_open, require_descriptive_fields=require_descriptive_fields)


def validate_booking_line(line, *, require_open=True, require_descriptive_fields=True):
    """Shared read-only prerequisite check, also rechecked under mutation locks."""
    if line is None or not line.is_active:
        raise BookingValidationError("The selected Operations line is no longer available.")
    from .closure import require_open_lines
    if require_open:
        require_open_lines([line], BookingValidationError)
    # Relationships are deliberately loaded after the row lock; they do not add
    # nullable eager joins to SELECT ... FOR UPDATE.
    _ = line.order
    _ = line.item
    if line.item_id is None or line.item is None:
        raise BookingValidationError("The selected Operations line is not linked to Item Master.")
    if require_descriptive_fields and not str(line.area or "").strip():
        raise BookingValidationError("The selected Operations line is missing Area.")
    if require_descriptive_fields and not str(line.type or "").strip():
        raise BookingValidationError("The selected Operations line is missing Type.")
    return line


def booking_line_payloads(lines):
    """Use one live snapshot for the PO, including unoffered Celiac requests."""
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.quantity_eligibility import preparation_quantity_snapshots_by_line_ids
    limits = preparation_quantity_snapshots_by_line_ids([line.id for line in lines], celiac_request_id=0)
    return [_booking_line_payload(line, limits[line.id]) for line in lines]


def booking_line_payload(line: OperationsOrderLine) -> dict:
    return booking_line_payloads([line])[0]


def _booking_line_payload(line, tracking):
    legacy = canonical_quantities(line)
    invoiced, booked, on_hold = tracking.invoiced_qty, tracking.booked_qty, tracking.on_hold_qty
    remaining = tracking.bookable_qty
    payload = _line_context(line)
    payload.update({
        "operations_id":str(line.id),
        "item_id":str(line.item_id) if line.item_id else None,
        "quantity": legacy.quantity,
        "invoiced_qty": int(invoiced or 0),
        "on_hold": int(on_hold or 0),
        "booked": int(booked or 0),
        "delivered": legacy.delivered,
        "open": max(0, int(remaining or 0)),
        "remaining": int(remaining or 0),
    })
    return payload


def _create_booking_header(*, line: OperationsOrderLine, remarks: str, actor_id: int, now, booking_ref: str | None = None) -> OperationsBookingHeader:
    ref = booking_ref or next_reference("BK", date_format="%y%m%d")
    header = OperationsBookingHeader(
        booking_ref=ref,
        operations_order_id=line.operations_order_id,
        remarks=remarks,
        created_by=actor_id,
        created_at=now,
        updated_at=now,
    )
    db.session.add(header)
    db.session.flush()
    return header


def create_booking(*, operations_entry_id, booked_qty, remarks, delivery_date=None, actor_id: int) -> OperationsBooking:
    """Create one Booking Header with one exact line transaction.

    This preserves the legacy single-line API while using the same normalized
    header/line architecture as the multi-line Book Quantity page.
    """
    qty = _positive_int(booked_qty, "Book Quantity")
    remarks_clean = _remarks(remarks)
    delivery_date_value = _optional_date(delivery_date)
    try:
        line = _load_locked_line(int(operations_entry_id))
        actor = db.session.get(User, int(actor_id))
        if actor is None or not can_access_operations_line(actor, line):
            raise BookingValidationError("The selected Operations line is outside your authorized Sales scope.")
        tracking = tracking_quantity_snapshots_by_line_ids([line.id]).get(int(line.id))
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import additional_note_delivery_commitments_by_line_ids
        note_commitment = additional_note_delivery_commitments_by_line_ids([line.id]).get(int(line.id), 0)
        available = int(tracking.bookable_qty if tracking is not None else 0) - note_commitment - pending_celiac_by_entry([line.id]).get(line.id, 0)
        if qty > available:
            raise BookingValidationError(f"{line.item.item_name} (PO line {line.line_number}): Book Quantity cannot exceed the current Available to Book Quantity of {max(0, available):,}.")
        now = utcnow()
        header = _create_booking_header(line=line, remarks=remarks_clean, actor_id=actor_id, now=now)
        preserved_update = line.updated_at
        try:
            snapshot = apply_booking(line, qty)
        except OperationsQuantityError as exc:
            raise BookingValidationError(str(exc)) from None
        line.updated_at = preserved_update
        booking = OperationsBooking(
            booking_ref=header.booking_ref,
            booking_header_id=header.id,
            operations_entry_id=line.id,
            item_id=line.item_id,
            booked_qty=qty,
            actual_fulfillment_qty=qty,
            delivery_date=delivery_date_value,
            remarks=remarks_clean,
            status="AWAITING_DELIVERY",
            created_by=actor_id,
            created_at=now,
            updated_at=now,
        )
        db.session.add(booking)
        db.session.flush()
        context = _line_context(line)
        add_audit_event(
            module="operations",
            action="operations_qty_booked",
            summary=f"{booking.booking_ref} booked {qty:,} quantity against Operations ID {line.id}.",
            entity_type="operations_booking",
            entity_id=booking.id,
            reference=booking.booking_ref,
            metadata={**context, "booking_header_id": int(header.id), "booked_qty": qty, "delivery_date": delivery_date_value.isoformat() if delivery_date_value else None, "remarks": remarks_clean, "remaining_after": int(available - qty)},
            actor_id=actor_id,
        )
        emit_permission_event(
            event_code="BOOKING_CREATED", permission_key="operations_booked_qty", capability="view",
            exclude_user_ids=(actor_id,), message=f"Booking {booking.booking_ref} has been created for Operations line {line.id}.",
            source_type="BOOKING", source_id=booking.id, target_action="BOOKING_DETAIL",
            event_key=f"booking-created:{header.id}", reference=booking.booking_ref,
        )
        return booking
    except BookingValidationError:
        raise
    except IntegrityError:
        raise BookingValidationError("The booking could not be created because the Operations quantity changed. Refresh and try again.") from None


_ALLOCATION_WORKSPACE_ASN = object()
# Internal reviewed GL issuance only; never accepted from request JSON.
_GL_ASN = object()


def _allocation_workspace_actor(actor_id, capability):
    """Internal capability for the reviewed Auto Allocation ASN confirmation.

    It cannot be supplied by JSON or ordinary ASN editors. The workspace owns
    its locked proposal validation; this service still owns every stock write.
    """
    if capability is _GL_ASN:
        actor = db.session.get(User, int(actor_id))
        from SIERRA_HEALTHCARE.app.modules.guarantee_letters.access import require
        require(actor, 'link')
        return actor
    if capability is not _ALLOCATION_WORKSPACE_ASN:
        raise BookingValidationError('Invalid allocation confirmation authority.')
    actor = db.session.get(User, int(actor_id))
    from apex_runtime.submodule_access import submodule_permissions
    from SIERRA_HEALTHCARE.app.modules.asn_booking.access import require_action
    if actor is None or not all(submodule_permissions(actor,'healthcare',key)['edit'] for key in (
        'auto_allocation.hub','operations.booked_qty')):
        raise PermissionError('Booking edit permission is required to confirm this allocation.')
    require_action(actor, 'create')
    require_action(actor, 'allocate')
    return actor


def create_bookings_bulk(*, po_number, remarks, lines: Iterable[dict], actor_id: int, booking_ref: str | None = None, allow_mixed_po: bool = False, asn_action: str | None = None, existing_asn_id=None, _allocation_workspace=None) -> list[OperationsBooking]:
    """Create one Booking Header and several exact Booking line rows atomically.

    One user submission gets one human BK reference. Existing OperationsBooking
    rows remain the line-specific transaction IDs used by allocation/delivery.
    All target Operations lines are locked in deterministic BIGINT-id order, and
    every requested quantity is validated before the header or line quantities
    are mutated.
    """
    workspace_actor = None
    if _allocation_workspace is not None or existing_asn_id is not None:
        workspace_actor = _allocation_workspace_actor(actor_id, _allocation_workspace)
        if asn_action is not None:
            raise BookingValidationError('Allocation confirmation must retain ordinary Sales PO access checks.')
    # 0159 optional caller-supplied reference for Healthcare Auto Allocation.
    # Manual Booking keeps its established generated BK reference unchanged.
    if booking_ref is not None:
        import re
        booking_ref = " ".join(str(booking_ref).split())
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._ /-]{0,31}", booking_ref):
            raise BookingValidationError("Booking Reference must be 1–32 valid characters.")
    po_clean = " ".join(str(po_number or "").strip().split())
    if not po_clean:
        raise BookingValidationError("PO Number is required.")
    if len(po_clean) > 120:
        raise BookingValidationError("PO Number must be 120 characters or fewer.")
    remarks_clean = _optional_remarks(remarks, label="Booking Remarks")
    raw_rows = list(lines or [])
    if not raw_rows:
        raise BookingValidationError("Select at least one Booking line before saving.")

    parsed: list[dict] = []
    seen: set[int] = set()
    for index, row in enumerate(raw_rows, start=1):
        if not isinstance(row, dict):
            raise BookingValidationError(f"Booking line {index}: invalid row.")
        try:
            entry_id = int(row.get("operations_entry_id"))
        except (TypeError, ValueError):
            raise BookingValidationError(f"Booking line {index}: select a valid Operations Line.") from None
        if entry_id <= 0:
            raise BookingValidationError(f"Booking line {index}: select a valid Operations Line.")
        if entry_id in seen:
            raise BookingValidationError("This line has already been added.")
        seen.add(entry_id)
        mode, replacement_item_id, allocation_lines = _fulfillment_identity(row, index=index)
        booked_qty = _positive_int(row.get("booked_qty"), f"Booking line {index} Quantity To Book")
        if allocation_lines and sum(qty for _source_id, qty in allocation_lines) != booked_qty:
            raise BookingValidationError(
                f"Booking line {index}: Allocation total must equal Quantity To Book exactly ({booked_qty:,})."
            )
        parsed.append({
            "operations_entry_id": entry_id,
            "booked_qty": booked_qty,
            "remarks": _remarks(row.get("remarks"), label=f"Booking line {index} ASN / Remarks"),
            "delivery_date": _optional_date(row.get("delivery_date")),
            "fulfillment_mode": mode,
            "replacement_item_id": replacement_item_id,
            "allocation_lines": allocation_lines,
        })

    ids = sorted(seen)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import _lock_po_lines
    context_ids = set(ids)
    if existing_asn_id is not None:
        from SIERRA_HEALTHCARE.app.modules.invoices.booking_locks import lock_booking_sources
        lock_booking_sources((('booking', int(existing_asn_id)),))
        context_ids.update(db.session.scalars(select(OperationsBooking.operations_entry_id)
            .where(OperationsBooking.booking_header_id == int(existing_asn_id))))
    _lock_po_lines(sorted(context_ids))
    locked_lines = db.session.execute(
        select(OperationsOrderLine)
        .where(OperationsOrderLine.id.in_(ids))
        .order_by(OperationsOrderLine.id.asc())
        .with_for_update()
    ).scalars().all()
    from .closure import require_open_lines
    require_open_lines(locked_lines, BookingValidationError)
    by_id = {int(line.id): line for line in locked_lines}
    if set(by_id) != set(ids):
        missing = next((entry_id for entry_id in ids if entry_id not in by_id), None)
        raise BookingValidationError(f"Operations line ID {missing} is no longer available.")

    hydrated_lines = db.session.execute(
        select(OperationsOrderLine)
        .where(OperationsOrderLine.id.in_(ids))
        .options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item))
    ).scalars().unique().all()
    by_id = {int(line.id): line for line in hydrated_lines}
    actor = db.session.get(User, int(actor_id))
    if actor is None:
        raise BookingValidationError("The current ERP user could not be resolved.")
    if asn_action is not None:
        if asn_action not in ('create', 'upload'):
            raise BookingValidationError('Invalid ASN creation action.')
        from SIERRA_HEALTHCARE.app.modules.asn_booking.access import require_action
        require_action(actor, asn_action)
    for line in hydrated_lines:
        if asn_action is None and not can_access_operations_line(actor, line):
            raise BookingValidationError(f"PO {po_clean} / Line {line.line_number} is outside your authorized Sales scope.")
        if not line.is_active:
            raise BookingValidationError(f"PO {po_clean} / Line {line.line_number} is no longer active.")
        if not allow_mixed_po and line.order.external_po_number != po_clean:
            raise BookingValidationError(f"Line {line.line_number} does not belong to PO {po_clean}.")
        if line.item_id is None or line.item is None:
            raise BookingValidationError(f"PO {po_clean} / Line {line.line_number} is not linked to Item Master.")
        if asn_action is None and _allocation_workspace is not _GL_ASN and not str(line.area or "").strip():
            raise BookingValidationError(f"PO {po_clean} / Line {line.line_number} is missing Area.")
        if asn_action is None and _allocation_workspace is not _GL_ASN and not str(line.type or "").strip():
            raise BookingValidationError(f"PO {po_clean} / Line {line.line_number} is missing Type.")

    tracking_map = tracking_quantity_snapshots_by_line_ids(ids)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import additional_note_delivery_commitments_by_line_ids
    note_commitments = additional_note_delivery_commitments_by_line_ids(ids)
    pending_celiac = pending_celiac_by_entry(ids)
    for row in parsed:
        line = by_id[row["operations_entry_id"]]
        if row["fulfillment_mode"] == "REPLACEMENT":
            if int(row["replacement_item_id"]) == int(line.item_id):
                raise BookingValidationError(
                    f"PO {po_clean} / Line {line.line_number}: Replacement Item must be different from the ordered Item."
                )
        tracking = tracking_map.get(int(line.id))
        available = int(tracking.bookable_qty if tracking is not None else 0) - note_commitments.get(int(line.id), 0) - pending_celiac.get(line.id, 0)
        if row["booked_qty"] > available:
            raise BookingValidationError(
                f"PO {po_clean} / Line {line.line_number} / {line.item.item_name}: requested Quantity {row['booked_qty']:,} exceeds current Available to Book Quantity {max(0, available):,}."
            )

    replacement_ids = sorted({int(row["replacement_item_id"]) for row in parsed if row["replacement_item_id"]})
    replacement_items = {}
    if replacement_ids:
        from ..items.stock_match import resolve
        originals = resolve({by_id[row['operations_entry_id']].item_id for row in parsed
                             if row['fulfillment_mode']=='REPLACEMENT'}, lock=True)
        if any(row['fulfillment_mode']=='REPLACEMENT' and
               int(row['replacement_item_id']) in originals[by_id[row['operations_entry_id']].item_id]
               for row in parsed):
            raise BookingValidationError('Matching product codes are available under Normal delivery. Choose a different replacement or select Normal.')
        replacement_items = {
            int(item.id): item
            for item in db.session.execute(
                select(Item).where(Item.id.in_(replacement_ids)).order_by(Item.id).with_for_update()
            ).scalars()
        }
        if set(replacement_items) != set(replacement_ids):
            raise BookingValidationError("One or more selected Replacement Items no longer exist.")
        from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed, is_delivery_cost_item
        if not delivery_cost_allowed(actor) and any(is_delivery_cost_item(item) for item in replacement_items.values()):
            raise BookingValidationError("One or more selected Replacement Items are not available to your account.")
        inactive = next((item for item in replacement_items.values() if not item.is_active), None)
        if inactive is not None:
            raise BookingValidationError(f"Replacement Item {inactive.item_name} is inactive.")

    existing_header = None
    if existing_asn_id is not None:
        from SIERRA_HEALTHCARE.app.modules.asn_booking import services as asn_services
        from .stock_lifecycle import lifecycle
        asn = asn_services.get_header(workspace_actor, existing_asn_id, manage=True, lock=True)
        lifecycle.guard_asn(asn)
        if asn.status not in ('New', 'Approved'):
            raise BookingValidationError('Only an existing New or Approved ASN can receive a confirmed allocation line.')
        children = asn_services.visible_bookings(workspace_actor, asn.id, fresh=True)
        if not children or any(child.status != 'AWAITING_DELIVERY' or child.transfer_out_id for child in children):
            raise BookingValidationError('The existing ASN has issued or closed lines and cannot accept new allocation lines.')
        dates = {child.delivery_date for child in children}
        if len(dates) != 1 or any(row['delivery_date'] not in dates for row in parsed):
            raise BookingValidationError('The existing ASN delivery date must be preserved for every appended line.')
        if {child.operations_entry_id for child in children}.intersection(ids):
            raise BookingValidationError('This PO line already belongs to that ASN. Manage its existing booking through ASN Booking.')
        existing_header = db.session.scalar(select(OperationsBookingHeader).where(OperationsBookingHeader.id == asn.id)
            .with_for_update().execution_options(populate_existing=True))
        if booking_ref is not None and booking_ref != existing_header.booking_ref:
            raise BookingValidationError('The existing ASN booking reference cannot be replaced.')

    # Acquire every draft Inventory source in one deterministic lock order before
    # any booking/allocation mutation. This prevents cross-line lock inversion and
    # lets the existing allocation service revalidate canonical Available stock.
    draft_source_ids = sorted({
        int(source_id)
        for row in parsed
        for source_id, _qty in row["allocation_lines"]
    })
    if draft_source_ids:
        locked_source_ids = list(db.session.execute(
            select(InventoryReceiptLocation.id)
            .where(InventoryReceiptLocation.id.in_(draft_source_ids))
            .order_by(InventoryReceiptLocation.id)
            .with_for_update()
        ).scalars())
        if set(locked_source_ids) != set(draft_source_ids):
            raise BookingValidationError("One or more selected Batch / Location sources no longer exist.")

    first_line = by_id[parsed[0]["operations_entry_id"]]
    now = utcnow()
    header = existing_header or _create_booking_header(line=first_line, remarks=remarks_clean, actor_id=actor_id, now=now, booking_ref=booking_ref)
    if existing_header is not None:header.updated_at = now
    created: list[OperationsBooking] = []
    for row in parsed:
        line = by_id[row["operations_entry_id"]]
        preserved_update = line.updated_at
        try:
            snapshot = apply_booking(line, row["booked_qty"])
        except OperationsQuantityError as exc:
            raise BookingValidationError(f"PO {po_clean} / Line {line.line_number}: {exc}") from None
        line.updated_at = preserved_update
        booking = OperationsBooking(
            booking_ref=header.booking_ref,
            booking_header_id=header.id,
            operations_entry_id=line.id,
            item_id=line.item_id,
            fulfillment_mode=row["fulfillment_mode"],
            replacement_item_id=row["replacement_item_id"],
            booked_qty=row["booked_qty"],
            actual_fulfillment_qty=row["booked_qty"],
            delivery_date=row["delivery_date"],
            remarks=row["remarks"],
            status="AWAITING_DELIVERY",
            created_by=actor_id,
            created_at=now,
            updated_at=now,
        )
        db.session.add(booking)
        db.session.flush()
        allocation = None
        if row["allocation_lines"]:
            allocation = allocate_booking_stock(
                booking_id=int(booking.id),
                lines=[{"allocation_id": source_id, "quantity": qty} for source_id, qty in row["allocation_lines"]],
                actor_id=actor_id,
                _allocation_workspace=_allocation_workspace,
            )
        context = _line_context(line)
        add_audit_event(
            module="operations",
            action="operations_qty_booked",
            summary=f"{booking.booking_ref} booked {row['booked_qty']:,} quantity against Operations ID {line.id}.",
            entity_type="operations_booking",
            entity_id=booking.id,
            reference=booking.booking_ref,
            metadata={
                **context,
                "booking_header_id": int(header.id),
                "booking_line_id": int(booking.id),
                "booked_qty": row["booked_qty"],
                "delivery_date": row["delivery_date"].isoformat() if row["delivery_date"] else None,
                "remarks": row["remarks"],
                "common_booking_remarks": remarks_clean,
                "remaining_after": int(tracking_map[int(line.id)].bookable_qty - row["booked_qty"]),
                "multi_line_submission": True,
                "fulfillment_mode": row["fulfillment_mode"],
                "replacement_item_id": row["replacement_item_id"],
                "replacement_item_name": replacement_items[row["replacement_item_id"]].item_name if row["replacement_item_id"] else None,
                "allocation_ref": allocation.allocation_ref if allocation else None,
            },
            actor_id=actor_id,
        )
        created.append(booking)
    add_audit_event(
        module="operations",
        action="operations_booking_group_appended" if existing_header is not None else "operations_booking_group_created",
        summary=f"{header.booking_ref}: {'appended' if existing_header is not None else 'created'} {len(created)} Booking line(s) for PO {po_clean}.",
        entity_type="operations_booking_header",
        entity_id=header.id,
        reference=header.booking_ref,
        metadata={"po_number": po_clean, "line_count": len(created), "booking_line_ids": [int(row.id) for row in created], "remarks": remarks_clean},
        actor_id=actor_id,
    )
    if created:
        emit_permission_event(
            event_code="BOOKING_CREATED", permission_key="operations_booked_qty", capability="view",
            exclude_user_ids=(actor_id,),
            message=f"Booking {header.booking_ref} has been created for PO {po_clean} with {len(created)} line(s).",
            source_type="BOOKING", source_id=created[0].id, target_action="BOOKING_DETAIL",
            event_key=f"booking-appended:{header.id}:{created[0].id}" if existing_header is not None else f"booking-created:{header.id}", reference=header.booking_ref,
        )
    return created

def _lock_booking_po_context(booking_id):
    """Canonical PO locks precede header/booking/allocation mutation locks."""
    header_id = db.session.scalar(select(OperationsBooking.booking_header_id).where(OperationsBooking.id == int(booking_id)))
    ids = list(db.session.scalars(select(OperationsBooking.operations_entry_id).where(
        OperationsBooking.booking_header_id == header_id))) if header_id else []
    if ids:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import _lock_po_lines
        _lock_po_lines(ids)


def update_booking(*, booking_id: int, booked_qty, remarks, delivery_date=None, edit_reason=None, actor_id: int) -> OperationsBooking:
    """Correct an active booking while preserving any exact stock hold."""
    qty = _positive_int(booked_qty, "Booked Quantity")
    remarks_clean = _remarks(remarks, label="ASN / Remarks")
    delivery_date_value = _optional_date(delivery_date)

    _lock_booking_po_context(booking_id)
    booking = db.session.execute(
        select(OperationsBooking).where(OperationsBooking.id == int(booking_id)).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if booking is None:
        raise BookingValidationError("Booking not found.")
    from .stock_lifecycle import lifecycle
    lifecycle.guard_booking(booking)
    if booking.status != "AWAITING_DELIVERY":
        raise BookingValidationError("Only an Awaiting Delivery booking can be edited.")

    from SIERRA_HEALTHCARE.app.modules.asn_booking.services import guard_booking_action
    guard_booking_action(booking, db.session.get(User, actor_id), 'edit')
    line = _load_locked_line(booking.operations_entry_id)
    current_qty = int(booking.booked_qty or 0)
    old_remarks = booking.remarks
    old_delivery_date = booking.delivery_date
    qty_changed = qty != current_qty
    if qty_changed and booking.source_delivery_request_line_id is not None:
        raise BookingValidationError("Use Edit Booked Qty in Delivery Schedule to revise a linked request.")
    if qty_changed:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import booking_invoiced_subquery
        invoiced = booking_invoiced_subquery('edit_booking_invoice_overlap')
        committed = int(db.session.scalar(select(invoiced.c.invoiced_qty).where(invoiced.c.booking_id == booking.id)) or 0)
        if qty < committed:
            raise BookingValidationError(f"Booked Quantity cannot be below its {committed:,} explicitly invoiced original units.")
    if qty_changed and booking.replacement_group is not None and booking.replacement_group.mapping_mode == 'COLLECTIVE':
        raise BookingValidationError('Collective coverage quantities cannot be edited independently. Cancel the group and submit a corrected Delivery Request.')
    remarks_changed = remarks_clean != old_remarks
    date_changed = delivery_date_value != old_delivery_date
    if not (qty_changed or remarks_changed or date_changed):
        raise BookingValidationError("No booking changes were detected.")

    active_allocation = _active_batch_allocation(booking.id, lock=True)
    if active_allocation is not None and qty_changed:
        raise BookingValidationError("Booked Quantity cannot change while an active Batch Allocation exists. Delivery Date and Booking Remarks may still be edited.")

    reason_clean = _remarks(edit_reason, label="Edit Reason")
    quantity_snapshot = canonical_quantities(line)
    tracking = tracking_quantity_snapshots_by_line_ids([line.id]).get(int(line.id))
    if tracking is None:
        raise BookingValidationError("Current Operations quantities could not be resolved.")
    final_remaining_after = int(tracking.bookable_qty)
    if qty_changed:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import additional_note_delivery_commitments_by_line_ids, booking_invoiced_subquery
        invoiced = booking_invoiced_subquery('booking_edit_invoice_overlap')
        allocated_invoice_qty = int(db.session.scalar(select(invoiced.c.invoiced_qty).where(invoiced.c.booking_id == booking.id)) or 0)
        if qty < allocated_invoice_qty:
            raise BookingValidationError('Booked Quantity cannot be reduced below the quantity already explicitly invoiced from this booking.')
        snap = canonical_quantities(line)
        note_commitment = additional_note_delivery_commitments_by_line_ids([line.id]).get(int(line.id), 0)
        available_for_this_booking = int(tracking.bookable_qty if tracking is not None else 0) + current_qty - note_commitment - pending_celiac_by_entry([line.id]).get(line.id, 0)
        if qty > available_for_this_booking:
            raise BookingValidationError(
                f"{line.item.item_name} (PO line {line.line_number}): Booked Quantity cannot exceed the current available quantity of {max(0, available_for_this_booking):,} for this booking."
            )
        preserved_update = line.updated_at
        line.booked = max(0, snap.booked - current_qty) + qty
        try:
            quantity_snapshot = sync_operations_quantities(line)
        except OperationsQuantityError as exc:
            raise BookingValidationError(str(exc)) from None
        line.updated_at = preserved_update
        final_remaining_after = int(tracking.bookable_qty) + current_qty - qty

    now = utcnow()
    booking.booked_qty = qty
    # Preserve a split physical Replacement quantity when the user edits only
    # Delivery Date / Remarks. Quantity edits are blocked while allocation is
    # active; for an unallocated legacy/manual booking, changing booked qty keeps
    # the historical one-quantity behavior.
    if qty_changed:
        booking.actual_fulfillment_qty = qty
    booking.remarks = remarks_clean
    booking.delivery_date = delivery_date_value
    booking.updated_at = now

    context = _line_context(line)
    add_audit_event(
        module="operations",
        action="operations_booking_updated",
        summary=f"{booking.booking_ref} booking was corrected.",
        entity_type="operations_booking",
        entity_id=booking.id,
        reference=booking.booking_ref,
        metadata={
            **context,
            "old_booked_qty": current_qty,
            "new_booked_qty": qty,
            "old_remarks": old_remarks,
            "new_remarks": remarks_clean,
            "old_delivery_date": old_delivery_date.isoformat() if old_delivery_date else None,
            "new_delivery_date": delivery_date_value.isoformat() if delivery_date_value else None,
            "edit_reason": reason_clean,
            "active_batch_allocation_ref": active_allocation.allocation_ref if active_allocation else None,
            "remaining_after": int(final_remaining_after),
        },
        actor_id=actor_id,
    )
    return booking


def inventory_removal_reallocation_groups(booking):
    """Missing approved groups retired by a completed Admin Item Removal.

Historical allocation and immutable source adjustments prove eligibility. An
ordinary cancellation/release does not enable this controlled replenishment.
    """
    from SIERRA_HEALTHCARE.app.modules.inventory.models import StockActivity
    from SIERRA_HEALTHCARE.app.modules.admin_inventory_removal.models import AdminInventoryRemovalRun
    if booking.status != "AWAITING_DELIVERY" or booking.fulfillment_owner_booking_id is not None:
        return []
    rows = list(db.session.scalars(select(OperationsBatchAllocation)
        .where(OperationsBatchAllocation.operations_booking_id == booking.id)
        .options(selectinload(OperationsBatchAllocation.lines), joinedload(OperationsBatchAllocation.item))
        .order_by(OperationsBatchAllocation.id)))
    replaced = {row.replaces_allocation_id for row in rows if row.replaces_allocation_id is not None}
    candidates = [row for row in rows if row.status == "RELEASED" and row.id not in replaced and row.lines]
    source_ids = {line.inventory_allocation_id for row in candidates for line in row.lines}
    evidence = list(db.session.execute(select(StockActivity.removed_inventory_allocation_id,
        AdminInventoryRemovalRun.id, AdminInventoryRemovalRun.before_snapshot)
        .join(AdminInventoryRemovalRun, AdminInventoryRemovalRun.id == StockActivity.admin_removal_run_id)
        .where(StockActivity.activity_type == "ADMIN_ITEM_REMOVAL", AdminInventoryRemovalRun.status == "COMPLETED",
               StockActivity.removed_inventory_allocation_id.in_(source_ids)))) if source_ids else []
    by_run = {}
    for source_id, run_id, snapshot in evidence:
        proven = by_run.setdefault(run_id, {"sources": set(), "groups": {str(row["source_id"])
            for row in (snapshot or {}).get("commitments", []) if row.get("type") == "Booking allocation"}})
        proven["sources"].add(source_id)
    return [row for row in candidates if any(str(row.id) in proof["groups"]
        and all(line.inventory_allocation_id in proof["sources"] for line in row.lines)
        for proof in by_run.values())]


_EXCEL_RESERVATION = object()
# Only coordinator_booking.book may exercise this internal capability when
# posting a new, original-item ASN in the final response transaction.
_COORDINATOR_RESERVATION = object()


def require_source_access(user, booking_ids, *, active_only=True):
    """Check physical item and warehouse rights without exposing restricted positions."""
    from ...core.delivery_cost_access import item_cost_visibility_predicate, delivery_cost_allowed
    from ..locations.models import Location
    from sqlalchemy import or_
    warehouse_ids = getattr(user, 'warehouse_ids', None)
    if warehouse_ids is None and delivery_cost_allowed(user):
        return
    hidden = [~item_cost_visibility_predicate(user)]
    if warehouse_ids is not None:
        hidden.extend((Location.warehouse_id.is_(None), Location.warehouse_id.notin_(tuple(warehouse_ids))))
    stmt = select(OperationsBatchAllocationLine.id).join(
        OperationsBatchAllocation,OperationsBatchAllocation.id==OperationsBatchAllocationLine.allocation_id
    ).join(InventoryReceipt,InventoryReceipt.id==OperationsBatchAllocationLine.inventory_receipt_id
    ).join(Item,Item.id==InventoryReceipt.item_id
    ).join(Location,Location.id==OperationsBatchAllocationLine.location_id).where(
        OperationsBatchAllocation.operations_booking_id.in_(booking_ids),or_(*hidden))
    if active_only:
        stmt=stmt.where(OperationsBatchAllocation.status=='ACTIVE')
    if db.session.scalar(stmt.limit(1)) is not None:
        raise PermissionError('Access to every booked item and stock location is required.')


def allocate_booking_stock(
    *,
    booking_id: int,
    lines: Iterable[dict],
    actor_id: int,
    fulfillment_mode: str | None = None,
    replacement_item_id=None,
    replacement_allocation_id=None,
    allow_partial: bool = False,
    _reservation_capability=None,
    _allocation_workspace=None,
) -> OperationsBatchAllocation:
    _lock_booking_po_context(booking_id)
    booking = db.session.execute(
        select(OperationsBooking).where(OperationsBooking.id == int(booking_id)).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if booking is None:
        raise BookingValidationError("Booking not found.")
    from .stock_lifecycle import lifecycle
    lifecycle.guard_booking(booking)
    if _allocation_workspace is not None:
        actor = _allocation_workspace_actor(actor_id, _allocation_workspace)
        if allow_partial or replacement_allocation_id not in (None, ''):
            raise BookingValidationError('Allocation confirmation requires one complete new stock allocation.')
        from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
        asn = db.session.get(ASNBooking, booking.booking_header_id)
        if asn is not None:
            lifecycle.guard_asn(asn)
            if asn.status not in ('New', 'Approved'):
                raise BookingValidationError('The allocation ASN is no longer New or Approved.')
    elif not allow_partial:
        from SIERRA_HEALTHCARE.app.modules.asn_booking.services import guard_booking_action
        guard_booking_action(booking, db.session.get(User, actor_id), 'allocate')
    if allow_partial:
        from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
        from SIERRA_HEALTHCARE.app.modules.asn_booking.access import require_action
        asn=db.session.get(ASNBooking,booking.booking_header_id) if booking.booking_header_id else None
        if asn is not None:
            require_action(db.session.get(User,actor_id),'allocate')
            if asn.status=='New' and _reservation_capability is _EXCEL_RESERVATION:
                require_action(db.session.get(User,actor_id),'upload')
            elif _reservation_capability is _COORDINATOR_RESERVATION:
                from ...core.workflow_actions import authorize
                actor = db.session.get(User, actor_id)
                authorize(actor, 'operations_asn_requests')
                authorize(actor, 'operations_asn_requests', True)
                require_action(actor, 'create')
                if (asn.status not in ('New', 'Approved') or booking.created_by != actor.id
                        or booking.source_delivery_request_line_id is not None
                        or asn.header.source_delivery_request_id is not None
                        or booking.fulfillment_mode != 'NORMAL' or fulfillment_mode is not None
                        or replacement_item_id is not None):
                    raise BookingValidationError('Select a new original-item ASN from the pending request.')
            elif asn.status!='Approved':
                raise BookingValidationError('Only an Approved ASN may reserve stock.')
    reallocate = replacement_allocation_id not in (None, "")
    if not reallocate and booking.replacement_group is not None and booking.replacement_group.mapping_mode == 'COLLECTIVE':
        raise BookingValidationError('This collective proposal already owns its exact stock allocation. Do not allocate its member lines again.')
    if booking.status != "AWAITING_DELIVERY":
        raise BookingValidationError("Only an Awaiting Delivery booking can be allocated.")
    existing_rows = list(db.session.execute(
        select(OperationsBatchAllocation)
        .where(OperationsBatchAllocation.operations_booking_id == booking.id)
        .order_by(OperationsBatchAllocation.id.asc())
        .with_for_update()
    ).scalars())
    existing = existing_rows[0] if existing_rows else None
    replaced_group = None
    if reallocate:
        try:
            prior_id = int(str(replacement_allocation_id))
        except (TypeError, ValueError):
            raise BookingValidationError("Select a valid removed physical allocation group.") from None
        if fulfillment_mode is not None or replacement_item_id not in (None, ""):
            raise BookingValidationError("Stock reselection must preserve the already approved Item and quantity.")
        prior = next((row for row in existing_rows if row.id == prior_id), None)
        if prior is None:
            raise BookingValidationError("The removed allocation group does not belong to this Booking.")
        child = next((row for row in existing_rows if row.replaces_allocation_id == prior_id), None)
        if child is not None:
            submitted = sorted(_parse_allocation_lines(lines))
            saved = sorted((int(line.inventory_allocation_id), int(line.allocated_qty)) for line in child.lines)
            if child.status == "ACTIVE" and submitted == saved:
                return child
            raise BookingValidationError("This physical group already has a newer stock selection. Reload the current Booking.")
        eligible = {row.id: row for row in inventory_removal_reallocation_groups(booking)}
        replaced_group = eligible.get(prior_id)
        if replaced_group is None:
            raise BookingValidationError("Only a group released by completed Admin Item Removal can be reselected here.")
        active_total = sum(int(row.allocated_qty) for row in existing_rows if row.status == "ACTIVE")
        if active_total + int(replaced_group.allocated_qty) > int(booking.physical_delivery_qty):
            raise BookingValidationError("The Booking's active physical quantity changed. Reload before reselecting stock.")
    elif existing is not None and not allow_partial:
        if existing.status == "ACTIVE":
            raise BookingValidationError(f"{booking.booking_ref} already has active Batch Allocation {existing.allocation_ref}.")
        raise BookingValidationError("This booking already has allocation history and cannot create a second competing allocation.")

    # Saved Booked Qty allocation uses the same fulfillment identity rules as
    # Add Entry.  The caller may choose Normal or Replacement only while no
    # allocation history exists; the original ordered item_id is never changed.
    if fulfillment_mode is not None:
        mode = str(fulfillment_mode or "NORMAL").strip().upper()
        if mode not in {"NORMAL", "REPLACEMENT"}:
            raise BookingValidationError("Delivery Type must be Normal or Replacement.")
        if mode == "REPLACEMENT":
            try:
                replacement_id = int(str(replacement_item_id or "").strip())
            except (TypeError, ValueError):
                raise BookingValidationError("Select a valid Replacement Delivery Item.") from None
            if replacement_id <= 0:
                raise BookingValidationError("Select a valid Replacement Delivery Item.")
            from ..items.stock_match import expand
            if replacement_id == int(booking.item_id) or replacement_id in expand([booking.item_id],lock=True):
                raise BookingValidationError("Matching stock belongs to Normal delivery. Select a different replacement product.")
            replacement_item = db.session.execute(
                select(Item).where(Item.id == replacement_id).with_for_update()
            ).scalar_one_or_none()
            if replacement_item is None or not replacement_item.is_active:
                raise BookingValidationError("The selected Replacement Delivery Item is no longer active in Item Master.")
            from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed, is_delivery_cost_item
            if is_delivery_cost_item(replacement_item) and not delivery_cost_allowed(db.session.get(User, actor_id)):
                raise BookingValidationError("The selected Replacement Delivery Item is not available to your account.")
            booking.fulfillment_mode = "REPLACEMENT"
            booking.replacement_item_id = replacement_id
        else:
            if replacement_item_id not in (None, "", 0, "0"):
                raise BookingValidationError("Normal delivery cannot store a Replacement Item.")
            booking.fulfillment_mode = "NORMAL"
            booking.replacement_item_id = None
        booking.updated_at = utcnow()
        db.session.flush()

    actual_item_id = int(replaced_group.item_id if replaced_group is not None else booking.actual_delivery_item_id)
    physical_qty = int(replaced_group.allocated_qty if replaced_group is not None else booking.physical_delivery_qty)
    parsed = _parse_allocation_lines(lines)
    if allow_partial:
        from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
        asn = db.session.get(ASNBooking, booking.booking_header_id)
        initial = (_reservation_capability is _EXCEL_RESERVATION
                   or _reservation_capability is _COORDINATOR_RESERVATION)
        valid_states = ('Approved','New') if initial else ('Approved','Not Delivered')
        if asn is None or asn.status not in valid_states or reallocate:
            raise BookingValidationError('Incremental allocation requires an open ASN Booking.')
        if _reservation_capability is _COORDINATOR_RESERVATION and (
                existing_rows or sum(q for _, q in parsed) != physical_qty):
            raise BookingValidationError('Reserve the entire original booking once on response confirmation.')
        active_source_ids = {int(line.inventory_allocation_id) for group in existing_rows if group.status == 'ACTIVE' for line in group.lines}
        if active_source_ids.intersection(source_id for source_id, _ in parsed):
            raise BookingValidationError('This stock source is already allocated to this ASN line. Edit its existing allocation instead of adding it again.')
        already = sum(int(row.allocated_qty) for row in existing_rows if row.status in ('ACTIVE','CONSUMED'))
        # A released ASN group no longer holds stock, but its posted issues
        # remain fulfilled. Never reserve that part of the revised quantity again.
        released = [row.id for row in existing_rows if row.status == 'RELEASED']
        if released and booking.delivered_coverage_qty:
            already += int(db.session.scalar(select(func.sum(OperationsBatchAllocationLine.issued_qty))
                .where(OperationsBatchAllocationLine.allocation_id.in_(released))) or 0)
        proposed = sum(qty for _, qty in parsed)
        if proposed <= 0 or proposed + already > physical_qty:
            raise BookingValidationError('Allocation exceeds the remaining booked quantity.')
        physical_qty = proposed
    if sum(qty for _source_id, qty in parsed) != physical_qty:
        raise BookingValidationError(f"Allocation total must equal Actual Delivery Quantity exactly ({physical_qty:,}).")

    source_ids = sorted(source_id for source_id, _qty in parsed)
    from ..items.stock_match import expand
    from ..inventory.internal_movements import lock_inventory_receipts
    from ..transfer_out.queries import product_source_scope
    from ..locations.models import Location
    from ..warehouses.models import Warehouse
    # The business allocation remains on the PO item. Lock every physical
    # receipt root before rereading balances, across all compatible codes.
    allowed = expand([actual_item_id], lock=True) if booking.fulfillment_mode != 'REPLACEMENT' else {actual_item_id}
    receipt_ids = sorted(set(db.session.scalars(select(InventoryReceiptLocation.receipt_id)
        .where(InventoryReceiptLocation.id.in_(source_ids)))))
    lock_inventory_receipts(receipt_ids)
    locked_ids = list(db.session.execute(
        select(InventoryReceiptLocation.id)
        .where(InventoryReceiptLocation.id.in_(source_ids))
        .order_by(InventoryReceiptLocation.id)
        .with_for_update()
    ).scalars())
    if set(locked_ids) != set(source_ids):
        raise BookingValidationError("One or more selected Inventory sources no longer exist.")

    actor = db.session.get(User, actor_id)
    eligible = product_source_scope(
        select(InventoryReceiptLocation)
        .join(InventoryReceipt, InventoryReceipt.id == InventoryReceiptLocation.receipt_id)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .join(Location, Location.id == InventoryReceiptLocation.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(InventoryReceiptLocation.id.in_(source_ids), InventoryReceipt.id.in_(receipt_ids),
               InventoryReceipt.item_id.in_(allowed), Location.is_active.is_(True),
               (Warehouse.id.is_(None) | Warehouse.is_active.is_(True))), actor)
    eligible = eligible.options(
        joinedload(InventoryReceiptLocation.location),
        joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.item),
        joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.stock_removal)
    ).execution_options(populate_existing=True)
    sources = {row.id:row for row in db.session.scalars(eligible).unique()}
    if set(sources) != set(source_ids):
        raise BookingValidationError("A selected batch no longer belongs to the authorized product, unit or warehouse.")
    balances = inventory_location_balance_subquery("operations_allocate_current_balances", allocation_ids=source_ids)
    available = {
        int(row.allocation_id): int(row.available_qty or 0)
        for row in db.session.execute(
            select(balances.c.allocation_id, balances.c.available_qty).where(balances.c.allocation_id.in_(source_ids))
        )
    }
    requested = dict(parsed)
    audit_lines = []
    for source_id in source_ids:
        source = sources[source_id]
        receipt = source.receipt
        qty = requested[source_id]
        if int(receipt.item_id) not in allowed:
            label = "Replacement Delivery Item" if booking.fulfillment_mode == "REPLACEMENT" else "Booking Item"
            raise BookingValidationError(f"Every allocated Batch must belong to the exact {label}.")
        if receipt.stock_removal is not None:
            raise BookingValidationError(f"Inventory {receipt.display_reference} is no longer active stock.")
        if not receipt.item.is_active or not source.location.is_active:
            raise BookingValidationError("One or more selected Item/Location records are inactive.")
        if receipt.exp_date < business_today():
            raise BookingValidationError(f"Batch {receipt.batch} is expired and cannot be allocated.")
        current_available = max(0, available.get(source_id, 0))
        if qty > current_available:
            raise BookingValidationError(
                f"{location_display_name(source.location)} currently has only {current_available:,} available units for Batch {receipt.batch}."
            )
        audit_lines.append({
            "inventory_receipt_id": int(receipt.id),
            "inventory_allocation_id": int(source.id),
            "location_id": int(source.location_id),
            "inventory_ref": receipt.inventory_ref,
            "batch": receipt.batch,
            "location": location_display_name(source.location),
            "qty": qty,
            "source_item_id": str(receipt.item_id), "available_before": current_available,
            "available_after": current_available - qty,
        })

    now = utcnow()
    active = [row for row in existing_rows if row.status == "ACTIVE"] if allow_partial else []
    if len(active) > 1 or any(row.item_id != actual_item_id for row in active):
        raise BookingValidationError("ASN allocation history requires reconciliation before additional stock is selected.")
    # Keep one canonical fulfillment group. Incremental confirmations add only
    # their delta; reusing a batch/location extends its exact source line.
    allocation = active[0] if active else None
    previous_allocated = int(allocation.allocated_qty) if allocation else 0
    if allocation is None:
        allocation = OperationsBatchAllocation(
            allocation_ref=next_reference("OBA"), operations_booking_id=booking.id,
            replaces_allocation_id=replaced_group.id if replaced_group is not None else None,
            operations_entry_id=booking.operations_entry_id,item_id=actual_item_id,
            allocated_qty=physical_qty,status="ACTIVE",created_by=actor_id,created_at=now)
        db.session.add(allocation)
        db.session.flush()
    else:
        allocation.allocated_qty = previous_allocated + physical_qty
    saved_lines = {int(row.inventory_allocation_id): row for row in allocation.lines}
    for source_id, qty in parsed:
        source = sources[source_id]
        if source_id in saved_lines:
            saved_lines[source_id].allocated_qty += qty
        else:
            allocation.lines.append(OperationsBatchAllocationLine(allocation_id=allocation.id,
                inventory_receipt_id=source.receipt_id,inventory_allocation_id=source.id,
                location_id=source.location_id,allocated_qty=qty,created_at=now))
    add_audit_event(
        module="operations",
        action="operations_batch_allocated",
        summary=f"{allocation.allocation_ref} allocated {allocation.allocated_qty:,} quantity for {booking.booking_ref}.",
        entity_type="operations_batch_allocation",
        entity_id=allocation.id,
        reference=allocation.allocation_ref,
        metadata={
            **_line_context(booking.operations_entry),
            "booking_id": int(booking.id),
            "booking_ref": booking.booking_ref,
            "allocated_qty": int(allocation.allocated_qty),
            "allocated_before": previous_allocated, "confirmed_delta": physical_qty,
            "fulfillment_mode": booking.fulfillment_mode,
            "replacement_item_id": int(booking.replacement_item_id) if booking.replacement_item_id else None,
            "replaces_allocation_id": replaced_group.id if replaced_group is not None else None,
            "lines": audit_lines,
        },
        actor_id=actor_id,
    )
    db.session.flush()
    emit_permission_event(
        event_code="BATCH_ALLOCATED", permission_key="operations_booked_qty", capability="view",
        exclude_user_ids=(actor_id,), message=f"Inventory has been allocated for {booking.booking_ref}.",
        source_type="BOOKING", source_id=booking.id, target_action="BOOKING_DETAIL",
        event_key=f"batch-allocated:{allocation.id}", reference=booking.booking_ref,
    )
    return allocation


def release_active_booking_allocation(*, booking: OperationsBooking, reason: str, actor_id: int, item_ids=None, _locked_groups=None) -> OperationsBatchAllocation | None:
    """Release ACTIVE physical groups atomically, optionally for selected Items.

    Return the first row for backward compatibility with older callers that only
    used the return value for display; multi-item bookings may release many rows.
    Item-scoped maintenance leaves other physical groups and the original
    business Booking quantity intact. Delivery already requires active physical
    groups to total its full actual fulfillment quantity before posting.
    """
    # The grouped ASN editor locks and validates the entire selection in one
    # pass. Individual callers still acquire their own group and child locks.
    if _locked_groups is None:
        allocations = _active_batch_allocations(booking.id, lock=True)
    else:
        allocations = list(_locked_groups)
        if any(a.operations_booking_id != booking.id or a.status != 'ACTIVE'
               or a.consumed_transfer_out_id is not None for a in allocations):
            raise BookingValidationError("The selected booking allocation has changed.")
    if item_ids is not None:
        selected = {int(value) for value in item_ids}
        # Removal acts on physical receipts only. A mixed group must be
        # revised first, because releasing it would affect unrelated items.
        membership = {}
        for parent, source in db.session.execute(select(OperationsBatchAllocationLine.allocation_id,
                InventoryReceipt.item_id).join(InventoryReceipt,
                InventoryReceipt.id==OperationsBatchAllocationLine.inventory_receipt_id)
                .where(OperationsBatchAllocationLine.allocation_id.in_([row.id for row in allocations]))):
            membership.setdefault(parent,set()).add(source)
        if any(ids & selected and ids-selected for ids in membership.values()):
            raise BookingValidationError('Revise the mixed booking allocation before removing only part of its stock.')
        allocations = [row for row in allocations if membership.get(row.id,set()) & selected]
    if not allocations:
        return None
    now = utcnow()
    for allocation in allocations:
        allocation.status = "RELEASED"
        allocation.released_by = actor_id
        allocation.released_at = now
        allocation.release_reason = reason
        add_audit_event(
            module="operations",
            action="operations_batch_allocation_released",
            summary=f"{allocation.allocation_ref} released for {booking.booking_ref}: {reason}.",
            entity_type="operations_batch_allocation",
            entity_id=allocation.id,
            reference=allocation.allocation_ref,
            metadata={
                "booking_id": int(booking.id), "booking_ref": booking.booking_ref,
                "allocated_qty": int(allocation.allocated_qty), "item_id": int(allocation.item_id), "reason": reason,
            },
            actor_id=actor_id,
        )
    return allocations[0]

def _cancel_single_booking(*, booking_id: int, reason, actor_id: int, _closure_capability=None) -> OperationsBooking:
    from ..asn_booking.lifecycle import _EXCEL_CLOSURE, reason_value
    reason_clean = (reason_value(reason, capability=_closure_capability) if _closure_capability is _EXCEL_CLOSURE
                    else _remarks(reason, label="Cancellation Reason"))
    _lock_booking_po_context(booking_id)
    booking = db.session.execute(
        select(OperationsBooking).where(OperationsBooking.id == int(booking_id)).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if booking is None:
        raise BookingValidationError("Booking not found.")
    from .stock_lifecycle import lifecycle
    from SIERRA_HEALTHCARE.app.modules.asn_booking.lifecycle import _RECONCILE_CAPABILITY
    if _closure_capability is not _RECONCILE_CAPABILITY:lifecycle.guard_booking(booking)
    if booking.status != "AWAITING_DELIVERY":
        raise BookingValidationError("Only an Awaiting Delivery booking can be cancelled.")
    if int(booking.delivered_coverage_qty or 0) or any(int(child.issued_qty or 0) for group in booking.batch_allocations for child in group.lines):
        from .delivery_progress import cancel_outstanding_booking
        return cancel_outstanding_booking(db.session.get(User, actor_id) if actor_id else None,
            booking, reason_clean, _closure_capability=_closure_capability)
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    is_asn = db.session.get(ASNBooking, booking.booking_header_id) is not None if booking.booking_header_id else False
    line = _load_locked_line(booking.operations_entry_id, require_open=False, require_descriptive_fields=not is_asn)
    tracking_before_cancel = tracking_quantity_snapshots_by_line_ids([line.id]).get(int(line.id))
    release_active_booking_allocation(booking=booking, reason=reason_clean, actor_id=actor_id)
    preserved_update = line.updated_at
    try:
        snapshot = release_booking(line, int(booking.booked_qty))
    except OperationsQuantityError as exc:
        raise BookingValidationError(str(exc)) from None
    line.updated_at = preserved_update
    now = utcnow()
    booking.status = "CANCELLED"
    booking.cancelled_by = actor_id
    booking.cancelled_at = now
    booking.cancellation_reason = reason_clean
    booking.updated_at = now
    context = _line_context(line)
    add_audit_event(
        module="operations",
        action="operations_booking_cancelled",
        summary=f"{booking.booking_ref} was cancelled; {booking.booked_qty:,} quantity released.",
        entity_type="operations_booking",
        entity_id=booking.id,
        reference=booking.booking_ref,
        metadata={**context, "booked_qty": int(booking.booked_qty), "reason": reason_clean, "remaining_after": int((tracking_before_cancel.bookable_qty if tracking_before_cancel is not None else 0) + int(booking.booked_qty))},
        actor_id=actor_id,
    )
    emit_permission_event(
        event_code="BOOKING_CANCELLED", permission_key="operations_booked_qty", capability="view",
        exclude_user_ids=(actor_id,),
        message=f"{booking.booking_ref} has been cancelled and applicable allocation has been released.",
        source_type="BOOKING", source_id=booking.id, target_action="BOOKING_DETAIL",
        event_key=f"booking-cancelled:{booking.id}", reference=booking.booking_ref,
    )
    return booking


def _deliver_single_booking_with_transfer_out(
    *,
    booking_id: int,
    actor_id: int,
    destination_type,
    destination_name,
    external_reference,
    transfer_date,
    remarks,
    lines: Iterable[dict],
    collective_bookings: tuple = (),
    _customer_delivery=None,
):
    _lock_booking_po_context(booking_id)
    booking = db.session.execute(
        select(OperationsBooking).where(OperationsBooking.id == int(booking_id)).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if booking is None:
        raise BookingValidationError("Booking not found.")
    from .stock_lifecycle import lifecycle
    lifecycle.guard_booking(booking)
    if booking.status == "DELIVERED":
        if booking.transfer_out_id is None or booking.transfer_out is None:
            raise BookingValidationError("This booking is already Delivered but its Transfer Out link is unavailable. Contact an administrator before retrying.")
        setattr(booking, "_delivery_already_completed", True)
        return booking, booking.transfer_out
    if booking.status != "AWAITING_DELIVERY":
        raise BookingValidationError("This booking is no longer awaiting delivery.")

    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    is_asn = db.session.get(ASNBooking, booking.booking_header_id) is not None if booking.booking_header_id else False
    line = _load_locked_line(booking.operations_entry_id, require_descriptive_fields=not is_asn)
    if int(line.item_id or 0) != int(booking.item_id):
        raise BookingValidationError("The Booking Item no longer matches the Operations line.")

    physical_qty = int(booking.physical_delivery_qty)
    active_allocations = _active_batch_allocations(booking.id, lock=True)
    transfer_lines = list(lines or [])
    fulfillment_groups: list[dict] = []

    if active_allocations:
        source_ids = sorted({
            int(row.inventory_allocation_id)
            for allocation in active_allocations
            for row in allocation.lines
        })
        from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import lock_inventory_receipts
        receipt_ids = db.session.scalars(select(InventoryReceiptLocation.receipt_id).where(InventoryReceiptLocation.id.in_(source_ids))).all()
        lock_inventory_receipts(receipt_ids)
        locked_ids = list(db.session.execute(
            select(InventoryReceiptLocation.id)
            .where(InventoryReceiptLocation.id.in_(source_ids))
            .order_by(InventoryReceiptLocation.id)
            .with_for_update()
        ).scalars()) if source_ids else []
        if set(locked_ids) != set(source_ids):
            raise BookingValidationError("Allocated Inventory source no longer exists.")

        source_rows = {
            int(row.id): row
            for row in db.session.execute(
                select(InventoryReceiptLocation)
                .where(InventoryReceiptLocation.id.in_(source_ids))
                .options(
                    joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse),
                    joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.item),
                    joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.stock_removal),
                )
            ).scalars().unique()
        } if source_ids else {}
        balances = inventory_location_balance_subquery("operations_delivery_physical_balances")
        physical = {
            int(row.allocation_id): int(row.remaining_qty or 0)
            for row in db.session.execute(
                select(balances.c.allocation_id, balances.c.remaining_qty).where(balances.c.allocation_id.in_(source_ids))
            )
        } if source_ids else {}

        seen_sources: set[int] = set()
        physical_total = 0
        for allocation in active_allocations:
            if booking.fulfillment_mode == 'NORMAL' and allocation.item_id != booking.item_id:
                raise BookingValidationError("The allocation no longer belongs to this booked PO item.")
            allocation_lines = list(allocation.lines)
            group_qty = int(allocation.allocated_qty or 0)
            if group_qty <= 0 or not allocation_lines:
                raise BookingValidationError("Active Batch Allocation is incomplete.")
            if sum(int(row.allocated_qty or 0) for row in allocation_lines) != group_qty:
                raise BookingValidationError("Active Batch Allocation lines no longer total that fulfillment Item Quantity.")
            group_transfer_lines: list[dict] = []
            for row in allocation_lines:
                source_id = int(row.inventory_allocation_id)
                if source_id in seen_sources:
                    raise BookingValidationError("The same allocated Inventory source is linked to more than one fulfillment Item.")
                seen_sources.add(source_id)
                source = source_rows.get(source_id)
                if source is None:
                    raise BookingValidationError("Allocated Inventory source no longer exists.")
                if int(source.receipt_id) != int(row.inventory_receipt_id) or int(source.location_id) != int(row.location_id):
                    raise BookingValidationError("Allocated Inventory lineage changed. No delivery was posted.")
                if booking.fulfillment_mode == "REPLACEMENT" and int(source.receipt.item_id) != int(allocation.item_id):
                    raise BookingValidationError("Allocated Batch no longer belongs to its physical fulfillment Item.")
                if source.receipt.stock_removal is not None or not source.receipt.item.is_active or not source.location.is_active:
                    raise BookingValidationError("Allocated stock is no longer active Inventory.")
                if source.receipt.stock_issue_status == STOCK_ISSUE_ACTIVE:
                    raise BookingValidationError(f"Batch {source.receipt.batch} is flagged with an active stock issue and cannot be delivered.")
                from SIERRA_HEALTHCARE.app.modules.inventory.eligibility import ensure_receipt_eligible
                ensure_receipt_eligible(source.receipt, source.location, error_type=BookingValidationError)
                if source.receipt.exp_date < business_today():
                    raise BookingValidationError(f"Batch {source.receipt.batch} is expired and cannot be delivered.")
                if physical.get(source_id, 0) < int(row.allocated_qty):
                    raise BookingValidationError("Allocated physical stock no longer covers this Booking. No delivery was posted.")
                group_transfer_lines.append({"allocation_id": source_id, "quantity": int(row.allocated_qty)})
            physical_total += group_qty
            fulfillment_groups.append({
                "allocation": allocation,
                "item_id": int(allocation.item_id),
                "quantity": group_qty,
                "lines": group_transfer_lines,
            })

        if physical_total < physical_qty and _customer_delivery is not None:
            # Preserve the already reserved positions and consume only the
            # validated missing physical selection in this same transaction.
            existing_totals = {int(r["allocation_id"]): int(r["quantity"]) for g in fulfillment_groups for r in g["lines"]}
            additions = defaultdict(list)
            for identity, quantity in _customer_delivery.stock.items():
                extra = int(quantity) - existing_totals.get(int(identity), 0)
                if extra < 0:
                    raise BookingValidationError("Existing stock allocations must be preserved.")
                if extra:
                    source = db.session.get(InventoryReceiptLocation, int(identity))
                    additions[int(source.receipt.item_id if booking.fulfillment_mode=='REPLACEMENT' else booking.item_id)].append({"allocation_id": int(identity), "quantity": extra})
            for item_id, extra_lines in additions.items():
                quantity = sum(r["quantity"] for r in extra_lines)
                fulfillment_groups.append({"allocation": None, "item_id": item_id, "quantity": quantity, "lines": extra_lines})
                physical_total += quantity
        if physical_total != physical_qty:
            raise BookingValidationError(
                f"Active physical fulfillment groups must total Actual Delivery Quantity exactly ({physical_qty:,}); currently {physical_total:,}."
            )

        original_item_id = int(booking.item_id)
        group_item_ids = {int(group["item_id"]) for group in fulfillment_groups}
        if _customer_delivery is None and not collective_bookings and original_item_id in group_item_ids and group_item_ids != {original_item_id}:
            raise BookingValidationError("A Booking cannot mix the Original Item with Replacement Items in one fulfillment line.")
        actual_replacement = booking.fulfillment_mode == "REPLACEMENT" if _customer_delivery is not None else any(int(group["item_id"]) != original_item_id for group in fulfillment_groups)
        if not actual_replacement and not collective_bookings:
            if (len(fulfillment_groups) != 1 and _customer_delivery is None) or sum(int(group["quantity"]) for group in fulfillment_groups) != int(booking.booked_qty):
                raise BookingValidationError("Normal fulfillment must use the original Item and equal the original booked business Quantity.")
        elif (actual_replacement or collective_bookings) and booking.fulfillment_mode != "REPLACEMENT":
            raise BookingValidationError("Replacement physical fulfillment is not marked as Replacement on this Booking.")

        # Release the holds only inside this transaction so the existing Transfer
        # Out engine can consume those exact sources. A later failure rolls back all.
        for group in fulfillment_groups:
            if group["allocation"] is not None:
                group["allocation"].status = "CONSUMED"
        db.session.flush()
        transfer_lines = ([{"allocation_id": identity, "quantity": quantity} for identity, quantity in sorted(_customer_delivery.stock.items())]
            if _customer_delivery is not None else [row for group in fulfillment_groups for row in group["lines"]])
        replacement_mode = actual_replacement
    else:
        if collective_bookings:
            raise BookingValidationError("The collective proposal has no active physical allocation. Cancel the group and create a corrected request.")
        # Legacy/manual Booked Qty path remains single-item and uses submitted stock.
        actual_item_id = int(booking.actual_delivery_item_id)
        replacement_mode = booking.fulfillment_mode == "REPLACEMENT"
        if replacement_mode:
            replacement_item = db.session.get(Item, actual_item_id)
            if replacement_item is None or not replacement_item.is_active:
                raise BookingValidationError("The Replacement Delivery Item is no longer active in Item Master.")
        fulfillment_groups = [{
            "allocation": None,
            "item_id": actual_item_id,
            "quantity": physical_qty,
            "lines": list(transfer_lines),
        }]
        if _customer_delivery is not None:
            missing_groups = defaultdict(list)
            for identity, quantity in _customer_delivery.stock.items():
                source = db.session.get(InventoryReceiptLocation, int(identity))
                missing_groups[int(source.receipt.item_id if booking.fulfillment_mode=='REPLACEMENT' else booking.item_id)].append({"allocation_id": int(identity), "quantity": int(quantity)})
            fulfillment_groups = [{"allocation": None, "item_id": item_id,
                "quantity": sum(row["quantity"] for row in stock_lines), "lines": stock_lines}
                for item_id, stock_lines in sorted(missing_groups.items())]

    replacement_pairs = None
    if replacement_mode and not collective_bookings and _customer_delivery is None:
        replacement_pairs = [
            {
                "original_item_id": int(booking.item_id),
                "original_business_qty": int(booking.booked_qty),
                "replacement_item_id": int(group["item_id"]),
                "replacement_physical_qty": int(group["quantity"]),
                "allocations": [
                    {"allocation_id": int(row["allocation_id"]), "quantity": int(row["quantity"])}
                    for row in group["lines"]
                ],
            }
            for group in fulfillment_groups
        ]

    tracking_before_delivery = tracking_quantity_snapshots_by_line_ids([line.id]).get(int(line.id))
    preserved_update = line.updated_at
    try:
        transfer = confirm_transfer_out(
            actor_id=actor_id,
            destination_type=destination_type,
            destination_name=destination_name,
            external_reference=external_reference or booking.booking_ref,
            transfer_date=transfer_date or business_today().isoformat(),
            remarks=remarks or f"Operations delivery for {booking.booking_ref}",
            lines=transfer_lines,
            replacement_mode=replacement_mode and not collective_bookings and _customer_delivery is None,
            original_lines=None,
            replacement_pairs=replacement_pairs,
            commit=False,
            source_type="Customer Delivery" if _customer_delivery is not None else "Internal Transfer",
            source_record_id=booking.id,
            _customer_delivery=_customer_delivery,
        )
    except TransferOutValidationError as exc:
        raise BookingValidationError(str(exc)) from None

    if _customer_delivery is not None:
        transfer.replacement_mode = any(g["method"] == "REPLACEMENT" for g in _customer_delivery.groups)
    if collective_bookings and _customer_delivery is None:
        from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOutReplacementOriginalLine
        # One original coverage record per canonical booking, no guessed
        # Original->Replacement ratio and no duplication per physical item.
        transfer.replacement_mode = True
        for member in collective_bookings:
            transfer.replacement_original_lines.append(TransferOutReplacementOriginalLine(
                item_id=member.item_id, reference_qty=member.booked_qty,
                operations_order_line_id=member.operations_entry_id, operations_booking_id=member.id))

    if int(transfer.total_quantity) != physical_qty:
        raise BookingValidationError(
            f"Transfer Out quantity must equal the Actual Delivery Quantity exactly ({physical_qty:,})."
        )
    # Compare physical splits by their permanent position. The immutable
    # allocation-to-receipt link continues to authorize an old reservation
    # after a name change. Fresh quantities must still qualify today.
    from collections import Counter
    from ..items.stock_match import expand
    expected, posted = Counter(), Counter()
    if active_allocations:
        for group in fulfillment_groups:
            for part in group["lines"]:
                expected[int(part["allocation_id"])] += int(part["quantity"])
    for transfer_line in transfer.lines:
        posted[int(transfer_line.inventory_receipt_location_id)] += int(transfer_line.quantity)
    if active_allocations and expected != posted:
        raise BookingValidationError("Transfer Out stock does not match the selected physical positions.")
    if not active_allocations and _customer_delivery is None:
        allowed = {actual_item_id} if replacement_mode else expand([actual_item_id], lock=True)
        if any(int(t.item_id) not in allowed for t in transfer.lines):
            raise BookingValidationError("A selected stock source does not match the booked product and unit.")

    if _customer_delivery is not None:
        # Missing stock is recorded in the established allocation history only
        # when its canonical Transfer Out succeeds. It never creates a draft or
        # a competing reservation, and existing allocations remain unchanged.
        for group in fulfillment_groups:
            if group["allocation"] is not None:
                continue
            allocation = OperationsBatchAllocation(allocation_ref=next_reference("OBA"),
                operations_entry_id=booking.operations_entry_id, item_id=group["item_id"],
                allocated_qty=group["quantity"], status="CONSUMED", created_by=actor_id,
                consumed_transfer_out_id=transfer.id)
            booking.batch_allocations.append(allocation)
            db.session.add(allocation)
            db.session.flush()
            for selected in group["lines"]:
                source = db.session.get(InventoryReceiptLocation, int(selected["allocation_id"]))
                allocation.lines.append(OperationsBatchAllocationLine(inventory_receipt_id=source.receipt_id,
                    inventory_allocation_id=source.id, location_id=source.location_id,
                    allocated_qty=int(selected["quantity"])))
            group["allocation"] = allocation
        db.session.flush()

    try:
        snapshot = apply_delivery_quantity(line, int(booking.booked_qty))
    except OperationsQuantityError as exc:
        raise BookingValidationError(str(exc)) from None
    line.updated_at = preserved_update
    now = utcnow()
    booking.status = "DELIVERED"
    booking.transfer_out_id = transfer.id
    lifecycle.bind_delivery(booking, transfer)
    booking.delivered_by = actor_id
    booking.delivered_at = now
    booking.updated_at = now
    context = _line_context(line)

    consumed_refs: list[str] = []
    for group in fulfillment_groups:
        allocation = group.get("allocation")
        if allocation is None:
            continue
        allocation.consumed_transfer_out_id = transfer.id
        consumed_refs.append(allocation.allocation_ref)
        add_audit_event(
            module="operations",
            action="operations_batch_allocation_consumed",
            summary=f"{allocation.allocation_ref} consumed by {transfer.transfer_ref}.",
            entity_type="operations_batch_allocation",
            entity_id=allocation.id,
            reference=allocation.allocation_ref,
            metadata={
                "booking_id": int(booking.id), "booking_ref": booking.booking_ref,
                "transfer_out_id": int(transfer.id), "transfer_ref": transfer.transfer_ref,
                "item_id": int(allocation.item_id), "qty": int(allocation.allocated_qty),
            },
            actor_id=actor_id,
        )
    add_audit_event(
        module="operations",
        action="operations_booking_delivered",
        summary=f"{booking.booking_ref} delivered through {transfer.transfer_ref}; {physical_qty:,} physical quantity transferred out and {booking.booked_qty:,} original PO quantity delivered.",
        entity_type="operations_booking",
        entity_id=booking.id,
        reference=booking.booking_ref,
        metadata={
            **context,
            "booked_qty": int(booking.booked_qty),
            "actual_fulfillment_qty": physical_qty,
            "transfer_out_id": int(transfer.id),
            "transfer_ref": transfer.transfer_ref,
            "allocation_refs": consumed_refs,
            "fulfillments": [
                {"item_id": int(group["item_id"]), "physical_qty": int(group["quantity"])}
                for group in fulfillment_groups
            ],
            "remaining_after": int((tracking_before_delivery.bookable_qty if tracking_before_delivery is not None else 0) + int(booking.booked_qty)),
        },
        actor_id=actor_id,
    )
    db.session.flush()
    emit_permission_event(
        event_code="BOOKING_DELIVERED", permission_key="operations_booked_qty", capability="view",
        exclude_user_ids=(actor_id,), message=f"{booking.booking_ref} has been confirmed delivered through {transfer.transfer_ref}.",
        source_type="BOOKING", source_id=booking.id, target_action="BOOKING_DETAIL",
        event_key=f"booking-delivered:{booking.id}", reference=booking.booking_ref,
    )
    return booking, transfer

def ensure_manual_quantity_edit_allowed(line: OperationsOrderLine, new_quantity: int) -> None:
    tracking = tracking_quantity_snapshots_by_line_ids([line.id]).get(int(line.id))
    if tracking is None:
        raise BookingValidationError("Current Operations quantities could not be resolved.")
    consumed = int(tracking.invoiced_qty) + int(tracking.booked_qty) + int(tracking.on_hold_qty) + int(tracking.doe_qty)
    if int(new_quantity) < consumed:
        raise BookingValidationError(
            f"Quantity cannot be below Effective Invoiced + DOE + Active Booked + Active On Hold ({consumed:,})."
        )


def _locked_booking_group(booking_id: int, actor_id: int):
    """Serialize all actions on a collective group through its existing header.

    This is not a reservation on reads. It runs only for mutation services.
    Authorization is rechecked for every original, not merely the clicked row.
    """
    _lock_booking_po_context(booking_id)
    identity = db.session.execute(select(OperationsBooking.booking_header_id,
        OperationsBooking.fulfillment_owner_booking_id).where(OperationsBooking.id == int(booking_id))).one_or_none()
    if identity is None:
        raise BookingValidationError('Booking not found.')
    if identity.booking_header_id is not None:
        locked_header = db.session.execute(select(OperationsBookingHeader.id).where(
            OperationsBookingHeader.id == identity.booking_header_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        if locked_header is None:
            raise BookingValidationError('The Booking header is unavailable.')
    owner_id = int(identity.fulfillment_owner_booking_id or booking_id)
    rows = list(db.session.scalars(select(OperationsBooking).where(
        (OperationsBooking.id == owner_id) | (OperationsBooking.fulfillment_owner_booking_id == owner_id)
    ).order_by(OperationsBooking.id).with_for_update().execution_options(populate_existing=True)))
    by_id = {int(row.id): row for row in rows}
    requested, owner = by_id.get(int(booking_id)), by_id.get(owner_id)
    if requested is None or owner is None or owner.fulfillment_owner_booking_id is not None:
        raise BookingValidationError('Collective Booking lineage is invalid.')
    group = owner.replacement_group
    collective = group is not None and group.mapping_mode == 'COLLECTIVE'
    if len(rows) > 1 and not collective:
        raise BookingValidationError('Booking group has no collective proposal lineage.')
    if any(row.booking_header_id != owner.booking_header_id or row.replacement_group_id != owner.replacement_group_id for row in rows):
        raise BookingValidationError('Collective Bookings must belong to the same PO proposal.')
    actor = db.session.get(User, actor_id)
    if actor is None or not actor.is_active or actor.access_status != 'ACTIVE':
        raise BookingValidationError('Your account is not authorized to change this Booking.')
    entry_ids = sorted({int(row.operations_entry_id) for row in rows})
    entries = {int(row.id): row for row in db.session.scalars(select(OperationsOrderLine)
        .where(OperationsOrderLine.id.in_(entry_ids)).order_by(OperationsOrderLine.id).with_for_update().execution_options(populate_existing=True))}
    if len(entries) != len(entry_ids):
        raise BookingValidationError('One or more original PO lines are unavailable.')
    for row in rows:
        row.operations_entry = entries[int(row.operations_entry_id)]
        if not can_access_operations_line(actor, row.operations_entry):
            raise BookingValidationError('You must have authorized access to every original line in this collective proposal.')
    from .stock_lifecycle import lifecycle
    for row in rows:
        lifecycle.guard_booking(row)
    return requested, owner, tuple(rows), collective


def cancel_booking(*, booking_id: int, reason, actor_id: int) -> OperationsBooking:
    _lock_booking_po_context(booking_id)
    from SIERRA_HEALTHCARE.app.modules.asn_booking.services import guard_booking_action
    candidate = db.session.get(OperationsBooking, int(booking_id))
    if candidate is not None:guard_booking_action(candidate, db.session.get(User, actor_id), 'cancel')
    reason_clean = _remarks(reason, label='Cancellation Reason')
    requested, owner, members, collective = _locked_booking_group(booking_id, actor_id)
    if not collective:
        return _cancel_single_booking(booking_id=booking_id, reason=reason_clean, actor_id=actor_id)
    if all(row.status == 'CANCELLED' for row in members):
        return requested
    if any(row.status != 'AWAITING_DELIVERY' for row in members):
        raise BookingValidationError('The collective group is no longer entirely awaiting delivery; no cancellation was posted.')
    for member in members:
        _cancel_single_booking(booking_id=member.id, reason=reason_clean, actor_id=actor_id)
    add_audit_event(module='operations', action='collective_booking_cancelled',
        summary=f'{owner.booking_ref}: collective proposal cancelled atomically.',
        entity_type='operations_booking', entity_id=owner.id, actor_id=actor_id,
        reference=owner.booking_ref, metadata={'booking_ids':[row.id for row in members], 'reason':reason_clean})
    db.session.flush()
    return requested


def deliver_booking_with_transfer_out(*, booking_id: int, actor_id: int, destination_type,
        destination_name, external_reference, transfer_date, remarks, lines: Iterable[dict], _customer_delivery=None):
    _lock_booking_po_context(booking_id)
    if _customer_delivery is None:
        raise BookingValidationError("Select an Invoice or Delivery Note through Customer Delivery before confirming this Booking.")
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    from SIERRA_HEALTHCARE.app.modules.asn_booking.services import guard_booking_action, sync_delivery
    candidate = db.session.get(OperationsBooking, int(booking_id))
    asn = db.session.scalar(select(ASNBooking).where(ASNBooking.id == candidate.booking_header_id).with_for_update().execution_options(populate_existing=True)) if candidate else None
    actor = db.session.get(User, actor_id)
    if asn is not None:guard_booking_action(candidate, actor, 'deliver',prepared_delivery=_customer_delivery)
    requested, owner, members, collective = _locked_booking_group(booking_id, actor_id)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.timing import validate_booking_delivery_window
    validate_booking_delivery_window(bookings=members,error_type=BookingValidationError)
    if collective and any(row.status != owner.status for row in members):
        raise BookingValidationError('Collective group states differ; no physical stock was moved.')
    from .booking_issuance import deliver_validated_booking
    transfer = deliver_validated_booking(owner, members, _customer_delivery, actor_id=actor_id,
        destination_type=destination_type, destination_name=destination_name,
        external_reference=external_reference, transfer_date=transfer_date, remarks=remarks)
    return requested, transfer
