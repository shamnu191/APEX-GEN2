from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from typing import Iterable

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.balances import (
    confirmed_return_qty_by_transfer_line_subquery,
    inventory_location_balance_subquery,
)
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.inventory.services import record_stock_activity
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name
from SIERRA_HEALTHCARE.app.modules.notifications.services import emit_event, emit_permission_event
from SIERRA_HEALTHCARE.app.modules.procurement.models import (
    APPROVED_CANCELLATION_ACTIONS,
    PurchaseOrderCancellationAction,
    PurchaseOrderLine,
    SupplierResponseLine,
)
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import (
    TransferOut,
    TransferOutBatchLine,
    TransferOutLine,
    TransferOutReplacementOriginalLine,
    TransferOutReturn,
    TransferOutReturnLine,
    TransferOutReturnLocation,
)


EXPIRED_OR_DAMAGED_DESTINATION = "Expired or Damaged"
DESTINATION_TYPES = ("Customer", "Hospital", "Branch", "Other Warehouse", "Other", EXPIRED_OR_DAMAGED_DESTINATION)


class TransferOutValidationError(ValueError):
    pass


@dataclass(frozen=True)
class NormalizedTransferLine:
    stock_source: InventoryReceiptLocation
    quantity: int
    available_before: int


@dataclass(frozen=True)
class ParsedReplacementOriginalLine:
    item: Item
    reference_qty: int


@dataclass(frozen=True)
class ParsedReplacementPair:
    original_item: Item
    original_business_qty: int
    replacement_item: Item
    replacement_physical_qty: int
    physical_lines: tuple[NormalizedTransferLine, ...]


@dataclass(frozen=True)
class ParsedReturnGroup:
    inventory_receipt_id: int
    return_qty: int
    locations: tuple[tuple[int, int], ...]


def _clean_text(value, label: str, *, required: bool = False, max_length: int = 255) -> str | None:
    clean = str(value or "").strip()
    if required and not clean:
        raise TransferOutValidationError(f"{label} is required.")
    if len(clean) > max_length:
        raise TransferOutValidationError(f"{label} must be {max_length} characters or fewer.")
    return clean or None


def _parse_transfer_date(value) -> date:
    from apex_runtime.business_dates import actual
    try:return actual(value,"Transfer Date")
    except ValueError as error:raise TransferOutValidationError(str(error)) from None


def _parse_positive_integer(value, label: str) -> int:
    raw = str(value or "").strip()
    if not raw:
        raise TransferOutValidationError(f"{label} is required.")
    if not raw.isdigit():
        raise TransferOutValidationError(f"{label} must be a whole number.")
    number = int(raw)
    if number <= 0:
        raise TransferOutValidationError(f"{label} must be greater than zero.")
    return number


def _parse_line_inputs(lines: Iterable[dict]) -> list[tuple[int, int]]:
    raw_lines = list(lines or [])
    if not raw_lines:
        raise TransferOutValidationError("At least one Transfer Item is required.")
    parsed: list[tuple[int, int]] = []
    seen: set[int] = set()
    for index, line in enumerate(raw_lines, start=1):
        raw_source = line.get("allocation_id")
        try:
            source_id = int(raw_source)
        except (TypeError, ValueError):
            raise TransferOutValidationError(f"Transfer Item {index}: select a valid Inventory stock source.") from None
        if source_id <= 0:
            raise TransferOutValidationError(f"Transfer Item {index}: select a valid Inventory stock source.")
        if source_id in seen:
            raise TransferOutValidationError("Duplicate stock source exists in this Transfer Out.")
        seen.add(source_id)
        quantity = _parse_positive_integer(line.get("quantity"), f"Transfer Item {index} quantity")
        parsed.append((source_id, quantity))
    return parsed


def _load_and_lock_sources(parsed: list[tuple[int, int]], *, transfer_date: date, allow_expired: bool = False, _holding_sources=None, _booked_sources=None) -> list[NormalizedTransferLine]:
    source_ids = [source_id for source_id, _ in parsed]

    # All stock mutations serialize at canonical receipt roots first, then
    # allocations. FOR NO KEY UPDATE remains compatible with FK key-share locks.
    from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import lock_inventory_receipts
    receipt_ids = tuple(db.session.scalars(select(InventoryReceiptLocation.receipt_id)
                       .where(InventoryReceiptLocation.id.in_(source_ids)).distinct()))
    _, locked = lock_inventory_receipts(receipt_ids)
    if not set(source_ids).issubset(locked):
        raise TransferOutValidationError("One or more selected stock sources no longer exist.")
    if _booked_sources is not None and dict(parsed) != _booked_sources:
        raise TransferOutValidationError("Booked source authorization does not match the confirmed quantities.")
    if _holding_sources is not None and dict(parsed) != _holding_sources:
        raise TransferOutValidationError("Holding transfer source authorization does not match the confirmed quantities.")

    sources = {
        source.id: source
        for source in db.session.execute(
            select(InventoryReceiptLocation)
            .where(InventoryReceiptLocation.id.in_(source_ids))
            .options(
                joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.item),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.stock_removal),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.purchase_order),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.shipment),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.dispatch),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.warehouse_receipt),
            )
        ).scalars().unique()
    }

    balances = inventory_location_balance_subquery("confirm_transfer_out_current_balances")
    available_by_source = {
        int(row.allocation_id): int(row.available_qty or 0)
        for row in db.session.execute(
            select(balances.c.allocation_id, balances.c.available_qty).where(balances.c.allocation_id.in_(source_ids))
        )
    }

    if _holding_sources is not None:
        # Only the Holding service can pass this private server-side argument.
        # Its consumed reservation has been removed under the same root locks.
        from SIERRA_HEALTHCARE.app.modules.inventory.models import SFDA_CLEARED, STOCK_ISSUE_ACTIVE
        for row in db.session.execute(select(balances.c.allocation_id, balances.c.raw_remaining_qty,
                balances.c.allocated_qty, balances.c.warehouse_held_qty, balances.c.unavailable_shelf_qty)
                .where(balances.c.allocation_id.in_(source_ids))):
            source = sources[int(row.allocation_id)]
            if source.location.location_kind != "WAREHOUSE_HOLDING":
                raise TransferOutValidationError("Reconcile this Holding before transferring its stock.")
            if source.receipt.sfda_status != SFDA_CLEARED or source.receipt.stock_issue_status == STOCK_ISSUE_ACTIVE:
                raise TransferOutValidationError("Holding stock is blocked by SFDA or an active stock issue.")
            available_by_source[int(row.allocation_id)] = max(0, int(row.raw_remaining_qty or 0)
                - int(row.allocated_qty or 0) - int(row.warehouse_held_qty or 0) - int(row.unavailable_shelf_qty))

    if _booked_sources is not None:
        # Exact source authority comes from the validated booked delivery, after
        # its selected allocation quantity was consumed in this transaction.
        from SIERRA_HEALTHCARE.app.modules.inventory.models import SFDA_CLEARED, STOCK_ISSUE_ACTIVE
        for row in db.session.execute(select(balances.c.allocation_id, balances.c.raw_remaining_qty,
                balances.c.allocated_qty, balances.c.warehouse_held_qty, balances.c.unavailable_shelf_qty)
                .where(balances.c.allocation_id.in_(_booked_sources))):
            source = sources[int(row.allocation_id)]
            if source.location.location_kind == 'WAREHOUSE_HOLDING':
                if source.receipt.sfda_status != SFDA_CLEARED or source.receipt.stock_issue_status == STOCK_ISSUE_ACTIVE:
                    raise TransferOutValidationError('Booked Holding stock is blocked by SFDA or an active stock issue.')
                available_by_source[int(row.allocation_id)] = max(0, int(row.raw_remaining_qty or 0)
                    - int(row.allocated_qty or 0) - int(row.warehouse_held_qty or 0) - int(row.unavailable_shelf_qty))

    requested_by_source = dict(parsed)
    validity_date = max(business_today(), transfer_date)
    normalized: list[NormalizedTransferLine] = []
    for source_id in source_ids:
        source = sources[source_id]
        receipt = source.receipt
        from SIERRA_HEALTHCARE.app.modules.inventory.eligibility import ensure_receipt_eligible
        ensure_receipt_eligible(receipt, source.location, allow_expired=allow_expired, today=validity_date, error_type=TransferOutValidationError)
        if receipt.stock_removal is not None:
            raise TransferOutValidationError(f"Selected Inventory {receipt.display_reference} is no longer active stock.")
        if not receipt.item.is_active:
            raise TransferOutValidationError(f"Selected Item {receipt.item.item_code} is inactive.")
        if not source.location.is_active:
            raise TransferOutValidationError(f"Selected Location {location_display_name(source.location)} is no longer active.")
        if not allow_expired and receipt.exp_date < validity_date:
            raise TransferOutValidationError(
                f"Selected stock has expired: {receipt.item.item_code} / Batch {receipt.batch} "
                f"(EXP {receipt.exp_date.isoformat()})."
            )
        available = max(0, available_by_source.get(source_id, 0))
        requested = requested_by_source[source_id]
        if available <= 0:
            raise TransferOutValidationError("Selected stock source no longer has available quantity.")
        if requested > available:
            raise TransferOutValidationError(
                f"{location_display_name(source.location)} currently has only {available:,} units available "
                f"for {receipt.item.item_code} / Batch {receipt.batch}."
            )
        normalized.append(NormalizedTransferLine(source, requested, available))
    return normalized



def _parse_replacement_original_inputs(lines: Iterable[dict] | None) -> list[tuple[int, int]]:
    raw_lines = list(lines or [])
    if not raw_lines:
        raise TransferOutValidationError("Select at least one Original Item for Replacement Delivery.")
    parsed: list[tuple[int, int]] = []
    seen: set[int] = set()
    for index, row in enumerate(raw_lines, start=1):
        if not isinstance(row, dict):
            raise TransferOutValidationError(f"Original Item {index}: invalid selection payload.")
        try:
            item_id = int(row.get("item_id"))
        except (TypeError, ValueError):
            raise TransferOutValidationError(f"Original Item {index}: select a valid Item Master record.") from None
        if item_id <= 0 or item_id in seen:
            raise TransferOutValidationError("The same Original Item cannot be selected twice.")
        seen.add(item_id)
        qty = _parse_positive_integer(row.get("reference_qty"), f"Original Item {index} Reference Quantity")
        parsed.append((item_id, qty))
    return parsed


def _load_and_lock_replacement_original_lines(lines: Iterable[dict] | None) -> list[ParsedReplacementOriginalLine]:
    parsed = _parse_replacement_original_inputs(lines)
    item_ids = [item_id for item_id, _ in parsed]

    locked_ids = list(db.session.execute(
        select(Item.id)
        .where(Item.id.in_(item_ids))
        .order_by(Item.id)
        .with_for_update()
    ).scalars())
    if set(locked_ids) != set(item_ids):
        raise TransferOutValidationError("One or more Original Items no longer exist in Item Master.")

    items = {
        int(row.id): row
        for row in db.session.execute(select(Item).where(Item.id.in_(item_ids))).scalars()
    }
    requested = dict(parsed)
    result: list[ParsedReplacementOriginalLine] = []
    for item_id in item_ids:
        item = items[item_id]
        if not item.is_active:
            raise TransferOutValidationError(f"Original Item {item.item_code} is inactive in Item Master.")
        # Reference Qty is intentionally independent from Inventory, Shipment,
        # PO, Batch and Location availability. Any positive whole number is valid.
        result.append(ParsedReplacementOriginalLine(item=item, reference_qty=requested[item_id]))
    return result




def _parse_replacement_pair_inputs(pairs: Iterable[dict] | None) -> list[dict]:
    raw_pairs = list(pairs or [])
    if not raw_pairs:
        raise TransferOutValidationError("Add at least one Original -> Replacement pair.")
    parsed: list[dict] = []
    original_qty_by_item: dict[int, int] = {}
    seen_pairs: set[tuple[int, int]] = set()
    seen_sources: set[int] = set()
    for index, row in enumerate(raw_pairs, start=1):
        if not isinstance(row, dict):
            raise TransferOutValidationError(f"Replacement Pair {index}: invalid pair payload.")
        try:
            original_item_id = int(row.get("original_item_id"))
            replacement_item_id = int(row.get("replacement_item_id"))
        except (TypeError, ValueError):
            raise TransferOutValidationError(f"Replacement Pair {index}: select both Original and Replacement Items.") from None
        if original_item_id <= 0 or replacement_item_id <= 0:
            raise TransferOutValidationError(f"Replacement Pair {index}: select valid Item Master records.")
        if original_item_id == replacement_item_id:
            raise TransferOutValidationError(f"Replacement Pair {index}: Replacement Item must be different from Original Item.")
        pair_key = (original_item_id, replacement_item_id)
        if pair_key in seen_pairs:
            raise TransferOutValidationError("The same Replacement Item cannot be added twice under one Original Item.")
        seen_pairs.add(pair_key)
        original_qty = _parse_positive_integer(row.get("original_business_qty"), f"Replacement Pair {index} Original Quantity")
        previous_original_qty = original_qty_by_item.get(original_item_id)
        if previous_original_qty is not None and previous_original_qty != original_qty:
            raise TransferOutValidationError(
                f"Replacement Pair {index}: all Replacement Items under the same Original Item must use the same Original Business Quantity."
            )
        original_qty_by_item[original_item_id] = original_qty
        replacement_qty = _parse_positive_integer(row.get("replacement_physical_qty"), f"Replacement Pair {index} Replacement Quantity")
        raw_allocations = list(row.get("allocations") or [])
        if not raw_allocations:
            raise TransferOutValidationError(f"Replacement Pair {index}: select replacement Batch / Location stock.")
        allocations: list[tuple[int, int]] = []
        allocation_total = 0
        for alloc_index, alloc in enumerate(raw_allocations, start=1):
            try:
                source_id = int(alloc.get("allocation_id"))
            except (TypeError, ValueError):
                raise TransferOutValidationError(f"Replacement Pair {index} Stock {alloc_index}: select a valid stock source.") from None
            if source_id <= 0 or source_id in seen_sources:
                raise TransferOutValidationError("The same Inventory stock source cannot be used twice in one Transfer Out.")
            seen_sources.add(source_id)
            qty = _parse_positive_integer(alloc.get("quantity"), f"Replacement Pair {index} Stock {alloc_index} Quantity")
            allocations.append((source_id, qty))
            allocation_total += qty
        if allocation_total != replacement_qty:
            raise TransferOutValidationError(
                f"Replacement Pair {index}: selected stock must total exactly {replacement_qty:,} units; currently {allocation_total:,}."
            )
        parsed.append({
            "original_item_id": original_item_id,
            "original_business_qty": original_qty,
            "replacement_item_id": replacement_item_id,
            "replacement_physical_qty": replacement_qty,
            "allocations": allocations,
        })
    return parsed


def _load_and_lock_replacement_pairs(pairs: Iterable[dict] | None, *, transfer_date: date) -> list[ParsedReplacementPair]:
    parsed = _parse_replacement_pair_inputs(pairs)
    item_ids = sorted({int(row["original_item_id"]) for row in parsed} | {int(row["replacement_item_id"]) for row in parsed})
    locked_item_ids = list(db.session.execute(
        select(Item.id).where(Item.id.in_(item_ids)).order_by(Item.id).with_for_update()
    ).scalars())
    if set(locked_item_ids) != set(item_ids):
        raise TransferOutValidationError("One or more Original / Replacement Items no longer exist.")
    items = {int(row.id): row for row in db.session.execute(select(Item).where(Item.id.in_(item_ids))).scalars()}
    for item_id in item_ids:
        if not items[item_id].is_active:
            raise TransferOutValidationError(f"Item {items[item_id].item_code} is inactive in Item Master.")

    flat_allocations = [allocation for row in parsed for allocation in row["allocations"]]
    normalized = _load_and_lock_sources(flat_allocations, transfer_date=transfer_date, allow_expired=False)
    normalized_by_source = {int(row.stock_source.id): row for row in normalized}
    result: list[ParsedReplacementPair] = []
    for index, row in enumerate(parsed, start=1):
        replacement_item_id = int(row["replacement_item_id"])
        physical_lines = tuple(normalized_by_source[source_id] for source_id, _ in row["allocations"])
        wrong = [line for line in physical_lines if int(line.stock_source.receipt.item_id) != replacement_item_id]
        if wrong:
            raise TransferOutValidationError(f"Replacement Pair {index}: selected Batch / Location does not belong to the selected Replacement Item.")
        if sum(int(line.quantity) for line in physical_lines) != int(row["replacement_physical_qty"]):
            raise TransferOutValidationError(f"Replacement Pair {index}: replacement stock quantity changed. Review the allocation.")
        result.append(ParsedReplacementPair(
            original_item=items[int(row["original_item_id"])],
            original_business_qty=int(row["original_business_qty"]),
            replacement_item=items[replacement_item_id],
            replacement_physical_qty=int(row["replacement_physical_qty"]),
            physical_lines=physical_lines,
        ))
    return result

def _lock_invoice_source(actor_id, invoice_id):
    """Serialize an existing Invoice-source issue with invoice amendments.

    Manual, booking, holding and other source workflows keep their own rules.
    Canonical PO/line/invoice locks are taken before any stock-location lock.
    """
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    from SIERRA_HEALTHCARE.app.modules.invoices.services import InvoiceValidationError
    try:
        identity = _parse_positive_integer(invoice_id, 'Source Invoice ID')
        actor = db.session.get(User, actor_id) if actor_id else None
        if actor is None:
            raise PermissionError('An authorized user is required to issue stock against an invoice.')
        invoice, invoice_lines = _load_invoice(actor, identity, lock=True, active=True)
        from ..celiac_notes.source import require_independent
        require_independent([invoice.id])
    except (InvoiceValidationError, PermissionError, TypeError, ValueError) as exc:
        raise TransferOutValidationError(str(exc)) from None
    return invoice, invoice_lines


def _validate_invoice_source_quantities(invoice, invoice_lines, requested):
    """Exact item IDs only; never infer line lineage from an invoice number."""
    limits = {}
    for line in invoice_lines:
        limits[line.item_id] = limits.get(line.item_id, 0) + line.effective_qty
    returns = confirmed_return_qty_by_transfer_line_subquery()
    # Ordinary issues have exact item quantities. For legacy replacement issues
    # keep original business coverage until its existing reconciliation resolves
    # a returned replacement; physical replacement units are not original units.
    prior = dict(db.session.execute(select(TransferOutLine.item_id,
        func.sum(TransferOutLine.quantity - func.coalesce(returns.c.returned_qty, 0)))
        .join(TransferOut, TransferOut.id == TransferOutLine.transfer_out_id)
        .outerjoin(returns, returns.c.transfer_out_line_id == TransferOutLine.id)
        .where(TransferOut.source_type == 'Invoice', TransferOut.source_record_id == invoice.id,
            TransferOut.status == 'Confirmed', TransferOut.replacement_mode.is_(False))
        .group_by(TransferOutLine.item_id)).all())
    for identity, qty in db.session.execute(select(TransferOutReplacementOriginalLine.item_id,
            func.sum(TransferOutReplacementOriginalLine.reference_qty))
            .join(TransferOut, TransferOut.id == TransferOutReplacementOriginalLine.transfer_out_id)
            .where(TransferOut.source_type == 'Invoice', TransferOut.source_record_id == invoice.id,
                TransferOut.status == 'Confirmed', TransferOut.replacement_mode.is_(True))
            .group_by(TransferOutReplacementOriginalLine.item_id)):
        prior[identity] = int(prior.get(identity, 0)) + int(qty)
    for identity, qty in requested.items():
        remaining = max(0, limits.get(identity, 0) - int(prior.get(identity, 0)))
        if qty > remaining:
            raise TransferOutValidationError('The source invoice no longer covers the selected item quantity. Review its current items and completed transfers before issuing stock.')


def confirm_transfer_out(
    *,
    actor_id: int | None,
    destination_type,
    destination_name,
    external_reference,
    transfer_date,
    remarks,
    lines: Iterable[dict],
    replacement_mode: bool = False,
    original_lines: Iterable[dict] | None = None,
    replacement_pairs: Iterable[dict] | None = None,
    commit: bool = True,
    source_type: str = "Manual",
    source_record_id: int | None = None,
    _holding_sources: dict[int, int] | None = None,
    _customer_delivery=None,
    _internal_destination_id=None,
    verification_key=None,
) -> TransferOut:
    destination_type_clean = _clean_text(destination_type, "Destination Type", required=True, max_length=32)
    if destination_type_clean not in DESTINATION_TYPES:
        raise TransferOutValidationError("Select a valid Destination Type.")
    special_destination = destination_type_clean == EXPIRED_OR_DAMAGED_DESTINATION
    if special_destination and replacement_mode:
        raise TransferOutValidationError("Expired or Damaged Transfer Out does not use Replacement transfer type.")
    destination_name_clean = None if special_destination else _clean_text(destination_name, "Destination Name", required=True, max_length=500)
    external_reference_clean = _clean_text(external_reference, "External Reference", max_length=255)
    remarks_clean = _clean_text(remarks, "Remarks", max_length=2000)
    transfer_date_value = _parse_transfer_date(transfer_date)
    direct_pairs_requested = bool(replacement_mode and replacement_pairs)
    parsed = [] if direct_pairs_requested else _parse_line_inputs(lines)

    # Every customer entry point uses the same exact, server-validated source
    # capability. A generic source label is never an exemption.
    if _customer_delivery is not None:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import validate_transfer_capability
        if direct_pairs_requested or replacement_mode or commit:
            raise TransferOutValidationError('Customer delivery posts its shared physical pool and source links in one transaction.')
        validate_transfer_capability(_customer_delivery, actor_id, parsed)
    elif not special_destination:
        from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
        from SIERRA_HEALTHCARE.app.core.models import User
        from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
        if _internal_destination_id is None or destination_type_clean not in {'Branch', 'Other Warehouse'}:
            raise TransferOutValidationError('Connect an Invoice or Delivery Note through Customer Delivery before confirming customer stock.')
        authorize(db.session.get(User, actor_id), 'transfer_out', edit=True)
        warehouse = db.session.scalar(select(Warehouse).where(Warehouse.id == _parse_positive_integer(_internal_destination_id, 'Destination Warehouse'), Warehouse.is_active.is_(True)).with_for_update(read=True))
        if warehouse is None:
            raise TransferOutValidationError('Select an active destination Warehouse for this internal movement.')
        destination_name_clean = warehouse.warehouse_code

    try:
        from ...core.models import User
        from . import verification
        claim = verification.claim_manual(actor_id, verification_key, destination_type_clean,
                _internal_destination_id, destination_name_clean, external_reference_clean, transfer_date_value, parsed) if verification_key else None
        if claim and claim.transfer_id:
            return verification._transfer(db.session.get(User, actor_id), claim.transfer_id)
        source_type_clean = str(source_type or "Manual").strip()
        if source_type_clean not in {"Manual", "Invoice", "Internal Transfer", "Return", "Other", "Customer Delivery", "Delivery Note"}:
            raise TransferOutValidationError("Transfer Out Source Type is invalid.")
        invoice_source = _lock_invoice_source(actor_id, source_record_id) if source_type_clean == 'Invoice' else None
        replacement_pairs_normalized = _load_and_lock_replacement_pairs(replacement_pairs, transfer_date=transfer_date_value) if direct_pairs_requested else []
        replacement_originals = _load_and_lock_replacement_original_lines(original_lines) if replacement_mode and not direct_pairs_requested else []
        normalized = (
            [line for pair in replacement_pairs_normalized for line in pair.physical_lines]
            if direct_pairs_requested else
            _load_and_lock_sources(parsed, transfer_date=transfer_date_value, allow_expired=special_destination, _holding_sources=_holding_sources,
                _booked_sources=dict(parsed) if _customer_delivery is not None and (_customer_delivery.context.get("bookings") or _customer_delivery.context.get("request")) else None)
        )
        if _customer_delivery is not None:
            # Recheck the reviewed positions after acquiring canonical inventory
            # locks. A concurrent issue may leave enough stock but change the review.
            reviewed = {p['allocation_id']:p['stock'] for group in _customer_delivery.groups
                        for p in group['physical'] if p.get('reviewed')}
            for line in normalized:
                position = line.stock_source
                prior = reviewed.get(position.id)
                if prior is None:
                    continue
                receipt = position.receipt
                if (line.available_before != int(prior['available_qty'])
                        or receipt.id != int(prior['inventory_id']) or position.location_id != int(prior['location_id'])
                        or receipt.item_id != int(prior['item_id']) or receipt.batch != prior['batch']
                        or receipt.mfg_date != prior['mfg_date'] or receipt.exp_date != prior['exp_date']):
                    raise TransferOutValidationError(f"{prior['item_code']} · batch {prior['batch']} changed. Review the selected stock.")
        claim = verification.check(claim, _customer_delivery, normalized, destination_name_clean or destination_type_clean, transfer_date_value)
        confirmed_total = sum(int(row.quantity) for row in normalized)
        if invoice_source:
            requested = {}
            quantities = ((p.original_item.id, p.original_business_qty) for p in replacement_pairs_normalized) if direct_pairs_requested else (
                ((p.item.id, p.reference_qty) for p in replacement_originals) if replacement_mode else
                ((line.stock_source.receipt.item_id, line.quantity) for line in normalized))
            for identity, qty in quantities: requested[identity] = requested.get(identity, 0) + int(qty)
            _validate_invoice_source_quantities(*invoice_source, requested)
        now = utcnow()
        transfer = TransferOut(
            transfer_ref=next_serial_reference("TRO", pad=6),
            source_type=source_type_clean,
            source_record_id=int(source_record_id) if source_record_id is not None else None,
            replacement_mode=bool(replacement_mode),
            destination_type=destination_type_clean,
            destination_name=destination_name_clean,
            external_reference=external_reference_clean,
            transfer_date=transfer_date_value,
            remarks=remarks_clean,
            status="Confirmed",
            created_by=actor_id,
            created_at=now,
            confirmed_by=actor_id,
            confirmed_at=now,
            updated_at=now,
        )
        db.session.add(transfer)
        db.session.flush()

        replacement_audit_lines: list[dict] = []
        replacement_pair_by_source: dict[int, TransferOutReplacementOriginalLine] = {}
        if direct_pairs_requested:
            for pair in replacement_pairs_normalized:
                reference = TransferOutReplacementOriginalLine(
                    transfer_out_id=transfer.id,
                    purchase_order_id=None,
                    purchase_order_line_id=None,
                    item_id=pair.original_item.id,
                    reference_qty=pair.original_business_qty,
                    replacement_item_id=pair.replacement_item.id,
                    replacement_qty=pair.replacement_physical_qty,
                    created_at=now,
                )
                db.session.add(reference)
                db.session.flush()
                for physical in pair.physical_lines:
                    replacement_pair_by_source[int(physical.stock_source.id)] = reference
                replacement_audit_lines.append({
                    "replacement_original_line_id": int(reference.id),
                    "source": "ITEM_MASTER",
                    "original_item_id": int(pair.original_item.id),
                    "original_item_code": pair.original_item.item_code,
                    "original_item_name": pair.original_item.item_name,
                    "original_business_qty": int(pair.original_business_qty),
                    "replacement_item_id": int(pair.replacement_item.id),
                    "replacement_item_code": pair.replacement_item.item_code,
                    "replacement_item_name": pair.replacement_item.item_name,
                    "replacement_physical_qty": int(pair.replacement_physical_qty),
                    "inventory_restricted": False,
                    "shipment_restricted": False,
                })
        else:
            for original in replacement_originals:
                item = original.item
                reference = TransferOutReplacementOriginalLine(
                    transfer_out_id=transfer.id,
                    purchase_order_id=None,
                    purchase_order_line_id=None,
                    item_id=item.id,
                    reference_qty=original.reference_qty,
                    created_at=now,
                )
                db.session.add(reference)
                db.session.flush()
                replacement_audit_lines.append({
                    "replacement_original_line_id": int(reference.id),
                    "source": "ITEM_MASTER",
                    "purchase_order_id": None,
                    "purchase_order_line_id": None,
                    "po_ref": None,
                    "item_id": int(item.id),
                    "item_code": item.item_code,
                    "item_name": item.item_name,
                    "reference_qty": int(original.reference_qty),
                    "inventory_restricted": False,
                    "shipment_restricted": False,
                })

        audit_lines: list[dict] = []
        batch_line_by_receipt: dict[int, TransferOutBatchLine] = {}
        for normalized_line in normalized:
            source = normalized_line.stock_source
            receipt = source.receipt
            batch_line = batch_line_by_receipt.get(int(receipt.id))
            if batch_line is None:
                batch_line = TransferOutBatchLine(
                    transfer_out=transfer,
                    inventory_receipt_id=receipt.id,
                    item_id=receipt.item_id,
                    batch=receipt.batch,
                    mfg_date=receipt.mfg_date,
                    exp_date=receipt.exp_date,
                    created_at=now,
                )
                db.session.add(batch_line)
                db.session.flush()
                batch_line_by_receipt[int(receipt.id)] = batch_line
            line = TransferOutLine(
                transfer_out=transfer,
                batch_line_id=batch_line.id,
                inventory_receipt_id=receipt.id,
                inventory_receipt_location_id=source.id,
                item_id=receipt.item_id,
                location_id=source.location_id,
                replacement_pair_id=(replacement_pair_by_source.get(int(source.id)).id if replacement_pair_by_source.get(int(source.id)) else None),
                quantity=normalized_line.quantity,
                batch=receipt.batch,
                mfg_date=receipt.mfg_date,
                exp_date=receipt.exp_date,
                created_at=now,
            )
            db.session.add(line)
            db.session.flush()

            available_after = normalized_line.available_before - normalized_line.quantity
            replacement_reference = replacement_pair_by_source.get(int(source.id))
            metadata = {
                "transfer_out_id": transfer.id,
                "transfer_ref": transfer.transfer_ref,
                "transfer_line_id": line.id,
                "replacement_mode": bool(transfer.replacement_mode),
                "inventory_receipt_location_id": source.id,
                "inventory_ref": receipt.inventory_ref,
                "item_id": receipt.item_id,
                "item_code": receipt.item.item_code,
                "item_name": receipt.item.item_name,
                "batch": receipt.batch,
                "location_id": source.location_id,
                "location": location_display_name(source.location),
                "quantity": normalized_line.quantity,
                "destination_type": transfer.destination_type,
                "destination_name": transfer.destination_name,
                "external_reference": transfer.external_reference,
                "available_before": normalized_line.available_before,
                "available_after": available_after,
                "allocations": [{
                    "location_id": source.location_id,
                    "location": location_display_name(source.location),
                    "quantity": normalized_line.quantity,
                }],
            }
            if replacement_reference is not None:
                metadata.update({
                    "replacement_original_line_id": int(replacement_reference.id),
                    "replacement_original_item_id": int(replacement_reference.item_id),
                    "replacement_original_item_code": replacement_reference.item.item_code,
                    "replacement_original_item_name": replacement_reference.item.item_name,
                    "replacement_original_qty": int(replacement_reference.reference_qty),
                })
            destination_display = transfer.destination_label
            record_stock_activity(
                receipt=receipt,
                activity_type="TRANSFER_OUT",
                reason=f"Transfer Out {transfer.transfer_ref} — {destination_display}.",
                actor_id=actor_id,
                old_quantity=normalized_line.available_before,
                new_quantity=available_after,
                metadata=metadata,
            )
            audit_lines.append(metadata)

        add_audit_event(
            module="transfer_out",
            action="transfer_out_confirmed",
            summary=(f"{transfer.transfer_ref} Replacement Delivery confirmed to {transfer.destination_label}; {confirmed_total:,} units transferred out." if transfer.replacement_mode else f"{transfer.transfer_ref} confirmed — {transfer.destination_label}; {confirmed_total:,} units transferred out."),
            entity_type="transfer_out",
            entity_id=transfer.id,
            reference=transfer.transfer_ref,
            metadata={
                "source_type": transfer.source_type,
                "replacement_mode": bool(transfer.replacement_mode),
                "replacement_original_lines": replacement_audit_lines,
                "destination_type": transfer.destination_type,
                "destination_name": transfer.destination_name,
                "external_reference": transfer.external_reference,
                "transfer_date": transfer.transfer_date.isoformat(),
                "remarks": transfer.remarks,
                "total_quantity": confirmed_total,
                "line_count": len(normalized),
                "lines": audit_lines,
                "verification_id": str(claim.id) if claim else None,
            },
            actor_id=actor_id,
        )
        db.session.flush()
        verification.bind(claim, transfer)
        item_codes = [str(row.get("item_code") or "").strip() for row in audit_lines if str(row.get("item_code") or "").strip()]
        item_summary = ", ".join(dict.fromkeys(item_codes))
        transfer_message = f"{transfer.transfer_ref} has been confirmed" + (f" for Item {item_summary}" if item_summary else "") + f". Quantity: {confirmed_total:,} pcs."
        emit_permission_event(
            event_code="TRANSFER_OUT_CONFIRMED", permission_key="transfer_out", capability="view",
            exclude_user_ids=((actor_id,) if actor_id is not None else ()), message=transfer_message,
            source_type="TRANSFER", source_id=transfer.id, target_action="TRANSFER_OUT",
            event_key=f"transfer-out-confirmed:{transfer.id}", reference=transfer.transfer_ref,
        )
        if transfer.source_type == "Internal Transfer" and transfer.source_record_id is not None:
            emit_permission_event(
                event_code="TRANSFER_OUT_CONFIRMED", permission_key="operations_booked_qty", capability="view",
                exclude_user_ids=((actor_id,) if actor_id is not None else ()), message=transfer_message,
                source_type="BOOKING", source_id=int(transfer.source_record_id), target_action="BOOKING_DETAIL",
                event_key=f"transfer-out-confirmed:{transfer.id}", reference=transfer.transfer_ref,
            )
        if commit:
            db.session.commit()
        return transfer
    except TransferOutValidationError:
        db.session.rollback()
        raise
    except IntegrityError:
        db.session.rollback()
        raise TransferOutValidationError("Transfer Out could not be confirmed because the stock changed or database validation failed. Refresh the stock source and try again.") from None
    except Exception:
        db.session.rollback()
        raise


def _parse_return_groups(groups: Iterable[dict]) -> list[ParsedReturnGroup]:
    raw_groups = list(groups or [])
    if not raw_groups:
        raise TransferOutValidationError("Select at least one Transfer Out line to return.")
    parsed: list[ParsedReturnGroup] = []
    seen_inventory: set[int] = set()
    for index, group in enumerate(raw_groups, start=1):
        try:
            inventory_id = int(group.get("inventory_id"))
        except (TypeError, ValueError):
            raise TransferOutValidationError(f"Return Item {index}: invalid Inventory source.") from None
        if inventory_id <= 0 or inventory_id in seen_inventory:
            raise TransferOutValidationError("The same Inventory batch cannot be added twice to one Return.")
        seen_inventory.add(inventory_id)
        return_qty = _parse_positive_integer(group.get("return_qty"), f"Return Item {index} quantity")
        raw_locations = list(group.get("locations") or [])
        if not raw_locations:
            raise TransferOutValidationError(f"Return Item {index}: allocate the returned stock to at least one Location.")
        locations: list[tuple[int, int]] = []
        seen_locations: set[int] = set()
        for loc_index, row in enumerate(raw_locations, start=1):
            try:
                location_id = int(row.get("location_id"))
            except (TypeError, ValueError):
                raise TransferOutValidationError(f"Return Item {index}, Location {loc_index}: select a valid Location.") from None
            if location_id <= 0 or location_id in seen_locations:
                raise TransferOutValidationError(f"Return Item {index}: the same Location cannot be selected twice.")
            seen_locations.add(location_id)
            qty = _parse_positive_integer(row.get("quantity"), f"Return Item {index}, Location {loc_index} quantity")
            locations.append((location_id, qty))
        if sum(qty for _, qty in locations) != return_qty:
            raise TransferOutValidationError(
                f"Return Item {index}: Location quantities must total exactly {return_qty:,}."
            )
        parsed.append(ParsedReturnGroup(inventory_id, return_qty, tuple(locations)))
    return parsed


def confirm_transfer_return(
    *,
    transfer_out_id: int,
    actor_id: int | None,
    reason,
    groups: Iterable[dict],
    idempotency_key: str | None = None,
    coverage_adjustments=None,
    coverage_reason=None,
    commit=True,
) -> TransferOutReturn:
    """Create one auditable stock return linked to the immutable original TRO.

    UI groups exact TRO source lines by Inventory lot/batch. Under the lock this
    service allocates each requested group quantity back across the exact original
    TransferOutLine rows, preserving source lineage while allowing new return racks.
    """
    reason_clean = _clean_text(reason, "Reason for Return / Cancellation", required=True, max_length=2000)
    parsed = _parse_return_groups(groups)

    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.accounting import request_token
    try:
        token = request_token(idempotency_key)
    except ValueError as exc:
        raise TransferOutValidationError("A valid Return request identity is required. Reload the Return form.") from exc
    normalized_coverage = []
    if coverage_adjustments:
        if not isinstance(coverage_adjustments, list) or len(coverage_adjustments) > 500:
            raise TransferOutValidationError("Select valid original coverage corrections.")
        for row in coverage_adjustments:
            if not isinstance(row, dict) or bool(row.get('coverage_id')) == bool(row.get('reconciliation_coverage_id')):
                raise TransferOutValidationError("Each correction requires one exact original coverage identity.")
            key = 'coverage_id' if row.get('coverage_id') else 'reconciliation_coverage_id'
            normalized_coverage.append({key: _parse_positive_integer(row[key], 'Coverage ID'),
                'released_qty': _parse_positive_integer(row.get('released_qty'), 'Released original quantity')})
        normalized_coverage.sort(key=lambda row: (row.get('coverage_id', 0), row.get('reconciliation_coverage_id', 0)))
    correction_reason = _clean_text(coverage_reason, "Original coverage correction reason", required=bool(normalized_coverage), max_length=2000)
    signature = {"transfer_id": int(transfer_out_id), "reason": reason_clean,
        "groups": sorted((g.inventory_receipt_id, g.return_qty, sorted(g.locations)) for g in parsed)}
    # Preserve historical physical-only retry identities byte-for-byte.
    if normalized_coverage:signature.update(coverage_adjustments=normalized_coverage, coverage_reason=correction_reason)
    digest = hashlib.sha256(json.dumps(signature, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    try:
        lock = int.from_bytes(hashlib.sha256(f"apex-return:{actor_id}:{token}".encode()).digest()[:8], "big", signed=True)
        db.session.execute(select(func.pg_advisory_xact_lock(lock)))
        previous = db.session.scalar(select(TransferOutReturn).where(
            TransferOutReturn.created_by == actor_id, TransferOutReturn.idempotency_key == token))
        if previous:
            if previous.request_hash != digest or int(previous.transfer_out_id) != int(transfer_out_id):
                raise TransferOutValidationError("This Return request was already confirmed with different details. Review its existing Return reference before creating another request.")
            if commit: db.session.commit()
            return previous
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import lock_transfer_sources
        customer_source_context = lock_transfer_sources(int(transfer_out_id), actor_id)
        from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
        lifecycle.lock_transfer_context(int(transfer_out_id))
        transfer = db.session.execute(
            select(TransferOut).where(TransferOut.id == int(transfer_out_id)).with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if transfer is None:
            raise TransferOutValidationError("The original Transfer Out no longer exists.")
        if transfer.status != "Confirmed":
            raise TransferOutValidationError("Only a confirmed Transfer Out can be returned.")

        original_lines = list(
            db.session.execute(
                select(TransferOutLine)
                .where(TransferOutLine.transfer_out_id == transfer.id)
                .order_by(TransferOutLine.id)
                .with_for_update()
            ).scalars()
        )
        if not original_lines:
            raise TransferOutValidationError("The original Transfer Out has no stock lines to return.")

        line_ids = [int(line.id) for line in original_lines]
        returned_subq = confirmed_return_qty_by_transfer_line_subquery("confirm_return_line_totals")
        returned_by_line = {
            int(row.transfer_out_line_id): int(row.returned_qty or 0)
            for row in db.session.execute(
                select(returned_subq.c.transfer_out_line_id, returned_subq.c.returned_qty)
                .where(returned_subq.c.transfer_out_line_id.in_(line_ids))
            )
        }

        lines_by_inventory: dict[int, list[TransferOutLine]] = {}
        for line in original_lines:
            lines_by_inventory.setdefault(int(line.inventory_receipt_id), []).append(line)

        requested_inventory_ids = [group.inventory_receipt_id for group in parsed]
        missing = [value for value in requested_inventory_ids if value not in lines_by_inventory]
        if missing:
            raise TransferOutValidationError("One or more selected return Items do not belong to this Transfer Out.")

        from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import lock_inventory_receipts
        try:
            receipts, _ = lock_inventory_receipts(requested_inventory_ids)
        except ValueError as exc:
            raise TransferOutValidationError(str(exc)) from exc
        if set(receipts) != set(requested_inventory_ids):
            raise TransferOutValidationError("One or more Inventory roots no longer exist.")
        for receipt in receipts.values():
            if receipt.stock_removal is not None:
                raise TransferOutValidationError(f"Inventory {receipt.display_reference} has been removed and cannot receive returned stock.")

        all_location_ids = sorted({location_id for group in parsed for location_id, _ in group.locations})
        locations = {
            location.id: location
            for location in db.session.execute(
                select(Location).where(Location.id.in_(all_location_ids)).order_by(Location.id).with_for_update().options(selectinload(Location.warehouse))
            ).scalars()
        }
        if set(locations) != set(all_location_ids):
            raise TransferOutValidationError("One or more return Locations no longer exist.")
        for location in locations.values():
            if location.location_kind == "WAREHOUSE_HOLDING":
                raise TransferOutValidationError("Transfer Return must use a physical return destination, not a Holding Area. Existing Holdings are not recreated.")
            if not location.is_active:
                raise TransferOutValidationError(f"Location {location_display_name(location)} is inactive.")
            if location.location_kind == "AISLE":
                from SIERRA_HEALTHCARE.app.modules.warehouse_map.aisle_locations import require_eligible_aisle
                require_eligible_aisle(location, TransferOutValidationError)

        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHoldingTransfer, WarehouseStockHoldingLine, WarehouseStockHolding
        holding_warehouses = set(db.session.scalars(select(WarehouseStockHolding.warehouse_id)
            .join(WarehouseStockHoldingLine, WarehouseStockHoldingLine.holding_id == WarehouseStockHolding.id)
            .join(WarehouseStockHoldingTransfer, WarehouseStockHoldingTransfer.holding_line_id == WarehouseStockHoldingLine.id)
            .where(WarehouseStockHoldingTransfer.transfer_out_id == transfer.id)))
        if holding_warehouses:
            from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import validate_return_location
            if len(holding_warehouses) != 1:
                raise TransferOutValidationError("Holding return lineage requires Admin review.")
            for location in locations.values():
                try:
                    validate_return_location(location, next(iter(holding_warehouses)))
                except ValueError as exc:
                    raise TransferOutValidationError(str(exc)) from exc

        # Revalidate returnable quantities while the original TRO lines are locked.
        returnable_by_inventory: dict[int, int] = {}
        source_parts_by_inventory: dict[int, list[tuple[TransferOutLine, int]]] = {}
        for inventory_id, source_lines in lines_by_inventory.items():
            parts: list[tuple[TransferOutLine, int]] = []
            total = 0
            for line in source_lines:
                returnable = max(0, int(line.quantity) - returned_by_line.get(int(line.id), 0))
                if returnable:
                    parts.append((line, returnable))
                    total += returnable
            returnable_by_inventory[inventory_id] = total
            source_parts_by_inventory[inventory_id] = parts

        for group in parsed:
            returnable = returnable_by_inventory.get(group.inventory_receipt_id, 0)
            if group.return_qty > returnable:
                receipt = receipts[group.inventory_receipt_id]
                raise TransferOutValidationError(
                    f"{receipt.item.item_code} / Batch {receipt.batch} has only {returnable:,} units still returnable."
                )

        # Lock any existing root/location allocation rows. Receipt row locks above
        # serialize creation of a new zero-baseline return location anchor.
        existing_allocations = {
            (int(row.receipt_id), int(row.location_id)): row
            for row in db.session.execute(
                select(InventoryReceiptLocation)
                .where(
                    InventoryReceiptLocation.receipt_id.in_(requested_inventory_ids),
                    InventoryReceiptLocation.location_id.in_(all_location_ids),
                )
                .order_by(InventoryReceiptLocation.id)
                .with_for_update()
            ).scalars()
        }
        now = utcnow()
        allocation_for_pair: dict[tuple[int, int], InventoryReceiptLocation] = dict(existing_allocations)
        for group in parsed:
            for location_id, _ in group.locations:
                key = (group.inventory_receipt_id, location_id)
                if key not in allocation_for_pair:
                    anchor = InventoryReceiptLocation(
                        receipt_id=group.inventory_receipt_id,
                        location_id=location_id,
                        quantity=0,
                        created_at=now,
                        updated_at=now,
                    )
                    db.session.add(anchor)
                    db.session.flush()
                    allocation_for_pair[key] = anchor

        destination_allocation_ids = [int(allocation_for_pair[(g.inventory_receipt_id, location_id)].id) for g in parsed for location_id, _ in g.locations]
        balance_subq = inventory_location_balance_subquery("return_destination_old_balance")
        old_balance = {
            int(row.allocation_id): int(row.remaining_qty or 0)
            for row in db.session.execute(
                select(balance_subq.c.allocation_id, balance_subq.c.remaining_qty)
                .where(balance_subq.c.allocation_id.in_(destination_allocation_ids))
            )
        }

        return_txn = TransferOutReturn(
            idempotency_key=token, request_hash=digest,
            return_ref=next_serial_reference("TRR", pad=6),
            transfer_out_id=transfer.id,
            reason=reason_clean,
            status="Confirmed",
            created_by=actor_id,
            created_at=now,
            confirmed_by=actor_id,
            confirmed_at=now,
        )
        db.session.add(return_txn)
        db.session.flush()

        returned_to_allocation: dict[int, int] = {}
        activity_context: dict[int, dict] = {}
        audit_groups: list[dict] = []

        for group in parsed:
            receipt = receipts[group.inventory_receipt_id]
            qty_to_source = group.return_qty
            source_parts: list[tuple[TransferOutLine, int]] = []
            for original_line, line_returnable in source_parts_by_inventory[group.inventory_receipt_id]:
                if qty_to_source <= 0:
                    break
                use = min(qty_to_source, line_returnable)
                if use > 0:
                    source_parts.append((original_line, use))
                    qty_to_source -= use
            if qty_to_source != 0:
                raise TransferOutValidationError("Return quantity could not be reconciled to the original Transfer Out lines.")

            destination_remaining = [
                [allocation_for_pair[(group.inventory_receipt_id, location_id)], locations[location_id], qty]
                for location_id, qty in group.locations
            ]
            group_return_line_ids: list[int] = []
            for original_line, source_qty in source_parts:
                return_line = TransferOutReturnLine(
                    return_transaction=return_txn,
                    transfer_out_line_id=original_line.id,
                    inventory_receipt_id=receipt.id,
                    item_id=receipt.item_id,
                    return_qty=source_qty,
                    batch=receipt.batch,
                    mfg_date=receipt.mfg_date,
                    exp_date=receipt.exp_date,
                    created_at=now,
                )
                db.session.add(return_line)
                db.session.flush()
                group_return_line_ids.append(int(return_line.id))

                remaining_source_qty = source_qty
                for destination in destination_remaining:
                    allocation, location, remaining_dest_qty = destination
                    if remaining_source_qty <= 0:
                        break
                    if remaining_dest_qty <= 0:
                        continue
                    use = min(remaining_source_qty, remaining_dest_qty)
                    db.session.add(TransferOutReturnLocation(
                        return_line_id=return_line.id,
                        inventory_receipt_location_id=allocation.id,
                        location_id=location.id,
                        quantity=use,
                        created_at=now,
                    ))
                    allocation_id = int(allocation.id)
                    returned_to_allocation[allocation_id] = returned_to_allocation.get(allocation_id, 0) + use
                    activity_context.setdefault(allocation_id, {
                        "receipt": receipt,
                        "allocation": allocation,
                        "location": location,
                        "return_line_ids": [],
                    })["return_line_ids"].append(int(return_line.id))
                    destination[2] -= use
                    remaining_source_qty -= use
                if remaining_source_qty != 0:
                    raise TransferOutValidationError("Return Location allocation could not be reconciled to the selected Return quantity.")

            if any(int(row[2]) != 0 for row in destination_remaining):
                raise TransferOutValidationError("Return Location allocations do not equal the selected Return quantity.")

            audit_groups.append({
                "inventory_receipt_id": receipt.id,
                "inventory_ref": receipt.inventory_ref,
                "item_id": receipt.item_id,
                "item_code": receipt.item.item_code,
                "item_name": receipt.item.item_name,
                "batch": receipt.batch,
                "return_qty": group.return_qty,
                "return_line_ids": group_return_line_ids,
                "locations": [
                    {
                        "location_id": location_id,
                        "location": location_display_name(locations[location_id]),
                        "quantity": qty,
                    }
                    for location_id, qty in group.locations
                ],
            })

        db.session.flush()

        for allocation_id, returned_qty in returned_to_allocation.items():
            context = activity_context[allocation_id]
            receipt = context["receipt"]
            allocation = context["allocation"]
            location = context["location"]
            before = old_balance.get(allocation_id, 0)
            after = before + returned_qty
            metadata = {
                "transfer_return_id": return_txn.id,
                "return_ref": return_txn.return_ref,
                "transfer_out_id": transfer.id,
                "transfer_ref": transfer.transfer_ref,
                "return_line_ids": sorted(set(context["return_line_ids"])),
                "inventory_receipt_location_id": allocation.id,
                "inventory_ref": receipt.inventory_ref,
                "item_id": receipt.item_id,
                "item_code": receipt.item.item_code,
                "item_name": receipt.item.item_name,
                "batch": receipt.batch,
                "location_id": location.id,
                "location": location_display_name(location),
                "quantity": returned_qty,
                "reason": reason_clean,
                "available_before": before,
                "available_after": after,
            }
            record_stock_activity(
                receipt=receipt,
                activity_type="TRANSFER_RETURN",
                reason=f"Transfer Return {return_txn.return_ref} against {transfer.transfer_ref}: {reason_clean}",
                actor_id=actor_id,
                old_quantity=before,
                new_quantity=after,
                metadata=metadata,
            )

        try:
            lifecycle.synchronize(transfer, actor_id=actor_id, return_txn=return_txn)
        except ValueError as exc:
            raise TransferOutValidationError(str(exc)) from exc

        from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import record_transfer_return
        from SIERRA_HEALTHCARE.app.core.models import User
        if normalized_coverage:
            from uuid import uuid5, NAMESPACE_URL
            from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import adjust_replacement_return_coverage
            try:
                adjust_replacement_return_coverage(db.session.get(User, actor_id), {
                    'request_key': str(uuid5(NAMESPACE_URL, f'customer-return-coverage:{actor_id}:{token}')),
                    'transfer_return_id': str(return_txn.id), 'reason': correction_reason,
                    'adjustments': normalized_coverage})
            except (PermissionError, ValueError) as exc:
                raise TransferOutValidationError(str(exc)) from exc
        record_transfer_return(db.session.get(User, actor_id), transfer, return_txn, customer_source_context)
        total_returned = sum(group.return_qty for group in parsed)
        add_audit_event(
            module="transfer_out",
            action="transfer_out_return_confirmed",
            summary=f"{return_txn.return_ref} returned {total_returned:,} units to Inventory against {transfer.transfer_ref}.",
            entity_type="transfer_out_return",
            entity_id=return_txn.id,
            reference=return_txn.return_ref,
            metadata={
                "transfer_out_id": transfer.id,
                "transfer_ref": transfer.transfer_ref,
                "reason": reason_clean,
                "total_returned": total_returned,
                "groups": audit_groups,
            },
            actor_id=actor_id,
        )
        db.session.flush()
        return_message = f"{return_txn.return_ref} has returned {total_returned:,} pcs to inventory against {transfer.transfer_ref}."
        emit_event(
            event_code="TRANSFER_RETURN_CONFIRMED", user_ids=(transfer.created_by,), permission_key="transfer_out",
            exclude_user_ids=((actor_id,) if actor_id is not None else ()), message=return_message,
            source_type="TRANSFER", source_id=return_txn.id, target_action="TRANSFER_RETURN",
            event_key=f"transfer-return-confirmed:{return_txn.id}", reference=return_txn.return_ref,
        )
        emit_permission_event(
            event_code="TRANSFER_RETURN_CONFIRMED", permission_key="transfer_return", capability="view",
            exclude_user_ids=((actor_id,) if actor_id is not None else ()), message=return_message,
            source_type="TRANSFER", source_id=return_txn.id, target_action="TRANSFER_RETURN",
            event_key=f"transfer-return-confirmed:{return_txn.id}", reference=return_txn.return_ref,
        )
        if commit: db.session.commit()
        return return_txn
    except TransferOutValidationError:
        db.session.rollback()
        raise
    except IntegrityError as exc:
        db.session.rollback()
        constraint = getattr(getattr(exc, "orig", None), "diag", None)
        constraint_name = getattr(constraint, "constraint_name", None)
        if constraint_name in {"uq_transfer_out_return_lines_source_once", "uq_transfer_out_return_locations_once"}:
            raise TransferOutValidationError(
                "The same Transfer Out stock source or return Location was selected more than once. Review the Return and try again."
            ) from None
        if constraint_name == "uq_inventory_receipt_location_once":
            raise TransferOutValidationError(
                "The selected return Location changed while this Return was being confirmed. Review the Location allocation and try again."
            ) from None
        if constraint_name in {
            "ck_transfer_out_return_lines_qty_positive",
            "ck_transfer_out_return_locations_qty_positive",
        }:
            raise TransferOutValidationError("Return quantities must be whole numbers greater than zero.") from None
        raise TransferOutValidationError(
            "Transfer Return could not be confirmed because returnable stock or Location data changed. Review the Return and try again."
        ) from None
    except Exception:
        db.session.rollback()
        raise
