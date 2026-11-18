from __future__ import annotations

from flask import current_app

from datetime import date, datetime
import html
import re

from sqlalchemy import exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.change_control import ChangeReasonError, normalize_reason
from SIERRA_HEALTHCARE.app.core.email import EmailAttachment
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions, verify_current_password
from SIERRA_HEALTHCARE.app.core.timezone import business_today, format_business_date, utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User, AuditEvent
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.email_connections.erp_transport import normalize_recipients
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_placed, is_sierra_supplier
from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceipt, InventoryReceipt
from SIERRA_HEALTHCARE.app.modules.notifications.services import emit_event, emit_permission_event
from SIERRA_HEALTHCARE.app.modules.damage_reports.models import WarehouseDamageReport
from SIERRA_HEALTHCARE.app.modules.shortage_reports.models import WarehouseShortageReport
from SIERRA_HEALTHCARE.app.modules.procurement.models import (
    APPROVED_CANCELLATION_ACTIONS,
    CANCEL_ACTION_APPROVE_FULL,
    CANCEL_ACTION_APPROVE_PARTIAL,
    CANCEL_ACTION_CANNOT,
    CANCEL_ACTION_DIRECT_FULL,
    CANCEL_ACTION_DIRECT_PARTIAL,
    CANCEL_REQUEST_APPROVED,
    CANCEL_REQUEST_PARTIAL,
    CANCEL_REQUEST_PENDING,
    CANCEL_REQUEST_REJECTED,
    CANCEL_TYPE_FULL,
    CANCEL_TYPE_PARTIAL,
    EMAIL_DELIVERY_USER_OAUTH,
    PO_EMAIL_FAILED,
    PO_EMAIL_NOT_SENT,
    PO_EMAIL_SENT,
    PO_STATUS_ARRIVED,
    PO_STATUS_CLEARED_PORT,
    PO_STATUS_ARRIVED_WAREHOUSE,
    PO_STATUS_RECEIVED_WAREHOUSE,
    PO_STATUS_CANCELLED,
    PO_STATUS_CANCELLATION_REQUESTED,
    PO_STATUS_DRAFT,
    PO_STATUS_EMAIL_FAILED,
    PO_STATUS_FULL_DISPATCH,
    PO_STATUS_IN_TRANSIT,
    PO_STATUS_OPEN,
    PO_STATUS_WAITING_SUPPLIER_REVIEW,
    PO_STATUS_SUPPLIER_CONFIRMED,
    PO_STATUS_SUPPLIER_PARTIALLY_CONFIRMED,
    PO_STATUS_SUPPLIER_NOT_CONFIRMED,
    PO_STATUS_PARTIAL_ARRIVED,
    PO_STATUS_PARTIAL_DISPATCH,
    PO_STATUS_PARTIALLY_CANCELLED,
    TRANSPORT_AIR,
    TRANSPORT_SEA,
    PurchaseOrder,
    PurchaseOrderCancellationAction,
    PurchaseOrderCancellationRequest,
    PurchaseOrderCancellationRequestLine,
    PurchaseOrderDispatch,
    PurchaseOrderDispatchLine,
    PurchaseOrderEmailAttempt,
    PurchaseOrderLine,
    PurchaseOrderReadyEvent,
    PurchaseOrderShortfall,
    SHORTFALL_OPEN,
    SHORTFALL_REORDERED,
    SHORTFALL_CLOSED,
    SupplierResponse,
    SupplierResponseLine,
    SUPPLIER_REVIEW_CONFIRMED,
    SUPPLIER_REVIEW_PARTIAL,
    SUPPLIER_REVIEW_NOT_CONFIRMED,
)
from SIERRA_HEALTHCARE.app.modules.procurement.pdf import PurchaseOrderPdfError, generate_purchase_order_pdf, load_purchase_order_document
from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import SupplierOrderSnapshot, current_po_line_quantities, current_supplier_order_snapshot
from SIERRA_HEALTHCARE.app.modules.shipments.identifiers import (
    ShippingIdentifierError,
    normalize_bl_number,
    normalize_container_number,
)
from SIERRA_HEALTHCARE.app.modules.shipments.models import (
    SHIPMENT_ARRIVED,
    SHIPMENT_DISPATCHED,
    SHIPMENT_CLEARED_PORT,
    SHIPMENT_IN_TRANSIT,
    SHIPMENT_ARRIVED_WAREHOUSE,
    SHIPMENT_RECEIVED_WAREHOUSE,
    Shipment,
    ShipmentActivity,
    ShipmentLine,
    ShipmentLineBatch,
    WarehouseReceipt,
)

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


class ProcurementValidationError(ValueError):
    pass


class ProcurementCreationConflict(ProcurementValidationError):
    http_status = 409


class ProcurementCreationForbidden(ProcurementValidationError):
    http_status = 403


def _shipment_identifiers(bl_number, container_number, *, require_bl: bool = True) -> tuple[str | None, str | None]:
    try:
        return (
            normalize_bl_number(bl_number, required=require_bl),
            normalize_container_number(container_number),
        )
    except ShippingIdentifierError as exc:
        raise ProcurementValidationError(str(exc)) from None


def _dispatch_batches(rows, *, dispatched_qty: int) -> list[dict]:
    """Normalize optional pre-receipt Shipment Batch rows entered during Dispatch."""
    normalized=[]
    for index, raw in enumerate(list(rows or []), start=1):
        if not isinstance(raw, dict):
            raise ProcurementValidationError(f"Batch {index} data is invalid.")
        batch_number=str(raw.get("batch_number") or raw.get("batch") or "").strip()
        if not batch_number:
            raise ProcurementValidationError(f"Batch {index}: Batch Number is required.")
        if len(batch_number)>128:
            raise ProcurementValidationError(f"Batch {index}: Batch Number is too long.")
        qty=_qty(raw.get("qty"), f"Batch {index} Quantity")
        mfg=_parse_date(raw.get("mfg_date"), f"Batch {index} MFG Date")
        exp=_parse_date(raw.get("exp_date"), f"Batch {index} EXP Date")
        today=business_today()
        if mfg>=today:
            raise ProcurementValidationError(f"Batch {index}: MFG Date must be a past date (before today in Asia/Riyadh).")
        if exp<=today:
            raise ProcurementValidationError(f"Batch {index}: EXP Date must be a future date (after today in Asia/Riyadh).")
        if exp<=mfg:
            raise ProcurementValidationError(f"Batch {index}: EXP Date must be after MFG Date.")
        normalized.append({"batch_number":batch_number,"mfg_date":mfg,"exp_date":exp,"qty":qty})
    if normalized:
        total=sum(row["qty"] for row in normalized)
        if total!=int(dispatched_qty):
            raise ProcurementValidationError(
                f"Batch quantities total {total:,} pcs. Update Batch quantities to match the Dispatch Quantity of {int(dispatched_qty):,} pcs."
            )
    return normalized


def _qty(value, label: str = "Quantity") -> int:
    if value is None or isinstance(value, bool):
        raise ProcurementValidationError(f"{label} is required.")
    text = str(value).strip()
    if not text:
        raise ProcurementValidationError(f"{label} is required.")
    if not text.isdigit():
        raise ProcurementValidationError(f"{label} must be a whole number.")
    result = int(text)
    if result <= 0:
        raise ProcurementValidationError(f"{label} must be greater than zero.")
    if result > 9_223_372_036_854_775_807:
        raise ProcurementValidationError(f"{label} is too large.")
    return result


def _nonnegative_qty(value, label: str) -> int:
    if value is None or isinstance(value, bool):
        raise ProcurementValidationError(f"{label} is required.")
    text = str(value).strip()
    if not text:
        raise ProcurementValidationError(f"{label} is required.")
    if not text.isdigit():
        raise ProcurementValidationError(f"{label} must be a whole number.")
    result = int(text)
    if result > 9_223_372_036_854_775_807:
        raise ProcurementValidationError(f"{label} is too large.")
    return result


def _parse_date(value, label: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        raise ProcurementValidationError(f"{label} is required.")
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ProcurementValidationError(f"{label} must be a valid date.") from None


def _reason(value, label: str = "Reason for Edit") -> str:
    try:
        return normalize_reason(value, label=label)
    except ChangeReasonError as exc:
        raise ProcurementValidationError(str(exc)) from None


def _valid_email(value: str) -> str:
    email = str(value or "").strip()
    if not _EMAIL_RE.fullmatch(email):
        raise ProcurementValidationError("Supplier Email is invalid.")
    return email


def _active_item(item_id) -> Item:
    try:
        item_pk = int(item_id)
    except (TypeError, ValueError):
        raise ProcurementValidationError("Select a valid Item Code.") from None
    item = db.session.get(Item, item_pk)
    if item is None:
        raise ProcurementValidationError("Selected Item is invalid.")
    if not item.is_active:
        raise ProcurementValidationError("Selected Item is inactive.")
    return item


def po_statement_by_id(po_id: int):
    return (
        select(PurchaseOrder)
        .where(PurchaseOrder.id == po_id)
        .options(
            joinedload(PurchaseOrder.requester),
            joinedload(PurchaseOrder.supplier),
            selectinload(PurchaseOrder.lines).joinedload(PurchaseOrderLine.item),
            selectinload(PurchaseOrder.dispatches).selectinload(PurchaseOrderDispatch.lines).joinedload(PurchaseOrderDispatchLine.item),
            selectinload(PurchaseOrder.dispatches).joinedload(PurchaseOrderDispatch.shipment).selectinload(Shipment.lines).joinedload(ShipmentLine.item),
            selectinload(PurchaseOrder.email_attempts).joinedload(PurchaseOrderEmailAttempt.actor),
            joinedload(PurchaseOrder.supplier_response).joinedload(SupplierResponse.recorder),
            joinedload(PurchaseOrder.supplier_response).joinedload(SupplierResponse.updater),
            joinedload(PurchaseOrder.supplier_response).selectinload(SupplierResponse.lines).joinedload(SupplierResponseLine.purchase_order_line).joinedload(PurchaseOrderLine.item),
            selectinload(PurchaseOrder.cancellation_requests).joinedload(PurchaseOrderCancellationRequest.requester),
            selectinload(PurchaseOrder.cancellation_requests).joinedload(PurchaseOrderCancellationRequest.line).joinedload(PurchaseOrderLine.item),
            selectinload(PurchaseOrder.cancellation_requests).selectinload(PurchaseOrderCancellationRequest.request_lines).joinedload(PurchaseOrderCancellationRequestLine.item),
            selectinload(PurchaseOrder.cancellation_requests).selectinload(PurchaseOrderCancellationRequest.request_lines).joinedload(PurchaseOrderCancellationRequestLine.line).joinedload(PurchaseOrderLine.item),
            selectinload(PurchaseOrder.cancellation_requests).selectinload(PurchaseOrderCancellationRequest.actions).joinedload(PurchaseOrderCancellationAction.actor),
            selectinload(PurchaseOrder.cancellation_actions).joinedload(PurchaseOrderCancellationAction.actor),
            selectinload(PurchaseOrder.cancellation_actions).joinedload(PurchaseOrderCancellationAction.line).joinedload(PurchaseOrderLine.item),
        )
        .limit(1)
    )


def _supplier_identity(name, email) -> tuple[str, str]:
    """Normalize mutable Supplier contact attributes; never use them as identity."""
    supplier_name = str(name or "").strip()
    supplier_email = _valid_email(email)
    if not supplier_name:
        raise ProcurementValidationError("Select a valid Supplier.")
    return supplier_name, supplier_email


def _supplier_by_id(supplier_id, *, active_only: bool = True, lock: bool = False) -> Supplier:
    try:
        supplier_pk = int(supplier_id)
    except (TypeError, ValueError):
        raise ProcurementValidationError("Select a valid Supplier.") from None
    stmt = select(Supplier).where(Supplier.id == supplier_pk)
    if active_only:
        stmt = stmt.where(Supplier.is_active.is_(True))
    if lock:
        stmt = stmt.with_for_update()
    supplier = db.session.execute(stmt).scalar_one_or_none()
    if supplier is None:
        raise ProcurementValidationError("Select a valid Supplier.")
    return supplier


def _supplier_match(item: Item, supplier_id: int) -> bool:
    """Exact relational Supplier membership; email/name are mutable attributes."""
    return int(item.supplier_id) == int(supplier_id)


def _po_lines(po_id: int, *, lock: bool = False) -> list[PurchaseOrderLine]:
    stmt = select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po_id).order_by(PurchaseOrderLine.id)
    if lock:
        stmt = stmt.with_for_update()
    return list(db.session.execute(stmt).scalars())


def _line_cancelled_qty(line_id: int) -> int:
    value = db.session.execute(
        select(func.coalesce(func.sum(PurchaseOrderCancellationAction.approved_cancel_qty), 0)).where(
            PurchaseOrderCancellationAction.purchase_order_line_id == line_id,
            PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)),
        )
    ).scalar_one()
    return int(value or 0)


def _line_dispatched_qty(line_id: int) -> int:
    value = db.session.execute(
        select(func.coalesce(func.sum(PurchaseOrderDispatchLine.dispatched_qty), 0))
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .where(
            PurchaseOrderDispatchLine.purchase_order_line_id == line_id,
            PurchaseOrderDispatch.is_active.is_(True),
        )
    ).scalar_one()
    return int(value or 0)


def po_line_progress(po_id: int) -> list[dict]:
    """Return line-safe Procurement quantities with fixed-size aggregate queries.

    All PO lines are loaded once, then Supplier Review, Cancellation and Dispatch
    quantities are aggregated by numeric purchase_order_line_id in PostgreSQL.
    This avoids one query per Product line as multi-product POs grow.
    """
    lines = _po_lines(po_id)
    if not lines:
        return []
    line_ids = [line.id for line in lines]
    response = db.session.execute(
        select(SupplierResponse).where(SupplierResponse.purchase_order_id == po_id).limit(1)
    ).scalar_one_or_none()
    response_lines = {}
    if response is not None:
        response_lines = {
            row.purchase_order_line_id: row
            for row in db.session.execute(
                select(SupplierResponseLine).where(
                    SupplierResponseLine.supplier_response_id == response.id,
                    SupplierResponseLine.purchase_order_line_id.in_(line_ids),
                )
            ).scalars()
        }
    canonical_line_quantities = {
        row.purchase_order_line_id: row
        for row in current_po_line_quantities(po_id, purchase_order_lines=lines)
    }
    dispatched_map = {
        int(line_id): int(qty or 0)
        for line_id, qty in db.session.execute(
            select(
                PurchaseOrderDispatchLine.purchase_order_line_id,
                func.coalesce(func.sum(PurchaseOrderDispatchLine.dispatched_qty), 0),
            )
            .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
            .where(
                PurchaseOrderDispatchLine.purchase_order_line_id.in_(line_ids),
                PurchaseOrderDispatch.is_active.is_(True),
            )
            .group_by(PurchaseOrderDispatchLine.purchase_order_line_id)
        ).all()
    }
    for line_id,qty in db.session.execute(select(PurchaseOrderDispatch.purchase_order_line_id,
            func.sum(PurchaseOrderDispatch.dispatched_qty)).where(
            PurchaseOrderDispatch.purchase_order_id == po_id, PurchaseOrderDispatch.is_active.is_(True),
            PurchaseOrderDispatch.purchase_order_line_id.in_(line_ids),
            ~exists(select(PurchaseOrderDispatchLine.id).where(PurchaseOrderDispatchLine.dispatch_id == PurchaseOrderDispatch.id)))
            .group_by(PurchaseOrderDispatch.purchase_order_line_id)):
        dispatched_map[int(line_id)] = dispatched_map.get(int(line_id),0)+int(qty or 0)
    # A local receipt may fulfil a historical Dispatch. Count each physical
    # receipt once by canonical lineage, without adding the same commitment twice.
    from .receiving_balance import receipt_totals_by_po_line, commitment_totals_by_po_line
    receipt_totals = receipt_totals_by_po_line(line_ids)
    received_map = {int(row.line_id):row for row in db.session.execute(select(receipt_totals))}
    commitments = commitment_totals_by_po_line(line_ids,(po_id,))
    committed_map = {int(row.line_id):int(row.committed or 0)
                     for row in db.session.execute(select(commitments))}
    from SIERRA_HEALTHCARE.app.modules.factory.lifecycle_models import FactoryOrderRequest
    from SIERRA_HEALTHCARE.app.modules.factory.dispatch import local_dispatch_totals_by_po_line, factory_dispatch_authority_value
    dispatch_required = bool(db.session.scalar(select(FactoryOrderRequest.requires_dispatch)
        .where(FactoryOrderRequest.purchase_order_id == po_id)))
    local_dispatch_totals = local_dispatch_totals_by_po_line(line_ids=line_ids, po_ids=(po_id,))
    local_dispatch_map = {int(row.line_id): row
        for row in db.session.execute(select(local_dispatch_totals))}
    legacy = response is None and _legacy_downstream_exists(po_id)
    rows = []
    for line in lines:
        quantity_state = canonical_line_quantities[int(line.id)]
        ordered = int(quantity_state.ordered_qty)
        cancelled = int(quantity_state.cancelled_qty)
        remaining_ordered = int(quantity_state.remaining_qty)
        sr_line = response_lines.get(line.id)
        responded = bool(sr_line is not None and sr_line.response_recorded) or legacy
        recorded_approved = int(sr_line.approved_qty) if sr_line is not None else (remaining_ordered if legacy else 0)
        # Confirmation is the supplier's actual response, including additional
        # production. Physical/cancellation authority remains a separate bounded
        # quantity; recording excess never amends the original PO automatically.
        approved = max(0, recorded_approved)
        dispatched = dispatched_map.get(line.id, 0)
        effective = min(approved, remaining_ordered)
        local = getattr(line, "procurement_route", "INTERNATIONAL") == "LOCAL_FACTORY"
        local_dispatch = local_dispatch_map.get(int(line.id))
        strict_local = local and (dispatch_required or local_dispatch is not None)
        if strict_local:
            effective = factory_dispatch_authority_value(
                remaining_ordered, approved,
                int(sr_line.ordered_qty) if sr_line is not None else remaining_ordered,
                responded,
            )
        receipts = received_map.get(int(line.id))
        physical_received = int(receipts.received or 0) if receipts else 0
        direct_received = int(receipts.local_received or 0) if receipts else 0
        local_received = physical_received if local else direct_received
        committed = committed_map.get(int(line.id),0)
        remaining = (max(0, effective - committed) if strict_local or not local else 0)
        # Before Supplier Review, the current uncancelled quantity is the ceiling.
        # After Supplier Review, only the current confirmed, undispatched quantity
        # remains cancellable.  Cancellation is already reflected in both values,
        # so never subtract it a second time here.
        cancellation_basis = min(approved, remaining_ordered) if responded else remaining_ordered
        cancellable = max(0, cancellation_basis - committed)
        remaining_receipt = max(0, effective - physical_received) if local else 0
        if strict_local:
            remaining_receipt = min(remaining_receipt, int(local_dispatch.remaining or 0) if local_dispatch else 0)
        rows.append({
            "line": line, "line_id": line.id, "ordered": ordered,
            "current_qty": remaining_ordered, "recorded_approved": recorded_approved,
            "approved": approved, "responded": responded, "shortfall": max(0, remaining_ordered - approved) if responded else 0,
            "waiting": 0 if responded else remaining_ordered,
            "excess_confirmed": max(0, recorded_approved - remaining_ordered),
            "cancelled": cancelled, "remaining_ordered": remaining_ordered,
            "effective": effective, "dispatched": dispatched,
            "committed": committed,
            "local_received": local_received, "remaining_receipt": remaining_receipt,
            "requires_factory_dispatch": strict_local,
            "physical_received":physical_received,"direct_local_received":direct_received,
            "eta": sr_line.eta if sr_line is not None else None,
            "remaining_dispatch": remaining, "cancellable": cancellable, "legacy": legacy,
        })
    return rows


def _resolve_po_line(po_id: int, line_id, *, require: bool = True) -> PurchaseOrderLine:
    lines = _po_lines(po_id)
    if not lines:
        raise ProcurementValidationError("Purchase Order has no order lines.")
    if line_id in (None, ""):
        if len(lines) == 1:
            return lines[0]
        if require:
            raise ProcurementValidationError("Select the Product line for this action.")
        return lines[0]
    try:
        line_pk = int(line_id)
    except (TypeError, ValueError):
        raise ProcurementValidationError("Selected Product line is invalid.") from None
    line = next((row for row in lines if row.id == line_pk), None)
    if line is None:
        raise ProcurementValidationError("Selected Product line does not belong to this Purchase Order.")
    return line


def prepare_purchase_order(
    *, requester_id: int, actor_id: int, supplier_id=None, supplier_name=None, supplier_email=None,
    lines=None, item_id=None, ordered_qty=None, planned_etd=None,
    po_numbering_mode=None, manual_po_number=None, request_key=None,
) -> PurchaseOrder:
    """Create through the established service, with atomic numbering and retries.

    A new Create PO always needs an explicit numbering choice and one stable
    client-generated request key. Historical rows and update editors are never
    renumbered. The caller's actor is resolved and authorized in this database.
    """
    from SIERRA_HEALTHCARE.app.independent.database import target
    from SIERRA_HEALTHCARE.app.core.workspaces import workspace_entitled
    from SIERRA_HEALTHCARE.app.modules.procurement.numbering import validate_creation_key, validate_numbering
    try:
        if target() != "healthcare":
            raise ProcurementCreationForbidden("Create PO is available only in the Sierra Healthcare workspace.")
        actor = db.session.get(User, actor_id)
        requester = db.session.get(User, requester_id)
        if (not actor or not actor.is_active or actor.access_status != "ACTIVE"
                or not workspace_entitled(actor, "healthcare")
                or not module_permissions(actor, "procurement_create_po").edit):
            raise ProcurementCreationForbidden("You do not have permission to create Purchase Orders.")
        if (not requester or not requester.is_active or requester.access_status != "ACTIVE"
                or not workspace_entitled(requester, "healthcare")
                or (actor.id != requester.id and not actor.is_admin)):
            raise ProcurementCreationForbidden("The Purchase Order requester is not authorized.")
        try:
            mode, number = validate_numbering(po_numbering_mode, manual_po_number)
            key = validate_creation_key(request_key)
        except ValueError as exc:
            raise ProcurementValidationError(str(exc)) from None
        return _prepare_purchase_order(
            requester_id=requester_id, actor_id=actor_id, supplier_id=supplier_id,
            supplier_name=supplier_name, supplier_email=supplier_email,
            lines=lines, item_id=item_id, ordered_qty=ordered_qty, planned_etd=planned_etd,
            po_numbering_mode=mode, manual_po_number=number, request_key=key,
        )
    except Exception:
        db.session.rollback()
        raise


def _prepare_purchase_order(
    *, requester_id: int, actor_id: int, supplier_id=None, supplier_name=None, supplier_email=None,
    lines=None, item_id=None, ordered_qty=None, planned_etd=None,
    po_numbering_mode, manual_po_number, request_key,
) -> PurchaseOrder:
    """Create one Draft PO header with one or more relational Product lines.

    ``item_id``/``ordered_qty`` remain accepted for legacy single-line callers and
    tests. New UI/API callers must send the Supplier plus ``lines``.
    """
    from SIERRA_HEALTHCARE.app.modules.procurement.planned_etd import parse_planned_etd
    try:
        planned_etd_date = parse_planned_etd(planned_etd)
    except ValueError as exc:
        raise ProcurementValidationError(str(exc)) from None
    if (not isinstance(lines, list) or not lines) and item_id not in (None, ""):
        legacy_item = _active_item(_qty(item_id, "Item ID"))
        supplier_id = supplier_id or legacy_item.supplier_id
        lines = [{"item_id": legacy_item.id, "ordered_qty": ordered_qty}]
    if supplier_id in (None, ""):
        # Legacy callers may still submit contact text. Resolve it once to the
        # current Supplier row, but never persist/use email as an identity key.
        supplier_name, supplier_email = _supplier_identity(supplier_name, supplier_email)
        matches = list(db.session.execute(
            select(Supplier).where(func.lower(func.btrim(Supplier.name)) == supplier_name.casefold()).limit(2)
        ).scalars())
        if len(matches) != 1:
            raise ProcurementValidationError("Select a valid Supplier.")
        supplier = matches[0]
        if not supplier.is_active:
            raise ProcurementValidationError("Select a valid Supplier.")
    else:
        supplier = _supplier_by_id(_qty(supplier_id, "Supplier ID"))
    supplier_name, supplier_email = supplier.name, supplier.email
    if not isinstance(lines, list) or not lines:
        raise ProcurementValidationError("Select at least one Product.")
    normalized = []
    seen = set()
    for row in lines:
        if not isinstance(row, dict):
            raise ProcurementValidationError("Selected Product data is invalid.")
        item = _active_item(_qty(row.get("item_id"), "Item ID"))
        if item.id in seen:
            raise ProcurementValidationError(f"Item {item.item_code} is selected more than once.")
        if not _supplier_match(item, supplier.id):
            raise ProcurementValidationError(f"Item {item.item_code} does not belong to the selected Supplier.")
        qty = _qty(row.get("ordered_qty"), f"Ordered Quantity for {item.item_code}")
        seen.add(item.id)
        normalized.append((item, qty))
    try:
        from SIERRA_HEALTHCARE.app.modules.procurement.numbering import (
            DUPLICATE_NUMBER, assign_po_number, creation_fingerprint, lock_creation_request,
        )
        fingerprint = creation_fingerprint(
            actor_id=actor_id, requester_id=requester_id, supplier_id=supplier.id,
            lines=normalized, planned_etd=planned_etd_date,
            mode=po_numbering_mode, manual_number=manual_po_number,
        )
        lock_creation_request(request_key)
        existing = db.session.scalar(select(PurchaseOrder).where(PurchaseOrder.creation_request_key == request_key))
        if existing is not None:
            if existing.created_by != actor_id or existing.creation_payload_sha256 != fingerprint:
                raise ProcurementCreationConflict("This creation request was already used for a different Purchase Order submission. Retry the original submission or open Create PO for a new order.")
            existing._creation_replayed = True
            db.session.commit()
            return existing
        try:
            po_ref = assign_po_number(po_numbering_mode, manual_po_number)
        except ValueError as exc:
            error_type = ProcurementCreationConflict if str(exc) == DUPLICATE_NUMBER else ProcurementValidationError
            raise error_type(str(exc)) from None
        po = PurchaseOrder(
            po_ref=po_ref, requester_id=requester_id,
            po_numbering_mode=po_numbering_mode, creation_request_key=request_key,
            creation_payload_sha256=fingerprint,
            supplier_name_snapshot=supplier_name, supplier_email_snapshot=supplier_email, supplier_id=supplier.id,
            status=PO_STATUS_DRAFT, email_status=PO_EMAIL_NOT_SENT,
            planned_etd=planned_etd_date,
            created_by=actor_id, updated_by=actor_id,
        )
        db.session.add(po)
        db.session.flush()
        created_lines = []
        from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import route_for_item
        for item, qty in normalized:
            line = PurchaseOrderLine(purchase_order_id=po.id, item_id=item.id, ordered_qty=qty,
                procurement_route=route_for_item(item,supplier))
            db.session.add(line)
            created_lines.append(line)
        db.session.flush()
        add_audit_event(
            module="procurement", action="purchase_order_created_draft",
            summary=f"Purchase Order {po.po_ref} was created as Draft with {len(created_lines)} Product line(s).",
            entity_type="purchase_order", entity_id=po.id, reference=po.po_ref,
            metadata={
                "purchase_order_id": po.id,
                "po_numbering_mode": po_numbering_mode,
                "creation_request_key": request_key,
                "supplier_name_snapshot": supplier_name,
                "supplier_email_snapshot": supplier_email,
                "email_status": PO_EMAIL_NOT_SENT,
                "planned_etd": planned_etd_date.isoformat() if planned_etd_date else None,
                "lines": [
                    {"purchase_order_line_id": line.id, "item_id": item.id, "item_code": item.item_code, "ordered_qty": qty}
                    for line, (item, qty) in zip(created_lines, normalized)
                ],
            },
            actor_id=actor_id,
        )
        emit_event(
            event_code="PO_CREATED", user_ids=(requester_id,), permission_key="procurement_my_orders",
            message=f"{po.po_ref} has been created.", source_type="PURCHASE_ORDER", source_id=po.id,
            target_action="PROCUREMENT_MY_ORDER", event_key=f"po-created:{po.id}", reference=po.po_ref,
        )
        emit_permission_event(
            event_code="PO_CREATED", permission_key="procurement_purchase_orders", capability="view",
            exclude_user_ids=(requester_id,), message=f"{po.po_ref} has been created for {supplier_name}.",
            source_type="PURCHASE_ORDER", source_id=po.id, target_action="PROCUREMENT_ORDER",
            event_key=f"po-created:{po.id}", reference=po.po_ref,
        )
        db.session.commit()
        po._creation_replayed = False
        return po
    except IntegrityError as exc:
        db.session.rollback()
        if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) == "uq_purchase_orders_ref":
            raise ProcurementCreationConflict(DUPLICATE_NUMBER) from None
        raise ProcurementValidationError("The Purchase Order could not be created because database validation failed.") from None
    except Exception:
        db.session.rollback()
        raise

def _current_po_supplier_contact(po: PurchaseOrder) -> tuple[str, str, str]:
    """Resolve current Supplier Master contact by stable BIGINT identity."""
    supplier = db.session.execute(
        select(Supplier).where(Supplier.id == po.supplier_id)
    ).scalar_one_or_none()
    if supplier is None or not supplier.is_active:
        raise ProcurementValidationError("Current Supplier master record could not be resolved.")
    rep_name = str(supplier.rep_name or "").strip()
    return str(supplier.name or "").strip(), _valid_email(supplier.email), rep_name


def _email_text_to_html(text: str) -> str:
    """Convert editable plain-text email copy into simple, client-safe HTML.

    Blank lines become paragraph boundaries and single newlines become <br>.
    All user-edited content is escaped before markup is added. This avoids
    relying on CSS white-space behavior that is inconsistent in Outlook.
    """
    normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    paragraphs = [part for part in re.split(r"\n\s*\n", normalized) if part.strip()]
    rendered = []
    for paragraph in paragraphs:
        lines = [html.escape(line.strip()) for line in paragraph.split("\n")]
        rendered.append(
            '<p style="margin:0 0 16px 0;">' + '<br>'.join(lines) + '</p>'
        )
    return (
        '<div style="font-family:Arial,Helvetica,sans-serif;color:#1f2937;'
        'line-height:1.6;font-size:14px;">'
        + ''.join(rendered)
        + '</div>'
    )


def _supplier_po_items_table(supplier_order: SupplierOrderSnapshot) -> tuple[str, str]:
    """Render PO line item/qty from the same effective snapshot as the PDF.

    All item names and codes are escaped, and fully cancelled lines do not
    exist in ``supplier_order.lines``. One table covers the entire PO.
    """
    rendered_rows = []
    text_rows = ["ITEM | QUANTITY"]
    for line in supplier_order.lines:
        item = line.item
        name = str(item.item_name or item.item_code or "Item")
        code = str(item.item_code or "").strip()
        nupco = str(item.nupco_code or "").strip()
        note = " · ".join(part for part in (code, f"NUPCO {nupco}" if nupco else "") if part)
        qty = f"{int(line.active_qty):,}"
        rendered_rows.append(
            '<tr><td style="border:1px solid #d9e2e6;padding:9px 12px;text-align:left">'
            f'<strong>{html.escape(name)}</strong>'
            + (f'<div style="font-size:11px;color:#64748b">{html.escape(note)}</div>' if note else '')
            + '</td><td style="border:1px solid #d9e2e6;padding:9px 12px;text-align:right;white-space:nowrap">'
            f'{html.escape(qty)}</td></tr>'
        )
        text_rows.append(f"{name} ({note}) | {qty}" if note else f"{name} | {qty}")
    header = ('<table role="presentation" style="border-collapse:collapse;width:100%;max-width:650px;margin:15px 0">'
              '<thead><tr style="background:#edf3fa">'
              '<th style="border:1px solid #d9e2e6;padding:9px 12px;text-align:left">ITEM</th>'
              '<th style="border:1px solid #d9e2e6;padding:9px 12px;text-align:right">QUANTITY</th>'
              '</tr></thead><tbody>')
    return header + ''.join(rendered_rows) + '</tbody></table>', '\n'.join(text_rows)


def po_email_content(
    po: PurchaseOrder,
    *,
    sender_name: str | None = None,
    sender_email: str | None = None,
    sender_phone: str | None = None,
    supplier_order: SupplierOrderSnapshot | None = None,
) -> dict:
    """Build the single supplier PO email from current centralized data.

    Supplier contact is re-read from the current canonical Supplier Master by BIGINT supplier_id. The
    supplier-facing quantity projection is the same canonical projection used
    by the official PDF and final Send operation.
    """
    lines = list(po.lines or [])
    if not lines:
        raise ProcurementValidationError("Purchase Order has no order lines.")
    supplier_name, current_supplier_email, supplier_rep_name = _current_po_supplier_contact(po)
    supplier_order = supplier_order or current_supplier_order_snapshot(po.id, purchase_order=po)
    items_html, items_text = _supplier_po_items_table(supplier_order)

    po_date = format_business_date(getattr(po, "created_at", None))
    delivery_location = str(getattr(po, "delivery_location", None) or "Main Warehouse").strip()

    resolved_sender_name = str(sender_name or "Procurement Department").strip() or "Procurement Department"
    # The optional ERP transport uses the central sender. External preparation
    # works without any configured sender and never uses a personal mailbox.
    resolved_sender_email = str(sender_email or "").strip()
    resolved_sender_phone = str(sender_phone or "").strip()

    document_version = int(getattr(po, "document_version", None) or 1)
    amendment_note = f"Amended Purchase Order — Version {document_version}" if document_version > 1 else ""
    subject = (f"Amended Purchase Order {po.po_ref} — Version {document_version}"
               if amendment_note else f"Purchase Order {po.po_ref}")
    greeting_name = supplier_rep_name or "Sir/Madam"
    sender_line = resolved_sender_email
    if resolved_sender_phone:
        sender_line = f"{sender_line} | {resolved_sender_phone}" if sender_line else resolved_sender_phone

    text = (
        f"Dear {greeting_name},\n\n"
        f"Please find attached Sierra Healthcare Purchase Order {po.po_ref}, dated {po_date}, for your review and confirmation.\n\n"
        f"PO Number: {po.po_ref}\n"
        f"Delivery Location: {delivery_location}\n\n"
        "Kindly review the attached Purchase Order and confirm acceptance together with the expected dispatch date by replying to this email.\n\n"
        "If there is any variation in specification or delivery timing, please advise us before dispatch so the change can be reviewed and approved.\n\n"
        "Best regards,\n"
        f"{resolved_sender_name}\n"
        "Procurement Department\n"
        "Sierra Healthcare"
        + (f"\n{sender_line}" if sender_line else "")
    )

    if amendment_note:
        text = f"{amendment_note}\nThis amendment belongs to the same existing PO {po.po_ref}.\n\n" + text
    contact_html = ""
    if sender_line:
        contact_html = f'<br>{html.escape(sender_line)}'
    body = (
        '<div style="font-family:Arial,Helvetica,sans-serif;color:#1f2937;line-height:1.6;font-size:14px">'
        f'<p>Dear {html.escape(greeting_name)},</p>'
        f'<p>Please find attached Sierra Healthcare Purchase Order <strong>{html.escape(po.po_ref)}</strong>, '
        f'dated <strong>{html.escape(po_date)}</strong>, for your review and confirmation.</p>'
        '<table role="presentation" style="border-collapse:collapse;width:100%;max-width:650px;margin:18px 0;border:1px solid #d9e2e6">'
        f'<tr><td style="padding:12px 16px;background:#f4f7f8"><strong>PO Number:</strong> {html.escape(po.po_ref)}<br>'
        f'<strong>Delivery Location:</strong> {html.escape(delivery_location)}</td></tr></table>'
        '<p><strong>Items in this Purchase Order</strong></p>'
        f'{items_html}'
        '<p>Kindly review the attached Purchase Order and confirm acceptance together with the expected dispatch date by replying to this email.</p>'
        '<p>If there is any variation in specification or delivery timing, please advise us before dispatch so the change can be reviewed and approved.</p>'
        '<p>Best regards,<br>'
        f'<strong>{html.escape(resolved_sender_name)}</strong><br>'
        'Procurement Department<br>'
        f'Sierra Healthcare{contact_html}</p>'
        '</div>'
    )
    if amendment_note:
        body = f'<p><strong>{html.escape(amendment_note)}</strong><br>This amendment belongs to the same existing PO {html.escape(po.po_ref)}.</p>' + body
    return {
        "to": current_supplier_email,
        "subject": subject,
        "text": text,
        "html": body,
        "items_html": items_html,
        "items_text": items_text,
        "supplier_name": supplier_name,
        "supplier_rep_name": supplier_rep_name,
        "po_date": po_date,
        "delivery_location": delivery_location,
        "product_count": int(supplier_order.product_count),
        "current_supplier_qty": int(supplier_order.active_qty),
        "supplier_order_state_token": supplier_order.state_token,
        "document_version": document_version,
        "amendment_note": amendment_note,
    }

def send_purchase_order_email(
    *, po_id: int, actor_id: int, recipient_override: str | None = None,
    subject_override: str | None = None, body_override: str | None = None,
    loaded_state_token: str | None = None, loaded_recipient_email: str | None = None,
    supporting_attachments: list[EmailAttachment] | tuple[EmailAttachment, ...] | None = None,
    include_official_pdf: bool = True, cc_recipients=None, send_request_key: str | None = None,
    loaded_document_version=None,
) -> tuple[PurchaseOrder, PurchaseOrderEmailAttempt]:
    """Persist a central outbox record before submitting via the ERP identity."""
    from uuid import UUID
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_service import enqueue_message, dispatch_message, current_sender
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_models import ERPEmailMessage
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_transport import normalize_recipients
    from SIERRA_HEALTHCARE.app.modules.procurement.email_workflow import (
        require_email_actor, current_document_version, current_version_has_sent_email,
        current_email_is_blocked,
    )
    try:
        nonce = UUID(str(send_request_key)).hex
    except (ValueError, TypeError, AttributeError):
        raise ProcurementValidationError("Reload Send Email to obtain a valid request key.") from None
    key = f"po:{int(po_id)}:actor:{int(actor_id)}:{nonce}"
    try:
        require_email_actor(actor_id)
        po = db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if po is None:
            raise ProcurementValidationError("Purchase Order was not found.")
        existing_message = db.session.execute(select(ERPEmailMessage).where(ERPEmailMessage.idempotency_key==key)).scalar_one_or_none()
        if existing_message is not None:
            message_id = int(existing_message.id)
            db.session.commit()
            outcome = dispatch_message(message_id, retry_failed=True)
            if not outcome.success:
                raise ProcurementValidationError(f"ERP email {message_id}: {outcome.error or outcome.status}")
            attempt = db.session.execute(select(PurchaseOrderEmailAttempt).where(PurchaseOrderEmailAttempt.erp_email_message_id==message_id)).scalar_one()
            return db.session.get(PurchaseOrder,po_id), attempt
        version = current_document_version(po)
        from SIERRA_HEALTHCARE.app.modules.procurement.email_workflow import current_version_is_issued
        if current_version_is_issued(po):
            raise ProcurementValidationError('This PO version is already placed. Use Amend PO under Purchase Orders for an authorized change.')
        if current_version_has_sent_email(po):
            raise ProcurementValidationError("A send is already recorded for this PO document version. A duplicate email was not created.")
        if loaded_document_version is not None and str(loaded_document_version) != str(version):
            raise ProcurementValidationError("The PO document version changed. Reopen PO Email and review the current document.")
        active_email = current_email_is_blocked(po_id, version)
        if active_email is not None:
            raise ProcurementValidationError(f"ERP email {active_email} is already queued, submitted or awaiting reconciliation. A duplicate message was not created.")
        if po.status == PO_STATUS_CANCELLED:
            raise ProcurementValidationError("Purchase Order has been cancelled and has no active quantity to send.")

        # Re-read only the persisted relational data required for the supplier
        # email and official PDF. The row lock above remains held until commit.
        po = load_purchase_order_document(po.id)
        if po is None:
            raise ProcurementValidationError("Purchase Order was not found.")
        # Rebuild the supplier-facing quantity projection while the PO row lock is
        # held. Requester cancellation uses the same PO lock, so a concurrent
        # cancellation either commits before this projection or waits until after
        # the successful send state is committed. Stale creation-time quantities
        # therefore cannot leak into the attachment.
        supplier_order = current_supplier_order_snapshot(po.id, purchase_order=po)
        if not supplier_order.has_active_quantity:
            raise ProcurementValidationError("Purchase Order has been cancelled and has no active quantity to send.")

        require_email_actor(actor_id)
        central_sender = current_sender()
        content = po_email_content(
            po,
            sender_name=(central_sender.display_name if central_sender else "APEX GEN2 ERP"),
            sender_email=(central_sender.sender_email if central_sender else None),
            supplier_order=supplier_order,
        )
        if not loaded_state_token or loaded_state_token != supplier_order.state_token:
            raise ProcurementValidationError("The Purchase Order changed or its preview is missing. Reopen PO Email and review the current document.")
        if loaded_recipient_email is not None and str(loaded_recipient_email).strip().lower() != str(content["to"]).strip().lower():
            raise ProcurementValidationError("Supplier email changed after the preview. Reopen PO Email before sending.")

        # Supplier Master is the canonical current recipient. The browser may
        # submit its loaded value for stale-page detection, but it cannot redirect
        # a PO to an arbitrary address or stale Item/PO snapshot.
        recipient = str(content["to"]).strip()
        primary, copies = normalize_recipients(recipient, cc_recipients)
        subject = str(subject_override or content["subject"]).strip()
        canonical_text = str(content["text"] or "").strip()
        body_text = str(body_override if body_override is not None else canonical_text).replace("\r\n", "\n").replace("\r", "\n").strip()
        if not recipient or "@" not in recipient:
            raise ProcurementValidationError("A valid recipient email is required.")
        if not subject or any(char in subject for char in '\r\n\x00'):
            raise ProcurementValidationError("Email Subject is required.")
        if not body_text:
            raise ProcurementValidationError("Email Body is required.")
        if len(recipient) > 320 or len(subject) > 255 or len(body_text) > 12000:
            raise ProcurementValidationError("Email content is too long.")
        # Keep the canonical professional HTML when the textarea was not edited.
        # If the User edits the plain-text body, convert it into real paragraph /
        # line-break markup instead of relying on CSS white-space rendering.
        body_html = (str(content["html"]) if body_text == canonical_text
                     else _email_text_to_html(body_text) +
                     '<p style="font-family:Arial,sans-serif"><strong>Items in this Purchase Order</strong></p>' +
                     str(content["items_html"]))
        # Plain-text fallback also has the complete effective item quantities.
        # The editable message is preserved; the canonical table cannot be
        # accidentally omitted from the outgoing supplier order.
        body_text += "\n\nItems in this Purchase Order:\n" + str(content["items_text"])

        pdf = None
        if include_official_pdf:
            try:
                pdf = generate_purchase_order_pdf(po.id, purchase_order=po, supplier_order=supplier_order)
            except PurchaseOrderPdfError as exc:
                raise ProcurementValidationError(
                    f"Unable to generate the Purchase Order PDF. Email was not sent. {exc}"
                ) from exc

        attachments: list[EmailAttachment] = []
        if pdf is not None:
            attachments.append(EmailAttachment(filename=pdf.filename,content=pdf.content,mimetype="application/pdf"))
        attachments.extend(list(supporting_attachments or ()))
        message = enqueue_message(actor_id=actor_id,purpose="PURCHASE_ORDER",idempotency_key=key,
            to=primary,cc=copies,subject=subject,text_body=body_text,html_body=body_html,attachments=attachments,
            purchase_order_id=po.id,source_state_token=supplier_order.state_token)
        from hashlib import sha256
        attempt = PurchaseOrderEmailAttempt(email_ref=next_serial_reference("EML",pad=6),purchase_order_id=po.id,
            recipient_email=recipient,subject=subject,status="PENDING",delivery_mode="ERP_SERVICE",
            attempted_by=actor_id,erp_email_message_id=message.id, document_version=version,
            source_state_token=supplier_order.state_token, request_key=f"erp:{actor_id}:{nonce}",
            payload_sha256=message.payload_hash, prepared_at=utcnow(), body_text=body_text,
            cc_text=", ".join(copies), pdf_filename=pdf.filename if pdf else None,
            pdf_content=pdf.content if pdf else None,
            pdf_sha256=sha256(pdf.content).hexdigest() if pdf else None)
        db.session.add(attempt); db.session.flush()
        message_id, attempt_id = int(message.id),int(attempt.id)
        add_audit_event(module="procurement",action="purchase_order_email_queued",
            summary=f"ERP email {message_id} queued for {po.po_ref}.",entity_type="erp_email_message",entity_id=message_id,
            reference=po.po_ref,actor_id=actor_id,metadata={"purchase_order_id":po.id,"document_version":version,"cc":copies,"attachment_count":len(attachments)})
        db.session.commit()
        outcome=dispatch_message(message_id,retry_failed=True)
        if not outcome.success:
            raise ProcurementValidationError(f"ERP email {message_id}: {outcome.error or outcome.status}. The message and attachment records are retained.")
        return db.session.get(PurchaseOrder,po_id),db.session.get(PurchaseOrderEmailAttempt,attempt_id)
    except (ProcurementValidationError, ValueError) as exc:
        db.session.rollback()
        raise ProcurementValidationError(str(exc)) from exc
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("Email was not duplicated. Another send may already be queued; check Email Delivery before retrying.") from None
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Central PO email operation failed purchase_order_id=%s",po_id)
        raise ProcurementValidationError("Email result could not be confirmed. Check Admin Email Delivery before retrying; any saved outbox record is retained.") from None


def _approved_cancelled_qty(po_id: int) -> int:
    value = db.session.execute(
        select(func.coalesce(func.sum(PurchaseOrderCancellationAction.approved_cancel_qty), 0)).where(
            PurchaseOrderCancellationAction.purchase_order_id == po_id,
            PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)),
        )
    ).scalar_one()
    return int(value or 0)


def _pending_cancellation_count(po_id: int) -> int:
    value = db.session.execute(
        select(func.count(PurchaseOrderCancellationRequest.id)).where(
            PurchaseOrderCancellationRequest.purchase_order_id == po_id,
            PurchaseOrderCancellationRequest.status == CANCEL_REQUEST_PENDING,
        )
    ).scalar_one()
    return int(value or 0)


def _po_totals(po_id: int) -> tuple[int, int, int]:
    ordered = db.session.execute(
        select(func.coalesce(func.sum(PurchaseOrderLine.ordered_qty), 0)).where(PurchaseOrderLine.purchase_order_id == po_id)
    ).scalar_one()
    cancelled = _approved_cancelled_qty(po_id)
    dispatched = db.session.execute(
        select(func.coalesce(func.sum(PurchaseOrderDispatchLine.dispatched_qty), 0))
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .where(
            PurchaseOrderDispatch.purchase_order_id == po_id,
            PurchaseOrderDispatch.is_active.is_(True),
        )
    ).scalar_one()
    return int(ordered or 0), cancelled, int(dispatched or 0)


def _legacy_downstream_exists(po_id: int) -> bool:
    # Historical POs created before Supplier Review remain operational when real
    # downstream fulfillment already exists. A requester PCR by itself is NOT a
    # Supplier-confirmation bypass: treating any cancellation request as legacy
    # downstream was the reason early pending cancellations changed PO state and
    # disappeared from Pending Orders.
    dispatch_exists = db.session.execute(
        select(PurchaseOrderDispatch.id).where(PurchaseOrderDispatch.purchase_order_id == po_id).limit(1)
    ).scalar_one_or_none() is not None
    if dispatch_exists:
        return True
    action_exists = db.session.execute(
        select(PurchaseOrderCancellationAction.id).where(PurchaseOrderCancellationAction.purchase_order_id == po_id).limit(1)
    ).scalar_one_or_none() is not None
    if not action_exists:
        return False
    stored_status = db.session.execute(
        select(PurchaseOrder.status).where(PurchaseOrder.id == po_id)
    ).scalar_one_or_none()
    # New pre-Supplier cancellation decisions deliberately stay inside the Draft /
    # Waiting Supplier Review lifecycle. Older operational states may still use
    # cancellation action history as their legacy signal.
    return stored_status not in {
        PO_STATUS_DRAFT,
        PO_STATUS_EMAIL_FAILED,
        PO_STATUS_WAITING_SUPPLIER_REVIEW,
        PO_STATUS_CANCELLED,
    }


def supplier_review_state(po_id: int) -> dict:
    line_rows = po_line_progress(po_id)
    ordered = sum(row["ordered"] for row in line_rows)
    cancelled = sum(row["cancelled"] for row in line_rows)
    dispatched = sum(row["dispatched"] for row in line_rows)
    response = db.session.execute(
        select(SupplierResponse).where(SupplierResponse.purchase_order_id == po_id).limit(1)
    ).scalar_one_or_none()
    legacy = response is None and _legacy_downstream_exists(po_id)
    approved = sum(row["approved"] for row in line_rows)
    shortfall = sum(row["shortfall"] for row in line_rows)
    excess = sum(row["excess_confirmed"] for row in line_rows)
    positive = approved > 0
    from .confirmation_rules import confirmation_summary
    summary = confirmation_summary([{"ordered":row["remaining_ordered"],"confirmed":row["approved"],"responded":row["responded"]} for row in line_rows])
    review_status = summary["status"] if response is not None else ("LEGACY_CONFIRMED" if legacy else "WAITING")
    effective = sum(row["effective"] for row in line_rows)
    remaining = sum(row["remaining_dispatch"] for row in line_rows)
    return {
        "response": response, "legacy": legacy, "review_status": review_status,
        "ordered": ordered, "approved": approved, "shortfall": shortfall, "excess_confirmed": excess,
        "cancelled": cancelled, "effective": effective, "dispatched": dispatched,
        "remaining_dispatch": remaining, "cancellable": remaining,
        "positive_confirmation": positive, "downstream_allowed": bool(positive or legacy),
        "has_answered_lines": any(row["responded"] for row in line_rows), "confirmation_summary":summary,
        "lines": line_rows,
    }

def _require_supplier_confirmation(po_id: int) -> dict:
    state = supplier_review_state(po_id)
    if not state["downstream_allowed"]:
        raise ProcurementValidationError("Supplier confirmation is required before Dispatch or Cancellation can proceed.")
    return state


def po_progress(po_id: int) -> dict:
    state = supplier_review_state(po_id)
    return {
        "ordered": state["ordered"],
        "original_ordered": state["ordered"],
        "supplier_approved": state["approved"],
        "supplier_shortfall": state["shortfall"],
        "excess_confirmed": state["excess_confirmed"],
        "cancelled": state["cancelled"],
        "remaining_ordered": max(0, int(state["ordered"]) - int(state["cancelled"])),
        "effective": state["effective"],
        "dispatched": state["dispatched"],
        "remaining_dispatch": state["remaining_dispatch"],
        "cancellable": state["cancellable"],
        "legacy_supplier_review": state["legacy"],
        "supplier_review_completed": state["response"] is not None,
        "positive_supplier_confirmation": state["positive_confirmation"],
    }


def refresh_po_status(po: PurchaseOrder) -> str:
    """Derive PO status with Supplier Review gating before downstream flow."""
    progress = po_progress(po.id)
    original = progress["original_ordered"]
    cancelled = progress["cancelled"]
    effective = progress["effective"]
    dispatched = progress["dispatched"]
    review = supplier_review_state(po.id)
    shipment_rows = list(db.session.execute(
        select(Shipment.status, func.sum(ShipmentLine.shipped_qty))
        .join(ShipmentLine, ShipmentLine.shipment_id == Shipment.id)
        .where(
            ShipmentLine.purchase_order_id == po.id,
            Shipment.is_active.is_(True),
        )
        .group_by(Shipment.id, Shipment.status)
    ).all())
    pending_cancel = _pending_cancellation_count(po.id) > 0

    received_warehouse_qty = sum(int(qty) for status, qty in shipment_rows if status == SHIPMENT_RECEIVED_WAREHOUSE)
    warehouse_qty = sum(int(qty) for status, qty in shipment_rows if status in {SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE})
    cleared_qty = sum(int(qty) for status, qty in shipment_rows if status in {SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE})
    port_or_later_qty = sum(int(qty) for status, qty in shipment_rows if status in {SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE})
    any_in_transit = any(status == SHIPMENT_IN_TRANSIT for status, _ in shipment_rows)

    # A fully approved cancellation closes the PO even when it occurs before
    # Supplier Review. Partial pre-send cancellation remains in the Draft/send
    # lifecycle for the uncancelled balance.
    local_rows = [row for row in review.get("lines",[]) if getattr(row["line"],"procurement_route","INTERNATIONAL") == "LOCAL_FACTORY"]
    local_complete = (bool(local_rows) and len(local_rows) == len(review.get("lines",[]))
        and not any(row["waiting"] for row in local_rows) and effective > 0
        and all(row["local_received"] >= row["effective"] for row in local_rows))
    if original > 0 and cancelled >= original:
        status = PO_STATUS_CANCELLED
    elif local_complete:
        status = PO_STATUS_RECEIVED_WAREHOUSE
    # Existing downstream history always remains readable. Shipment movement is
    # ARRIVED_AT_PORT -> CLEARED_FROM_PORT -> ARRIVED_AT_WAREHOUSE, followed by
    # physical receiving -> RECEIVED_IN_WAREHOUSE. All PO pages read this same
    # stored, system-derived status; users never choose the PO status manually.
    elif review["downstream_allowed"] and effective == 0 and (cancelled > 0 or review["legacy"]):
        status = PO_STATUS_CANCELLED
    elif review["downstream_allowed"] and effective > 0 and dispatched >= effective and received_warehouse_qty >= effective:
        status = PO_STATUS_RECEIVED_WAREHOUSE
    elif review["downstream_allowed"] and effective > 0 and dispatched >= effective and warehouse_qty >= effective:
        status = PO_STATUS_ARRIVED_WAREHOUSE
    elif review["downstream_allowed"] and cleared_qty > 0:
        status = PO_STATUS_CLEARED_PORT if (dispatched >= effective and cleared_qty >= effective) else PO_STATUS_PARTIAL_ARRIVED
    elif review["downstream_allowed"] and port_or_later_qty > 0:
        status = PO_STATUS_ARRIVED if (dispatched >= effective and port_or_later_qty >= effective) else PO_STATUS_PARTIAL_ARRIVED
    elif review["downstream_allowed"] and any_in_transit:
        status = PO_STATUS_IN_TRANSIT
    elif review["downstream_allowed"] and effective > 0 and dispatched >= effective:
        status = PO_STATUS_FULL_DISPATCH
    elif review["downstream_allowed"] and cancelled > 0 and progress["remaining_dispatch"] > 0:
        status = PO_STATUS_PARTIALLY_CANCELLED
    elif review["downstream_allowed"] and dispatched > 0:
        status = PO_STATUS_PARTIAL_DISPATCH
    elif review["downstream_allowed"] and pending_cancel:
        status = PO_STATUS_CANCELLATION_REQUESTED
    elif not int(po.issued_version or 0) and po.email_status == PO_EMAIL_FAILED:
        status = PO_STATUS_EMAIL_FAILED
    elif not int(po.issued_version or 0) and po.email_status != PO_EMAIL_SENT:
        status = PO_STATUS_DRAFT
    elif review["response"] is None and not review["legacy"]:
        status = PO_STATUS_WAITING_SUPPLIER_REVIEW
    elif review["response"] is not None:
        # Partial describes unanswered lines, never the numeric shortage of an answer.
        from .models import PO_STATUS_SUPPLIER_SHORTFALL
        summary=review["confirmation_summary"]
        status={"CONFIRMED":PO_STATUS_SUPPLIER_CONFIRMED,"PARTIALLY_CONFIRMED":PO_STATUS_SUPPLIER_PARTIALLY_CONFIRMED,
                "SHORTFALL":PO_STATUS_SUPPLIER_SHORTFALL}.get(summary["status"],PO_STATUS_WAITING_SUPPLIER_REVIEW)
    else:
        # Legacy email-sent records with historical downstream are represented by
        # their existing operational state; if no later state applies, keep Open.
        status = PO_STATUS_OPEN
    po.status = status
    po.updated_at = utcnow()
    return status


def record_supplier_response(
    *, po_id: int, actor_id: int, approvals=None, approved_qty=None,
    supplier_reference, etd, remarks=None, edit_reason=None,
) -> SupplierResponse:
    supplier_ref = str(supplier_reference or "").strip()
    if not supplier_ref:
        raise ProcurementValidationError("Supplier Reference Number is required.")
    if len(supplier_ref) > 255:
        raise ProcurementValidationError("Supplier Reference Number is too long.")
    etd_date = _parse_date(etd, "ETD") if etd not in (None, "") else None
    remarks_text = str(remarks or "").strip() or None
    try:
        po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update()).scalar_one_or_none()
        if po is None:
            raise ProcurementValidationError("Purchase Order was not found.")
        if is_sierra_supplier(po.supplier):
            raise ProcurementValidationError("Factory owns Sierra supplier quantities, ETA and response remarks. Use Factory response actions, or Edit Order when the original PO is Returned for Edit.")
        if not int(po.issued_version or 0) and po.email_status != PO_EMAIL_SENT:
            raise ProcurementValidationError("Place the Purchase Order before recording Supplier Response.")
        lines = _po_lines(po.id, lock=True)
        if not lines:
            raise ProcurementValidationError("Purchase Order has no order lines.")
        issued_version = int(po.issued_version or 0) or (1 if po.email_status == PO_EMAIL_SENT else 0)
        if any(int(line.added_version or 1) > issued_version for line in lines):
            raise ProcurementValidationError("Issue the amended Purchase Order before recording its new supplier responses.")
        if any(line.procurement_route != "LOCAL_FACTORY" for line in lines) and etd_date is None:
            raise ProcurementValidationError("ETD is required for international supplier responses.")
        existing_response_lines = {row.purchase_order_line_id: row for row in db.session.execute(
            select(SupplierResponseLine).join(SupplierResponse, SupplierResponse.id == SupplierResponseLine.supplier_response_id)
            .where(SupplierResponse.purchase_order_id == po.id).order_by(SupplierResponseLine.purchase_order_line_id)
            .with_for_update(of=SupplierResponseLine)).scalars()}
        if approvals is None:
            if len(lines) != 1:
                raise ProcurementValidationError("Supplier Confirmed Quantity must be entered for every Product line.")
            approvals = [{"purchase_order_line_id": lines[0].id, "approved_qty": approved_qty}]
        if not isinstance(approvals, list):
            raise ProcurementValidationError("Supplier line approvals are invalid.")
        supplied = {}
        eta_submissions = {}
        for row in approvals:
            try:
                line_id = int(row.get("purchase_order_line_id"))
            except (TypeError, ValueError, AttributeError):
                raise ProcurementValidationError("Supplier response contains an invalid Product line.") from None
            if line_id in supplied:
                raise ProcurementValidationError("Each Product line may appear only once in Supplier Review.")
            supplied[line_id] = _nonnegative_qty(row.get("approved_qty"), "Supplier Confirmed Quantity")
            if "eta" in row:
                eta_submissions[line_id] = row.get("eta")
        if set(supplied) != {line.id for line in lines}:
            raise ProcurementValidationError("Enter Supplier Confirmed Quantity for every Product line.")
        current_progress = {row["line_id"]: row for row in po_line_progress(po.id)}
        canonical_quantities = {
            row.purchase_order_line_id: row
            for row in current_po_line_quantities(po.id, purchase_order_lines=lines)
        }
        line_values = []
        eta_values = {}
        from .confirmation_rules import response_eta, ConfirmationValidationError
        for line in lines:
            original_ordered = int(line.ordered_qty)
            current_qty = int(canonical_quantities[line.id].remaining_qty)
            approved = supplied[line.id]
            previous = existing_response_lines.get(line.id)
            if current_qty <= 0 and (previous is None or approved != int(previous.approved_qty)):
                raise ProcurementValidationError("An inactive or cancelled PO line cannot receive a new supplier response.")
            unchanged = (previous is not None and previous.response_recorded and approved == int(previous.approved_qty)
                and line.id not in eta_submissions)
            try:
                eta_values[line.id] = response_eta(eta_submissions.get(line.id, previous.eta if previous else None),
                    required=line.procurement_route == "LOCAL_FACTORY" and approved > 0 and not unchanged)
            except ConfirmationValidationError as exc:
                raise ProcurementValidationError(str(exc)) from exc
            minimum = int(current_progress[line.id].get("committed", max(int(current_progress[line.id]["dispatched"]), int(current_progress[line.id].get("physical_received", 0)))))
            if approved < minimum:
                raise ProcurementValidationError(
                    f"Supplier Confirmed Quantity for {line.item.item_code} cannot be below already dispatched/received quantity ({minimum:,})."
                )
            line_values.append((line, original_ordered, current_qty, approved))
        ordered_total = sum(row[2] for row in line_values)
        if ordered_total <= 0:
            raise ProcurementValidationError("No current supplier quantity remains to confirm for this Purchase Order.")
        approved_total = sum(row[3] for row in line_values)
        if max(ordered_total, approved_total) > 9223372036854775807:
            raise ProcurementValidationError("PO aggregate quantity exceeds the supported BIGINT range.")
        from .confirmation_rules import confirmation_summary
        status=confirmation_summary([{"ordered":current_qty,"confirmed":approved,"responded":True}
            for _,_,current_qty,approved in line_values])["status"]
        response = db.session.execute(
            select(SupplierResponse).where(SupplierResponse.purchase_order_id == po.id).with_for_update()
        ).scalar_one_or_none()
        is_new = response is None
        now = utcnow()
        changes = None
        if is_new:
            response = SupplierResponse(
                response_ref=next_serial_reference("SPR", pad=6), purchase_order_id=po.id,
                ordered_qty=ordered_total, approved_qty=approved_total,
                supplier_reference=supplier_ref, etd=etd_date, remarks=remarks_text, status=status,
                recorded_by=actor_id, recorded_at=now, updated_by=actor_id, updated_at=now,
            )
            db.session.add(response)
            db.session.flush()
        else:
            reason = _reason(edit_reason)
            old_lines = {line_id: int(row.approved_qty) for line_id, row in existing_response_lines.items()}
            line_changes = {
                str(line.id): {"old": old_lines.get(line.id), "new": approved}
                for line, _, _, approved in line_values if old_lines.get(line.id) != approved
            }
            eta_changes = {str(line.id): {
                "old": existing_response_lines[line.id].eta.isoformat() if existing_response_lines.get(line.id) and existing_response_lines[line.id].eta else None,
                "new": eta_values[line.id].isoformat() if eta_values[line.id] else None,
            } for line, _, _, _ in line_values
                if (existing_response_lines[line.id].eta if existing_response_lines.get(line.id) else None) != eta_values[line.id]}
            header_changed = any((
                int(response.ordered_qty) != ordered_total,
                int(response.approved_qty) != approved_total,
                response.supplier_reference != supplier_ref,
                etd_date is not None and response.etd != etd_date,
                (response.remarks or None) != remarks_text,
                response.status != status,
            ))
            if not line_changes and not eta_changes and not header_changed:
                raise ProcurementValidationError("No Supplier Response changes to save.")
            changes = {"lines": line_changes, "eta": eta_changes}
            response.ordered_qty = ordered_total
            response.approved_qty = approved_total
            response.supplier_reference = supplier_ref
            if etd_date is not None: response.etd = etd_date
            response.remarks = remarks_text
            response.status = status
            response.updated_by = actor_id
            response.updated_at = now
        created_response_lines = []
        for line, original_ordered, current_qty, approved in line_values:
            response_line = existing_response_lines.get(line.id)
            if current_qty <= 0:
                continue
            if response_line is None:
                response_line = SupplierResponseLine(
                    supplier_response_id=response.id, purchase_order_line_id=line.id, response_recorded=True,
                    ordered_qty=current_qty, approved_qty=approved, eta=eta_values[line.id], created_at=now, updated_at=now,
                )
                db.session.add(response_line)
            elif (int(response_line.approved_qty) != approved or response_line.eta != eta_values[line.id]
                  or not response_line.response_recorded
                  or (line.procurement_route != "LOCAL_FACTORY" and int(response_line.ordered_qty) != current_qty)):
                # Preserve canonical response IDs, line ETA/remarks and all
                # history/Shortfall references when correcting an existing PO.
                if (int(response_line.approved_qty) != approved or not response_line.response_recorded
                        or line.procurement_route != "LOCAL_FACTORY"):
                    #An ETA-only revision does not reauthorize previously
                    #cancelled excess above the original Factory response basis.
                    response_line.ordered_qty = current_qty
                response_line.approved_qty = approved
                response_line.eta = eta_values[line.id]
                response_line.response_recorded = True
                response_line.updated_at = now
            created_response_lines.append((line, original_ordered, current_qty, approved, response_line))
        db.session.flush()

        # Persist line-level Shortfall entities. Supplier Review is the source of
        # truth; an open SFL is updated on correction, and closes automatically
        # when the corrected confirmation fully covers the ordered quantity.
        for line, original_ordered, current_qty, approved, response_line in created_response_lines:
            shortfall_qty = max(0, current_qty - approved)
            existing_shortfall = db.session.execute(
                select(PurchaseOrderShortfall)
                .where(
                    PurchaseOrderShortfall.purchase_order_id == po.id,
                    PurchaseOrderShortfall.purchase_order_line_id == line.id,
                    PurchaseOrderShortfall.status == SHORTFALL_OPEN,
                )
                .order_by(PurchaseOrderShortfall.id.desc())
                .limit(1)
                .with_for_update()
            ).scalar_one_or_none()
            if shortfall_qty > 0:
                if existing_shortfall is None:
                    existing_shortfall = PurchaseOrderShortfall(
                        shortfall_ref=next_serial_reference("SFL", pad=6),
                        purchase_order_id=po.id, purchase_order_line_id=line.id,
                        supplier_response_line_id=response_line.id,
                        supplier_name_snapshot=po.supplier_name_snapshot,
                        supplier_email_snapshot=po.supplier_email_snapshot,
                        item_id=line.item_id, ordered_qty=current_qty, confirmed_qty=approved,
                        shortfall_qty=shortfall_qty, status=SHORTFALL_OPEN,
                        created_at=now, updated_at=now,
                    )
                    db.session.add(existing_shortfall)
                else:
                    existing_shortfall.supplier_response_line_id = response_line.id
                    existing_shortfall.ordered_qty = current_qty
                    existing_shortfall.confirmed_qty = approved
                    existing_shortfall.shortfall_qty = shortfall_qty
                    existing_shortfall.updated_at = now
            elif existing_shortfall is not None:
                existing_shortfall.supplier_response_line_id = response_line.id
                existing_shortfall.ordered_qty = current_qty
                existing_shortfall.confirmed_qty = approved
                existing_shortfall.shortfall_qty = 0
                existing_shortfall.status = SHORTFALL_CLOSED
                existing_shortfall.updated_at = now
        zero_current_ids = [line.id for line, _, current_qty, _ in line_values if current_qty <= 0]
        if zero_current_ids:
            for stale_shortfall in db.session.execute(
                select(PurchaseOrderShortfall).where(
                    PurchaseOrderShortfall.purchase_order_id == po.id,
                    PurchaseOrderShortfall.purchase_order_line_id.in_(zero_current_ids),
                    PurchaseOrderShortfall.status == SHORTFALL_OPEN,
                ).with_for_update()
            ).scalars():
                stale_shortfall.confirmed_qty = 0
                stale_shortfall.shortfall_qty = 0
                stale_shortfall.status = SHORTFALL_CLOSED
                stale_shortfall.updated_at = now
        db.session.flush()
        po.updated_by = actor_id
        refresh_po_status(po)
        metadata = {
            "supplier_response_id": response.id, "supplier_response_ref": response.response_ref,
            "purchase_order_id": po.id, "ordered_qty": ordered_total, "approved_qty": approved_total,
            "supplier_shortfall_qty": sum(max(current_qty - approved, 0) for _, _, current_qty, approved in line_values),
            "excess_confirmed_qty": sum(max(approved - current_qty, 0) for _, _, current_qty, approved in line_values),
            "supplier_reference": supplier_ref,
            "etd": etd_date.isoformat() if etd_date else None, "supplier_review_status": status, "remarks": remarks_text,
            "lines": [
                {"purchase_order_line_id": line.id, "item_code": line.item.item_code,
                 "original_ordered_qty": original_ordered, "current_qty": current_qty, "approved_qty": approved,
                 "shortfall_qty": max(current_qty - approved, 0), "excess_confirmed_qty": max(approved-current_qty,0),
                 "eta": eta_values[line.id].isoformat() if eta_values[line.id] else None}
                for line, original_ordered, current_qty, approved in line_values
            ],
        }
        if not is_new:
            metadata["changes"] = changes
            metadata["edit_reason"] = reason
        add_audit_event(
            module="procurement", action="supplier_response_recorded" if is_new else "supplier_response_edited",
            summary=(
                f"Supplier Response {response.response_ref} recorded for {po.po_ref}: {approved_total:,} of {ordered_total:,} units confirmed."
                if is_new else f"Supplier Response {response.response_ref} was corrected for {po.po_ref}."
            ),
            entity_type="supplier_response", entity_id=response.id, reference=response.response_ref,
            metadata=metadata, actor_id=actor_id,
        )
        if approved_total > 0:
            confirm_message = (
                f"{po.po_ref} has been confirmed by the supplier. Confirmed Quantity: {approved_total:,} pcs. "
                + (f"Expected Dispatch: {format_business_date(etd_date)}." if etd_date else "Review the confirmed line ETAs.")
            )
            emit_event(
                event_code="SUPPLIER_CONFIRMED", user_ids=(po.requester_id,), permission_key="procurement_my_orders",
                message=confirm_message, source_type="PURCHASE_ORDER", source_id=po.id,
                target_action="PROCUREMENT_MY_ORDER", event_key=f"supplier-confirmed:{response.id}", reference=po.po_ref,
            )
            emit_permission_event(
                event_code="SUPPLIER_CONFIRMED", permission_key="procurement_open_orders", capability="view",
                exclude_user_ids=(po.requester_id,), message=confirm_message, source_type="PURCHASE_ORDER",
                source_id=po.id, target_action="PROCUREMENT_OPEN_ORDER",
                event_key=f"supplier-confirmed:{response.id}", reference=po.po_ref,
            )
        open_shortfalls = list(db.session.execute(
            select(PurchaseOrderShortfall).where(
                PurchaseOrderShortfall.purchase_order_id == po.id,
                PurchaseOrderShortfall.status == SHORTFALL_OPEN,
                PurchaseOrderShortfall.shortfall_qty > 0,
            )
        ).scalars())
        for shortfall in open_shortfalls:
            short_message = f"{po.po_ref} has a supplier shortfall of {int(shortfall.shortfall_qty):,} pcs."
            emit_event(
                event_code="SHORTFALL_IDENTIFIED", user_ids=(po.requester_id,), permission_key="procurement_my_orders",
                message=short_message, source_type="PURCHASE_ORDER", source_id=po.id,
                target_action="PROCUREMENT_MY_ORDER", event_key=f"shortfall-identified:{shortfall.id}", reference=shortfall.shortfall_ref,
            )
            emit_permission_event(
                event_code="SHORTFALL_IDENTIFIED", permission_key="procurement_shortfall_orders", capability="view",
                message=short_message, source_type="PURCHASE_ORDER", source_id=shortfall.id,
                target_action="PROCUREMENT_SHORTFALL", event_key=f"shortfall-identified:{shortfall.id}", reference=shortfall.shortfall_ref,
            )
        db.session.commit()
        return response
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("Supplier Response failed database validation. No changes were saved.") from None
    except Exception:
        db.session.rollback()
        raise

def create_purchase_order_from_shortfalls(*, shortfall_ids, requester_id: int, actor_id: int) -> PurchaseOrder:
    """Create one Draft multi-product PO from OPEN Shortfalls of one Supplier.

    Quantity is aggregated by Product when multiple SFL records point to the same
    Item. Different Suppliers are never combined. Selected SFL rows are locked and
    marked REORDERED only after the new PO header/lines exist in the same transaction.
    """
    if not isinstance(shortfall_ids, (list, tuple, set)) or not shortfall_ids:
        raise ProcurementValidationError("Select at least one open Shortfall.")
    try:
        ids = sorted({int(value) for value in shortfall_ids})
    except (TypeError, ValueError):
        raise ProcurementValidationError("Selected Shortfall data is invalid.") from None
    if not ids or any(value <= 0 for value in ids):
        raise ProcurementValidationError("Selected Shortfall data is invalid.")
    try:
        rows = list(db.session.execute(
            select(PurchaseOrderShortfall)
            .where(PurchaseOrderShortfall.id.in_(ids))
            .order_by(PurchaseOrderShortfall.id)
            .with_for_update()
        ).scalars())
        if len(rows) != len(ids):
            raise ProcurementValidationError("One or more selected Shortfalls were not found.")
        response_ids={row.supplier_response_line_id for row in rows if row.supplier_response_line_id is not None}
        answer_flags=dict(db.session.execute(select(SupplierResponseLine.id,SupplierResponseLine.response_recorded)
            .where(SupplierResponseLine.id.in_(response_ids))).all()) if response_ids else {}
        if any(row.supplier_response_line_id is not None and not answer_flags.get(row.supplier_response_line_id,False) for row in rows):
            raise ProcurementValidationError("An unanswered supplier line is not a Shortfall and cannot be reordered.")
        if any(row.status != SHORTFALL_OPEN or int(row.shortfall_qty) <= 0 for row in rows):
            raise ProcurementValidationError("Only open Shortfalls with a remaining quantity can be reordered.")
        # Shortfall snapshots remain historical. Current Supplier identity comes
        # from the relational Item -> Supplier BIGINT lineage.
        current_item_ids = sorted({int(row.item_id) for row in rows})
        current_items = list(db.session.execute(
            select(Item).where(Item.id.in_(current_item_ids)).order_by(Item.id)
        ).scalars())
        item_map = {int(item.id): item for item in current_items}
        if len(item_map) != len(current_item_ids):
            raise ProcurementValidationError("One or more Shortfall Items are missing.")

        item_qty: dict[int, int] = {}
        supplier_ids: set[int] = set()
        for row in rows:
            item = item_map.get(int(row.item_id))
            if item is None or not item.is_active:
                raise ProcurementValidationError(f"Item for Shortfall {row.shortfall_ref} is missing or inactive.")
            supplier_ids.add(int(item.supplier_id))
            item_qty[item.id] = item_qty.get(item.id, 0) + int(row.shortfall_qty)

        if len(supplier_ids) != 1:
            raise ProcurementValidationError("Shortfalls from different Suppliers cannot be combined into one Purchase Order.")
        current_supplier = _supplier_by_id(next(iter(supplier_ids)))
        current_supplier_name = current_supplier.name
        current_supplier_email = current_supplier.email

        from SIERRA_HEALTHCARE.app.modules.procurement.numbering import AUTOMATIC, assign_po_number
        po = PurchaseOrder(
            po_ref=assign_po_number(AUTOMATIC), po_numbering_mode=AUTOMATIC, requester_id=requester_id,
            supplier_name_snapshot=current_supplier_name, supplier_email_snapshot=current_supplier_email, supplier_id=current_supplier.id,
            status=PO_STATUS_DRAFT, email_status=PO_EMAIL_NOT_SENT, created_by=actor_id, updated_by=actor_id,
        )
        db.session.add(po)
        db.session.flush()
        new_lines = []
        for item_id, qty in item_qty.items():
            from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import route_for_item
            line = PurchaseOrderLine(purchase_order_id=po.id, item_id=item_id, ordered_qty=qty,
                procurement_route=route_for_item(item_map[item_id],current_supplier))
            db.session.add(line)
            new_lines.append(line)
        db.session.flush()
        now = utcnow()
        for row in rows:
            row.status = SHORTFALL_REORDERED
            row.reordered_po_id = po.id
            row.updated_at = now
        add_audit_event(
            module="procurement", action="shortfalls_reordered",
            summary=f"{len(rows)} Shortfall(s) were converted into Purchase Order {po.po_ref}.",
            entity_type="purchase_order", entity_id=po.id, reference=po.po_ref,
            metadata={
                "purchase_order_id": po.id, "shortfall_ids": [row.id for row in rows],
                "po_numbering_mode": AUTOMATIC,
                "shortfall_refs": [row.shortfall_ref for row in rows],
                "supplier_name": current_supplier_name,
                "supplier_email": current_supplier_email,
                "source_supplier_name_snapshot": rows[0].supplier_name_snapshot,
                "source_supplier_email_snapshot": rows[0].supplier_email_snapshot,
                "lines": [{"item_id": line.item_id, "ordered_qty": int(line.ordered_qty)} for line in new_lines],
            }, actor_id=actor_id,
        )
        emit_event(
            event_code="PO_CREATED", user_ids=(requester_id,), permission_key="procurement_my_orders",
            message=f"{po.po_ref} has been created from supplier shortfalls.", source_type="PURCHASE_ORDER",
            source_id=po.id, target_action="PROCUREMENT_MY_ORDER", event_key=f"po-created:{po.id}", reference=po.po_ref,
        )
        emit_permission_event(
            event_code="PO_CREATED", permission_key="procurement_purchase_orders", capability="view",
            exclude_user_ids=(requester_id,), message=f"{po.po_ref} has been created from supplier shortfalls.",
            source_type="PURCHASE_ORDER", source_id=po.id, target_action="PROCUREMENT_ORDER",
            event_key=f"po-created:{po.id}", reference=po.po_ref,
        )
        db.session.commit()
        return po
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("Shortfall reorder failed database validation. No changes were saved.") from None
    except Exception:
        db.session.rollback()
        raise


_AUTO_CANCELLATION_REMARK = "Automatically approved before Supplier send."


def _pre_supplier_auto_cancellation(po: PurchaseOrder) -> bool:
    """Sierra auto-approves until real Factory acceptance; other routes retain their rule."""
    from SIERRA_HEALTHCARE.app.modules.procurement.sierra_cancellation import automatic_cancellation_allowed
    return automatic_cancellation_allowed(po)


def _auto_approve_cancellation_request(
    *,
    po: PurchaseOrder,
    request_row: PurchaseOrderCancellationRequest,
    approvals: list[tuple[int, int, int]],
    requester_id: int,
    publish_document: bool = True,
) -> list[PurchaseOrderCancellationAction]:
    """Approve the full requested amount for each PCR line without faking a Procurement actor.

    approvals entries are: (purchase_order_line_id, requested_qty, available_at_request).
    """
    from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
    from SIERRA_HEALTHCARE.app.modules.procurement.sierra_cancellation import prepare_cancellation_document, finish_cancellation_document
    automatic_remark = ("Automatically approved before Factory acceptance."
                        if is_sierra_supplier(po.supplier) else _AUTO_CANCELLATION_REMARK)
    prepare_cancellation_document(po, requester_id)
    actions: list[PurchaseOrderCancellationAction] = []
    for line_id, requested_qty, available_at_request in approvals:
        action_type = (
            CANCEL_ACTION_APPROVE_FULL
            if int(requested_qty) >= int(available_at_request)
            else CANCEL_ACTION_APPROVE_PARTIAL
        )
        action = PurchaseOrderCancellationAction(
            action_ref=next_serial_reference("PCA", pad=6),
            cancellation_request_id=request_row.id,
            purchase_order_id=po.id,
            purchase_order_line_id=int(line_id),
            action_type=action_type,
            approved_cancel_qty=int(requested_qty),
            remarks=automatic_remark,
            performed_by=None,
        )
        db.session.add(action)
        actions.append(action)
    db.session.flush()
    request_row.status = CANCEL_REQUEST_APPROVED
    request_row.updated_at = utcnow()
    refresh_po_status(po)
    if publish_document:
        finish_cancellation_document(po, requester_id, reason=request_row.remarks,
                                     cancellation_ref=request_row.request_ref)
    add_audit_event(
        module="procurement",
        action="po_cancellation_auto_approved",
        summary=f"Cancellation request {request_row.request_ref} for {po.po_ref}: {automatic_remark}",
        entity_type="purchase_order_cancellation_request",
        entity_id=request_row.id,
        reference=po.po_ref,
        metadata={
            "purchase_order_id": po.id,
            "request_ref": request_row.request_ref,
            "decision_source": "SYSTEM_AUTOMATIC",
            "approval_basis": automatic_remark,
            "approved_cancel_qty": sum(int(qty) for _line_id, qty, _available in approvals),
            "actions": [
                {
                    "action_ref": action.action_ref,
                    "purchase_order_line_id": action.purchase_order_line_id,
                    "approved_cancel_qty": int(action.approved_cancel_qty),
                    "action_type": action.action_type,
                }
                for action in actions
            ],
        },
        actor_id=requester_id,
    )
    return actions


def _require_cancellation_reviewable(po: PurchaseOrder) -> dict:
    """Cancellation review is valid after PO send, even before Supplier Response.

    Dispatch remains gated by Supplier confirmation through _require_supplier_confirmation.
    """
    state = supplier_review_state(po.id)
    if is_placed(po) or state["downstream_allowed"]:
        return state
    raise ProcurementValidationError(
        "This pre-Supplier cancellation should have been automatically approved; Procurement review is not required."
    )


def create_cancellation_request(
    *, po_id: int, requester_id: int, cancellation_type, purchase_order_line_id=None,
    requested_qty=None, remarks=None, request_key=None, cancellation_token=None,
) -> PurchaseOrderCancellationRequest:
    kind = str(cancellation_type or "").strip().upper()
    if kind not in {CANCEL_TYPE_FULL, CANCEL_TYPE_PARTIAL}:
        raise ProcurementValidationError("Cancellation Type must be Full or Partial.")
    reason = _reason(remarks, label="Cancellation Remarks")
    try:
        po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
        if po is None:
            raise ProcurementValidationError("Purchase Order was not found.")
        if po.requester_id != requester_id:
            raise ProcurementValidationError("You can request cancellation only for your own Purchase Order.")
        from SIERRA_HEALTHCARE.app.modules.procurement.sierra_cancellation import check_cancellation_retry
        previous, retry_key, retry_digest = check_cancellation_retry(po, requester_id,
            request_key=request_key, token=cancellation_token, payload={"cancellation_type": kind, "purchase_order_line_id": purchase_order_line_id, "requested_qty": requested_qty, "remarks": reason})
        if previous is not None:
            db.session.commit()
            return previous
        if po.status == PO_STATUS_CANCELLED:
            raise ProcurementValidationError("This Purchase Order is no longer cancellable.")
        line = _resolve_po_line(po.id, purchase_order_line_id)
        existing = db.session.execute(
            select(PurchaseOrderCancellationRequest.id).where(
                PurchaseOrderCancellationRequest.purchase_order_id == po.id,
                PurchaseOrderCancellationRequest.purchase_order_line_id == line.id,
                PurchaseOrderCancellationRequest.status == CANCEL_REQUEST_PENDING,
            ).limit(1)
        ).scalar_one_or_none()
        if existing is not None:
            raise ProcurementValidationError("A cancellation request is already pending Procurement review for this Product line.")
        line_progress = next(row for row in po_line_progress(po.id) if row["line_id"] == line.id)
        cancellable = line_progress["cancellable"]
        if cancellable <= 0:
            raise ProcurementValidationError(f"There is no undispatched quantity available to cancel for {line.item.item_code}.")
        qty = cancellable if kind == CANCEL_TYPE_FULL else _qty(requested_qty, "Quantity to Cancel")
        if qty > cancellable:
            raise ProcurementValidationError(
                f"Cancellation quantity exceeds cancellable quantity for {line.item.item_code}. Maximum cancellable is {cancellable:,}."
            )
        request_row = PurchaseOrderCancellationRequest(
            request_ref=next_serial_reference("PCR", pad=6),
            request_key=retry_key, payload_sha256=retry_digest, purchase_order_id=po.id,
            purchase_order_line_id=line.id, requested_by=requester_id, cancellation_type=kind,
            requested_qty=qty, remarks=reason, status=CANCEL_REQUEST_PENDING,
        )
        db.session.add(request_row)
        db.session.flush()
        if _pre_supplier_auto_cancellation(po):
            _auto_approve_cancellation_request(
                po=po,
                request_row=request_row,
                approvals=[(line.id, qty, cancellable)],
                requester_id=requester_id,
            )
        else:
            refresh_po_status(po)
        add_audit_event(
            module="procurement", action="po_cancellation_requested",
            summary=f"Cancellation request {request_row.request_ref} was submitted for {po.po_ref} / {line.item.item_code}.",
            entity_type="purchase_order_cancellation_request", entity_id=request_row.id, reference=po.po_ref,
            metadata={"purchase_order_id": po.id, "purchase_order_line_id": line.id, "item_code": line.item.item_code,
                      "request_ref": request_row.request_ref, "cancellation_type": kind, "requested_qty": qty,
                      "remarks": reason, "cancellable_qty_at_request": cancellable},
            actor_id=requester_id,
        )
        if request_row.status == CANCEL_REQUEST_PENDING:
            emit_permission_event(
                event_code="CANCELLATION_REQUESTED", permission_key="procurement_open_orders", capability="edit",
                exclude_user_ids=(requester_id,), message=f"{request_row.request_ref} for {po.po_ref} is waiting for Procurement review.",
                source_type="PURCHASE_ORDER", source_id=po.id, target_action="PROCUREMENT_OPEN_ORDER",
                event_key=f"cancellation-requested:{request_row.id}", reference=request_row.request_ref,
            )
        else:
            emit_event(
                event_code="FACTORY_ORDER_CANCELLED" if is_sierra_supplier(po.supplier) else "CANCELLATION_APPROVED", user_ids=(requester_id,), permission_key="procurement_my_orders",
                message=f"{request_row.request_ref} for {po.po_ref} was automatically approved.",
                source_type="PURCHASE_ORDER", source_id=po.id, target_action="PROCUREMENT_MY_ORDER",
                event_key=f"cancellation-approved:{request_row.id}", reference=request_row.request_ref,
            )
        db.session.commit()
        return request_row
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("Cancellation request failed database validation. No changes were saved.") from None
    except Exception:
        db.session.rollback()
        raise


def create_multi_product_cancellation_request(
    *, po_id: int, requester_id: int, lines, request_key=None, cancellation_token=None, commit=True, publish_document=True,
) -> PurchaseOrderCancellationRequest:
    """Create one PCR header containing one or more normalized Product request lines."""
    raw_lines = list(lines or []) if isinstance(lines, list) else []
    if not raw_lines:
        raise ProcurementValidationError("Select at least one Product to cancel.")
    try:
        po = db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if po is None:
            raise ProcurementValidationError("Purchase Order was not found.")
        if po.requester_id != requester_id:
            raise ProcurementValidationError("You can request cancellation only for your own Purchase Order.")
        from SIERRA_HEALTHCARE.app.modules.procurement.sierra_cancellation import check_cancellation_retry
        previous, retry_key, retry_digest = check_cancellation_retry(po, requester_id,
            request_key=request_key, token=cancellation_token, payload={"lines": raw_lines})
        if previous is not None:
            if commit: db.session.commit()
            return previous
        if po.status == PO_STATUS_CANCELLED:
            raise ProcurementValidationError("This Purchase Order is no longer cancellable.")

        existing = db.session.execute(
            select(PurchaseOrderCancellationRequest.id).where(
                PurchaseOrderCancellationRequest.purchase_order_id == po.id,
                PurchaseOrderCancellationRequest.status == CANCEL_REQUEST_PENDING,
            ).limit(1)
        ).scalar_one_or_none()
        if existing is not None:
            raise ProcurementValidationError("A cancellation request is already pending Procurement review for this Purchase Order.")

        progress_rows = po_line_progress(po.id)
        progress_by_line = {int(row["line_id"]): row for row in progress_rows}
        normalized: list[tuple[PurchaseOrderLine, int, str, int]] = []
        seen: set[int] = set()
        for index, row in enumerate(raw_lines, start=1):
            if not isinstance(row, dict):
                raise ProcurementValidationError(f"Cancellation Product {index} is invalid.")
            try:
                line_id = int(row.get("purchase_order_line_id"))
            except (TypeError, ValueError):
                raise ProcurementValidationError(f"Cancellation Product {index}: select a valid Product.") from None
            if line_id in seen:
                raise ProcurementValidationError("The same Product cannot be selected twice in one cancellation request.")
            state = progress_by_line.get(line_id)
            if state is None:
                raise ProcurementValidationError("One selected Product does not belong to this Purchase Order.")
            line = state["line"]
            available = int(state["cancellable"])
            if available <= 0:
                raise ProcurementValidationError(f"There is no quantity available to cancel for {line.item.item_code}.")
            qty = _qty(row.get("requested_qty"), f"Cancel Quantity for {line.item.item_code}")
            if qty > available:
                raise ProcurementValidationError(
                    f"Cancellation quantity for {line.item.item_code} exceeds current available quantity {available:,}."
                )
            reason = _reason(row.get("remarks"), label=f"Reason for {line.item.item_code}")
            seen.add(line_id)
            normalized.append((line, qty, reason, available))

        eligible_ids = {int(row["line_id"]) for row in progress_rows if int(row["cancellable"]) > 0}
        full_request = (
            seen == eligible_ids
            and all(qty == available for _, qty, _, available in normalized)
        )
        request_row = PurchaseOrderCancellationRequest(
            request_ref=next_serial_reference("PCR", pad=6),
            request_key=retry_key, payload_sha256=retry_digest,
            purchase_order_id=po.id,
            purchase_order_line_id=None,
            requested_by=requester_id,
            cancellation_type=CANCEL_TYPE_FULL if full_request else CANCEL_TYPE_PARTIAL,
            requested_qty=sum(qty for _, qty, _, _ in normalized),
            remarks=(normalized[0][2] if len(normalized) == 1 else "Multi-product cancellation request."),
            status=CANCEL_REQUEST_PENDING,
        )
        db.session.add(request_row)
        db.session.flush()
        child_rows = []
        for line, qty, reason, _available in normalized:
            child = PurchaseOrderCancellationRequestLine(
                cancellation_request_id=request_row.id,
                purchase_order_line_id=line.id,
                item_id=line.item_id,
                requested_qty=qty,
                remarks=reason,
            )
            db.session.add(child)
            child_rows.append(child)
        db.session.flush()
        if _pre_supplier_auto_cancellation(po):
            _auto_approve_cancellation_request(
                po=po,
                request_row=request_row,
                approvals=[(line.id, qty, available) for line, qty, _reason_text, available in normalized],
                requester_id=requester_id,
                publish_document=publish_document,
            )
        else:
            refresh_po_status(po)
        add_audit_event(
            module="procurement",
            action="po_cancellation_requested",
            summary=f"Cancellation request {request_row.request_ref} was submitted for {po.po_ref} with {len(child_rows)} Product line(s).",
            entity_type="purchase_order_cancellation_request",
            entity_id=request_row.id,
            reference=po.po_ref,
            metadata={
                "purchase_order_id": po.id,
                "request_ref": request_row.request_ref,
                "requested_qty": int(request_row.requested_qty),
                "lines": [
                    {
                        "request_line_id": child.id,
                        "purchase_order_line_id": line.id,
                        "item_id": line.item_id,
                        "item_code": line.item.item_code,
                        "requested_qty": qty,
                        "remarks": reason,
                        "cancellable_qty_at_request": available,
                    }
                    for child, (line, qty, reason, available) in zip(child_rows, normalized)
                ],
            },
            actor_id=requester_id,
        )
        if request_row.status == CANCEL_REQUEST_PENDING:
            emit_permission_event(
                event_code="CANCELLATION_REQUESTED", permission_key="procurement_open_orders", capability="edit",
                exclude_user_ids=(requester_id,), message=f"{request_row.request_ref} for {po.po_ref} is waiting for Procurement review.",
                source_type="PURCHASE_ORDER", source_id=po.id, target_action="PROCUREMENT_OPEN_ORDER",
                event_key=f"cancellation-requested:{request_row.id}", reference=request_row.request_ref,
            )
        else:
            emit_event(
                event_code="FACTORY_ORDER_CANCELLED" if is_sierra_supplier(po.supplier) else "CANCELLATION_APPROVED", user_ids=(requester_id,), permission_key="procurement_my_orders",
                message=f"{request_row.request_ref} for {po.po_ref} was automatically approved.",
                source_type="PURCHASE_ORDER", source_id=po.id, target_action="PROCUREMENT_MY_ORDER",
                event_key=f"cancellation-approved:{request_row.id}", reference=request_row.request_ref,
            )
        if commit: db.session.commit()
        else: db.session.flush()
        return request_row
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("Cancellation request failed database validation. No changes were saved.") from None
    except Exception:
        db.session.rollback()
        raise


def review_multi_product_cancellation_request(
    *, request_id: int, actor_id: int, decision, line_decisions=None, remarks=None,
) -> tuple[PurchaseOrderCancellationRequest, list[PurchaseOrderCancellationAction]]:
    """Review one normalized multi-product PCR atomically and create line-safe PCA actions."""
    decision_key = str(decision or "").strip().upper()
    if decision_key not in {CANCEL_ACTION_APPROVE_FULL, CANCEL_ACTION_APPROVE_PARTIAL, CANCEL_ACTION_CANNOT}:
        raise ProcurementValidationError("Selected cancellation decision is invalid.")
    reason = _reason(remarks, label="Procurement Remarks")
    try:
        request_row = db.session.execute(
            select(PurchaseOrderCancellationRequest)
            .where(PurchaseOrderCancellationRequest.id == request_id)
            .with_for_update()
        ).scalar_one_or_none()
        if request_row is None:
            raise ProcurementValidationError("Cancellation request was not found.")
        if request_row.status != CANCEL_REQUEST_PENDING:
            raise ProcurementValidationError("This cancellation request has already been reviewed.")
        request_lines = list(db.session.execute(
            select(PurchaseOrderCancellationRequestLine)
            .where(PurchaseOrderCancellationRequestLine.cancellation_request_id == request_row.id)
            .order_by(PurchaseOrderCancellationRequestLine.id)
            .with_for_update()
        ).scalars())
        if not request_lines:
            # Preserve the original single-line PCR/PCA path for historical requests.
            action = review_cancellation_request(
                request_id=request_id, actor_id=actor_id, decision=decision,
                approved_qty=(line_decisions or [{}])[0].get("approved_qty") if isinstance(line_decisions, list) and line_decisions else None,
                remarks=remarks,
            )
            return request_row, [action]

        po = db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id == request_row.purchase_order_id).with_for_update()
        ).scalar_one()
        _require_cancellation_reviewable(po)
        progress_by_line = {int(row["line_id"]): row for row in po_line_progress(po.id)}
        submitted = {}
        if isinstance(line_decisions, list):
            for row in line_decisions:
                if not isinstance(row, dict):
                    continue
                try:
                    line_id = int(row.get("purchase_order_line_id"))
                except (TypeError, ValueError):
                    continue
                submitted[line_id] = row

        normalized: list[tuple[PurchaseOrderCancellationRequestLine, int, int]] = []
        for req_line in request_lines:
            state = progress_by_line.get(int(req_line.purchase_order_line_id))
            if state is None:
                raise ProcurementValidationError("A requested Product line no longer belongs to this Purchase Order.")
            current_available = int(state["cancellable"])
            requested = int(req_line.requested_qty)
            if decision_key == CANCEL_ACTION_CANNOT:
                approved = 0
            elif decision_key == CANCEL_ACTION_APPROVE_FULL:
                if requested > current_available:
                    raise ProcurementValidationError(
                        f"{state['line'].item.item_code}: only {current_available:,} remains cancellable. Use Approve Partial."
                    )
                approved = requested
            else:
                raw = submitted.get(int(req_line.purchase_order_line_id), {}).get("approved_qty", 0)
                approved = _nonnegative_qty(raw, f"Approved Quantity for {state['line'].item.item_code}")
                if approved > requested:
                    raise ProcurementValidationError(
                        f"Approved Quantity for {state['line'].item.item_code} cannot exceed requested Quantity {requested:,}."
                    )
                if approved > current_available:
                    raise ProcurementValidationError(
                        f"Approved Quantity for {state['line'].item.item_code} exceeds current available Quantity {current_available:,}."
                    )
            normalized.append((req_line, approved, current_available))

        total_approved = sum(approved for _, approved, _ in normalized)
        total_requested = sum(int(row.requested_qty) for row, _, _ in normalized)
        if decision_key == CANCEL_ACTION_APPROVE_PARTIAL:
            if total_approved <= 0:
                raise ProcurementValidationError("Approve Partial must approve at least one Product quantity. Use Cannot Cancel to reject the request.")
            if total_approved >= total_requested and all(approved == int(req_line.requested_qty) for req_line, approved, _ in normalized):
                raise ProcurementValidationError("All requested quantities are approved. Use Approve instead of Approve Partial.")

        from SIERRA_HEALTHCARE.app.modules.procurement.sierra_cancellation import prepare_cancellation_document, finish_cancellation_document
        if total_approved > 0:
            prepare_cancellation_document(po, actor_id)
        actions: list[PurchaseOrderCancellationAction] = []
        for req_line, approved, _available in normalized:
            if decision_key == CANCEL_ACTION_CANNOT or (decision_key == CANCEL_ACTION_APPROVE_PARTIAL and approved == 0):
                action_type = CANCEL_ACTION_CANNOT
            elif decision_key == CANCEL_ACTION_APPROVE_FULL:
                action_type = CANCEL_ACTION_APPROVE_FULL
            else:
                action_type = CANCEL_ACTION_APPROVE_PARTIAL
            action = PurchaseOrderCancellationAction(
                action_ref=next_serial_reference("PCA", pad=6),
                cancellation_request_id=request_row.id,
                purchase_order_id=po.id,
                purchase_order_line_id=req_line.purchase_order_line_id,
                action_type=action_type,
                approved_cancel_qty=approved,
                remarks=reason,
                performed_by=actor_id,
            )
            db.session.add(action)
            actions.append(action)
        db.session.flush()

        if decision_key == CANCEL_ACTION_CANNOT:
            request_row.status = CANCEL_REQUEST_REJECTED
        elif decision_key == CANCEL_ACTION_APPROVE_FULL:
            request_row.status = CANCEL_REQUEST_APPROVED
        else:
            request_row.status = CANCEL_REQUEST_PARTIAL
        request_row.updated_at = utcnow()
        refresh_po_status(po)
        if total_approved > 0:
            finish_cancellation_document(po, actor_id, reason=reason, cancellation_ref=request_row.request_ref)
        add_audit_event(
            module="procurement",
            action="po_cancellation_reviewed",
            summary=f"Cancellation request {request_row.request_ref} for {po.po_ref} was reviewed across {len(request_lines)} Product line(s).",
            entity_type="purchase_order_cancellation_request",
            entity_id=request_row.id,
            reference=po.po_ref,
            metadata={
                "purchase_order_id": po.id,
                "request_ref": request_row.request_ref,
                "decision": decision_key,
                "procurement_remarks": reason,
                "requested_qty": total_requested,
                "approved_cancel_qty": total_approved,
                "actions": [
                    {
                        "action_ref": action.action_ref,
                        "purchase_order_line_id": action.purchase_order_line_id,
                        "approved_cancel_qty": int(action.approved_cancel_qty),
                        "action_type": action.action_type,
                    }
                    for action in actions
                ],
            },
            actor_id=actor_id,
        )
        review_event = "CANCELLATION_REJECTED" if request_row.status == CANCEL_REQUEST_REJECTED else ("FACTORY_ORDER_CANCELLED" if is_sierra_supplier(po.supplier) else "CANCELLATION_APPROVED")
        review_message = (
            f"{request_row.request_ref} for {po.po_ref} was rejected."
            if review_event == "CANCELLATION_REJECTED"
            else f"{request_row.request_ref} for {po.po_ref} was approved for {total_approved:,} pcs."
        )
        emit_event(
            event_code=review_event, user_ids=(request_row.requested_by,), permission_key="procurement_my_orders",
            message=review_message, source_type="PURCHASE_ORDER", source_id=po.id,
            target_action="PROCUREMENT_MY_ORDER", event_key=f"cancellation-reviewed:{request_row.id}", reference=request_row.request_ref,
        )
        db.session.commit()
        return request_row, actions
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("Cancellation decision failed database validation. No changes were saved.") from None
    except Exception:
        db.session.rollback()
        raise

def review_cancellation_request(*, request_id: int, actor_id: int, decision, approved_qty=None, remarks=None) -> PurchaseOrderCancellationAction:
    decision_key = str(decision or "").strip().upper()
    if decision_key not in {CANCEL_ACTION_APPROVE_FULL, CANCEL_ACTION_APPROVE_PARTIAL, CANCEL_ACTION_CANNOT}:
        raise ProcurementValidationError("Selected cancellation decision is invalid.")
    reason = _reason(remarks, label="Cancellation Decision Remarks")
    try:
        request_row = db.session.execute(
            select(PurchaseOrderCancellationRequest).where(PurchaseOrderCancellationRequest.id == request_id).with_for_update()
        ).scalar_one_or_none()
        if request_row is None:
            raise ProcurementValidationError("Cancellation request was not found.")
        if request_row.status != CANCEL_REQUEST_PENDING:
            raise ProcurementValidationError("This cancellation request has already been reviewed.")
        po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == request_row.purchase_order_id).with_for_update()).scalar_one()
        _require_cancellation_reviewable(po)
        line = _resolve_po_line(po.id, request_row.purchase_order_line_id)
        line_progress = next(row for row in po_line_progress(po.id) if row["line_id"] == line.id)
        cancellable = line_progress["cancellable"]
        approved = 0
        if decision_key == CANCEL_ACTION_CANNOT:
            request_row.status = CANCEL_REQUEST_REJECTED
        elif decision_key == CANCEL_ACTION_APPROVE_FULL:
            if request_row.requested_qty > cancellable:
                raise ProcurementValidationError(f"Only {cancellable:,} remains cancellable for {line.item.item_code}. Use Approve Partial.")
            approved = int(request_row.requested_qty)
            request_row.status = CANCEL_REQUEST_APPROVED
        else:
            approved = _qty(approved_qty, "Approved Cancellation Quantity")
            requested = int(request_row.requested_qty)
            if approved >= requested:
                raise ProcurementValidationError(f"Approve Partial must be less than the requested quantity {requested:,}. Use Approve for the full request.")
            if approved > cancellable:
                raise ProcurementValidationError(f"Approved cancellation exceeds current cancellable quantity for {line.item.item_code}. Maximum is {cancellable:,}.")
            request_row.status = CANCEL_REQUEST_PARTIAL
        from SIERRA_HEALTHCARE.app.modules.procurement.sierra_cancellation import prepare_cancellation_document, finish_cancellation_document
        if approved > 0:
            prepare_cancellation_document(po, actor_id)
        action = PurchaseOrderCancellationAction(
            action_ref=next_serial_reference("PCA", pad=6), cancellation_request_id=request_row.id,
            purchase_order_id=po.id, purchase_order_line_id=line.id, action_type=decision_key,
            approved_cancel_qty=approved, remarks=reason, performed_by=actor_id,
        )
        db.session.add(action)
        db.session.flush()
        request_row.updated_at = utcnow()
        refresh_po_status(po)
        if approved > 0:
            finish_cancellation_document(po, actor_id, reason=reason, cancellation_ref=request_row.request_ref)
        add_audit_event(
            module="procurement", action="po_cancellation_reviewed",
            summary=f"Cancellation request {request_row.request_ref} for {po.po_ref} / {line.item.item_code}: {action.action_label}.",
            entity_type="purchase_order_cancellation_action", entity_id=action.id, reference=po.po_ref,
            metadata={"purchase_order_id": po.id, "purchase_order_line_id": line.id, "item_code": line.item.item_code,
                      "request_ref": request_row.request_ref, "action_ref": action.action_ref, "decision": decision_key,
                      "requested_qty": int(request_row.requested_qty), "approved_cancel_qty": approved,
                      "remarks": reason, "effective_qty_after": po_progress(po.id)["effective"]},
            actor_id=actor_id,
        )
        review_event = "CANCELLATION_REJECTED" if request_row.status == CANCEL_REQUEST_REJECTED else ("FACTORY_ORDER_CANCELLED" if is_sierra_supplier(po.supplier) else "CANCELLATION_APPROVED")
        review_message = (
            f"{request_row.request_ref} for {po.po_ref} was rejected."
            if review_event == "CANCELLATION_REJECTED"
            else f"{request_row.request_ref} for {po.po_ref} was approved for {approved:,} pcs."
        )
        emit_event(
            event_code=review_event, user_ids=(request_row.requested_by,), permission_key="procurement_my_orders",
            message=review_message, source_type="PURCHASE_ORDER", source_id=po.id, target_action="PROCUREMENT_MY_ORDER",
            event_key=f"cancellation-reviewed:{request_row.id}", reference=request_row.request_ref,
        )
        db.session.commit()
        return action
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("Cancellation decision failed database validation. No changes were saved.") from None
    except Exception:
        db.session.rollback()
        raise

def direct_cancel_purchase_order(
    *, po_id: int, actor_id: int, cancellation_type, purchase_order_line_id=None,
    cancellation_qty=None, remarks=None,
) -> PurchaseOrderCancellationAction:
    kind = str(cancellation_type or "").strip().upper()
    if kind not in {CANCEL_TYPE_FULL, CANCEL_TYPE_PARTIAL}:
        raise ProcurementValidationError("Cancellation Type must be Full or Partial.")
    reason = _reason(remarks, label="Cancellation Remarks")
    try:
        po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update()).scalar_one_or_none()
        if po is None:
            raise ProcurementValidationError("Purchase Order was not found.")
        if po.status == PO_STATUS_CANCELLED:
            raise ProcurementValidationError("This Purchase Order cannot be cancelled further.")
        _require_supplier_confirmation(po.id)
        line = _resolve_po_line(po.id, purchase_order_line_id)
        line_progress = next(row for row in po_line_progress(po.id) if row["line_id"] == line.id)
        cancellable = line_progress["cancellable"]
        if cancellable <= 0:
            raise ProcurementValidationError(f"There is no undispatched quantity available to cancel for {line.item.item_code}.")
        approved = cancellable if kind == CANCEL_TYPE_FULL else _qty(cancellation_qty, "Cancellation Quantity")
        if approved > cancellable:
            raise ProcurementValidationError(f"Cancellation quantity exceeds current cancellable quantity for {line.item.item_code}. Maximum is {cancellable:,}.")
        from SIERRA_HEALTHCARE.app.modules.procurement.sierra_cancellation import prepare_cancellation_document, finish_cancellation_document
        if approved > 0:
            prepare_cancellation_document(po, actor_id)
        action = PurchaseOrderCancellationAction(
            action_ref=next_serial_reference("PCA", pad=6), cancellation_request_id=None,
            purchase_order_id=po.id, purchase_order_line_id=line.id,
            action_type=CANCEL_ACTION_DIRECT_FULL if kind == CANCEL_TYPE_FULL else CANCEL_ACTION_DIRECT_PARTIAL,
            approved_cancel_qty=approved, remarks=reason, performed_by=actor_id,
        )
        db.session.add(action)
        db.session.flush()
        refresh_po_status(po)
        if approved > 0:
            finish_cancellation_document(po, actor_id, reason=reason, cancellation_ref=action.action_ref)
        add_audit_event(
            module="procurement", action="po_procurement_cancellation",
            summary=f"{action.action_label} {action.action_ref} applied to {po.po_ref} / {line.item.item_code}.",
            entity_type="purchase_order_cancellation_action", entity_id=action.id, reference=po.po_ref,
            metadata={"purchase_order_id": po.id, "purchase_order_line_id": line.id, "item_code": line.item.item_code,
                      "action_ref": action.action_ref, "approved_cancel_qty": approved, "remarks": reason,
                      "effective_qty_after": po_progress(po.id)["effective"]},
            actor_id=actor_id,
        )
        emit_event(
            event_code="FACTORY_ORDER_CANCELLED" if is_sierra_supplier(po.supplier) else "CANCELLATION_APPROVED", user_ids=(po.requester_id,), permission_key="procurement_my_orders",
            exclude_user_ids=() if int(po.requester_id) != int(actor_id) else (actor_id,),
            message=f"{po.po_ref} cancellation was confirmed for {approved:,} pcs.",
            source_type="PURCHASE_ORDER", source_id=po.id, target_action="PROCUREMENT_MY_ORDER",
            event_key=f"direct-cancellation:{action.id}", reference=action.action_ref,
        )
        db.session.commit()
        return action
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("Purchase Order cancellation failed database validation. No changes were saved.") from None
    except Exception:
        db.session.rollback()
        raise

def create_dispatch(
    *, po_id: int, actor_id: int, lines=None, purchase_order_line_id=None, dispatched_qty=None,
    transport_mode, dispatch_date, expected_arrival_date, bl_number=None, container_number=None,
) -> tuple[PurchaseOrderDispatch, Shipment]:
    """Create one Dispatch header + one Shipment header with one or more Product lines.

    ``purchase_order_line_id``/``dispatched_qty`` remain accepted for legacy
    single-product API callers. New callers should pass ``lines`` as a list of
    ``{purchase_order_line_id, dispatched_qty}`` objects.
    """
    mode = str(transport_mode or "").strip().upper()
    if mode not in {TRANSPORT_AIR, TRANSPORT_SEA}:
        raise ProcurementValidationError("Transport Mode must be Air or Sea.")
    dispatch_day = _parse_date(dispatch_date, "Dispatch Date")
    eta = _parse_date(expected_arrival_date, "ETA")
    if eta < dispatch_day:
        raise ProcurementValidationError("ETA cannot be earlier than Dispatch Date.")
    bl_no, container_no = _shipment_identifiers(bl_number, container_number, require_bl=True)

    raw_lines = lines if isinstance(lines, list) else None
    if raw_lines is None:
        raw_lines = [{"purchase_order_line_id": purchase_order_line_id, "dispatched_qty": dispatched_qty}]
    if not raw_lines:
        raise ProcurementValidationError("Select at least one Product for this Dispatch.")

    normalized: list[tuple[int, int, list[dict]]] = []
    seen: set[int] = set()
    for raw in raw_lines:
        if not isinstance(raw, dict):
            raise ProcurementValidationError("Dispatch Product data is invalid.")
        try:
            line_id = int(raw.get("purchase_order_line_id"))
        except (TypeError, ValueError):
            raise ProcurementValidationError("Selected Product line is invalid.") from None
        if line_id in seen:
            raise ProcurementValidationError("The same Product cannot be selected twice in one Dispatch.")
        seen.add(line_id)
        qty = _qty(raw.get("dispatched_qty"), "Dispatch Quantity")
        normalized.append((line_id, qty, _dispatch_batches(raw.get("batches"), dispatched_qty=qty)))

    try:
        po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update()).scalar_one_or_none()
        if po is None:
            raise ProcurementValidationError("Purchase Order was not found.")
        if not is_placed(po):
            raise ProcurementValidationError("Place the Purchase Order before creating a dispatch.")
        _require_supplier_confirmation(po.id)

        selected_ids = [line_id for line_id, _, _ in normalized]
        locked_lines = list(db.session.execute(
            select(PurchaseOrderLine)
            .where(PurchaseOrderLine.purchase_order_id == po.id, PurchaseOrderLine.id.in_(selected_ids))
            .order_by(PurchaseOrderLine.id)
            .with_for_update()
        ).scalars())
        line_map = {line.id: line for line in locked_lines}
        if len(line_map) != len(selected_ids):
            raise ProcurementValidationError("One or more selected Products do not belong to this Purchase Order.")
        if is_sierra_supplier(po.supplier):
            raise ProcurementValidationError("Use Factory → Confirmed Orders to dispatch Sierra local goods. An international Shipment cannot be created for these lines.")

        progress_map = {row["line_id"]: row for row in po_line_progress(po.id)}
        from .ready_queries import raw_ready_by_po_line
        reserved = {int(row.line_id):int(row.raw_ready_qty) for row in db.session.execute(select(raw_ready_by_po_line(selected_ids)))}
        validated: list[tuple[PurchaseOrderLine, int, dict, list[dict]]] = []
        for line_id, qty, batches in normalized:
            line = line_map[line_id]
            progress = progress_map.get(line_id)
            if progress is None:
                raise ProcurementValidationError(f"Dispatch Product {line.item.item_code} could not be resolved.")
            remaining = max(0, int(progress["remaining_dispatch"]) - reserved.get(line_id, 0))
            if remaining <= 0:
                raise ProcurementValidationError(f"There is no remaining confirmed quantity available to dispatch for {line.item.item_code}.")
            if qty > remaining:
                raise ProcurementValidationError(
                    f"Dispatch quantity for {line.item.item_code} exceeds Remaining to Dispatch. Maximum is {remaining:,}."
                )
            validated.append((line, qty, progress, batches))

        first_line = validated[0][0]
        total_qty = sum(qty for _, qty, _, _ in validated)
        dispatch = PurchaseOrderDispatch(
            dispatch_ref=next_serial_reference("DSP", pad=6), purchase_order_id=po.id,
            purchase_order_line_id=first_line.id, dispatched_qty=total_qty, transport_mode=mode,
            dispatch_date=dispatch_day, expected_arrival_date=eta, created_by=actor_id, updated_by=actor_id,
        )
        db.session.add(dispatch)
        db.session.flush()

        dispatch_lines: list[PurchaseOrderDispatchLine] = []
        for line, qty, _, _ in validated:
            row = PurchaseOrderDispatchLine(
                dispatch_id=dispatch.id, purchase_order_id=po.id, purchase_order_line_id=line.id, item_id=line.item_id,
                dispatched_qty=qty, created_at=utcnow(), updated_at=utcnow(),
            )
            db.session.add(row)
            dispatch_lines.append(row)
        db.session.flush()

        shipment = Shipment(
            shipment_ref=next_serial_reference("SHP", pad=6), purchase_order_id=po.id,
            dispatch_id=dispatch.id, item_id=first_line.item_id, shipped_qty=total_qty,
            transport_mode=mode, dispatch_date=dispatch_day, expected_arrival_date=eta,
            bl_number=bl_no, container_number=container_no, status="DISPATCHED",
        )
        db.session.add(shipment)
        db.session.flush()
        shipment_lines: list[ShipmentLine] = []
        for dline in dispatch_lines:
            sline = ShipmentLine(
                shipment_id=shipment.id, purchase_order_id=po.id, dispatch_line_id=dline.id, purchase_order_line_id=dline.purchase_order_line_id,
                item_id=dline.item_id, shipped_qty=dline.dispatched_qty, created_at=utcnow(), updated_at=utcnow(),
            )
            db.session.add(sline)
            shipment_lines.append(sline)
        db.session.flush()

        batch_count = 0
        for (_, _, _, batches), sline in zip(validated, shipment_lines):
            for batch in batches:
                db.session.add(ShipmentLineBatch(shipment_line_id=sline.id, **batch))
                batch_count += 1
        if batch_count:
            db.session.flush()

        line_meta = [
            {
                "dispatch_line_id": dline.id, "shipment_line_id": sline.id,
                "purchase_order_line_id": dline.purchase_order_line_id,
                "item_id": dline.item_id, "item_code": dline.item.item_code if getattr(dline, "item", None) else None,
                "quantity": int(dline.dispatched_qty),
            }
            for dline, sline in zip(dispatch_lines, shipment_lines)
        ]
        db.session.add(ShipmentActivity(
            activity_ref=next_serial_reference("STA", pad=6), shipment_id=shipment.id,
            purchase_order_id=po.id, activity_type="SHIPMENT_CREATED", old_status=None,
            new_status="DISPATCHED", reason=f"Dispatch {dispatch.dispatch_ref} confirmed.", performed_by=actor_id,
            activity_metadata={"dispatch_ref": dispatch.dispatch_ref, "product_count": len(dispatch_lines),
                               "total_quantity": total_qty, "transport_mode": mode,
                               "bl_number": bl_no, "container_number": container_no, "batch_count": batch_count, "lines": line_meta},
        ))
        refresh_po_status(po)
        add_audit_event(
            module="procurement", action="dispatch_created",
            summary=f"Dispatch {dispatch.dispatch_ref} and Shipment {shipment.shipment_ref} were created for {po.po_ref} with {len(dispatch_lines)} Product line(s).",
            entity_type="purchase_order_dispatch", entity_id=dispatch.id, reference=po.po_ref,
            metadata={"purchase_order_id": po.id, "dispatch_ref": dispatch.dispatch_ref,
                      "shipment_id": shipment.id, "shipment_ref": shipment.shipment_ref,
                      "bl_number": bl_no, "container_number": container_no,
                      "product_count": len(dispatch_lines), "dispatched_qty": total_qty, "lines": line_meta},
            actor_id=actor_id,
        )
        shipment_message = (f"Dispatch {dispatch.dispatch_ref} has been created for {po.po_ref}. "
                            f"Quantity: {total_qty:,} pcs. Mode: {mode.title()}. ETA: {format_business_date(eta)}.")
        for event_code, event_key, event_message in (
            ("DISPATCH_CREATED", f"dispatch-created:{dispatch.id}", shipment_message),
            ("SHIPMENT_DISPATCHED", f"shipment-dispatched:{shipment.id}",
             f"Shipment {dispatch.dispatch_ref} for {po.po_ref} has been dispatched. Mode: {mode.title()}. "
             f"Dispatch Date: {format_business_date(dispatch_day)}. ETA: {format_business_date(eta)}."),
        ):
            emit_event(
                event_code=event_code, user_ids=(po.requester_id,), permission_key="procurement_my_orders",
                message=event_message, source_type="PURCHASE_ORDER", source_id=po.id,
                target_action="PROCUREMENT_MY_ORDER", event_key=event_key, reference=po.po_ref,
            )
            emit_permission_event(
                event_code=event_code, permission_key="procurement_upcoming_shipments", capability="view",
                exclude_user_ids=(po.requester_id,), message=event_message, source_type="SHIPMENT", source_id=shipment.id,
                target_action="SHIPMENT_STATUS", event_key=event_key, reference=dispatch.dispatch_ref,
            )
        db.session.commit()
        return dispatch, shipment
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("The Dispatch could not be created because database validation failed.") from None
    except Exception:
        db.session.rollback()
        raise

def create_multi_po_dispatch(
    *, actor_id: int, supplier_id, lines, supplier_name=None, supplier_email=None,
    transport_mode, dispatch_date, expected_arrival_date, bl_number=None, container_number=None,
    _commit=True, _ready_allowance=None,
) -> tuple[PurchaseOrderDispatch, Shipment]:
    """Create one physical DSP + one SHP across multiple Open POs of one Supplier.

    All selected PO headers/lines are re-read and locked in a stable order. Any
    invalid line aborts the single transaction before a header is committed.
    """
    supplier = _supplier_by_id(supplier_id)
    name = supplier.name
    email = supplier.email
    mode = str(transport_mode or "").strip().upper()
    if mode not in {TRANSPORT_AIR, TRANSPORT_SEA}:
        raise ProcurementValidationError("Transport Mode must be Air or Sea.")
    dispatch_day = _parse_date(dispatch_date, "Dispatch Date")
    eta = _parse_date(expected_arrival_date, "ETA")
    if eta < dispatch_day:
        raise ProcurementValidationError("ETA cannot be earlier than Dispatch Date.")
    bl_no, container_no = _shipment_identifiers(bl_number, container_number, require_bl=True)
    if not isinstance(lines, list) or not lines:
        raise ProcurementValidationError("Select at least one Product from an Open Order.")

    normalized: list[tuple[int, int, list[dict]]] = []
    seen: set[int] = set()
    for raw in lines:
        if not isinstance(raw, dict):
            raise ProcurementValidationError("Dispatch Product data is invalid.")
        try:
            line_id = int(raw.get("purchase_order_line_id"))
        except (TypeError, ValueError):
            raise ProcurementValidationError("Selected Product line is invalid.") from None
        if line_id in seen:
            raise ProcurementValidationError("The same PO Product line cannot be selected twice.")
        seen.add(line_id)
        qty = _qty(raw.get("dispatched_qty"), "Dispatch Quantity")
        normalized.append((line_id, qty, _dispatch_batches(raw.get("batches"), dispatched_qty=qty)))

    try:
        selected_ids = sorted(line_id for line_id, _, _ in normalized)
        ownership = list(db.session.execute(
            select(PurchaseOrderLine.id, PurchaseOrderLine.purchase_order_id)
            .where(PurchaseOrderLine.id.in_(selected_ids))
        ).all())
        if len(ownership) != len(selected_ids):
            raise ProcurementValidationError("One or more selected Product lines were not found.")
        po_ids = sorted({int(row.purchase_order_id) for row in ownership})
        pos = list(db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids)).order_by(PurchaseOrder.id).with_for_update()
        ).scalars())
        if len(pos) != len(po_ids):
            raise ProcurementValidationError("One or more selected Purchase Orders were not found.")
        if any(int(po.supplier_id) != int(supplier.id) for po in pos):
            raise ProcurementValidationError("Purchase Orders from different Suppliers cannot be combined into one Dispatch.")
        for po in pos:
            if not is_placed(po):
                raise ProcurementValidationError(f"{po.po_ref} has not been placed with the Supplier.")

        # Lock only the selected relational PO lines. Quantity state for those
        # lines is then calculated in bounded PostgreSQL queries rather
        # than calling po_line_progress once per selected PO.
        # IMPORTANT: lock only purchase_order_lines. Using joinedload(Item) together
        # with FOR UPDATE produces a LEFT OUTER JOIN and PostgreSQL can reject the
        # statement with "FOR UPDATE cannot be applied to the nullable side of an
        # outer join". Items are reference data, so load them separately in one
        # bounded query after the PO lines are locked.
        locked_lines = list(db.session.execute(
            select(PurchaseOrderLine)
            .where(PurchaseOrderLine.id.in_(selected_ids))
            .order_by(PurchaseOrderLine.id)
            .with_for_update()
        ).scalars())
        line_map = {line.id: line for line in locked_lines}
        if len(line_map) != len(selected_ids):
            raise ProcurementValidationError("One or more selected Product lines were not found.")
        item_ids = sorted({int(line.item_id) for line in locked_lines})
        item_map = {
            item.id: item
            for item in db.session.execute(select(Item).where(Item.id.in_(item_ids))).scalars()
        }
        if len(item_map) != len(item_ids):
            raise ProcurementValidationError("One or more selected Products were not found.")

        approved_map = {
            int(line_id): int(qty or 0)
            for line_id, qty in db.session.execute(
                select(SupplierResponseLine.purchase_order_line_id, SupplierResponseLine.approved_qty)
                .join(SupplierResponse, SupplierResponse.id == SupplierResponseLine.supplier_response_id)
                .where(
                    SupplierResponse.purchase_order_id.in_(po_ids),
                    SupplierResponseLine.purchase_order_line_id.in_(selected_ids),
                    SupplierResponseLine.response_recorded.is_(True),
                )
            ).all()
        }
        cancelled_map = {
            int(line_id): int(qty or 0)
            for line_id, qty in db.session.execute(
                select(
                    PurchaseOrderCancellationAction.purchase_order_line_id,
                    func.coalesce(func.sum(PurchaseOrderCancellationAction.approved_cancel_qty), 0),
                )
                .where(
                    PurchaseOrderCancellationAction.purchase_order_line_id.in_(selected_ids),
                    PurchaseOrderCancellationAction.action_type.in_(tuple(APPROVED_CANCELLATION_ACTIONS)),
                )
                .group_by(PurchaseOrderCancellationAction.purchase_order_line_id)
            ).all()
        }
        dispatched_map = {
            int(line_id): int(qty or 0)
            for line_id, qty in db.session.execute(
                select(
                    PurchaseOrderDispatchLine.purchase_order_line_id,
                    func.coalesce(func.sum(PurchaseOrderDispatchLine.dispatched_qty), 0),
                )
                .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
                .where(
                    PurchaseOrderDispatchLine.purchase_order_line_id.in_(selected_ids),
                    PurchaseOrderDispatch.is_active.is_(True),
                )
                .group_by(PurchaseOrderDispatchLine.purchase_order_line_id)
            ).all()
        }

        # Match the canonical single-PO physical authority. Additional supplier
        # confirmation is a recorded response, never permission for extra stock.
        for line_id, qty in db.session.execute(select(PurchaseOrderDispatch.purchase_order_line_id,
                func.sum(PurchaseOrderDispatch.dispatched_qty)).where(
                PurchaseOrderDispatch.purchase_order_id.in_(po_ids),
                PurchaseOrderDispatch.is_active.is_(True),
                PurchaseOrderDispatch.purchase_order_line_id.in_(selected_ids),
                ~exists(select(PurchaseOrderDispatchLine.id).where(
                    PurchaseOrderDispatchLine.dispatch_id==PurchaseOrderDispatch.id)))
                .group_by(PurchaseOrderDispatch.purchase_order_line_id)):
            dispatched_map[int(line_id)]=dispatched_map.get(int(line_id),0)+int(qty or 0)
        from .receiving_balance import commitment_totals_by_po_line
        commitments=commitment_totals_by_po_line(selected_ids,po_ids)
        committed_map={int(row.line_id):int(row.committed or 0) for row in db.session.execute(select(commitments))}
        from .ready_queries import raw_ready_by_po_line
        ready_map={int(row.line_id):int(row.raw_ready_qty) for row in db.session.execute(select(raw_ready_by_po_line(selected_ids)))}

        input_map = {line_id: (qty, batches) for line_id, qty, batches in normalized}
        validated: list[tuple[PurchaseOrderLine, PurchaseOrder, int, dict, list[dict]]] = []
        po_map = {po.id: po for po in pos}
        for line_id in selected_ids:
            line = line_map[line_id]
            if is_sierra_supplier(supplier):
                raise ProcurementValidationError("Use Factory → Confirmed Orders for local Dispatch, then Warehouse Receiving. International Dispatch is not available for these lines.")
            po = po_map[line.purchase_order_id]
            approved = approved_map.get(line.id)
            if approved is None or approved <= 0:
                item = item_map[line.item_id]
                raise ProcurementValidationError(f"{po.po_ref} / {item.item_code} is not an eligible Open Order line.")
            cancelled = cancelled_map.get(line.id, 0)
            if cancelled > int(line.ordered_qty):
                raise ProcurementValidationError(f"Effective cancellation exceeds original ordered quantity for PO line {line.id}.")
            dispatched = dispatched_map.get(line.id, 0)
            effective = min(approved, max(0,int(line.ordered_qty)-cancelled))
            committed=committed_map.get(line.id,0)
            capacity = max(0, effective - committed)
            reserved = ready_map.get(line_id, 0)
            allowance = int((_ready_allowance or {}).get(line_id, 0))
            if allowance < 0 or allowance > reserved:
                raise ProcurementValidationError('Invalid reviewed Ready reservation allowance.')
            remaining = min(capacity, max(0, capacity - min(capacity, reserved) + allowance))
            progress = {
                "approved": approved, "cancelled": cancelled, "effective": effective,
                "dispatched": dispatched, "remaining_dispatch": remaining,
                "committed": committed,
            }
            qty, batches = input_map[line_id]
            qty = int(qty)
            if qty > remaining:
                raise ProcurementValidationError(
                    f"Dispatch quantity for {po.po_ref} / {item_map[line.item_id].item_code} exceeds Remaining to Dispatch. Maximum is {remaining:,}."
                )
            validated.append((line, po, qty, progress, batches))

        total_qty = sum(row[2] for row in validated)
        dispatch = PurchaseOrderDispatch(
            dispatch_ref=next_serial_reference("DSP", pad=6),
            purchase_order_id=None, purchase_order_line_id=None,
            dispatched_qty=total_qty, transport_mode=mode, dispatch_date=dispatch_day,
            expected_arrival_date=eta, created_by=actor_id, updated_by=actor_id,
        )
        db.session.add(dispatch)
        db.session.flush()

        dispatch_lines: list[PurchaseOrderDispatchLine] = []
        for line, po, qty, _, _batches in validated:
            dline = PurchaseOrderDispatchLine(
                dispatch_id=dispatch.id, purchase_order_id=po.id,
                purchase_order_line_id=line.id, item_id=line.item_id,
                dispatched_qty=qty, created_at=utcnow(), updated_at=utcnow(),
            )
            db.session.add(dline)
            dispatch_lines.append(dline)
        db.session.flush()

        shipment = Shipment(
            shipment_ref=next_serial_reference("SHP", pad=6), purchase_order_id=None,
            dispatch_id=dispatch.id, item_id=None, shipped_qty=total_qty,
            transport_mode=mode, dispatch_date=dispatch_day, expected_arrival_date=eta,
            bl_number=bl_no, container_number=container_no, status="DISPATCHED",
        )
        db.session.add(shipment)
        db.session.flush()
        shipment_lines: list[ShipmentLine] = []
        for dline in dispatch_lines:
            sline = ShipmentLine(
                shipment_id=shipment.id, purchase_order_id=dline.purchase_order_id,
                dispatch_line_id=dline.id, purchase_order_line_id=dline.purchase_order_line_id,
                item_id=dline.item_id, shipped_qty=dline.dispatched_qty,
                created_at=utcnow(), updated_at=utcnow(),
            )
            db.session.add(sline)
            shipment_lines.append(sline)
        db.session.flush()
        batch_count = 0
        validated_by_line = {int(row[0].id): row for row in validated}
        for sline in shipment_lines:
            row = validated_by_line[int(sline.purchase_order_line_id)]
            for batch in row[4]:
                db.session.add(ShipmentLineBatch(shipment_line_id=sline.id, **batch))
                batch_count += 1
        if batch_count:
            db.session.flush()

        line_meta = []
        for dline, sline in zip(dispatch_lines, shipment_lines):
            po = po_map[dline.purchase_order_id]
            source_line = line_map[dline.purchase_order_line_id]
            line_meta.append({
                "dispatch_line_id": dline.id, "shipment_line_id": sline.id,
                "purchase_order_id": po.id, "po_ref": po.po_ref,
                "purchase_order_line_id": dline.purchase_order_line_id,
                "item_id": dline.item_id, "item_code": item_map[source_line.item_id].item_code,
                "quantity": int(dline.dispatched_qty),
                "batch_count": len(validated_by_line[int(dline.purchase_order_line_id)][4]),
            })
        po_refs = [po.po_ref for po in pos]
        db.session.add(ShipmentActivity(
            activity_ref=next_serial_reference("STA", pad=6), shipment_id=shipment.id,
            purchase_order_id=None, activity_type="SHIPMENT_CREATED", old_status=None,
            new_status="DISPATCHED", reason=f"Multi-PO Dispatch {dispatch.dispatch_ref} confirmed.",
            performed_by=actor_id,
            activity_metadata={"dispatch_ref": dispatch.dispatch_ref, "multi_po": True,
                               "purchase_order_ids": po_ids, "po_refs": po_refs,
                               "product_count": len(dispatch_lines), "total_quantity": total_qty,
                               "transport_mode": mode, "bl_number": bl_no,
                               "container_number": container_no, "batch_count": batch_count, "lines": line_meta},
        ))
        for po in pos:
            refresh_po_status(po)
        add_audit_event(
            module="procurement", action="multi_po_dispatch_created",
            summary=(f"Multi-PO Dispatch {dispatch.dispatch_ref} and Shipment {shipment.shipment_ref} "
                     f"were created for {len(pos)} Purchase Order(s) with {len(dispatch_lines)} Product line(s)."),
            entity_type="purchase_order_dispatch", entity_id=dispatch.id, reference=dispatch.dispatch_ref,
            metadata={"multi_po": True, "supplier_name": name, "supplier_email": email,
                      "purchase_order_ids": po_ids, "po_refs": po_refs,
                      "shipment_id": shipment.id, "shipment_ref": shipment.shipment_ref,
                      "bl_number": bl_no, "container_number": container_no,
                      "product_count": len(dispatch_lines), "dispatched_qty": total_qty,
                      "batch_count": batch_count, "lines": line_meta}, actor_id=actor_id,
        )
        requester_targets = {}
        for po in pos:
            requester_targets.setdefault(int(po.requester_id), (int(po.id), po.po_ref))
        requester_ids = tuple(sorted(requester_targets))
        po_display = ", ".join(po_refs)
        for event_code, event_key, event_message in (
            ("DISPATCH_CREATED", f"dispatch-created:{dispatch.id}",
             f"Dispatch {dispatch.dispatch_ref} has been created for {po_display}. Quantity: {total_qty:,} pcs. "
             f"Mode: {mode.title()}. ETA: {format_business_date(eta)}."),
            ("SHIPMENT_DISPATCHED", f"shipment-dispatched:{shipment.id}",
             f"Shipment {dispatch.dispatch_ref} for {po_display} has been dispatched. Mode: {mode.title()}. "
             f"Dispatch Date: {format_business_date(dispatch_day)}. ETA: {format_business_date(eta)}."),
        ):
            for requester_id, (requester_po_id, requester_po_ref) in requester_targets.items():
                emit_event(
                    event_code=event_code, user_ids=(requester_id,), permission_key="procurement_my_orders",
                    message=event_message, source_type="PURCHASE_ORDER", source_id=requester_po_id,
                    target_action="PROCUREMENT_MY_ORDER", event_key=event_key, reference=requester_po_ref,
                )
            emit_permission_event(
                event_code=event_code, permission_key="procurement_upcoming_shipments", capability="view",
                exclude_user_ids=requester_ids, message=event_message, source_type="SHIPMENT", source_id=shipment.id,
                target_action="SHIPMENT_STATUS", event_key=event_key, reference=dispatch.dispatch_ref,
            )
        if _commit: db.session.commit()
        return dispatch, shipment
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("Multi PO Dispatch failed database validation. Nothing was created.") from None
    except Exception:
        db.session.rollback()
        raise


def revise_po_line_quantity(*, po_id: int, line_id: int, new_qty, new_confirmed_qty=None,
                            remarks, actor_id: int, expected_po_qty=None, expected_confirmed_qty=None, new_eta=None):
    """Atomically revise current PO and cumulative Supplier Confirmed totals.

    Supplier confirmations are absolute, not additional quantities. Existing
    shipment/receipt identities and historical response/audit records are not
    recreated. No readiness ledger is involved in this temporarily restored flow.
    """
    requested = _qty(new_qty, "Revised PO Quantity")
    try:
        po = db.session.execute(select(PurchaseOrder).where(
            PurchaseOrder.id == po_id).with_for_update()).scalar_one_or_none()
        if po is None or po.status == PO_STATUS_CANCELLED:
            raise ProcurementValidationError("Purchase Order is missing or cancelled.")
        if is_sierra_supplier(po.supplier):
            raise ProcurementValidationError("Factory owns Sierra supplier quantities, ETA and response remarks. Use Factory response actions, or Edit Order when the original PO is Returned for Edit.")
        line = db.session.execute(select(PurchaseOrderLine).where(
            PurchaseOrderLine.id == line_id,
            PurchaseOrderLine.purchase_order_id == po_id
        ).with_for_update()).scalar_one_or_none()
        if line is None:
            raise ProcurementValidationError("Purchase Order item was not found.")
        before = int(line.ordered_qty)
        response = db.session.execute(select(SupplierResponse).where(
            SupplierResponse.purchase_order_id == po_id).with_for_update()).scalar_one_or_none()
        response_line = None
        if response is not None:
            response_line = db.session.execute(select(SupplierResponseLine).where(
                SupplierResponseLine.supplier_response_id == response.id,
                SupplierResponseLine.purchase_order_line_id == line_id
            ).with_for_update()).scalar_one_or_none()
        progress = next((r for r in po_line_progress(po_id) if r["line_id"] == line_id), None)
        if progress is None:
            raise ProcurementValidationError("Purchase Order quantity status is unavailable.")
        previous_confirmed = int(response_line.approved_qty) if response_line is not None else 0
        confirmed = (previous_confirmed if new_confirmed_qty is None else
                     _nonnegative_qty(new_confirmed_qty, "New Total Supplier Confirmed Quantity"))
        previous_eta = response_line.eta if response_line is not None else None
        from .confirmation_rules import response_eta, ConfirmationValidationError
        try:
            eta_value = response_eta(previous_eta if new_eta is None else new_eta,
                required=line.procurement_route == "LOCAL_FACTORY" and confirmed > 0)
        except ConfirmationValidationError as exc:
            raise ProcurementValidationError(str(exc)) from exc
        if expected_po_qty is not None and int(expected_po_qty) != before:
            raise ProcurementValidationError("PO Quantity has changed since this popup opened. Refresh and retry.")
        if expected_confirmed_qty is not None and int(expected_confirmed_qty) != previous_confirmed:
            raise ProcurementValidationError("Supplier Confirmed Quantity changed since this popup opened. Refresh and retry.")
        if requested == before and confirmed == previous_confirmed and eta_value == previous_eta:
            raise ProcurementValidationError("No PO or Supplier Confirmation quantity change to save.")
        if confirmed != previous_confirmed or eta_value != previous_eta:
            issued_version = int(po.issued_version or 0) or (1 if po.email_status == PO_EMAIL_SENT else 0)
            if int(line.added_version or 1) > issued_version:
                raise ProcurementValidationError("Place the Purchase Order before revising its supplier response.")
        reason = _reason(remarks)
        cancelled = int(progress["cancelled"])
        dispatched = int(progress["dispatched"])
        physical_received = int(progress.get("physical_received",progress.get("local_received",0)))
        committed = int(progress.get("committed", max(dispatched,physical_received)))
        if requested != before and requested < cancelled + committed:
            raise ProcurementValidationError(
                f"Revised PO Quantity cannot be below cancelled plus dispatched/received stock ({cancelled + committed:,} pcs)."
            )
        available_order = requested - cancelled
        if response_line is not None and available_order <= 0:
            raise ProcurementValidationError("A Supplier Response line must retain a positive uncancelled PO Quantity. Use the protected cancellation workflow instead.")
        if confirmed < committed:
            raise ProcurementValidationError(
                f"Supplier Confirmed total cannot be less than already dispatched/received stock ({committed:,} pcs)."
            )
        if (response_line is None or not response_line.response_recorded) and confirmed != 0:
            raise ProcurementValidationError(
                "Record the initial Supplier Response through Supplier Confirmation before revising its total."
            )
        old_gap = max(0, before - cancelled - previous_confirmed)
        if requested != before:
            from SIERRA_HEALTHCARE.app.modules.factory.documents import prepare_factory_po_change
            prepare_factory_po_change(po, actor_id)
        line.ordered_qty = requested
        now = utcnow()
        if response_line is not None:
            if requested != before or confirmed != previous_confirmed:
                response_line.ordered_qty = available_order
            response_line.approved_qty = confirmed
            response_line.eta = eta_value
            response_line.updated_at = now
        db.session.flush()
        current_lines = po_line_progress(po_id)
        if response is not None:
            response.ordered_qty = sum(int(row["remaining_ordered"]) for row in current_lines)
            response.approved_qty = sum(int(row["approved"]) for row in current_lines)
            if max(response.ordered_qty,response.approved_qty) > 9223372036854775807:
                raise ProcurementValidationError("PO aggregate quantity exceeds the supported BIGINT range.")
            from .confirmation_rules import confirmation_summary
            response.status = confirmation_summary([{
                "ordered": int(row["remaining_ordered"]), "confirmed": int(row["approved"]),
                "responded": bool(row["responded"]),
            } for row in current_lines])["status"]
            response.updated_by = actor_id
            response.updated_at = now
            if response_line is not None:
                gap = max(0, available_order - confirmed)
                active_shortfall = db.session.execute(select(PurchaseOrderShortfall).where(
                    PurchaseOrderShortfall.purchase_order_id == po_id,
                    PurchaseOrderShortfall.purchase_order_line_id == line_id,
                    PurchaseOrderShortfall.status == SHORTFALL_OPEN
                ).order_by(PurchaseOrderShortfall.id.desc()).limit(1).with_for_update()).scalar_one_or_none()
                if active_shortfall is not None:
                    active_shortfall.ordered_qty = available_order
                    active_shortfall.confirmed_qty = confirmed
                    active_shortfall.shortfall_qty = gap
                    active_shortfall.supplier_response_line_id = response_line.id
                    active_shortfall.updated_at = now
                    if gap == 0:
                        active_shortfall.status = SHORTFALL_CLOSED
                elif gap > 0:
                    db.session.add(PurchaseOrderShortfall(
                        shortfall_ref=next_serial_reference("SFL", pad=6),
                        purchase_order_id=po_id, purchase_order_line_id=line_id,
                        supplier_response_line_id=response_line.id,
                        supplier_name_snapshot=po.supplier_name_snapshot,
                        supplier_email_snapshot=po.supplier_email_snapshot,
                        item_id=line.item_id, ordered_qty=available_order,
                        confirmed_qty=confirmed, shortfall_qty=gap,
                        status=SHORTFALL_OPEN, created_at=now, updated_at=now,
                    ))
        po.updated_by = actor_id
        po.updated_at = now
        if requested != before:
            from SIERRA_HEALTHCARE.app.modules.factory.documents import mark_factory_po_changed
            mark_factory_po_changed(po, actor_id, reason=reason)
        refresh_po_status(po)
        add_audit_event(
            module="procurement", action="purchase_order_line_quantity_revised",
            summary=f"Purchase Order {po.po_ref} PO/Supplier confirmation quantities revised.",
            entity_type="purchase_order_line", entity_id=line.id, reference=po.po_ref,
            actor_id=actor_id, metadata={
                "purchase_order_id": po.id, "purchase_order_line_id": line.id,
                "original_qty": before, "previous_qty": before, "new_qty": requested,
                "difference": requested - before,
                "previous_confirmed_qty": previous_confirmed,
                "new_confirmed_qty": confirmed,
                "confirmed_difference": confirmed - previous_confirmed,
                "previous_shortfall_qty": old_gap,
                "new_shortfall_qty": max(0, available_order - confirmed),
                "additional_confirmed_qty": max(0, confirmed - available_order),
                "previous_eta": previous_eta.isoformat() if previous_eta else None,
                "new_eta": eta_value.isoformat() if eta_value else None,
                "remarks": reason,
            })
        db.session.commit()
        return line
    except ProcurementValidationError:
        db.session.rollback()
        raise
    except (ValueError, TypeError):
        db.session.rollback()
        raise ProcurementValidationError("Invalid quantity or stale form values. Refresh and try again.") from None
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("PO/Supplier confirmation update failed database validation. Nothing changed.") from None
    except Exception:
        db.session.rollback()
        raise


def confirm_product_ready(*, po_id: int, line_id: int, new_ready_balance_qty, remarks, actor_id: int, request_key: str):
    """Legacy readiness is retained as history; new changes use reviewed Ready records."""
    raise ProcurementValidationError("Use Procurement → Ready to Ship to stage or release quantities. The historical Ready balance cannot be overwritten.")


def update_purchase_order(*, po_id: int, actor_id: int, ordered_qty, supplier_email, edit_reason) -> PurchaseOrder:
    """Safely edit legacy/single-line quantity and shared Supplier email.

    Multi-product PO line quantities are intentionally read-only in this generic
    PO edit surface. This prevents a header-level edit from silently changing one
    Product while leaving line-level Supplier Review/Dispatch history inconsistent.
    """
    try:
        po = db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update()
        ).scalar_one_or_none()
        if po is None:
            raise ProcurementValidationError("Purchase Order was not found.")
        lines = _po_lines(po.id, lock=True)
        if not lines:
            raise ProcurementValidationError("Purchase Order has no order lines.")
        email = _valid_email(supplier_email)
        changes = {}

        if len(lines) == 1:
            line = lines[0]
            qty = _qty(ordered_qty, "Original Ordered Quantity")
            line_progress = po_line_progress(po.id)[0]
            minimum_original = line_progress["cancelled"] + int(line_progress.get("committed", max(line_progress["dispatched"],line_progress.get("physical_received",0))))
            if int(line.ordered_qty) != qty and qty < minimum_original:
                raise ProcurementValidationError(
                    f"Original Ordered Quantity cannot be below approved cancellations plus dispatched quantity ({minimum_original:,})."
                )
            response = db.session.execute(
                select(SupplierResponse).where(SupplierResponse.purchase_order_id == po.id).with_for_update()
            ).scalar_one_or_none()
            response_line = None
            if response is not None:
                response_line = db.session.execute(
                    select(SupplierResponseLine).where(
                        SupplierResponseLine.supplier_response_id == response.id,
                        SupplierResponseLine.purchase_order_line_id == line.id,
                    ).with_for_update()
                ).scalar_one_or_none()
                if qty <= int(line_progress["cancelled"]):
                    raise ProcurementValidationError("Use the protected cancellation workflow to close the remaining PO quantity.")
            if int(line.ordered_qty) != qty:
                from SIERRA_HEALTHCARE.app.modules.factory.documents import prepare_factory_po_change
                prepare_factory_po_change(po, actor_id)
                changes["ordered_qty"] = {"old": int(line.ordered_qty), "new": qty}
                line.ordered_qty = qty
                if response is not None:
                    response.ordered_qty = qty - int(line_progress["cancelled"])
                    if response_line is not None:
                        response_line.ordered_qty = response.ordered_qty
                        response_line.updated_at = utcnow()
                    from .confirmation_rules import confirmation_summary
                    response.status = confirmation_summary([{"ordered":int(response.ordered_qty),
                        "confirmed":int(response.approved_qty),
                        "responded":bool(response_line.response_recorded) if response_line else False}])["status"]
                    response.updated_by = actor_id
                    response.updated_at = utcnow()
        else:
            # Preserve the existing request contract but do not let a PO-wide
            # quantity input mutate only the first line of a multi-product PO.
            if ordered_qty not in (None, "", str(sum(int(row.ordered_qty) for row in lines)), sum(int(row.ordered_qty) for row in lines)):
                raise ProcurementValidationError(
                    "Product quantities on a multi-product PO are line-specific and cannot be edited from the PO header."
                )

        supplier = _supplier_by_id(po.supplier_id, active_only=False, lock=True)
        if supplier.email.casefold() != email.casefold():
            raise ProcurementValidationError(
                "Supplier Email is maintained in Supplier Master. Update the Supplier there, then reopen this PO."
            )

        # Historical PO snapshots are preserved as historical transaction data.
        # Do not rewrite them merely because the current Supplier contact changed.

        if not changes:
            raise ProcurementValidationError("No changes to save.")
        reason = _reason(edit_reason)
        if "ordered_qty" in changes:
            from SIERRA_HEALTHCARE.app.modules.factory.documents import mark_factory_po_changed
            mark_factory_po_changed(po, actor_id, reason=reason)
        po.updated_by = actor_id
        po.updated_at = utcnow()
        refresh_po_status(po)
        add_audit_event(
            module="procurement", action="purchase_order_edited",
            summary=f"Purchase Order {po.po_ref} was updated.",
            entity_type="purchase_order", entity_id=po.id, reference=po.po_ref,
            metadata={"changes": changes, "edit_reason": reason, "purchase_order_id": po.id},
            actor_id=actor_id,
        )
        db.session.commit()
        return po
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("Purchase Order update failed database validation.") from None
    except Exception:
        db.session.rollback()
        raise


class DispatchVoidBlockedError(ProcurementValidationError):
    pass


DISPATCH_DELETE_PROGRESSED_MESSAGE = (
    "This Dispatch can no longer be deleted because the Shipment has already progressed beyond Dispatched."
)
DISPATCH_DELETE_DOWNSTREAM_MESSAGE = (
    "This Dispatch cannot be deleted because downstream Warehouse or Inventory records already exist."
)


def dispatch_delete_eligibility(
    dispatch: PurchaseOrderDispatch,
    shipment: Shipment | None,
    *,
    has_later_progression: bool = False,
    has_downstream: bool = False,
) -> tuple[bool, str | None]:
    """Canonical business-stage gate for the Open Orders Delete Dispatch action.

    The caller supplies progression/downstream facts so list/detail rendering can
    batch those checks without N+1 queries, while the final mutation endpoint
    reuses the exact same rule after locking the Dispatch and Shipment rows.
    """
    if shipment is None:
        if dispatch.transport_mode != 'LOCAL':
            return False, "Dispatch or its Shipment was not found."
        if not dispatch.is_active:
            return False, "This Dispatch has already been deleted/voided."
        if has_downstream:
            return False, DISPATCH_DELETE_DOWNSTREAM_MESSAGE
        if has_later_progression:
            return False, DISPATCH_DELETE_PROGRESSED_MESSAGE
        return True, None
    if not dispatch.is_active or not shipment.is_active:
        return False, "This Dispatch has already been deleted/voided."
    if (
        shipment.status != SHIPMENT_DISPATCHED
        or shipment.actual_port_arrival_date
        or shipment.cleared_from_port_date
        or shipment.actual_warehouse_arrival_date
        or has_later_progression
    ):
        return False, DISPATCH_DELETE_PROGRESSED_MESSAGE
    if has_downstream:
        return False, DISPATCH_DELETE_DOWNSTREAM_MESSAGE
    return True, None


def void_dispatch(
    *, dispatch_id: int, actor, current_password, reason
) -> tuple[PurchaseOrderDispatch, Shipment]:
    """Safely deactivate one Dispatch + Shipment while it is still only Dispatched.

    Historical Dispatch/Shipment/line rows remain intact. Operational quantity
    calculations ignore the deactivated Dispatch through ``is_active``.
    """
    reason_text = str(reason or "").strip()
    if not reason_text:
        raise ProcurementValidationError("Reason is required.")
    if len(reason_text) > 1000:
        raise ProcurementValidationError("Reason is too long.")
    password = str(current_password or "")
    if not password:
        raise ProcurementValidationError("Current Password is required.")

    try:
        # The service, not just its HTTP route, owns the protected action gate.
        # International progression/receiving lock Shipment first; keep the same
        # order here so a concurrent milestone cannot race a stale cancellation.
        from SIERRA_HEALTHCARE.app.modules.procurement.dispatch_cancellation import fresh_dispatch_actor
        actor = fresh_dispatch_actor(actor, local=False)
        shipment = db.session.scalar(select(Shipment).where(Shipment.dispatch_id == dispatch_id)
            .with_for_update().execution_options(populate_existing=True))
        dispatch = db.session.scalar(select(PurchaseOrderDispatch).where(PurchaseOrderDispatch.id == dispatch_id)
            .with_for_update().execution_options(populate_existing=True))
        if shipment is None or dispatch is None or dispatch.transport_mode == 'LOCAL':
            raise ProcurementValidationError("Dispatch or its Shipment was not found.")
        later_statuses = {
            SHIPMENT_IN_TRANSIT, SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT,
            SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE,
        }
        progressed_activity = db.session.execute(
            select(ShipmentActivity.id).where(
                ShipmentActivity.shipment_id == shipment.id,
                ShipmentActivity.new_status.in_(tuple(later_statuses)),
            ).limit(1)
        ).scalar_one_or_none()
        downstream_checks = (
            select(WarehouseReceipt.id).where(
                (WarehouseReceipt.shipment_id == shipment.id) | (WarehouseReceipt.dispatch_id == dispatch.id)
            ).limit(1),
            select(WarehouseDamageReport.id).where(
                (WarehouseDamageReport.shipment_id == shipment.id) | (WarehouseDamageReport.dispatch_id == dispatch.id)
            ).limit(1),
            select(WarehouseShortageReport.id).where(
                (WarehouseShortageReport.shipment_id == shipment.id) | (WarehouseShortageReport.dispatch_id == dispatch.id)
            ).limit(1),
            select(InboundReceipt.id).where(
                (InboundReceipt.shipment_id == shipment.id) | (InboundReceipt.dispatch_id == dispatch.id)
            ).limit(1),
            select(InventoryReceipt.id).where(
                (InventoryReceipt.shipment_id == shipment.id) | (InventoryReceipt.dispatch_id == dispatch.id)
            ).limit(1),
        )
        has_downstream = any(db.session.execute(stmt).scalar_one_or_none() is not None for stmt in downstream_checks)
        eligible, blocked_reason = dispatch_delete_eligibility(
            dispatch,
            shipment,
            has_later_progression=progressed_activity is not None,
            has_downstream=has_downstream,
        )
        if not eligible:
            raise DispatchVoidBlockedError(blocked_reason or DISPATCH_DELETE_PROGRESSED_MESSAGE)

        if not verify_current_password(actor, password):
            raise ProcurementValidationError("Incorrect password. Please try again.")

        line_rows = list(db.session.execute(
            select(PurchaseOrderDispatchLine)
            .where(PurchaseOrderDispatchLine.dispatch_id == dispatch.id)
            .order_by(PurchaseOrderDispatchLine.id)
            .with_for_update()
        ).scalars())
        if not line_rows:
            raise DispatchVoidBlockedError("Dispatch line history is missing; deletion was blocked for safety.")

        po_ids = sorted({int(row.purchase_order_id) for row in line_rows})
        pos = list(db.session.execute(
            select(PurchaseOrder)
            .where(PurchaseOrder.id.in_(po_ids))
            .order_by(PurchaseOrder.id)
            .with_for_update()
        ).scalars())
        if len(pos) != len(po_ids):
            raise DispatchVoidBlockedError("Dispatch Purchase Order linkage is invalid; deletion was blocked.")

        from SIERRA_HEALTHCARE.app.modules.procurement.dispatch_cancellation import ready_restoration_payload
        restored_sources = ready_restoration_payload([row.id for row in line_rows])
        now = utcnow()
        dispatch.is_active = False
        dispatch.void_reason = reason_text
        dispatch.voided_by = actor.id
        dispatch.voided_at = now
        dispatch.updated_by = actor.id
        dispatch.updated_at = now
        shipment.is_active = False
        shipment.void_reason = reason_text
        shipment.voided_by = actor.id
        shipment.voided_at = now
        shipment.updated_at = now

        po_refs = [po.po_ref for po in pos]
        line_meta = [
            {
                "purchase_order_id": int(row.purchase_order_id),
                "purchase_order_line_id": int(row.purchase_order_line_id),
                "item_id": int(row.item_id),
                "quantity": int(row.dispatched_qty),
            }
            for row in line_rows
        ]
        total_qty = sum(row["quantity"] for row in line_meta)

        db.session.add(ShipmentActivity(
            activity_ref=next_serial_reference("STA", pad=6),
            shipment_id=shipment.id,
            purchase_order_id=shipment.purchase_order_id,
            activity_type="DISPATCH_VOIDED",
            old_status=shipment.status,
            new_status=shipment.status,
            reason=reason_text,
            performed_by=actor.id,
            created_at=now,
            activity_metadata={
                "dispatch_id": dispatch.id,
                "dispatch_ref": dispatch.dispatch_ref,
                "shipment_ref": shipment.shipment_ref,
                "purchase_order_ids": po_ids,
                "purchase_order_refs": po_refs,
                "affected_qty": total_qty,
                "voided": True,
                "restored_ready_sources": restored_sources,
            },
        ))

        for po in pos:
            refresh_po_status(po)

        add_audit_event(
            module="procurement",
            action="dispatch_voided",
            summary=f"Dispatch {dispatch.dispatch_ref} and Shipment {shipment.shipment_ref} were voided.",
            entity_type="dispatch",
            entity_id=dispatch.id,
            reference=dispatch.dispatch_ref,
            metadata={
                "shipment_id": shipment.id,
                "shipment_ref": shipment.shipment_ref,
                "purchase_order_ids": po_ids,
                "purchase_order_refs": po_refs,
                "affected_qty": total_qty,
                "reason": reason_text,
                "lines": line_meta,
                "restored_ready_sources": restored_sources,
                "inventory_changed": False,
            },
            actor_id=actor.id,
        )
        db.session.commit()
        return dispatch, shipment
    except IntegrityError:
        db.session.rollback()
        raise ProcurementValidationError("Dispatch deletion failed database validation. No changes were saved.") from None
    except Exception:
        db.session.rollback()
        raise


def update_dispatch(
    *, dispatch_id: int, actor_id: int, dispatched_qty, transport_mode,
    dispatch_date, expected_arrival_date, edit_reason, bl_number=None, container_number=None,
) -> PurchaseOrderDispatch:
    mode = str(transport_mode or "").strip().upper()
    if mode not in {TRANSPORT_AIR, TRANSPORT_SEA}:
        raise ProcurementValidationError("Transport Mode must be Air or Sea.")
    ddate = _parse_date(dispatch_date, "Dispatch Date")
    eta = _parse_date(expected_arrival_date, "ETA")
    if eta < ddate:
        raise ProcurementValidationError("ETA cannot be earlier than Dispatch Date.")
    try:
        dispatch = db.session.execute(select(PurchaseOrderDispatch).where(
            PurchaseOrderDispatch.id == dispatch_id,
            PurchaseOrderDispatch.is_active.is_(True),
        ).with_for_update()).scalar_one_or_none()
        if dispatch is None:
            raise ProcurementValidationError("Dispatch was not found.")
        if dispatch.transport_mode == "LOCAL":
            raise ProcurementValidationError("Local Factory Dispatch cannot be changed through the international Shipment editor.")
        lines = list(db.session.execute(
            select(PurchaseOrderDispatchLine).where(PurchaseOrderDispatchLine.dispatch_id == dispatch.id).order_by(PurchaseOrderDispatchLine.id).with_for_update()
        ).scalars())
        if not lines:
            raise ProcurementValidationError("Dispatch Product lines could not be resolved.")
        po_ids = sorted({int(row.purchase_order_id) for row in lines})
        pos = list(db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id.in_(po_ids)).order_by(PurchaseOrder.id).with_for_update()
        ).scalars())
        if len(pos) != len(po_ids):
            raise ProcurementValidationError("Dispatch Purchase Order linkage is invalid.")
        po_map = {row.id: row for row in pos}
        shipment = db.session.execute(select(Shipment).where(Shipment.dispatch_id == dispatch.id).with_for_update()).scalar_one_or_none()
        shipment_lines = list(db.session.execute(
            select(ShipmentLine).where(ShipmentLine.shipment_id == shipment.id).order_by(ShipmentLine.id).with_for_update()
        ).scalars()) if shipment else []

        changes = {}
        normalized_bl = shipment.bl_number if shipment is not None and bl_number is None else None
        normalized_container = shipment.container_number if shipment is not None and container_number is None else None
        if shipment is not None:
            try:
                if bl_number is not None:
                    normalized_bl = normalize_bl_number(bl_number, required=bool(shipment.bl_number))
                if container_number is not None:
                    normalized_container = normalize_container_number(container_number)
            except ShippingIdentifierError as exc:
                raise ProcurementValidationError(str(exc)) from None
            if shipment.bl_number != normalized_bl:
                changes["bl_number"] = {"old": shipment.bl_number, "new": normalized_bl}
            if shipment.container_number != normalized_container:
                changes["container_number"] = {"old": shipment.container_number, "new": normalized_container}

        # Quantity editing remains supported for a historical/single-product DSP.
        # Multi-product quantities are intentionally reviewed line-by-line and are
        # read-only in this generic Dispatch edit surface.
        if len(lines) == 1:
            qty = _qty(dispatched_qty, "Dispatched Quantity")
            from .ready_models import ReadyDispatchAllocation
            linked_ready = db.session.scalar(select(ReadyDispatchAllocation.id).where(
                ReadyDispatchAllocation.dispatch_line_id == lines[0].id).limit(1))
            if linked_ready is not None and qty != int(lines[0].dispatched_qty):
                raise ProcurementValidationError('A Ready-linked Dispatch quantity cannot be rewritten. Use the authorized void workflow when eligible, then review the restored Ready quantity.')
            line_po = po_map.get(int(lines[0].purchase_order_id))
            progress = next((row for row in po_line_progress(line_po.id) if row["line_id"] == lines[0].purchase_order_line_id), None) if line_po else None
            if progress is None:
                raise ProcurementValidationError("Dispatch Product line could not be resolved.")
            others = int(progress["dispatched"]) - int(lines[0].dispatched_qty)
            maximum = max(0, int(progress["effective"]) - others)
            if qty > int(lines[0].dispatched_qty):
                from .ready_queries import raw_ready_by_po_line
                staged = db.session.scalar(select(raw_ready_by_po_line((lines[0].purchase_order_line_id,)).c.raw_ready_qty)) or 0
                other_commitments = max(0, int(progress.get('committed', progress['dispatched'])) - int(lines[0].dispatched_qty))
                maximum = min(maximum, max(0, int(progress['effective']) - other_commitments - int(staged)))
            if qty > maximum:
                raise ProcurementValidationError(f"Maximum quantity for this Dispatch / Product line is {maximum:,}.")
            if qty != int(lines[0].dispatched_qty):
                changes["dispatched_qty"] = {"old": int(lines[0].dispatched_qty), "new": qty}
                lines[0].dispatched_qty = qty
                dispatch.dispatched_qty = qty
                if shipment:
                    shipment.shipped_qty = qty
                if shipment_lines:
                    shipment_lines[0].shipped_qty = qty
        elif str(dispatched_qty or "").strip() and int(str(dispatched_qty).strip()) != int(dispatch.dispatched_qty):
            raise ProcurementValidationError("Product quantities are read-only for a multi-product Dispatch.")

        for key, new in {"transport_mode": mode, "dispatch_date": ddate, "expected_arrival_date": eta}.items():
            old = getattr(dispatch, key)
            if old != new:
                changes[key] = {"old": old.isoformat() if isinstance(old, date) else old, "new": new.isoformat() if isinstance(new, date) else new}
        if not changes:
            raise ProcurementValidationError("No changes to save.")
        reason = _reason(edit_reason)

        if shipment is not None:
            already_received = db.session.execute(
                select(func.coalesce(func.sum(WarehouseReceipt.received_qty), 0)).where(WarehouseReceipt.shipment_id == shipment.id)
            ).scalar_one()
            if len(lines) == 1 and int(lines[0].dispatched_qty) < int(already_received or 0):
                raise ProcurementValidationError(f"Dispatched Quantity cannot be below historical warehouse-received quantity {int(already_received or 0):,}.")
            if shipment.actual_port_arrival_date and ddate > shipment.actual_port_arrival_date:
                raise ProcurementValidationError("Dispatch Date cannot be after Actual Port Arrival.")
            if shipment.actual_warehouse_arrival_date and ddate > shipment.actual_warehouse_arrival_date:
                raise ProcurementValidationError("Dispatch Date cannot be after Actual Warehouse Arrival.")

        dispatch.transport_mode = mode; dispatch.dispatch_date = ddate; dispatch.expected_arrival_date = eta
        dispatch.updated_by = actor_id; dispatch.updated_at = utcnow()
        if shipment:
            shipment.transport_mode = mode; shipment.dispatch_date = ddate; shipment.expected_arrival_date = eta
            shipment.bl_number = normalized_bl; shipment.container_number = normalized_container; shipment.updated_at = utcnow()
            db.session.add(ShipmentActivity(
                activity_ref=next_serial_reference("STA", pad=6), shipment_id=shipment.id, purchase_order_id=dispatch.purchase_order_id,
                activity_type="DISPATCH_UPDATED", old_status=shipment.status, new_status=shipment.status, reason=reason, performed_by=actor_id,
                activity_metadata={"dispatch_ref": dispatch.dispatch_ref, "purchase_order_ids": po_ids, "changes": changes},
            ))
        for related_po in pos:
            refresh_po_status(related_po)
        add_audit_event(
            module="procurement", action="dispatch_edited", summary=f"Dispatch {dispatch.dispatch_ref} was updated.",
            entity_type="purchase_order_dispatch", entity_id=dispatch.id, reference=dispatch.dispatch_ref,
            metadata={"purchase_order_id": dispatch.purchase_order_id, "purchase_order_ids": po_ids, "dispatch_ref": dispatch.dispatch_ref, "changes": changes, "edit_reason": reason},
            actor_id=actor_id,
        )
        db.session.commit(); return dispatch
    except IntegrityError:
        db.session.rollback(); raise ProcurementValidationError("Dispatch update failed database validation.") from None
    except Exception:
        db.session.rollback(); raise
