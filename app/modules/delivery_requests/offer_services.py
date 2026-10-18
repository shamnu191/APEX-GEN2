from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectinload

from app.core.audit import add_audit_event
from app.core.references import next_reference, reserve_references
from app.core.timezone import business_today, utcnow
from app.extensions import db
from app.modules.notifications.services import emit_event, emit_permission_event
from app.modules.delivery_requests.models import (
    DELIVERY_REQUEST_ACCEPTED,
    DELIVERY_REQUEST_CANCELLED,
    DELIVERY_REQUEST_AWAITING_RESPONSE,
    DELIVERY_REQUEST_EXPIRED,
    DELIVERY_REQUEST_PENDING,
    DELIVERY_REQUEST_PENDING_WAREHOUSE,
    DELIVERY_REQUEST_REJECTED,
    DELIVERY_REQUEST_UNABLE_TO_SUPPLY,
    OFFER_STATUS_ACCEPTED,
    OFFER_STATUS_CANCELLED,
    OFFER_STATUS_CONVERTED,
    OFFER_STATUS_AWAITING_RESPONSE,
    OFFER_STATUS_EXPIRED,
    OFFER_STATUS_REJECTED,
    OFFER_STATUS_UNABLE_TO_SUPPLY,
    OFFER_LINE_STOCK_PROPOSED,
    OFFER_LINE_UNABLE_TO_SUPPLY,
    REQUEST_MODE_ORIGINAL_ONLY,
    REQUEST_MODE_REPLACEMENT_ALLOWED,
    REQUEST_TYPE_PRIVATE,
    DeliveryRequest,
    DeliveryRequestLine,
    DeliveryRequestOffer,
    DeliveryRequestOfferAllocationLine,
    DeliveryRequestOfferLine,
)
from app.modules.inventory.balances import inventory_location_balance_subquery
from app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_CLEAR
from app.modules.items.models import Item
from app.modules.operations.booking_quantities import OperationsQuantityError, canonical_quantities, sync_operations_quantities
from app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from app.modules.transfer_out.services import confirm_transfer_out
from app.modules.operations.models import (
    OperationsBatchAllocation, OperationsBatchAllocationLine, OperationsBooking, OperationsBookingHeader, OperationsOrderLine,
)


class DeliveryRequestOfferError(ValueError):
    pass


def _positive_int(value, label: str) -> int:
    try:
        parsed = int(str(value or "").strip())
    except (TypeError, ValueError):
        raise DeliveryRequestOfferError(f"{label} must be a positive whole number.") from None
    if parsed <= 0:
        raise DeliveryRequestOfferError(f"{label} must be a positive whole number.")
    return parsed


def _first_present(*values):
    """Return the first explicitly supplied value, preserving numeric zero for validation."""
    for value in values:
        if value is not None and str(value).strip() != "":
            return value
    return None


def _parse_allocation_lines(values) -> list[tuple[int, int]]:
    if not isinstance(values, list) or not values:
        raise DeliveryRequestOfferError("Select at least one Batch / Location source for every proposed Line.")
    parsed: dict[int, int] = {}
    for row in values:
        if not isinstance(row, dict):
            raise DeliveryRequestOfferError("Stock selection is invalid. Refresh and select the stock again.")
        source_id = _positive_int(row.get("allocation_id"), "Inventory source")
        qty = _positive_int(row.get("quantity"), "Stock Qty")
        if source_id in parsed:
            raise DeliveryRequestOfferError("Select each exact Batch / Location source only once per request Line.")
        parsed[source_id] = qty
    return sorted(parsed.items())


def _normalize_offer_payload(payload: dict, valid_request_line_ids: set[int], *, is_private: bool = False) -> list[dict]:
    """Normalize one explicit Warehouse decision for every requested Line.

    A STOCK_PROPOSED row owns one original/business PO quantity and one or more
    physical fulfillment groups. Each group has one Item, its own physical Qty,
    and exact Batch/Location allocations. Existing allocation child rows remain
    the persisted physical truth; no duplicate replacement table is introduced.
    """
    raw_lines = payload.get("lines") if isinstance(payload, dict) else None
    if not isinstance(raw_lines, list) or not raw_lines:
        raise DeliveryRequestOfferError("Every requested Line must have a Warehouse response decision.")

    normalized: list[dict] = []
    seen: set[int] = set()
    for index, row in enumerate(raw_lines, start=1):
        if not isinstance(row, dict):
            raise DeliveryRequestOfferError(f"Response Line {index} is invalid.")
        request_line_id = _positive_int(row.get("request_line_id"), f"Response Line {index}")
        if request_line_id in seen:
            raise DeliveryRequestOfferError("Each Delivery Request Line may appear only once in the Warehouse response.")
        seen.add(request_line_id)
        if request_line_id not in valid_request_line_ids:
            raise DeliveryRequestOfferError("One or more response Lines do not belong to this Delivery Request.")

        disposition = str(row.get("disposition") or OFFER_LINE_STOCK_PROPOSED).strip().upper()
        if disposition == OFFER_LINE_UNABLE_TO_SUPPLY:
            remark = str(row.get("unable_remark") or "").strip()
            if not remark:
                raise DeliveryRequestOfferError(f"Response Line {index}: Unable to Supply Remark is required.")
            if len(remark) > 2000:
                raise DeliveryRequestOfferError(f"Response Line {index}: Unable to Supply Remark must be 2,000 characters or fewer.")
            normalized.append({
                "request_line_id": request_line_id,
                "disposition": OFFER_LINE_UNABLE_TO_SUPPLY,
                "actual_item_id": None,
                "original_qty_consumed": 0,
                "actual_fulfillment_qty": 0,
                "proposed_qty": 0,
                "fulfillments": [],
                "allocations": [],
                "unable_remark": remark,
            })
            continue
        if disposition != OFFER_LINE_STOCK_PROPOSED:
            raise DeliveryRequestOfferError(f"Response Line {index}: Warehouse response decision is invalid.")

        original_qty_consumed = None if is_private else _positive_int(
            _first_present(row.get("original_qty_consumed"), row.get("proposed_qty")),
            f"Response Line {index} Original PO Qty to Consume",
        )

        raw_fulfillments = row.get("fulfillments")
        fulfillments: list[dict] = []
        if isinstance(raw_fulfillments, list) and raw_fulfillments:
            seen_items: set[int] = set()
            seen_sources: set[int] = set()
            for child_index, child in enumerate(raw_fulfillments, start=1):
                if not isinstance(child, dict):
                    raise DeliveryRequestOfferError(f"Response Line {index}, Fulfillment {child_index} is invalid.")
                item_id = _positive_int(
                    _first_present(child.get("item_id"), child.get("actual_item_id")),
                    f"Response Line {index}, Fulfillment {child_index} Item",
                )
                if item_id in seen_items:
                    raise DeliveryRequestOfferError(
                        f"Response Line {index}: the same Actual Item cannot be added twice. Combine its quantity into one fulfillment child."
                    )
                seen_items.add(item_id)
                physical_qty = _positive_int(
                    _first_present(child.get("physical_qty"), child.get("actual_fulfillment_qty"), child.get("replacement_qty")),
                    f"Response Line {index}, Fulfillment {child_index} Qty",
                )
                allocations = _parse_allocation_lines(child.get("allocations"))
                for source_id, _qty in allocations:
                    if source_id in seen_sources:
                        raise DeliveryRequestOfferError(
                            f"Response Line {index}: the same Batch / Location source cannot be used by two fulfillment children."
                        )
                    seen_sources.add(source_id)
                allocated_qty = sum(qty for _source_id, qty in allocations)
                if allocated_qty != physical_qty:
                    raise DeliveryRequestOfferError(
                        f"Response Line {index}, Fulfillment {child_index}: selected Batch / Location Qty must total exactly {physical_qty:,}."
                    )
                fulfillments.append({
                    "item_id": item_id,
                    "physical_qty": physical_qty,
                    "allocations": allocations,
                })
        else:
            # Backward-compatible single-item payload used by older browsers/tests.
            actual_item_id = _positive_int(row.get("actual_item_id"), f"Response Line {index} Actual Delivery Item")
            physical_raw = row.get("actual_fulfillment_qty")
            if physical_raw in (None, ""):
                legacy_physical = row.get("replacement_delivery_qty")
                physical_raw = legacy_physical if legacy_physical not in (None, "") else original_qty_consumed
            actual_fulfillment_qty = _positive_int(physical_raw, f"Response Line {index} Actual Delivery Qty")
            allocations = _parse_allocation_lines(row.get("allocations"))
            allocated_qty = sum(qty for _source_id, qty in allocations)
            if allocated_qty != actual_fulfillment_qty:
                raise DeliveryRequestOfferError(
                    f"Response Line {index}: selected Batch / Location Qty must total Actual Delivery Qty {actual_fulfillment_qty:,}."
                )
            fulfillments.append({
                "item_id": actual_item_id,
                "physical_qty": actual_fulfillment_qty,
                "allocations": allocations,
            })

        actual_fulfillment_qty = sum(int(child["physical_qty"]) for child in fulfillments)
        if is_private:
            # PRIVATE/CASH has no sales-side fulfillment mode or separate PO business quantity.
            # The covered request quantity is the exact physical quantity proposed by Warehouse.
            original_qty_consumed = actual_fulfillment_qty
        flat_allocations = [allocation for child in fulfillments for allocation in child["allocations"]]
        shortcut_item_id = int(fulfillments[0]["item_id"]) if len(fulfillments) == 1 else None
        normalized.append({
            "request_line_id": request_line_id,
            "disposition": OFFER_LINE_STOCK_PROPOSED,
            "actual_item_id": shortcut_item_id,
            "original_qty_consumed": original_qty_consumed,
            "actual_fulfillment_qty": actual_fulfillment_qty,
            "proposed_qty": original_qty_consumed,
            "fulfillments": fulfillments,
            "allocations": flat_allocations,
            "unable_remark": None,
        })

    missing = valid_request_line_ids - seen
    if missing:
        raise DeliveryRequestOfferError("Every requested Line must be either Stock Proposed or Unable to Supply.")
    return normalized


def _load_request_lines_locked(request_id: int) -> tuple[DeliveryRequest, list[DeliveryRequestLine]]:
    request_row = db.session.execute(
        select(DeliveryRequest).where(DeliveryRequest.id == int(request_id)).with_for_update()
    ).scalar_one_or_none()
    if request_row is None:
        raise DeliveryRequestOfferError("Delivery Request not found.")
    lines = list(db.session.execute(
        select(DeliveryRequestLine)
        .where(DeliveryRequestLine.delivery_request_id == request_row.id)
        .order_by(DeliveryRequestLine.id.asc())
        .with_for_update()
    ).scalars())
    if not lines:
        raise DeliveryRequestOfferError("Delivery Request has no request Lines.")
    if request_row.request_type == REQUEST_TYPE_PRIVATE:
        item_ids = sorted({int(row.item_id) for row in lines})
        active_items = {int(row.id): row for row in db.session.execute(
            select(Item).where(Item.id.in_(item_ids), Item.is_active.is_(True)).order_by(Item.id.asc()).with_for_update(of=Item)
        ).scalars()}
        if set(active_items) != set(item_ids):
            raise DeliveryRequestOfferError("One or more requested Private Items are missing or inactive.")
        for line in lines:
            if line.operations_entry_id is not None or line.source_order_line_id is not None:
                raise DeliveryRequestOfferError("Private Delivery Request lineage is invalid; PO/Operations links must be empty.")
            line.item = active_items[int(line.item_id)]
        return request_row, lines
    entry_ids = sorted({int(row.operations_entry_id) for row in lines if row.operations_entry_id})
    entries = {
        int(row.id): row
        for row in db.session.execute(
            select(OperationsOrderLine)
            .where(OperationsOrderLine.id.in_(entry_ids), OperationsOrderLine.is_active.is_(True))
            .options(joinedload(OperationsOrderLine.item), joinedload(OperationsOrderLine.order))
            .order_by(OperationsOrderLine.id.asc())
            .with_for_update(of=OperationsOrderLine)
        ).scalars().unique()
    }
    for line in lines:
        if line.operations_entry_id is None or int(line.operations_entry_id) not in entries:
            raise DeliveryRequestOfferError("One or more source Operations Lines are missing or inactive.")
        line.operations_entry = entries[int(line.operations_entry_id)]
    return request_row, lines


def _is_exact_match_offer(*, request_lines: list[DeliveryRequestLine], offer: DeliveryRequestOffer) -> bool:
    """True only when every persisted Warehouse line is exact normal fulfillment."""
    request_by_id = {int(row.id): row for row in request_lines}
    offer_lines = list(offer.lines)
    if not request_by_id or len(offer_lines) != len(request_by_id):
        return False
    seen: set[int] = set()
    for offer_line in offer_lines:
        if offer_line.disposition != OFFER_LINE_STOCK_PROPOSED:
            return False
        request_line_id = int(offer_line.delivery_request_line_id)
        request_line = request_by_id.get(request_line_id)
        if request_line is None or request_line_id in seen:
            return False
        seen.add(request_line_id)
        groups = offer_line.fulfillment_groups
        business_qty = int(offer_line.original_qty_consumed or offer_line.proposed_qty or 0)
        if len(groups) != 1:
            return False
        if int(groups[0]["item_id"]) != int(request_line.item_id):
            return False
        if int(groups[0]["quantity"]) != business_qty:
            return False
        if business_qty != int(request_line.requested_qty or 0):
            return False
    return seen == set(request_by_id)


def create_warehouse_offer(*, request_id: int, payload: dict, actor_id: int) -> DeliveryRequestOffer:
    """Atomically save Warehouse fulfillment and create business-quantity holds."""
    request_row, request_lines = _load_request_lines_locked(request_id)
    if request_row.status not in {DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE}:
        raise DeliveryRequestOfferError("Only a Delivery Request pending Warehouse review can receive a Warehouse response.")
    existing = db.session.execute(
        select(DeliveryRequestOffer).where(DeliveryRequestOffer.delivery_request_id == request_row.id).with_for_update()
    ).scalar_one_or_none()
    if existing is not None:
        raise DeliveryRequestOfferError("This Delivery Request already has Warehouse response history.")

    by_id = {int(row.id): row for row in request_lines}
    normalized = _normalize_offer_payload(payload, set(by_id), is_private=request_row.request_type == REQUEST_TYPE_PRIVATE)
    warehouse_reply_remarks = str((payload or {}).get("warehouse_reply_remarks") or "").strip() or None
    if warehouse_reply_remarks and len(warehouse_reply_remarks) > 4000:
        raise DeliveryRequestOfferError("Warehouse Reply Remarks must be 4,000 characters or fewer.")
    stock_rows = [row for row in normalized if row["disposition"] == OFFER_LINE_STOCK_PROPOSED]
    unable_rows = [row for row in normalized if row["disposition"] == OFFER_LINE_UNABLE_TO_SUPPLY]

    item_ids = {
        int(child["item_id"])
        for row in stock_rows
        for child in row["fulfillments"]
    }
    items = {
        int(item.id): item
        for item in db.session.execute(
            select(Item).where(Item.id.in_(sorted(item_ids)), Item.is_active.is_(True))
        ).scalars()
    } if item_ids else {}
    if set(items) != item_ids:
        raise DeliveryRequestOfferError("One or more proposed actual Items are no longer active in Item Master.")

    requested_sources = sorted({
        source_id
        for row in stock_rows
        for child in row["fulfillments"]
        for source_id, _qty in child["allocations"]
    })
    locked_source_ids = list(db.session.execute(
        select(InventoryReceiptLocation.id)
        .where(InventoryReceiptLocation.id.in_(requested_sources))
        .order_by(InventoryReceiptLocation.id.asc())
        .with_for_update()
    ).scalars()) if requested_sources else []
    if set(locked_source_ids) != set(requested_sources):
        raise DeliveryRequestOfferError("One or more selected Inventory sources no longer exist.")
    sources = {
        int(row.id): row
        for row in db.session.execute(
            select(InventoryReceiptLocation)
            .where(InventoryReceiptLocation.id.in_(requested_sources))
            .options(
                joinedload(InventoryReceiptLocation.location),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.item),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.stock_removal),
            )
        ).scalars().unique()
    } if requested_sources else {}
    balances = inventory_location_balance_subquery("dr_offer_current_balances")
    available = {
        int(row.allocation_id): int(row.available_qty or 0)
        for row in db.session.execute(
            select(balances.c.allocation_id, balances.c.available_qty)
            .where(balances.c.allocation_id.in_(requested_sources))
        )
    } if requested_sources else {}

    source_use_totals: dict[int, int] = defaultdict(int)
    audit_lines: list[dict] = []
    hold_by_entry: dict[int, int] = defaultdict(int)
    offer_entry_ids = [int(row.operations_entry.id) for row in request_lines if row.operations_entry is not None]
    tracking_map = tracking_quantity_snapshots_by_line_ids(offer_entry_ids)
    for row in normalized:
        request_line = by_id[row["request_line_id"]]
        op_line = request_line.operations_entry
        line_label = (f"Line {op_line.line_number}" if op_line is not None else f"Private Item {request_line.item.item_code}")
        if row["disposition"] == OFFER_LINE_UNABLE_TO_SUPPLY:
            audit_lines.append({
                "delivery_request_line_id": int(request_line.id),
                "operations_entry_id": int(op_line.id) if op_line is not None else None,
                "ordered_item_id": int(request_line.item_id),
                "disposition": OFFER_LINE_UNABLE_TO_SUPPLY,
                "unable_remark": row["unable_remark"],
            })
            continue

        business_qty = int(row["original_qty_consumed"])
        fulfillments = list(row["fulfillments"])
        is_private = request_row.request_type == REQUEST_TYPE_PRIVATE
        if not is_private and request_row.request_mode not in {REQUEST_MODE_ORIGINAL_ONLY, REQUEST_MODE_REPLACEMENT_ALLOWED}:
            raise DeliveryRequestOfferError("Delivery Request Mode is invalid. Refresh and try again.")
        if business_qty <= 0 or business_qty > int(request_line.requested_qty):
            label = "Requested Qty Fulfilled" if is_private else "Original PO Qty to Consume"
            raise DeliveryRequestOfferError(
                f"{line_label}: {label} must be greater than zero and cannot exceed Requested Qty {int(request_line.requested_qty):,}."
            )
        if not is_private:
            tracking = tracking_map.get(int(op_line.id))
            remaining = int(tracking.remaining_qty if tracking is not None else int(op_line.quantity or 0))
            if business_qty > remaining:
                raise DeliveryRequestOfferError(
                    f"{line_label}: current Operations Remaining Qty no longer covers Original PO Qty to Consume {business_qty:,}."
                )

        original_item_id = int(request_line.item_id)
        fulfillment_item_ids = {int(child["item_id"]) for child in fulfillments}
        has_replacement = any(item_id != original_item_id for item_id in fulfillment_item_ids)
        has_original = original_item_id in fulfillment_item_ids
        if not is_private and request_row.request_mode == REQUEST_MODE_ORIGINAL_ONLY:
            if len(fulfillments) != 1 or fulfillment_item_ids != {original_item_id}:
                raise DeliveryRequestOfferError(
                    f"{line_label}: Request Mode is Original Item Only; Warehouse cannot substitute another Item."
                )
        elif has_replacement and has_original:
            raise DeliveryRequestOfferError(
                f"{line_label}: choose either the Original Item or Replacement Item(s), not a mixture of both."
            )

        if not has_replacement:
            if len(fulfillments) != 1 or int(fulfillments[0]["item_id"]) != original_item_id:
                raise DeliveryRequestOfferError(f"{line_label}: Original fulfillment must use the requested Item only.")
            if int(fulfillments[0]["physical_qty"]) != business_qty:
                raise DeliveryRequestOfferError(
                    f"{line_label}: Original Item response quantity must equal Requested Qty covered {business_qty:,}."
                )
        elif not is_private and request_row.request_mode != REQUEST_MODE_REPLACEMENT_ALLOWED:
            raise DeliveryRequestOfferError(f"{line_label}: Replacement Item is not allowed for this request.")
        if is_private and sum(int(child["physical_qty"]) for child in fulfillments) != business_qty:
            raise DeliveryRequestOfferError(f"{line_label}: Private / Cash physical stock Qty must equal the fulfilled request Qty.")

        fulfillment_audit: list[dict] = []
        for child in fulfillments:
            item_id = int(child["item_id"])
            physical_qty = int(child["physical_qty"])
            allocation_total = sum(int(qty) for _source_id, qty in child["allocations"])
            if allocation_total != physical_qty:
                raise DeliveryRequestOfferError(
                    f"{line_label}: selected stock for {items[item_id].item_code} must total exactly {physical_qty:,}."
                )
            child_allocations = []
            for source_id, qty in child["allocations"]:
                source = sources[source_id]
                receipt = source.receipt
                if int(receipt.item_id) != item_id:
                    raise DeliveryRequestOfferError(
                        f"{line_label}: every selected Batch must belong to its selected Actual Item."
                    )
                if receipt.stock_removal is not None or not receipt.item.is_active or not source.location.is_active:
                    raise DeliveryRequestOfferError("One or more selected Inventory Item/Location records are no longer active.")
                if receipt.exp_date < business_today():
                    raise DeliveryRequestOfferError(f"Batch {receipt.batch} is expired and cannot be proposed.")
                source_use_totals[source_id] += int(qty)
                if source_use_totals[source_id] > max(0, int(available.get(source_id, 0))):
                    raise DeliveryRequestOfferError(
                        f"{source.location.display_name} no longer has enough Available stock for Batch {receipt.batch}."
                    )
                child_allocations.append({"inventory_allocation_id": int(source_id), "qty": int(qty)})
            fulfillment_audit.append({
                "actual_item_id": item_id,
                "actual_item_code": items[item_id].item_code,
                "actual_item_name": items[item_id].item_name,
                "physical_qty": physical_qty,
                "replacement": item_id != original_item_id,
                "allocations": child_allocations,
            })

        # Only PO Delivery participates in Operations On Hold. PRIVATE reserves
        # physical Inventory through the existing Offer allocation rows only.
        if op_line is not None:
            hold_by_entry[int(op_line.id)] += business_qty
        audit_lines.append({
            "delivery_request_line_id": int(request_line.id),
            "operations_entry_id": int(op_line.id) if op_line is not None else None,
            "ordered_item_id": original_item_id,
            "disposition": OFFER_LINE_STOCK_PROPOSED,
            "requested_qty": int(request_line.requested_qty),
            "original_qty_consumed": business_qty,
            "actual_fulfillment_qty": int(row["actual_fulfillment_qty"]),
            "replacement": has_replacement,
            "fulfillments": fulfillment_audit,
        })

    now = utcnow()
    has_stock = bool(stock_rows)
    offer = DeliveryRequestOffer(
        offer_ref=next_reference("DRO"),
        delivery_request_id=int(request_row.id),
        status=OFFER_STATUS_AWAITING_RESPONSE if has_stock else OFFER_STATUS_UNABLE_TO_SUPPLY,
        created_by_user_id=int(actor_id),
        response_at=now,
        expires_at=(now + timedelta(days=3)) if has_stock else None,
        warehouse_reply_remarks=warehouse_reply_remarks,
        created_at=now,
        updated_at=now,
    )
    db.session.add(offer)
    db.session.flush()

    for row in normalized:
        request_line = by_id[row["request_line_id"]]
        offer_line = DeliveryRequestOfferLine(
            offer_id=int(offer.id),
            delivery_request_line_id=int(request_line.id),
            disposition=row["disposition"],
            actual_item_id=int(row["actual_item_id"]) if row["actual_item_id"] is not None else None,
            proposed_qty=int(row["original_qty_consumed"]),
            original_qty_consumed=int(row["original_qty_consumed"]),
            actual_fulfillment_qty=int(row["actual_fulfillment_qty"]),
            unable_remark=row["unable_remark"],
            created_at=now,
        )
        db.session.add(offer_line)
        db.session.flush()
        if row["disposition"] == OFFER_LINE_STOCK_PROPOSED:
            for child in row["fulfillments"]:
                for source_id, qty in child["allocations"]:
                    source = sources[source_id]
                    db.session.add(DeliveryRequestOfferAllocationLine(
                        offer_line_id=int(offer_line.id),
                        inventory_receipt_id=int(source.receipt_id),
                        inventory_allocation_id=int(source.id),
                        location_id=int(source.location_id),
                        allocated_qty=int(qty),
                        created_at=now,
                    ))
            request_line.status = DELIVERY_REQUEST_AWAITING_RESPONSE
        else:
            request_line.status = DELIVERY_REQUEST_UNABLE_TO_SUPPLY
        request_line.updated_at = now

    operations_by_id = {int(row.operations_entry_id): row.operations_entry for row in request_lines if row.operations_entry_id is not None}
    for entry_id, qty in hold_by_entry.items():
        op_line = operations_by_id[entry_id]
        snap = canonical_quantities(op_line)
        op_line.on_hold = int(snap.on_hold) + int(qty)
        sync_operations_quantities(op_line)
        op_line.updated_at = now

    request_row.status = DELIVERY_REQUEST_AWAITING_RESPONSE if has_stock else DELIVERY_REQUEST_UNABLE_TO_SUPPLY
    request_row.updated_at = now
    db.session.flush()

    persisted_offer = _offer_with_relations(int(offer.id), lock=False)
    if persisted_offer is None:
        raise DeliveryRequestOfferError("Warehouse response could not be reloaded after validation.")
    exact_match = bool(
        request_row.request_type != REQUEST_TYPE_PRIVATE
        and has_stock
        and _is_exact_match_offer(request_lines=request_lines, offer=persisted_offer)
    )
    auto_booking = None
    if exact_match:
        persisted_offer.expires_at = None
        auto_booking = _convert_offer_to_booking(
            request_row=request_row, offer=persisted_offer, actor_id=int(actor_id), now=now
        )
        persisted_offer.expires_at = None

    add_audit_event(
        module="delivery_requests",
        action="warehouse_stock_response_prepared",
        summary=f"Warehouse response {offer.offer_ref} was validated for {request_row.request_ref}.",
        entity_type="delivery_request_offer",
        entity_id=int(offer.id),
        reference=offer.offer_ref,
        actor_id=int(actor_id),
        metadata={
            "delivery_request_id": int(request_row.id),
            "request_mode": request_row.request_mode,
            "requester_remarks": request_row.remarks,
            "warehouse_reply_remarks": warehouse_reply_remarks,
            "exact_match": exact_match,
            "lines": audit_lines,
        },
    )
    if has_stock and not exact_match:
        add_audit_event(
            module="delivery_requests",
            action="temporary_stock_hold_created",
            summary=f"Temporary stock hold created for Warehouse proposal {offer.offer_ref} until requester response or expiry.",
            entity_type="delivery_request_offer",
            entity_id=int(offer.id),
            reference=offer.offer_ref,
            actor_id=int(actor_id),
            metadata={
                "delivery_request_id": int(request_row.id),
                "request_type": request_row.request_type,
                "held_qty": int(sum(hold_by_entry.values())) if request_row.request_type != REQUEST_TYPE_PRIVATE else int(sum(int(row["actual_fulfillment_qty"]) for row in stock_rows)),
                "expires_at": persisted_offer.expires_at.isoformat(),
            },
        )
    if exact_match and auto_booking is not None:
        add_audit_event(
            module="delivery_requests",
            action="delivery_request_auto_approved",
            summary=f"{request_row.request_ref} auto-approved because every Warehouse Item and business Qty matched the request exactly; Booking {auto_booking.booking_ref} created.",
            entity_type="delivery_request",
            entity_id=int(request_row.id),
            reference=request_row.request_ref,
            actor_id=int(actor_id),
            metadata={
                "reason": "WAREHOUSE ITEM AND QTY MATCHED REQUEST EXACTLY",
                "warehouse_offer_id": int(persisted_offer.id),
                "warehouse_offer_ref": persisted_offer.offer_ref,
                "booking_header_id": int(auto_booking.id),
                "booking_ref": auto_booking.booking_ref,
                "requester_user_id": int(request_row.requested_by_user_id),
                "warehouse_actor_user_id": int(actor_id),
                "delivery_request_line_ids": [int(row.id) for row in request_lines],
                "business_qty": int(sum(int(row.requested_qty or 0) for row in request_lines)),
            },
        )
    add_audit_event(
        module="delivery_requests",
        action="warehouse_stock_response_sent",
        summary=(
            f"Warehouse response {offer.offer_ref} sent and auto-approved for {request_row.request_ref}."
            if exact_match else
            (f"Warehouse response {offer.offer_ref} sent for {request_row.request_ref}."
             if has_stock else f"Warehouse reported Unable to Supply for all Lines in {request_row.request_ref}.")
        ),
        entity_type="delivery_request_offer",
        entity_id=int(offer.id),
        reference=offer.offer_ref,
        actor_id=int(actor_id),
        metadata={
            "delivery_request_id": int(request_row.id),
            "request_ref": request_row.request_ref,
            "request_mode": request_row.request_mode,
            "expires_at": persisted_offer.expires_at.isoformat() if persisted_offer.expires_at else None,
            "has_stock_proposal": has_stock,
            "exact_match_auto_approved": exact_match,
            "booking_ref": auto_booking.booking_ref if auto_booking is not None else None,
            "requester_remarks": request_row.remarks,
            "warehouse_reply_remarks": warehouse_reply_remarks,
            "lines": audit_lines,
            "unavailable_request_line_ids": [int(row["request_line_id"]) for row in unable_rows],
        },
    )
    db.session.flush()
    return persisted_offer


def _offer_with_relations(offer_id: int, *, lock: bool = False) -> DeliveryRequestOffer | None:
    stmt = select(DeliveryRequestOffer).where(DeliveryRequestOffer.id == int(offer_id))
    if lock:
        stmt = stmt.with_for_update()
    offer = db.session.execute(stmt).scalar_one_or_none()
    if offer is None:
        return None
    # Load relations separately so FOR UPDATE is never combined with nullable eager joins.
    return db.session.execute(
        select(DeliveryRequestOffer)
        .where(DeliveryRequestOffer.id == int(offer.id))
        .options(
            joinedload(DeliveryRequestOffer.delivery_request).joinedload(DeliveryRequest.requested_by),
            selectinload(DeliveryRequestOffer.lines).options(
                joinedload(DeliveryRequestOfferLine.actual_item),
                joinedload(DeliveryRequestOfferLine.request_line).joinedload(DeliveryRequestLine.item),
                joinedload(DeliveryRequestOfferLine.request_line).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.order),
                selectinload(DeliveryRequestOfferLine.allocation_lines).options(
                    joinedload(DeliveryRequestOfferAllocationLine.inventory_receipt).joinedload(InventoryReceipt.item),
                    joinedload(DeliveryRequestOfferAllocationLine.location),
                ),
            ),
        )
    ).unique().scalar_one()


def _lock_offer_graph(offer_id: int) -> DeliveryRequestOffer | None:
    """Lock the current persisted Warehouse-response graph before requester action.

    Acceptance never trusts browser-side relationship snapshots.  The Offer header,
    normalized Offer Lines, and exact Inventory allocation children are locked and
    then reloaded from PostgreSQL so multi-replacement children inserted during the
    Warehouse response are treated as the authoritative current graph.
    """
    locked_offer_id = db.session.execute(
        select(DeliveryRequestOffer.id)
        .where(DeliveryRequestOffer.id == int(offer_id))
        .with_for_update()
    ).scalar_one_or_none()
    if locked_offer_id is None:
        return None
    line_ids = list(db.session.execute(
        select(DeliveryRequestOfferLine.id)
        .where(DeliveryRequestOfferLine.offer_id == int(locked_offer_id))
        .order_by(DeliveryRequestOfferLine.id.asc())
        .with_for_update()
    ).scalars())
    if line_ids:
        list(db.session.execute(
            select(DeliveryRequestOfferAllocationLine.id)
            .where(DeliveryRequestOfferAllocationLine.offer_line_id.in_(line_ids))
            .order_by(DeliveryRequestOfferAllocationLine.id.asc())
            .with_for_update()
        ).scalars())
    return _offer_with_relations(int(locked_offer_id), lock=False)


def _release_offer_holds(offer: DeliveryRequestOffer, *, terminal_status: str, request_status: str, actor_id: int | None, reason: str | None = None) -> None:
    hold_by_entry: dict[int, int] = defaultdict(int)
    for offer_line in offer.lines:
        if offer_line.disposition != OFFER_LINE_STOCK_PROPOSED:
            continue
        request_line = offer_line.request_line
        if request_line.operations_entry_id is not None:
            hold_by_entry[int(request_line.operations_entry_id)] += int(offer_line.original_qty_consumed or offer_line.proposed_qty or 0)
    entry_ids = sorted(hold_by_entry)
    entries = {
        int(row.id): row
        for row in db.session.execute(
            select(OperationsOrderLine)
            .where(OperationsOrderLine.id.in_(entry_ids))
            .order_by(OperationsOrderLine.id.asc())
            .with_for_update()
        ).scalars()
    } if entry_ids else {}
    now = utcnow()
    for entry_id, qty in hold_by_entry.items():
        line = entries.get(entry_id)
        if line is None:
            raise DeliveryRequestOfferError("Operations Line linked to Warehouse proposal no longer exists.")
        snap = canonical_quantities(line)
        if int(qty) > int(snap.on_hold):
            raise DeliveryRequestOfferError("Operations On Hold is inconsistent with the Warehouse proposal; nothing was released.")
        line.on_hold = int(snap.on_hold) - int(qty)
        sync_operations_quantities(line)
        line.updated_at = now

    offer.status = terminal_status
    offer.responded_by_user_id = int(actor_id) if actor_id else None
    offer.responded_at = now
    offer.updated_at = now
    if reason is not None:
        offer.rejection_reason = reason
    request_row = offer.delivery_request
    request_row.status = request_status
    request_row.updated_at = now
    unable_ids = {
        int(row.delivery_request_line_id)
        for row in offer.lines
        if row.disposition == OFFER_LINE_UNABLE_TO_SUPPLY
    }
    for request_line in request_row.lines:
        # Preserve the exact Warehouse inability history line-by-line for Reject /
        # Expiry. Request cancellation is itself the terminal decision for all lines.
        if int(request_line.id) in unable_ids and request_status != DELIVERY_REQUEST_CANCELLED:
            request_line.status = DELIVERY_REQUEST_UNABLE_TO_SUPPLY
        else:
            request_line.status = request_status
        request_line.updated_at = now
    add_audit_event(
        module="delivery_requests",
        action="stock_allocation_released",
        summary=f"Stock allocation for Warehouse proposal {offer.offer_ref} was released.",
        entity_type="delivery_request_offer",
        entity_id=int(offer.id),
        reference=offer.offer_ref,
        actor_id=actor_id,
        metadata={"delivery_request_id": int(request_row.id), "released_qty": int(offer.total_proposed_qty), "terminal_status": terminal_status, "reason": reason},
    )

def expire_delivery_request_offers(*, now=None, request_id: int | None = None, limit: int = 100, actor_id: int | None = None) -> int:
    """Idempotently release unanswered proposals using Request -> Offer lock order.

    Candidate discovery is intentionally unlocked. Each candidate is then rechecked
    after locking the parent Delivery Request first and the Offer second. This matches
    requester Accept/Reject lock order and prevents Accept+Expire dual terminal states.
    """
    cutoff = now or utcnow()
    stmt = (
        select(DeliveryRequestOffer.id, DeliveryRequestOffer.delivery_request_id)
        .where(
            DeliveryRequestOffer.status == OFFER_STATUS_AWAITING_RESPONSE,
            DeliveryRequestOffer.expires_at <= cutoff,
        )
        .order_by(DeliveryRequestOffer.expires_at.asc(), DeliveryRequestOffer.id.asc())
        .limit(max(1, min(int(limit), 500)))
    )
    if request_id is not None:
        stmt = stmt.where(DeliveryRequestOffer.delivery_request_id == int(request_id))
    candidates = [(int(oid), int(rid)) for oid, rid in db.session.execute(stmt).all()]
    expired = 0
    for offer_id, parent_request_id in candidates:
        parent = db.session.execute(
            select(DeliveryRequest).where(DeliveryRequest.id == parent_request_id).with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if parent is None:
            continue
        locked_offer_id = db.session.execute(
            select(DeliveryRequestOffer.id).where(
                DeliveryRequestOffer.id == offer_id,
                DeliveryRequestOffer.delivery_request_id == parent_request_id,
                DeliveryRequestOffer.status == OFFER_STATUS_AWAITING_RESPONSE,
                DeliveryRequestOffer.expires_at <= cutoff,
            ).with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if locked_offer_id is None:
            continue
        offer = _offer_with_relations(int(locked_offer_id), lock=False)
        if offer is None or offer.status != OFFER_STATUS_AWAITING_RESPONSE or offer.expires_at > cutoff:
            continue
        _release_offer_holds(
            offer,
            terminal_status=OFFER_STATUS_EXPIRED,
            request_status=DELIVERY_REQUEST_EXPIRED,
            actor_id=actor_id,
        )
        add_audit_event(
            module="delivery_requests",
            action="warehouse_response_expired",
            summary=f"Warehouse proposal {offer.offer_ref} expired and its stock hold was released.",
            entity_type="delivery_request_offer",
            entity_id=int(offer.id),
            reference=offer.offer_ref,
            actor_id=actor_id,
            metadata={"delivery_request_id": int(offer.delivery_request_id), "released_qty": int(offer.total_proposed_qty)},
        )
        request_row = offer.delivery_request
        expired_message = (f"{request_row.request_ref} expired because the warehouse proposal was not accepted "
                           "within the allowed response period.")
        emit_event(
            event_code="DELIVERY_REQUEST_EXPIRED", user_ids=(request_row.requested_by_user_id,),
            permission_key="operations_delivery_request", message=expired_message, source_type="DELIVERY_REQUEST",
            source_id=request_row.id, target_action="DELIVERY_REQUESTER_REVIEW",
            event_key=f"delivery-request-expired:{offer.id}", reference=request_row.request_ref,
        )
        emit_permission_event(
            event_code="DELIVERY_REQUEST_EXPIRED", permission_key="warehouse_delivery_requests", capability="view",
            message=expired_message, source_type="DELIVERY_REQUEST", source_id=request_row.id,
            target_action="DELIVERY_WAREHOUSE_REVIEW", event_key=f"delivery-request-expired:{offer.id}",
            reference=request_row.request_ref,
        )
        expired += 1
    if expired:
        db.session.flush()
    return expired



def _system_booking_remark(request_row: DeliveryRequest) -> str:
    base = f"Created from Delivery Request {request_row.request_ref}"
    extra = " ".join(str(request_row.remarks or "").strip().split())
    return f"{base} · {extra}" if extra else base


def _convert_offer_to_booking(*, request_row: DeliveryRequest, offer: DeliveryRequestOffer, actor_id: int, now) -> OperationsBookingHeader:
    """Atomically convert Warehouse holds into canonical Operations Bookings.

    ``original_qty_consumed`` is the one business quantity moved On Hold -> Booked
    for the original PO Line. Physical fulfillment is represented by one or more
    existing ``OperationsBatchAllocation`` child rows, each owning one actual Item
    and its exact Batch/Location allocations. Replacement totals intentionally do
    not need to equal the original business quantity.
    """
    existing_header = db.session.execute(
        select(OperationsBookingHeader)
        .where(OperationsBookingHeader.source_delivery_request_id == int(request_row.id))
        .with_for_update()
    ).scalar_one_or_none()
    if existing_header is not None:
        raise DeliveryRequestOfferError(
            f"{request_row.request_ref} has already created Booking {existing_header.booking_ref}."
        )

    request_lines = list(db.session.execute(
        select(DeliveryRequestLine)
        .where(DeliveryRequestLine.delivery_request_id == int(request_row.id))
        .order_by(DeliveryRequestLine.id.asc())
        .with_for_update()
    ).scalars())
    request_by_id = {int(row.id): row for row in request_lines}
    stock_offer_lines = [row for row in offer.lines if row.disposition == OFFER_LINE_STOCK_PROPOSED]
    if not stock_offer_lines:
        raise DeliveryRequestOfferError("This Warehouse response contains no stock proposal to Accept.")

    offered_request_line_ids = [int(row.delivery_request_line_id) for row in stock_offer_lines]
    if any(line_id not in request_by_id for line_id in offered_request_line_ids):
        raise DeliveryRequestOfferError("Warehouse proposal no longer matches the Delivery Request Lines.")

    entry_ids = sorted({
        int(request_by_id[int(offer_line.delivery_request_line_id)].operations_entry_id)
        for offer_line in stock_offer_lines
        if request_by_id[int(offer_line.delivery_request_line_id)].operations_entry_id is not None
    })
    entries = {
        int(row.id): row
        for row in db.session.execute(
            select(OperationsOrderLine)
            .where(OperationsOrderLine.id.in_(entry_ids), OperationsOrderLine.is_active.is_(True))
            .order_by(OperationsOrderLine.id.asc())
            .with_for_update()
        ).scalars()
    }
    if set(entries) != set(entry_ids):
        raise DeliveryRequestOfferError("One or more Operations Lines are no longer active.")

    source_ids = sorted({
        int(allocation.inventory_allocation_id)
        for offer_line in stock_offer_lines
        for allocation in offer_line.allocation_lines
    })
    locked_source_ids = list(db.session.execute(
        select(InventoryReceiptLocation.id)
        .where(InventoryReceiptLocation.id.in_(source_ids))
        .order_by(InventoryReceiptLocation.id.asc())
        .with_for_update()
    ).scalars()) if source_ids else []
    if set(locked_source_ids) != set(source_ids):
        raise DeliveryRequestOfferError("One or more Warehouse-held Inventory sources no longer exist.")
    source_rows = {
        int(row.id): row
        for row in db.session.execute(
            select(InventoryReceiptLocation)
            .where(InventoryReceiptLocation.id.in_(source_ids))
            .options(
                joinedload(InventoryReceiptLocation.location),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.item),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.stock_removal),
            )
        ).scalars().unique()
    } if source_ids else {}

    order_ids = {int(entries[entry_id].operations_order_id) for entry_id in entry_ids}
    if len(order_ids) != 1:
        raise DeliveryRequestOfferError("One Delivery Request must resolve to one Operations PO before Booking creation.")
    tracking_map = tracking_quantity_snapshots_by_line_ids(entry_ids)

    validated_groups: dict[int, list[dict]] = {}
    audit_rows: list[dict] = []
    for offer_line in stock_offer_lines:
        request_line = request_by_id[int(offer_line.delivery_request_line_id)]
        if request_line.operations_entry_id is None:
            raise DeliveryRequestOfferError("Delivery Request Line is missing exact Operations lineage.")
        op_line = entries[int(request_line.operations_entry_id)]
        business_qty = int(offer_line.original_qty_consumed or offer_line.proposed_qty or 0)
        groups = list(offer_line.fulfillment_groups)
        physical_qty = sum(int(group["quantity"] or 0) for group in groups)
        original_item_id = int(request_line.item_id)

        if business_qty <= 0 or business_qty > int(request_line.requested_qty or 0):
            raise DeliveryRequestOfferError(f"Line {op_line.line_number}: Warehouse Original PO Qty to Consume is invalid.")
        if not groups or physical_qty <= 0:
            raise DeliveryRequestOfferError(f"Line {op_line.line_number}: Warehouse physical fulfillment is missing.")
        if int(offer_line.actual_fulfillment_qty or 0) != physical_qty:
            raise DeliveryRequestOfferError(
                f"Line {op_line.line_number}: Warehouse physical total no longer matches its persisted fulfillment total."
            )

        group_item_ids = {int(group["item_id"]) for group in groups}
        if request_row.request_mode == REQUEST_MODE_ORIGINAL_ONLY:
            if group_item_ids != {original_item_id} or len(groups) != 1:
                raise DeliveryRequestOfferError(f"Line {op_line.line_number}: Original Item Only request cannot become Replacement.")
        else:
            # Replacement Allowed means either the original Item OR one/many replacements.
            # Do not allow mixing original and replacement Items inside one business Line.
            if original_item_id in group_item_ids and group_item_ids != {original_item_id}:
                raise DeliveryRequestOfferError(
                    f"Line {op_line.line_number}: choose either the Original Item or Replacement Item(s), not both."
                )
        if group_item_ids == {original_item_id}:
            if len(groups) != 1 or physical_qty != business_qty:
                raise DeliveryRequestOfferError(
                    f"Line {op_line.line_number}: Original Item fulfillment must physically equal the Original PO Qty to Consume."
                )

        seen_source_ids: set[int] = set()
        normalized_groups: list[dict] = []
        for group in groups:
            item_id = int(group["item_id"])
            group_qty = int(group["quantity"] or 0)
            group_allocations = list(group["allocations"] or [])
            if group_qty <= 0 or not group_allocations:
                raise DeliveryRequestOfferError(f"Line {op_line.line_number}: every fulfillment Item needs positive Qty and stock allocation.")
            if sum(int(a.allocated_qty or 0) for a in group_allocations) != group_qty:
                raise DeliveryRequestOfferError(
                    f"Line {op_line.line_number}: each fulfillment Item's Batch allocation must exactly equal that Item Qty."
                )
            for allocation in group_allocations:
                source_id = int(allocation.inventory_allocation_id)
                if source_id in seen_source_ids:
                    raise DeliveryRequestOfferError("One exact Batch / Location source cannot be reused twice in the same response Line.")
                seen_source_ids.add(source_id)
                source = source_rows.get(source_id)
                if source is None or int(source.receipt_id) != int(allocation.inventory_receipt_id):
                    raise DeliveryRequestOfferError("Warehouse allocation lineage changed. Refresh and try again.")
                if int(source.location_id) != int(allocation.location_id):
                    raise DeliveryRequestOfferError("Warehouse Location lineage changed. Refresh and try again.")
                if int(source.receipt.item_id) != item_id:
                    raise DeliveryRequestOfferError("Warehouse-held Batch no longer belongs to its physical fulfillment Item.")
                if source.receipt.stock_removal is not None or not source.receipt.item.is_active or not source.location.is_active:
                    raise DeliveryRequestOfferError("Warehouse-held stock is no longer active Inventory.")
                # Legacy receipts created before the stock-issue phase are treated as CLEAR.
                # The current schema backfills CLEAR, but getattr keeps acceptance robust for
                # already-loaded legacy ORM identities during a rolling application restart.
                if getattr(source.receipt, "stock_issue_status", STOCK_ISSUE_CLEAR) == STOCK_ISSUE_ACTIVE:
                    raise DeliveryRequestOfferError(f"Batch {source.receipt.batch} is flagged with an active stock issue and cannot be accepted.")
                if source.receipt.exp_date < business_today():
                    raise DeliveryRequestOfferError(f"Batch {source.receipt.batch} expired before acceptance.")
            normalized_groups.append({
                "item_id": item_id,
                "quantity": group_qty,
                "allocations": group_allocations,
            })

        tracking = tracking_map.get(int(op_line.id))
        if tracking is None:
            raise DeliveryRequestOfferError(f"Line {op_line.line_number}: current Operations quantities could not be resolved.")
        # The offer's own ACTIVE hold has already reduced Remaining. Acceptance is
        # a conversion of that same business Qty from Hold -> Booking, so the Qty
        # must be covered by current Hold, not by Remaining a second time.
        if int(tracking.remaining_qty) < 0:
            raise DeliveryRequestOfferError(
                f"Line {op_line.line_number}: Invoice + Booking + On Hold exceeds Order Qty; acceptance cannot continue."
            )
        if business_qty > int(tracking.on_hold_qty):
            raise DeliveryRequestOfferError(
                f"Line {op_line.line_number}: active Warehouse On Hold no longer covers Original PO Qty {business_qty:,}."
            )
        snap = canonical_quantities(op_line)
        if business_qty > int(snap.on_hold):
            raise DeliveryRequestOfferError(
                f"Line {op_line.line_number}: synchronized Operations On Hold is inconsistent with the active Warehouse proposal."
            )

        validated_groups[int(offer_line.id)] = normalized_groups
        audit_rows.append({
            "delivery_request_line_id": int(request_line.id),
            "operations_entry_id": int(op_line.id),
            "ordered_item_id": original_item_id,
            "original_qty_consumed": business_qty,
            "actual_fulfillment_qty": physical_qty,
            "fulfillments": [
                {"item_id": row["item_id"], "physical_qty": row["quantity"]}
                for row in normalized_groups
            ],
        })

    booking_ref = next_reference("BK", date_format="%y%m%d")
    booking_remark = _system_booking_remark(request_row)
    header = OperationsBookingHeader(
        booking_ref=booking_ref,
        operations_order_id=next(iter(order_ids)),
        source_delivery_request_id=int(request_row.id),
        remarks=booking_remark,
        created_by=int(actor_id),
        created_at=now,
        updated_at=now,
    )
    db.session.add(header)
    db.session.flush()

    created_bookings: list[OperationsBooking] = []
    for offer_line in stock_offer_lines:
        request_line = request_by_id[int(offer_line.delivery_request_line_id)]
        op_line = entries[int(request_line.operations_entry_id)]
        business_qty = int(offer_line.original_qty_consumed or offer_line.proposed_qty)
        groups = validated_groups[int(offer_line.id)]
        physical_qty = sum(int(row["quantity"]) for row in groups)
        original_item_id = int(request_line.item_id)
        all_original = len(groups) == 1 and int(groups[0]["item_id"]) == original_item_id
        fulfillment_mode = "NORMAL" if all_original else "REPLACEMENT"
        replacement_item_id = (
            int(groups[0]["item_id"])
            if fulfillment_mode == "REPLACEMENT" and len(groups) == 1
            else None
        )

        before = canonical_quantities(op_line)
        op_line.on_hold = int(before.on_hold) - business_qty
        op_line.booked = int(before.booked) + business_qty
        try:
            after = sync_operations_quantities(op_line)
        except OperationsQuantityError as exc:
            raise DeliveryRequestOfferError(
                f"Line {op_line.line_number}: {exc}"
            ) from exc
        if int(after.remaining) != int(before.remaining):
            raise DeliveryRequestOfferError(
                f"Line {op_line.line_number}: On Hold to Booked conversion changed Remaining unexpectedly."
            )
        op_line.updated_at = now

        booking = OperationsBooking(
            booking_ref=booking_ref,
            booking_header_id=int(header.id),
            operations_entry_id=int(op_line.id),
            source_delivery_request_line_id=int(request_line.id),
            item_id=original_item_id,
            fulfillment_mode=fulfillment_mode,
            replacement_item_id=replacement_item_id,
            booked_qty=business_qty,
            actual_fulfillment_qty=physical_qty,
            delivery_date=None,
            remarks=booking_remark,
            status="AWAITING_DELIVERY",
            created_by=int(actor_id),
            created_at=now,
            updated_at=now,
        )
        db.session.add(booking)
        db.session.flush()

        # Reserve all physical-group references first and flush the normalized
        # allocation headers together. This keeps one multi-replacement Accept
        # as one deterministic ORM unit-of-work instead of interleaving a new
        # reference-counter statement with partially-created allocation children.
        # The Warehouse hold rows are not released/reallocated; the exact source
        # BIGINT lineage is copied atomically into the canonical Booking children
        # and the Offer becomes ACCEPTED in this same transaction. The exact
        # Booking Header linkage distinguishes converted Accepts from preserved
        # historical ACCEPTED offers that pre-date Booking conversion.
        allocation_refs = reserve_references("OBA", len(groups))
        allocation_headers: list[tuple[OperationsBatchAllocation, dict]] = []
        for allocation_ref, group in zip(allocation_refs, groups, strict=True):
            batch_allocation = OperationsBatchAllocation(
                allocation_ref=allocation_ref,
                operations_booking_id=int(booking.id),
                operations_entry_id=int(op_line.id),
                item_id=int(group["item_id"]),
                allocated_qty=int(group["quantity"]),
                status="ACTIVE",
                created_by=int(actor_id),
                created_at=now,
            )
            db.session.add(batch_allocation)
            allocation_headers.append((batch_allocation, group))

        db.session.flush()
        batch_allocation_ids: list[int] = [int(row.id) for row, _group in allocation_headers]
        for batch_allocation, group in allocation_headers:
            for warehouse_allocation in group["allocations"]:
                db.session.add(OperationsBatchAllocationLine(
                    allocation_id=int(batch_allocation.id),
                    inventory_receipt_id=int(warehouse_allocation.inventory_receipt_id),
                    inventory_allocation_id=int(warehouse_allocation.inventory_allocation_id),
                    location_id=int(warehouse_allocation.location_id),
                    allocated_qty=int(warehouse_allocation.allocated_qty),
                    created_at=now,
                ))

        created_bookings.append(booking)
        add_audit_event(
            module="operations",
            action="operations_qty_booked_from_delivery_request",
            summary=f"{booking_ref} booked {business_qty:,} original PO qty from accepted Delivery Request {request_row.request_ref}.",
            entity_type="operations_booking",
            entity_id=int(booking.id),
            reference=booking_ref,
            actor_id=int(actor_id),
            metadata={
                "delivery_request_id": int(request_row.id),
                "delivery_request_line_id": int(request_line.id),
                "operations_entry_id": int(op_line.id),
                "booked_qty": business_qty,
                "actual_fulfillment_qty": physical_qty,
                "fulfillment_mode": fulfillment_mode,
                "replacement_item_id": replacement_item_id,
                "batch_allocation_ids": batch_allocation_ids,
                "fulfillments": [
                    {"item_id": int(row["item_id"]), "physical_qty": int(row["quantity"])}
                    for row in groups
                ],
                "remaining_after": int(tracking.remaining_qty),
            },
        )

    # ACCEPTED is the stable persisted business state for a requester decision.
    # The source_delivery_request_id BIGINT link on the new Booking Header proves
    # that this accepted Offer has been converted, avoiding dependency on an older
    # schema-specific CONVERTED_TO_BOOKING check value while preserving history.
    offer.status = OFFER_STATUS_ACCEPTED
    offer.responded_by_user_id = int(actor_id)
    offer.responded_at = now
    offer.updated_at = now
    request_row.status = DELIVERY_REQUEST_ACCEPTED
    request_row.updated_at = now
    stock_ids = set(offered_request_line_ids)
    for request_line in request_lines:
        request_line.status = DELIVERY_REQUEST_ACCEPTED if int(request_line.id) in stock_ids else DELIVERY_REQUEST_UNABLE_TO_SUPPLY
        request_line.updated_at = now

    add_audit_event(
        module="delivery_requests",
        action="warehouse_hold_converted_to_booking",
        summary=f"{request_row.request_ref} accepted; Warehouse holds converted atomically to Booking {booking_ref}.",
        entity_type="delivery_request",
        entity_id=int(request_row.id),
        reference=request_row.request_ref,
        actor_id=int(actor_id),
        metadata={
            "warehouse_offer_id": int(offer.id),
            "warehouse_offer_ref": offer.offer_ref,
            "booking_header_id": int(header.id),
            "booking_ref": booking_ref,
            "booking_line_ids": [int(row.id) for row in created_bookings],
            "lines": audit_rows,
        },
    )
    db.session.flush()
    if created_bookings:
        first_booking = created_bookings[0]
        booking_message = f"Booking {booking_ref} has been created from Delivery Request {request_row.request_ref}."
        emit_event(
            event_code="BOOKING_CREATED", user_ids=(request_row.requested_by_user_id,),
            permission_key="operations_booked_qty", message=booking_message, source_type="BOOKING",
            source_id=int(first_booking.id), target_action="BOOKING_DETAIL",
            event_key=f"booking-created:{header.id}", reference=booking_ref,
        )
        emit_permission_event(
            event_code="BOOKING_CREATED", permission_key="operations_booked_qty", capability="view",
            exclude_user_ids=(request_row.requested_by_user_id,), message=booking_message, source_type="BOOKING",
            source_id=int(first_booking.id), target_action="BOOKING_DETAIL",
            event_key=f"booking-created:{header.id}", reference=booking_ref,
        )
    return header

def cancel_delivery_request(*, request_id: int, actor_user, cancellation_reason: str) -> DeliveryRequest:
    """Requester cancellation before acceptance/Booking only."""
    reason = " ".join(str(cancellation_reason or "").strip().split())
    if not reason:
        raise DeliveryRequestOfferError("Cancellation Reason is required.")
    if len(reason) > 2000:
        raise DeliveryRequestOfferError("Cancellation Reason must be 2,000 characters or fewer.")

    request_row = db.session.execute(
        select(DeliveryRequest).where(DeliveryRequest.id == int(request_id)).with_for_update()
    ).scalar_one_or_none()
    if request_row is None:
        raise DeliveryRequestOfferError("Delivery Request not found.")
    if int(actor_user.id) != int(request_row.requested_by_user_id) and not bool(getattr(actor_user, "is_admin", False)):
        raise DeliveryRequestOfferError("Only the actual requester may cancel this Delivery Request.")
    if request_row.status not in {DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_AWAITING_RESPONSE}:
        raise DeliveryRequestOfferError("This Delivery Request can no longer be cancelled here. Use the current downstream workflow.")
    existing_header = db.session.execute(
        select(OperationsBookingHeader)
        .where(OperationsBookingHeader.source_delivery_request_id == int(request_row.id))
        .with_for_update()
    ).scalar_one_or_none()
    if existing_header is not None:
        raise DeliveryRequestOfferError(
            f"This request already created Booking {existing_header.booking_ref}. Use Booked Qty cancellation instead."
        )

    now = utcnow()
    offer_id = db.session.execute(
        select(DeliveryRequestOffer.id)
        .where(DeliveryRequestOffer.delivery_request_id == int(request_row.id))
        .with_for_update()
    ).scalar_one_or_none()
    if request_row.status == DELIVERY_REQUEST_AWAITING_RESPONSE:
        if offer_id is None:
            raise DeliveryRequestOfferError("Warehouse proposal is missing for this awaiting-response request.")
        offer = _offer_with_relations(int(offer_id), lock=False)
        if offer is None or offer.status != OFFER_STATUS_AWAITING_RESPONSE:
            raise DeliveryRequestOfferError("Warehouse proposal is no longer cancellable. Refresh Request Details.")
        _release_offer_holds(
            offer,
            terminal_status=OFFER_STATUS_CANCELLED,
            request_status=DELIVERY_REQUEST_CANCELLED,
            actor_id=int(actor_user.id),
        )
    else:
        # Pending Warehouse Review: there is no stock hold to release.
        request_row.status = DELIVERY_REQUEST_CANCELLED
        request_row.updated_at = now
        for request_line in request_row.lines:
            request_line.status = DELIVERY_REQUEST_CANCELLED
            request_line.updated_at = now

    request_row.cancelled_by_user_id = int(actor_user.id)
    request_row.cancelled_at = now
    request_row.cancellation_reason = reason
    request_row.updated_at = now
    add_audit_event(
        module="delivery_requests",
        action="delivery_request_cancelled",
        summary=f"{request_row.request_ref} was cancelled before Booking creation.",
        entity_type="delivery_request",
        entity_id=int(request_row.id),
        reference=request_row.request_ref,
        actor_id=int(actor_user.id),
        metadata={
            "cancellation_reason": reason,
            "warehouse_offer_id": int(offer_id) if offer_id else None,
            "stock_released": bool(offer_id),
            "booking_created": False,
        },
    )
    db.session.flush()
    return request_row


def _fulfill_private_offer(*, request_row: DeliveryRequest, offer: DeliveryRequestOffer, actor_id: int, now):
    """Accept PRIVATE Warehouse stock and deduct it once through Transfer Out.

    The Offer allocations are the temporary Inventory hold while the requester
    decides.  Marking the offer ACCEPTED before the balance query releases that
    hold inside this same uncommitted transaction, allowing the canonical Transfer
    Out service to lock/revalidate and consume the exact Batch/Location sources.
    Any failure rolls the whole transaction back.
    """
    stock_offer_lines = [row for row in offer.lines if row.disposition == OFFER_LINE_STOCK_PROPOSED]
    if not stock_offer_lines:
        raise DeliveryRequestOfferError("This Warehouse response contains no stock proposal to Accept.")
    source_totals: dict[int, int] = defaultdict(int)
    for offer_line in stock_offer_lines:
        for allocation in offer_line.allocation_lines:
            source_totals[int(allocation.inventory_allocation_id)] += int(allocation.allocated_qty or 0)
    if not source_totals:
        raise DeliveryRequestOfferError("Private Warehouse response has no valid Inventory allocation to fulfil.")

    # Release the temporary offer hold inside the same transaction; no other
    # session can consume locked allocation rows while Transfer Out revalidates.
    offer.status = OFFER_STATUS_ACCEPTED
    offer.responded_by_user_id = int(actor_id)
    offer.responded_at = now
    offer.updated_at = now
    db.session.flush()

    transfer = confirm_transfer_out(
        actor_id=int(actor_id),
        destination_type="Other",
        destination_name=f"Private Delivery {request_row.request_ref}",
        external_reference=request_row.request_ref,
        transfer_date=business_today(),
        remarks=f"Private Delivery Request {request_row.request_ref}",
        lines=[{"allocation_id": source_id, "quantity": qty} for source_id, qty in sorted(source_totals.items())],
        replacement_mode=False,
        commit=False,
        source_type="Other",
        source_record_id=int(request_row.id),
    )
    request_row.status = DELIVERY_REQUEST_ACCEPTED
    request_row.updated_at = now
    accepted_ids = {int(row.delivery_request_line_id) for row in stock_offer_lines}
    for request_line in request_row.lines:
        request_line.status = DELIVERY_REQUEST_ACCEPTED if int(request_line.id) in accepted_ids else DELIVERY_REQUEST_UNABLE_TO_SUPPLY
        request_line.updated_at = now
    add_audit_event(
        module="delivery_requests",
        action="private_delivery_request_fulfilled",
        summary=f"{request_row.request_ref} accepted; physical stock deducted through Transfer Out {transfer.transfer_ref}.",
        entity_type="delivery_request",
        entity_id=int(request_row.id),
        reference=request_row.request_ref,
        actor_id=int(actor_id),
        metadata={
            "request_type": REQUEST_TYPE_PRIVATE,
            "warehouse_offer_id": int(offer.id),
            "transfer_out_id": int(transfer.id),
            "transfer_ref": transfer.transfer_ref,
            "source_allocation_ids": sorted(source_totals),
            "physical_qty": int(sum(source_totals.values())),
            "purchase_order_id": None,
            "operations_entry_id": None,
        },
    )
    db.session.flush()
    return transfer


def respond_to_warehouse_offer(*, request_id: int, actor_user, action: str, rejection_reason: str | None = None) -> DeliveryRequestOffer:
    request_row = db.session.execute(
        select(DeliveryRequest).where(DeliveryRequest.id == int(request_id)).with_for_update()
    ).scalar_one_or_none()
    if request_row is None:
        raise DeliveryRequestOfferError("Delivery Request not found.")
    offer_id = db.session.execute(
        select(DeliveryRequestOffer.id).where(DeliveryRequestOffer.delivery_request_id == request_row.id).with_for_update()
    ).scalar_one_or_none()
    if offer_id is None:
        raise DeliveryRequestOfferError("Warehouse has not sent a stock proposal for this request.")
    offer = _lock_offer_graph(int(offer_id))
    if offer is None:
        raise DeliveryRequestOfferError("Warehouse response no longer exists for this Delivery Request.")
    normalized_action = str(action or "").strip().upper()
    if normalized_action not in {"ACCEPT", "REJECT"}:
        raise DeliveryRequestOfferError("Response must be Accept or Reject.")

    # Idempotent Accept: the request row lock serializes double-click/concurrent
    # responses.  Once the first Accept has committed its one canonical Booking
    # Header, a repeated Accept returns the current accepted state instead of
    # attempting a second Booking or surfacing an HTTP 500/duplicate-key error.
    if normalized_action == "ACCEPT" and (
        (offer.status == OFFER_STATUS_CONVERTED or offer.status == OFFER_STATUS_ACCEPTED)
        and request_row.status == DELIVERY_REQUEST_ACCEPTED
    ):
        if request_row.request_type == REQUEST_TYPE_PRIVATE:
            return offer
        existing_header = db.session.execute(
            select(OperationsBookingHeader)
            .where(OperationsBookingHeader.source_delivery_request_id == int(request_row.id))
            .with_for_update()
        ).scalar_one_or_none()
        if existing_header is not None:
            return offer

    if offer.status != OFFER_STATUS_AWAITING_RESPONSE or request_row.status != DELIVERY_REQUEST_AWAITING_RESPONSE:
        raise DeliveryRequestOfferError("This Warehouse proposal is no longer awaiting a response.")
    now = utcnow()
    if offer.expires_at is None:
        raise DeliveryRequestOfferError("This Warehouse response has no stock proposal to Accept or Reject.")
    if offer.expires_at <= now:
        raise DeliveryRequestOfferError("The 3-day response window has expired. Refresh Request Details.")
    if int(actor_user.id) != int(request_row.requested_by_user_id) and not bool(getattr(actor_user, "is_admin", False)):
        raise DeliveryRequestOfferError("Only the actual requester may Accept or Reject this Warehouse proposal.")

    if normalized_action == "ACCEPT":
        if request_row.request_type == REQUEST_TYPE_PRIVATE:
            transfer = _fulfill_private_offer(
                request_row=request_row, offer=offer, actor_id=int(actor_user.id), now=now
            )
            add_audit_event(
                module="delivery_requests",
                action="requester_accepted_private_warehouse_response",
                summary=f"{request_row.request_ref} accepted Warehouse proposal {offer.offer_ref}; Transfer Out {transfer.transfer_ref} fulfilled the Private request.",
                entity_type="delivery_request_offer",
                entity_id=int(offer.id),
                reference=offer.offer_ref,
                actor_id=int(actor_user.id),
                metadata={
                    "delivery_request_id": int(request_row.id),
                    "accepted_qty": int(offer.total_proposed_qty),
                    "transfer_out_id": int(transfer.id),
                    "transfer_ref": transfer.transfer_ref,
                    "booking_header_id": None,
                },
            )
        else:
            header = _convert_offer_to_booking(
                request_row=request_row, offer=offer, actor_id=int(actor_user.id), now=now
            )
            add_audit_event(
                module="delivery_requests",
                action="requester_accepted_warehouse_response",
                summary=f"{request_row.request_ref} accepted Warehouse proposal {offer.offer_ref}; Booking {header.booking_ref} was created automatically.",
                entity_type="delivery_request_offer",
                entity_id=int(offer.id),
                reference=offer.offer_ref,
                actor_id=int(actor_user.id),
                metadata={
                    "delivery_request_id": int(request_row.id),
                    "accepted_qty": int(offer.total_proposed_qty),
                    "booking_header_id": int(header.id),
                    "booking_ref": header.booking_ref,
                },
            )
    elif normalized_action == "REJECT":
        reason = str(rejection_reason or "").strip()
        if not reason:
            raise DeliveryRequestOfferError("Rejection Reason is required.")
        if len(reason) > 2000:
            raise DeliveryRequestOfferError("Rejection Reason must be 2,000 characters or fewer.")
        _release_offer_holds(
            offer,
            terminal_status=OFFER_STATUS_REJECTED,
            request_status=DELIVERY_REQUEST_REJECTED,
            actor_id=int(actor_user.id),
            reason=reason,
        )
        add_audit_event(
            module="delivery_requests",
            action="requester_rejected_warehouse_response",
            summary=f"{request_row.request_ref} rejected Warehouse proposal {offer.offer_ref}; stock hold was released.",
            entity_type="delivery_request_offer",
            entity_id=int(offer.id),
            reference=offer.offer_ref,
            actor_id=int(actor_user.id),
            metadata={"delivery_request_id": int(request_row.id), "released_qty": int(offer.total_proposed_qty), "reason": reason},
        )
    else:
        raise DeliveryRequestOfferError("Response must be Accept or Reject.")
    db.session.flush()
    return offer
