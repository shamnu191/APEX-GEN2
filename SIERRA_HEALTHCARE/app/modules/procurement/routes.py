from __future__ import annotations

from collections import defaultdict
from io import BytesIO
import hashlib
import re
from uuid import uuid4

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_HEALTHCARE.app.core.email import EmailAttachment
from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename, xlsx_response_bytes, EXCEL_RECORD_COUNT, excel_total_metric
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import format_business_date, format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.damage_reports.models import WarehouseDamageReport
from SIERRA_HEALTHCARE.app.modules.delivery_requests.access import can_access_order_request
from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceipt, InventoryReceipt
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.email_connections.models import EMAIL_CONNECTION_CONNECTED
from SIERRA_HEALTHCARE.app.modules.email_connections.services import get_connection_for_user
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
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
    CANCEL_STATE_CANCELLED,
    CANCEL_STATE_CANNOT,
    CANCEL_STATE_LABELS,
    CANCEL_STATE_NONE,
    CANCEL_STATE_PARTIAL,
    CANCEL_STATE_REQUESTED,
    PO_EMAIL_SENT,
    PO_STATUS_CANCELLED,
    PO_STATUS_LABELS,
    canonical_po_status_label,
    PurchaseOrder,
    PurchaseOrderCancellationAction,
    PurchaseOrderCancellationRequest,
    PurchaseOrderCancellationRequestLine,
    PurchaseOrderDispatch,
    PurchaseOrderDispatchLine,
    PurchaseOrderLine,
    PurchaseOrderShortfall,
    SupplierResponse,
    SupplierResponseLine,
)
from SIERRA_HEALTHCARE.app.modules.procurement.queries import (
    open_order_suppliers_statement,
    open_purchase_orders_statement,
    pending_purchase_orders_statement,
    purchase_order_shortfalls_statement,
    purchase_order_list_aggregates_statement,
    purchase_order_product_counts_statement,
    purchase_orders_export_statement,
    purchase_orders_statement,
    requester_orders_statement,
    accessible_requester_orders_statement,
    supplier_open_purchase_orders_statement,
)
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_rules import line_confirmation, confirmation_summary, ConfirmationValidationError, ConfirmationConflictError
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_queries import confirmation_summary_map
from SIERRA_HEALTHCARE.app.modules.procurement.pdf import (
    PurchaseOrderPdfError,
    generate_purchase_order_pdf,
    load_purchase_order_document,
    purchase_order_pdf_filename,
)
from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import current_supplier_order_snapshot
from SIERRA_HEALTHCARE.app.modules.procurement.planned_etd import resolve_order_planned_etd, ORDER_ETD_SOURCE_LABELS
from SIERRA_HEALTHCARE.app.modules.procurement.order_etd import update_order_planned_etd, OrderEtdValidationError, OrderEtdConflictError
from SIERRA_HEALTHCARE.app.modules.procurement.services import (
    DispatchVoidBlockedError,
    ProcurementValidationError,
    create_cancellation_request,
    create_multi_product_cancellation_request,
    create_dispatch,
    create_multi_po_dispatch,
    create_purchase_order_from_shortfalls,
    direct_cancel_purchase_order,
    dispatch_delete_eligibility,
    po_email_content,
    po_progress,
    po_line_progress,
    revise_po_line_quantity,
    confirm_product_ready,
    po_statement_by_id,
    prepare_purchase_order,
    review_cancellation_request,
    review_multi_product_cancellation_request,
    record_supplier_response,
    supplier_review_state,
    send_purchase_order_email,
    update_dispatch,
    update_purchase_order,
    void_dispatch,
)
from SIERRA_HEALTHCARE.app.modules.shortage_reports.models import WarehouseShortageReport
from SIERRA_HEALTHCARE.app.modules.shipments.models import (
    SHIPMENT_ARRIVED,
    SHIPMENT_CLEARED_PORT,
    SHIPMENT_DISPATCHED,
    SHIPMENT_IN_TRANSIT,
    SHIPMENT_ARRIVED_WAREHOUSE,
    SHIPMENT_RECEIVED_WAREHOUSE,
    Shipment,
    ShipmentActivity,
    ShipmentLine,
    WarehouseReceipt,
)

bp = Blueprint("procurement", __name__, url_prefix="/procurement", template_folder="templates")
procurement_view_required = permission_required("procurement", "view")
procurement_edit_required = permission_required("procurement", "edit")
LOOKUP_LIMIT = 20
from . import factory_progress, factory_delivery
from SIERRA_HEALTHCARE.app.modules.factory.current_status import CURRENT_STATUS_LABELS, current_po_statuses
from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier

PO_FILTER_STATUSES = set(CURRENT_STATUS_LABELS) | {"ACTION_REQUIRED"}
CONFIRMATION_FILTER_STATUSES = {"WAITING", "PARTIALLY_CONFIRMED", "AWAITING_REQUESTER_APPROVAL",
    "REVISION_REQUIRED", "CONFIRMED", "SHORTFALL", "UNABLE_TO_SUPPLY"}
PO_EMAIL_FILTERS = {"NOT_SENT", "SENT", "FAILED"}
PO_CANCELLATION_FILTERS = set(CANCEL_STATE_LABELS)

PO_EMAIL_MAX_SUPPORTING_ATTACHMENTS = 10
PO_EMAIL_MAX_ATTACHMENT_BYTES = 2 * 1024 * 1024
PO_EMAIL_MAX_SUPPORTING_TOTAL_BYTES = 2 * 1024 * 1024
PO_EMAIL_ATTACHMENT_TYPES = {
    ".pdf": "application/pdf",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xls": "application/vnd.ms-excel",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".csv": "text/csv",
    ".txt": "text/plain",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


def _safe_po_attachment_name(value: str) -> str:
    raw = str(value or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    raw = re.sub(r"[\x00-\x1f\x7f]+", "", raw)
    safe = re.sub(r"[^A-Za-z0-9._() +\-]", "_", raw).strip(" .")
    if not safe or safe in {".", ".."}:
        raise ProcurementValidationError("One supporting attachment has an invalid filename.")
    if len(safe) > 180:
        stem, dot, ext = safe.rpartition(".")
        safe = (stem[:150] + dot + ext[:20]) if dot else safe[:170]
    return safe


def _attachment_signature_valid(extension: str, content: bytes) -> bool:
    if extension == ".pdf":
        return content.startswith(b"%PDF")
    if extension in {".xlsx", ".docx"}:
        return content.startswith(b"PK")
    if extension in {".xls", ".doc"}:
        return content.startswith(bytes.fromhex("D0CF11E0"))
    if extension == ".png":
        return content.startswith(b"\x89PNG\r\n\x1a\n")
    if extension in {".jpg", ".jpeg"}:
        return content.startswith(b"\xff\xd8\xff")
    return True


def _validated_po_supporting_attachments(files) -> list[EmailAttachment]:
    uploads = [row for row in files if row is not None and str(getattr(row, "filename", "") or "").strip()]
    if len(uploads) > PO_EMAIL_MAX_SUPPORTING_ATTACHMENTS:
        raise ProcurementValidationError(f"A maximum of {PO_EMAIL_MAX_SUPPORTING_ATTACHMENTS} supporting attachments is allowed per email.")
    total = 0
    seen_hashes: set[str] = set()
    attachments: list[EmailAttachment] = []
    for upload in uploads:
        filename = _safe_po_attachment_name(upload.filename)
        extension = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        mimetype = PO_EMAIL_ATTACHMENT_TYPES.get(extension)
        if mimetype is None:
            allowed = ", ".join(sorted(PO_EMAIL_ATTACHMENT_TYPES))
            raise ProcurementValidationError(f"Attachment {filename} is not an allowed file type. Allowed: {allowed}.")
        content = upload.stream.read(PO_EMAIL_MAX_ATTACHMENT_BYTES + 1)
        if not content:
            raise ProcurementValidationError(f"Attachment {filename} is empty.")
        if len(content) > PO_EMAIL_MAX_ATTACHMENT_BYTES:
            raise ProcurementValidationError(f"Attachment {filename} exceeds the 2 MB per-file limit.")
        if not _attachment_signature_valid(extension, content):
            raise ProcurementValidationError(f"Attachment {filename} does not match its file type.")
        total += len(content)
        if total > PO_EMAIL_MAX_SUPPORTING_TOTAL_BYTES:
            raise ProcurementValidationError("Supporting attachments exceed the 2 MB total limit for one PO email.")
        digest = hashlib.sha256(content).hexdigest()
        if digest in seen_hashes:
            raise ProcurementValidationError(f"Duplicate attachment detected: {filename}.")
        seen_hashes.add(digest)
        attachments.append(EmailAttachment(filename=filename, content=bytes(content), mimetype=mimetype))
    return attachments


def _form_bool(value, *, default: bool = True) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() not in {"0", "false", "no", "off"}


def _filter_value(name: str, allowed: set[str]) -> str:
    value = str(request.args.get(name, "") or "").strip().upper()
    return value if value in allowed else ""


def _action_cancellation_state(action: PurchaseOrderCancellationAction) -> str:
    if action.action_type in {CANCEL_ACTION_APPROVE_PARTIAL, CANCEL_ACTION_DIRECT_PARTIAL}:
        return CANCEL_STATE_PARTIAL
    if action.action_type in {CANCEL_ACTION_APPROVE_FULL, CANCEL_ACTION_DIRECT_FULL}:
        return CANCEL_STATE_CANCELLED
    if action.action_type == CANCEL_ACTION_CANNOT:
        return CANCEL_STATE_CANNOT
    return CANCEL_STATE_NONE


def _cancellation_state(po: PurchaseOrder) -> str:
    # Pending requester work takes precedence. For normalized multi-Product PCRs,
    # the PCR status is the consolidated decision; do not derive the whole request
    # from whichever child PCA happened to be inserted last. Legacy/direct actions
    # retain the original latest-action behavior.
    if any(req.status == CANCEL_REQUEST_PENDING for req in po.cancellation_requests):
        return CANCEL_STATE_REQUESTED
    if po.cancellation_requests:
        latest_request = max(po.cancellation_requests, key=lambda row: (row.updated_at, row.id))
        if getattr(latest_request, "request_lines", None):
            return {
                CANCEL_REQUEST_PENDING: CANCEL_STATE_REQUESTED,
                CANCEL_REQUEST_PARTIAL: CANCEL_STATE_PARTIAL,
                CANCEL_REQUEST_APPROVED: CANCEL_STATE_CANCELLED,
                CANCEL_REQUEST_REJECTED: CANCEL_STATE_CANNOT,
            }.get(latest_request.status, CANCEL_STATE_NONE)
    if po.cancellation_actions:
        latest_action = max(po.cancellation_actions, key=lambda row: (row.created_at, row.id))
        return _action_cancellation_state(latest_action)
    if po.cancellation_requests:
        latest_request = max(po.cancellation_requests, key=lambda row: (row.updated_at, row.id))
        return {
            CANCEL_REQUEST_PENDING: CANCEL_STATE_REQUESTED,
            CANCEL_REQUEST_PARTIAL: CANCEL_STATE_PARTIAL,
            CANCEL_REQUEST_APPROVED: CANCEL_STATE_CANCELLED,
            CANCEL_REQUEST_REJECTED: CANCEL_STATE_CANNOT,
        }.get(latest_request.status, CANCEL_STATE_NONE)
    return CANCEL_STATE_NONE


def _cancellation_rows(po: PurchaseOrder) -> list[dict]:
    """Return immutable PCR and PCA events as separate history rows.

    PCR rows describe requester intent only. PCA rows describe the actual
    Procurement decision/action. Approved quantities are never attributed to
    a PCR and no total is attributed to the latest actor.
    """
    rows: list[dict] = []
    requests_by_id = {req.id: req for req in po.cancellation_requests}

    for req in po.cancellation_requests:
        state = {
            CANCEL_REQUEST_PENDING: CANCEL_STATE_REQUESTED,
            CANCEL_REQUEST_PARTIAL: CANCEL_STATE_PARTIAL,
            CANCEL_REQUEST_APPROVED: CANCEL_STATE_CANCELLED,
            CANCEL_REQUEST_REJECTED: CANCEL_STATE_CANNOT,
        }.get(req.status, CANCEL_STATE_NONE)
        request_type_label = "Cancel Remaining Request" if req.cancellation_type == "FULL" else "Partial Cancellation Request"
        rows.append({
            "kind": "REQUEST",
            "request_id": int(req.id),
            "reference": req.request_ref,
            "request_ref": req.request_ref,
            "request_type": req.cancellation_type,
            "request_type_label": request_type_label,
            "requested_qty": int(req.requested_qty),
            "purchase_order_line_id": int(req.purchase_order_line_id) if req.purchase_order_line_id else None,
            "item_code": req.line.item.item_code if req.line and req.line.item else "",
            "item_name": req.line.item.item_name if req.line and req.line.item else "",
            "requested_by": req.requester.username if req.requester else "System / former user",
            "requester_reason": req.remarks,
            "created_at": format_business_date(req.created_at),
            "request_created_at": format_business_date(req.created_at),
            "status": state,
            "status_label": req.status_label,
            "review_url": url_for("procurement.review_cancellation", request_id=req.id),
            "_sort_at": req.created_at,
            "_sort_id": req.id,
        })

    for action in po.cancellation_actions:
        related_request = requests_by_id.get(action.cancellation_request_id) if action.cancellation_request_id else None
        if action.action_type == CANCEL_ACTION_APPROVE_FULL:
            action_label = "Cancellation Approved"
        elif action.action_type == CANCEL_ACTION_APPROVE_PARTIAL:
            action_label = "Partial Cancellation Approved"
        elif action.action_type == CANCEL_ACTION_CANNOT:
            action_label = "Cannot Cancel"
        elif action.action_type == CANCEL_ACTION_DIRECT_FULL:
            action_label = "Procurement Initiated Cancellation"
        elif action.action_type == CANCEL_ACTION_DIRECT_PARTIAL:
            action_label = "Procurement Initiated Partial Cancellation"
        else:
            action_label = action.action_label
        rows.append({
            "kind": "ACTION",
            "action_id": int(action.id),
            "related_request_id": int(action.cancellation_request_id) if action.cancellation_request_id else None,
            "reference": action.action_ref,
            "action_ref": action.action_ref,
            "action_type": action.action_type,
            "action_label": action_label,
            "source": "Procurement Decision" if related_request else "Procurement Initiated",
            "approved_qty": int(action.approved_cancel_qty),
            "cancelled_qty": int(action.approved_cancel_qty),
            "purchase_order_line_id": int(action.purchase_order_line_id) if action.purchase_order_line_id else None,
            "item_code": action.line.item.item_code if action.line and action.line.item else (related_request.line.item.item_code if related_request and related_request.line and related_request.line.item else ""),
            "item_name": action.line.item.item_name if action.line and action.line.item else (related_request.line.item.item_name if related_request and related_request.line and related_request.line.item else ""),
            "performed_by": action.actor.username if action.actor else "System / former user",
            "procurement_remarks": action.remarks,
            "created_at": format_business_date(action.created_at),
            "related_request_ref": related_request.request_ref if related_request else "",
            "state": _action_cancellation_state(action),
            "_sort_at": action.created_at,
            "_sort_id": action.id,
        })

    rows.sort(key=lambda row: (row["_sort_at"], row["_sort_id"]))
    for row in rows:
        row.pop("_sort_at", None)
        row.pop("_sort_id", None)
    return rows



def _request_product_rows(req: PurchaseOrderCancellationRequest, progress_by_line: dict[int, dict] | None = None) -> list[dict]:
    """Return exact Product rows for one PCR, supporting both new normalized and legacy PCRs."""
    progress_by_line = progress_by_line or {}
    rows = []
    if getattr(req, "request_lines", None):
        source_rows = [
            (int(child.id), int(child.purchase_order_line_id), child.item, int(child.requested_qty), child.remarks)
            for child in req.request_lines
        ]
    elif req.purchase_order_line_id and req.line:
        source_rows = [(None, int(req.purchase_order_line_id), req.line.item, int(req.requested_qty), req.remarks)]
    else:
        source_rows = []
    action_by_line = {}
    for action in req.actions or []:
        if action.purchase_order_line_id:
            action_by_line[int(action.purchase_order_line_id)] = action
    for request_line_id, po_line_id, item, requested_qty, reason in source_rows:
        state = progress_by_line.get(po_line_id, {})
        action = action_by_line.get(po_line_id)
        rows.append({
            "request_line_id": request_line_id,
            "purchase_order_line_id": po_line_id,
            "item_id": int(item.id) if item else None,
            "item_code": item.item_code if item else "",
            "item_name": item.item_name if item else "",
            "order_qty": int(state.get("approved", 0) or state.get("ordered", 0)),
            "dispatched_qty": int(state.get("dispatched", 0)),
            "cancelled_qty": int(state.get("cancelled", 0)),
            "current_available_qty": int(state.get("cancellable", 0)),
            "requested_qty": requested_qty,
            "requester_reason": reason,
            "approved_qty": int(action.approved_cancel_qty) if action else None,
            "decision": ("Automatically Approved" if action and not action.actor and str(action.remarks or "").startswith("Automatically approved") else action.action_label) if action else None,
            "procurement_remarks": (None if action and not action.actor and str(action.remarks or "").startswith("Automatically approved") else action.remarks) if action else None,
            "decision_by": ("Automatic" if action and not action.actor and str(action.remarks or "").startswith("Automatically approved") else (action.actor.username if action and action.actor else None)),
            "decision_date": format_business_date(action.created_at) if action else None,
        })
    return rows


def _cancellation_conversations(po: PurchaseOrder, progress_rows: list[dict] | None = None) -> list[dict]:
    """Consolidated requester PCR cards with linked PCA results for requester/procurement views."""
    progress_rows = progress_rows or po_line_progress(po.id)
    progress_by_line = {int(row["line_id"]): row for row in progress_rows}
    result = []
    for req in po.cancellation_requests or []:
        lines = _request_product_rows(req, progress_by_line)
        linked_actions = list(req.actions or [])
        automatic = bool(
            linked_actions
            and all(a.actor is None for a in linked_actions)
            and all(str(a.remarks or "").startswith("Automatically approved") for a in linked_actions)
        )
        decision_actor = None if automatic else next((a.actor.username for a in reversed(linked_actions) if a.actor), None)
        decision_date = format_business_date(max((a.created_at for a in linked_actions), default=None)) if linked_actions else None
        procurement_remarks = None if automatic else next((a.remarks for a in reversed(linked_actions) if a.remarks), None)
        result.append({
            "request_id": int(req.id),
            "request_ref": req.request_ref,
            "requested_by": req.requester.username if req.requester else "System / former user",
            "request_date": format_business_date(req.created_at),
            "status": req.status,
            "status_label": "Automatically Approved" if automatic else req.status_label,
            "pending": req.status == CANCEL_REQUEST_PENDING,
            "automatic": automatic,
            "requested_qty": sum(int(row["requested_qty"]) for row in lines) if lines else int(req.requested_qty),
            "approved_qty": sum(int(row["approved_qty"] or 0) for row in lines),
            "lines": lines,
            "decision_by": decision_actor,
            "decision_date": decision_date,
            "procurement_remarks": procurement_remarks,
            "review_url": url_for("procurement.review_cancellation", request_id=req.id),
            "review_page_url": url_for("procurement.review_cancellation_page", request_id=req.id),
        })
    return result

def _cancellation_summary(po: PurchaseOrder, progress: dict | None = None) -> dict:
    progress = progress or po_progress(po.id)
    return {
        "has_history": bool(po.cancellation_requests or po.cancellation_actions),
        "total_cancelled_qty": int(progress["cancelled"]),
    }


def _shipment_activity_map(shipment_ids: list[int]) -> dict[int, list[ShipmentActivity]]:
    grouped: dict[int, list[ShipmentActivity]] = defaultdict(list)
    if not shipment_ids:
        return grouped
    rows = db.session.execute(
        select(ShipmentActivity)
        .where(ShipmentActivity.shipment_id.in_(shipment_ids))
        .options(joinedload(ShipmentActivity.actor))
        .order_by(ShipmentActivity.created_at, ShipmentActivity.id)
    ).scalars()
    for row in rows:
        grouped[row.shipment_id].append(row)
    return grouped




def _warehouse_receipt_map(shipment_ids: list[int]) -> dict[int, list[WarehouseReceipt]]:
    grouped: dict[int, list[WarehouseReceipt]] = defaultdict(list)
    if not shipment_ids:
        return grouped
    rows = db.session.execute(
        select(WarehouseReceipt)
        .where(WarehouseReceipt.shipment_id.in_(shipment_ids))
        .options(joinedload(WarehouseReceipt.actor), joinedload(WarehouseReceipt.inventory_receipt), joinedload(WarehouseReceipt.damage_report))
        .order_by(WarehouseReceipt.created_at, WarehouseReceipt.id)
    ).scalars()
    for row in rows:
        grouped[row.shipment_id].append(row)
    return grouped


def _dispatch_downstream_ids(dispatches: list[PurchaseOrderDispatch]) -> set[int]:
    """Return Dispatch IDs that already have downstream warehouse/inventory data.

    This is intentionally fixed-query-count so Open Orders can calculate the
    Delete Dispatch action per Dispatch without introducing N+1 checks.
    """
    dispatch_ids = {int(row.id) for row in dispatches}
    shipment_to_dispatch = {
        int(row.shipment.id): int(row.id)
        for row in dispatches
        if row.shipment is not None
    }
    shipment_ids = set(shipment_to_dispatch)
    if not dispatch_ids:
        return set()

    blocked: set[int] = set()
    for model in (
        WarehouseReceipt,
        WarehouseDamageReport,
        WarehouseShortageReport,
        InboundReceipt,
        InventoryReceipt,
    ):
        rows = db.session.execute(
            select(model.dispatch_id, model.shipment_id).where(
                or_(model.dispatch_id.in_(dispatch_ids), model.shipment_id.in_(shipment_ids))
            )
        ).all()
        for dispatch_id, shipment_id in rows:
            if dispatch_id is not None and int(dispatch_id) in dispatch_ids:
                blocked.add(int(dispatch_id))
            elif shipment_id is not None and int(shipment_id) in shipment_to_dispatch:
                blocked.add(shipment_to_dispatch[int(shipment_id)])
    return blocked


def _warehouse_receiving_payload(
    shipment: Shipment,
    receipts: list[WarehouseReceipt],
    *,
    purchase_order_id: int | None = None,
) -> dict:
    """Build warehouse progress for either the whole Shipment or one PO slice.

    Shipment-centric pages call this without ``purchase_order_id`` and retain
    the complete shared Shipment totals.  PO-centric Procurement/My Orders
    views pass the current numeric PO id so a shared Multi-PO Shipment cannot
    leak another PO's receipt/damage/shortage quantities into the current PO.
    """
    if purchase_order_id is not None:
        po_id = int(purchase_order_id)
        receipts = [row for row in receipts if int(row.purchase_order_id) == po_id]
        shipped = sum(
            int(row.shipped_qty)
            for row in (shipment.lines or [])
            if int(row.purchase_order_id) == po_id
        )
        # Compatibility for historical single-PO Shipments predating child
        # Shipment lines.  Current Multi-PO records always use exact line IDs.
        if shipped <= 0 and shipment.purchase_order_id is not None and int(shipment.purchase_order_id) == po_id:
            shipped = int(shipment.shipped_qty)
    else:
        shipped = int(shipment.shipped_qty)
    accounted = sum(int(row.received_qty) for row in receipts)
    accepted = sum(int(getattr(row, "accepted_qty", row.received_qty)) for row in receipts)
    missing = sum(int(getattr(row, "missing_qty", 0) or 0) for row in receipts)
    damage = max(0, accounted - accepted - missing)
    remaining = max(0, shipped - accounted)
    if accounted <= 0:
        status = "AWAITING_RECEIPT"; label = "Awaiting Receipt"
    elif accounted < shipped:
        status = "PARTIALLY_RECEIVED"; label = "Partially Received"
    elif damage > 0 and missing > 0:
        status = "RECEIVED_WITH_DAMAGE_SHORTAGE"; label = "Received with Damage & Shortage"
    elif damage > 0:
        status = "RECEIVED_WITH_DAMAGE"; label = "Received with Damage"
    elif missing > 0:
        status = "RECEIVED_WITH_SHORTAGE"; label = "Received with Shortage"
    else:
        status = "RECEIVED"; label = "Received"
    return {
        "status": status, "status_label": label, "shipment_qty": shipped,
        "received_qty": accounted, "accounted_qty": accounted, "good_received_qty": accepted,
        "damage_qty": damage, "missing_qty": missing, "remaining_qty": remaining,
        "receipts": [
            {
                "receipt_ref": row.receipt_ref,
                "inventory_ref": row.inventory_receipt.display_reference if row.inventory_receipt else None,
                "accounted_qty": int(row.received_qty),
                "good_qty": int(getattr(row, "accepted_qty", row.received_qty)),
                "damage_qty": max(0, int(row.received_qty) - int(getattr(row, "accepted_qty", row.received_qty)) - int(getattr(row, "missing_qty", 0) or 0)),
                "missing_qty": int(getattr(row, "missing_qty", 0) or 0),
                "damage_ref": row.damage_report.damage_ref if row.damage_report else None,
                "received_by": row.actor.username if row.actor else "System / former user",
                "received_at": format_business_date(row.created_at),
            } for row in receipts
        ],
    }

def _shipment_steps(shipment: Shipment, activities: list[ShipmentActivity]) -> list[dict]:
    """Canonical four-node Shipment timeline for read-only Procurement views.

    Operational updates are owned by Shipments. Procurement detail
    views render the same Port/Warehouse node semantics without inventing a
    second status calculation.
    """
    activity_dates = {
        activity.new_status: format_business_date(activity.created_at)
        for activity in activities
        if activity.new_status
    }
    in_transit_done = shipment.status in {
        SHIPMENT_IN_TRANSIT, SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT,
        SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE,
    }
    port_done = shipment.status in {
        SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE,
        SHIPMENT_RECEIVED_WAREHOUSE,
    }
    warehouse_done = shipment.status in {SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}
    port_label = (
        "Cleared from Port"
        if shipment.status in {SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}
        else "Arrived at Port" if shipment.status == SHIPMENT_ARRIVED else "Port"
    )
    warehouse_label = (
        "Received in Warehouse" if shipment.status == SHIPMENT_RECEIVED_WAREHOUSE
        else "Arrived in Warehouse" if shipment.status == SHIPMENT_ARRIVED_WAREHOUSE
        else "Warehouse"
    )
    return [
        {
            "key": SHIPMENT_DISPATCHED,
            "label": "Dispatched",
            "done": True,
            "date": shipment.dispatch_date.isoformat() if shipment.dispatch_date else "",
        },
        {
            "key": SHIPMENT_IN_TRANSIT,
            "label": "In Transit",
            "done": in_transit_done,
            "date": activity_dates.get(SHIPMENT_IN_TRANSIT, ""),
        },
        {
            "key": "PORT",
            "label": port_label,
            "done": port_done,
            "date": (
                shipment.cleared_from_port_date.isoformat()
                if shipment.cleared_from_port_date
                else shipment.actual_port_arrival_date.isoformat()
                if shipment.actual_port_arrival_date
                else ""
            ),
        },
        {
            "key": "WAREHOUSE",
            "label": warehouse_label,
            "done": warehouse_done,
            "date": (
                activity_dates.get(SHIPMENT_RECEIVED_WAREHOUSE, "")
                if shipment.status == SHIPMENT_RECEIVED_WAREHOUSE
                else shipment.actual_warehouse_arrival_date.isoformat()
                if shipment.actual_warehouse_arrival_date
                else ""
            ),
        },
    ]


def _supplier_review_payload(po: PurchaseOrder, *, can_edit: bool = False) -> dict:
    state = supplier_review_state(po.id)
    response = po.supplier_response
    latest_email = po.email_attempts[-1] if po.email_attempts else None
    from .confirmation_eligibility import line_is_issued,ready_line_ids
    confirmation_ready_ids=ready_line_ids(po)
    email_sent = bool(int(po.issued_version or 0) or po.email_status == PO_EMAIL_SENT)
    response_line_map = {row.purchase_order_line_id: row for row in response.lines} if response is not None else {}
    line_rows = []
    for line_number, progress_row in enumerate(state.get("lines", []), 1):
        line = progress_row["line"]
        response_line = response_line_map.get(line.id)
        line_rows.append({
            "purchase_order_line_id": str(line.id), "item_id": str(line.item_id), "po_line": str(line.line_number or line_number),
            "eta": response_line.eta.isoformat() if response_line and response_line.eta else None,
            "procurement_route": line.procurement_route, "local_received_qty":int(progress_row.get("local_received",0)),
            "is_issued": line_is_issued(po, line), "confirmation_ready": line.id in confirmation_ready_ids, "added_version": int(line.added_version or 1),
            "current_qty_exact": str(progress_row["remaining_ordered"]),
            "confirmed_qty_exact": str(progress_row["recorded_approved"]),
            "waiting_qty": str(progress_row["waiting"]),
            "response_recorded": bool(progress_row["responded"]),
            "confirmation_ambiguous": bool(progress_row.get("confirmation_ambiguous")),
            "remarks": response_line.remarks or "" if response_line else "",
            "shortfall_qty_exact": str(progress_row["shortfall"]),
            "additional_confirmed_qty": str(progress_row.get("excess_confirmed",0)),
            "confirmation_status": line_confirmation(int(progress_row["remaining_ordered"]), int(progress_row["recorded_approved"]),responded=progress_row["responded"])["status"],
            "confirmation_status_label": line_confirmation(int(progress_row["remaining_ordered"]), int(progress_row["recorded_approved"]),responded=progress_row["responded"])["status_label"],
            "item_code": line.item.item_code, "item_name": line.item.item_name, "nupco_code": line.item.nupco_code,
            "ordered_qty": int(line.ordered_qty),
            "current_qty": int(progress_row["remaining_ordered"]),
            "approved_qty": int(progress_row["approved"]) if progress_row["responded"] else None,
            "shortfall_qty": int(progress_row["shortfall"]), "excess_confirmed_qty": int(progress_row.get("excess_confirmed", 0)),
            "cancelled_qty": int(progress_row["cancelled"]),
            "effective_qty": int(progress_row["effective"]), "dispatched_qty": int(progress_row["dispatched"]),
            "remaining_dispatch": int(progress_row["remaining_dispatch"]), "cancellable_qty": int(progress_row["cancellable"]),
        })
    if response is not None:
        status=state["confirmation_summary"]["status"]; status_label=state["confirmation_summary"]["status_label"]; approved=int(state["approved"])
        shortfall=int(state["shortfall"])
        excess=int(state.get("excess_confirmed", 0))
        response_payload={
            "id":response.id,"response_ref":response.response_ref,"status":status,"status_label":status_label,
            "ordered_qty":sum(int(row["current_qty"]) for row in line_rows),"current_qty":sum(int(row["current_qty"]) for row in line_rows),"approved_qty":approved,"shortfall_qty":shortfall,"excess_confirmed_qty":excess,
            "supplier_reference":response.supplier_reference,"etd":response.etd.isoformat() if response.etd else "","remarks":response.remarks or "",
            "recorded_by":response.recorder.username if response.recorder else "System / former user",
            "recorded_at":format_business_date(response.recorded_at),
            "updated_by":response.updater.username if response.updater else "System / former user",
            "updated_at":format_business_date(response.updated_at),"lines":line_rows,
        }
    elif state["legacy"]:
        status="LEGACY_OPERATIONAL";status_label="Legacy Operational PO";approved=int(state["approved"]);shortfall=0;response_payload=None
    else:
        status="WAITING" if email_sent else "NOT_READY";status_label="Waiting for Supplier Review" if email_sent else "PO Not Sent";approved=None;shortfall=None;response_payload=None
    return {
        "visible":bool(email_sent or response is not None or state["legacy"]),"status":status,"status_label":status_label,
        "ordered_qty":int(state["ordered"]),"current_qty":sum(int(row["remaining_ordered"]) for row in state.get("lines", [])),
        "approved_qty":approved,"shortfall_qty":shortfall,"excess_confirmed_qty":int(state.get("excess_confirmed",0)) if response is not None else 0,
        "supplier_reference":response.supplier_reference if response else "","etd":response.etd.isoformat() if response and response.etd else "",
        "remarks":response.remarks or "" if response else "","recorded_by":response.recorder.username if response and response.recorder else "",
        "recorded_at":format_business_date(response.recorded_at) if response else "","email_status":po.email_status_label,
        "email_ref":latest_email.email_ref if latest_email else "","sent_by":latest_email.actor.username if latest_email and latest_email.actor else "",
        "sent_at":format_business_date(latest_email.created_at) if latest_email else "","delivery_mode":latest_email.delivery_mode if latest_email else "",
        "has_response":response is not None,"positive_confirmation":bool(state["downstream_allowed"]),"legacy":bool(state["legacy"]),
        "pre_confirmation":bool(email_sent and not state["downstream_allowed"]),"downstream_visible":bool(state["downstream_allowed"]),
        "can_record":bool(can_edit and email_sent),"response":response_payload,
        "response_url":url_for("procurement.save_supplier_response",po_id=po.id),"lines":line_rows,
        "confirmation_url":url_for("procurement.confirm_supplier_quantities_action",po_id=po.id),
        "confirmation_token":uuid4().hex,
        "can_correct":bool(can_edit and response is not None and po.status != PO_STATUS_CANCELLED and not any(int(row["waiting_qty"])>0 or not row["confirmation_ready"] for row in line_rows)
            and module_permissions(current_user,"procurement_pending_orders").edit),
        "confirmation_summary":state["confirmation_summary"],
        "history_url":url_for("procurement.supplier_confirmation_history",po_id=po.id),
        "can_confirm":bool(can_edit and email_sent and po.status != PO_STATUS_CANCELLED
            and any(int(row["waiting_qty"]) > 0 and row["confirmation_ready"] and not row["confirmation_ambiguous"] for row in line_rows)
            and any(module_permissions(current_user,key).edit for key in ("procurement_pending_orders","procurement_purchase_orders"))),
    }


def _confirmation_queue_state(po, summary=None):
    """Authoritative membership for both entry points and lost-response retries."""
    if summary is None:
        summary = confirmation_summary_map((po.id,)).get(int(po.id), {})
    pending = bool(db.session.scalar(select(pending_purchase_orders_statement()
        .where(PurchaseOrder.id == po.id).order_by(None).exists())))
    opened = bool(db.session.scalar(select(open_purchase_orders_statement()
        .where(PurchaseOrder.id == po.id).order_by(None).exists())))
    return {"status": po.status, "status_label": summary.get("status_label", po.status_label),
        "supplier_response_complete": int(summary.get("unresolved_lines", 0)) == 0,
        "pending_eligible": pending, "open_eligible": opened,
        "pending_orders_url": url_for("procurement.pending_orders", open=po.id) if pending else None,
        "open_orders_url": url_for("procurement.open_orders", open=po.id) if opened else None,
        "confirmation_summary": summary}


def _enrich_confirmation_payload(po, payload):
    """One line-stage presentation for list details and requester PO details."""
    from .confirmation_queries import confirmation_stage_lines_statement, STAGE_LABELS
    summary = confirmation_summary_map((po.id,)).get(int(po.id), {})
    stages = {int(row["line_id"]): row for row in db.session.execute(
        confirmation_stage_lines_statement((po.id,))).mappings()}
    review = payload.get("supplier_review", {})
    review["confirmation_summary"] = summary
    review["status"] = summary.get("status", review.get("status"))
    review["status_label"] = summary.get("status_label", review.get("status_label"))
    review["awaiting_requester_lines"] = int(summary.get("awaiting_requester_lines", 0))
    review["has_proposals"] = bool(review["awaiting_requester_lines"])
    for row in review.get("lines", ()):
        stage = stages.get(int(row["purchase_order_line_id"]))
        if stage is None:
            continue
        code = stage["stage_status"]
        ambiguous = bool(row.get("confirmation_ambiguous"))
        from .confirmation_eligibility import effective_issued_version
        needs_issue = bool(code == "WAITING" and not row.get("confirmation_ready"))
        row["confirmation_blocker"] = (
            "Complete initial PO placement before confirming." if needs_issue and not effective_issued_version(po) else
            "This line needs review of its saved addition history; no amendment email is required." if needs_issue else
            "Review the historical confirmation and stock commitments in Confirmation Diagnostic." if ambiguous else
            "Sierra Life owns this line's departmental confirmation." if review.get("read_only") and code == "WAITING" else "")
        row["issue_amendment_url"] = None
        row.update(confirmation_status="REVIEW_REQUIRED" if ambiguous else code,
            confirmation_status_label="Historical Confirmation Review Required" if ambiguous else STAGE_LABELS[code],
            awaiting_requester_approval=bool(stage["awaiting_requester"]),
            can_confirm=bool(review.get("can_confirm") and code == "WAITING" and row.get("confirmation_ready") and not ambiguous))
    by_line = {int(row["purchase_order_line_id"]): row for row in review.get("lines", ())}
    for row in payload.get("lines", ()):
        source = by_line.get(int(row["id"]), {})
        for key in ("confirmation_status", "confirmation_status_label", "can_confirm", "confirmation_ambiguous", "confirmation_blocker", "issue_amendment_url",
                    "response_recorded", "awaiting_requester_approval", "remarks"):
            row[key] = source.get(key)
        row["confirmed_qty"] = source.get("approved_qty")
    payload["confirmation_summary"] = summary
    payload["confirmation_status"] = summary.get("status")
    payload["confirmation_status_label"] = summary.get("status_label")
    # History visibility is independent from permission to create more supply.
    # An ambiguous old confirmation must never make actual shipments disappear.
    payload["show_downstream"] = bool(payload.get("show_downstream") or payload.get("dispatches") or payload.get("shipments"))
    state = _confirmation_queue_state(po, summary)
    payload.update(pending_eligible=state["pending_eligible"], open_eligible=state["open_eligible"],
        pending_orders_url=state["pending_orders_url"], open_orders_url=state["open_orders_url"],
        supplier_response_complete=state["supplier_response_complete"])
    payload["can_view_pending"] = bool(state["pending_eligible"] and module_permissions(current_user, "procurement_pending_orders").view)
    payload["confirmation_action_url"] = state["pending_orders_url"] if payload["can_view_pending"] else None
    payload["confirmation_details_url"] = url_for("procurement.po_details",po_id=po.id,context=request.args.get("context", "pending"))
    # Keep fulfillment/approval status separate; the confirmation section has
    # its own aggregate and never calls a partially answered PO fully open.
    return payload

def _dispatch_line_payloads(
    dispatch: PurchaseOrderDispatch,
    line_progress: dict[int, dict] | None = None,
    *,
    purchase_order_id: int | None = None,
) -> list[dict]:
    rows = list(dispatch.lines or [])
    if not rows:
        # Defensive compatibility for an unmigrated in-memory object. Database
        # migrations backfill every historical DSP into one child line.
        line = dispatch.line
        rows = [type("LegacyDispatchLine", (), {
            "id": None, "purchase_order_line_id": dispatch.purchase_order_line_id,
            "purchase_order_id": dispatch.purchase_order_id,
            "purchase_order": dispatch.purchase_order,
            "item": line.item, "dispatched_qty": dispatch.dispatched_qty,
        })()]
    if purchase_order_id is not None:
        po_id = int(purchase_order_id)
        rows = [
            row for row in rows
            if getattr(row, "purchase_order_id", None) is not None
            and int(row.purchase_order_id) == po_id
        ]
    payload=[]
    for row in rows:
        lp=(line_progress or {}).get(row.purchase_order_line_id, {})
        payload.append({
            "id": row.id, "purchase_order_id": getattr(row, "purchase_order_id", None),
            "po_ref": row.purchase_order.po_ref if getattr(row, "purchase_order", None) else "",
            "purchase_order_line_id": row.purchase_order_line_id,
            "item_code": row.item.item_code, "item_name": row.item.item_name,
            "nupco_code": row.item.nupco_code or "", "quantity": int(row.dispatched_qty),
            "ordered_qty": int(lp.get("ordered", 0)), "supplier_approved_qty": int(lp.get("approved", 0)),
            "cancelled_qty": int(lp.get("cancelled", 0)), "effective_qty": int(lp.get("effective", 0)),
            "already_dispatched_qty": int(lp.get("dispatched", 0)), "remaining_dispatch": int(lp.get("remaining_dispatch", 0)),
        })
    return payload


def _build_po_payload(po: PurchaseOrder, *, can_edit: bool, allow_dispatch_delete: bool = False) -> dict:
    lines=list(po.lines or [])
    if not lines:return {}
    progress=po_progress(po.id);supplier_review=_supplier_review_payload(po,can_edit=can_edit)
    line_progress={row["line_id"]:row for row in po_line_progress(po.id)}
    dispatches=list(db.session.execute(
        select(PurchaseOrderDispatch)
        .join(PurchaseOrderDispatchLine, PurchaseOrderDispatchLine.dispatch_id == PurchaseOrderDispatch.id)
        .where(PurchaseOrderDispatchLine.purchase_order_id == po.id, PurchaseOrderDispatch.transport_mode != "LOCAL")
        .options(
            joinedload(PurchaseOrderDispatch.purchase_order),
            joinedload(PurchaseOrderDispatch.line).joinedload(PurchaseOrderLine.item),
            selectinload(PurchaseOrderDispatch.lines).joinedload(PurchaseOrderDispatchLine.item),
            selectinload(PurchaseOrderDispatch.lines).joinedload(PurchaseOrderDispatchLine.purchase_order),
            joinedload(PurchaseOrderDispatch.shipment).selectinload(Shipment.lines).joinedload(ShipmentLine.item),
            joinedload(PurchaseOrderDispatch.shipment).selectinload(Shipment.lines).joinedload(ShipmentLine.purchase_order),
        )
        .order_by(PurchaseOrderDispatch.created_at)
    ).unique().scalars())
    shipment_ids=[d.shipment.id for d in dispatches if d.shipment];activity_map=_shipment_activity_map(shipment_ids);warehouse_receipt_map=_warehouse_receipt_map(shipment_ids);downstream_dispatch_ids=_dispatch_downstream_ids(dispatches)
    dispatch_rows=[]
    for dispatch in dispatches:
        shipment=dispatch.shipment;activities=activity_map.get(shipment.id,[]) if shipment else []
        # Open Orders / Purchase Order details are PO-centric even when the
        # underlying DSP/SHP is shared by several POs.  Scope Product/Qty data
        # by exact numeric PO lineage; do not aggregate sibling PO lines here.
        dlines=_dispatch_line_payloads(dispatch,line_progress,purchase_order_id=po.id)
        first=dlines[0] if dlines else {"item_code":"","item_name":""}
        dispatch_po_refs=[]
        shared_quantity=0
        for row in (dispatch.lines or []):
            shared_quantity += int(row.dispatched_qty)
            po_ref = row.purchase_order.po_ref if row.purchase_order else ""
            if po_ref and po_ref not in dispatch_po_refs:
                dispatch_po_refs.append(po_ref)
        if not dispatch_po_refs and dispatch.purchase_order:
            dispatch_po_refs=[dispatch.purchase_order.po_ref]
            shared_quantity=int(dispatch.dispatched_qty)
        progressed_activity = any(
            getattr(activity, "new_status", None) in {SHIPMENT_IN_TRANSIT, SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}
            for activity in activities
        ) if shipment else False
        delete_eligible, _delete_block_reason = dispatch_delete_eligibility(
            dispatch,
            shipment,
            has_later_progression=progressed_activity,
            has_downstream=dispatch.id in downstream_dispatch_ids,
        )
        delete_eligible = bool(allow_dispatch_delete and can_edit and delete_eligible)
        dispatch_rows.append({
            "id":dispatch.id,"dispatch_ref":dispatch.dispatch_ref,"purchase_order_line_id":dispatch.purchase_order_line_id,
            "item_code":first["item_code"],"item_name":first["item_name"],"quantity":sum(row["quantity"] for row in dlines),
            "shared_quantity":shared_quantity,
            "product_count":len(dlines),"lines":dlines,
            "transport_mode":dispatch.transport_mode,"transport_label":dispatch.transport_label,"dispatch_date":dispatch.dispatch_date.isoformat(),
            "expected_arrival_date":dispatch.expected_arrival_date.isoformat(),"shipment_id":shipment.id if shipment else None,
            "shipment_ref":shipment.shipment_ref if shipment else None,"shipment_status":shipment.status if shipment else None,
            "etd":shipment.dispatch_date.isoformat() if shipment and shipment.dispatch_date else "",
            "etd_display":format_business_date(shipment.dispatch_date) if shipment and shipment.dispatch_date else "—",
            "shipment_status_label":shipment.status_label if shipment else None,
            "bl_number":shipment.bl_number if shipment else None,
            "container_number":shipment.container_number if shipment else None,
            "is_active":bool(dispatch.is_active and shipment and shipment.is_active),
            "voided":bool((not dispatch.is_active) or (shipment is not None and not shipment.is_active)),
            "void_reason":dispatch.void_reason or (shipment.void_reason if shipment else None),
            "voided_at":format_business_datetime(dispatch.voided_at) if dispatch.voided_at else None,
            "po_refs":dispatch_po_refs,"po_count":len(dispatch_po_refs),
            "can_delete_dispatch":delete_eligible,
            "delete_dispatch_url":url_for("procurement.delete_dispatch_from_open_orders",dispatch_id=dispatch.id) if delete_eligible else None,
            "actual_port_arrival_date":shipment.actual_port_arrival_date.isoformat() if shipment and shipment.actual_port_arrival_date else "",
            "cleared_from_port_date":shipment.cleared_from_port_date.isoformat() if shipment and shipment.cleared_from_port_date else "",
            "actual_warehouse_arrival_date":shipment.actual_warehouse_arrival_date.isoformat() if shipment and shipment.actual_warehouse_arrival_date else "",
            "steps":_shipment_steps(shipment,activities) if shipment else [],"details_url":url_for("procurement.dispatch_details",dispatch_id=dispatch.id,po_id=po.id),
            "update_url":url_for("procurement.edit_dispatch",dispatch_id=dispatch.id),
            "completed":bool(shipment and shipment.status in {SHIPMENT_CLEARED_PORT,SHIPMENT_ARRIVED_WAREHOUSE,SHIPMENT_RECEIVED_WAREHOUSE}),
            "warehouse_receiving":_warehouse_receiving_payload(shipment,warehouse_receipt_map.get(shipment.id,[]),purchase_order_id=po.id) if shipment and shipment.status in {SHIPMENT_CLEARED_PORT,SHIPMENT_ARRIVED_WAREHOUSE,SHIPMENT_RECEIVED_WAREHOUSE} else None,
        })
    cancellation_rows=_cancellation_rows(po);cancellation_conversations=_cancellation_conversations(po,list(line_progress.values()));pending=next((row for row in cancellation_conversations if row["pending"]),None)
    from .comments import comments_by_identity
    po_comment_text, line_comment_text = comments_by_identity([po.id], line_ids=[line.id for line in lines])
    line_payloads=[]
    for line in lines:
        lp=line_progress[line.id]
        line_payloads.append({"id":line.id,"id_exact":str(line.id),"comments_text":line_comment_text.get(line.id,""),"item_id":line.item_id,"item_code":line.item.item_code,"item_name":line.item.item_name,"nupco_code":line.item.nupco_code,"manufacturer":po.supplier.name,"ordered_qty":int(line.ordered_qty),"supplier_approved_qty":int(lp["approved"]),"supplier_shortfall_qty":int(lp["shortfall"]),"supplier_excess_confirmed_qty":int(lp.get("excess_confirmed",0)),"cancelled_qty":int(lp["cancelled"]),"remaining_ordered_qty":int(lp["remaining_ordered"]),"effective_qty":int(lp["effective"]),"dispatched_qty":int(lp["dispatched"]),"remaining_dispatch":int(lp["remaining_dispatch"]),"cancellable_qty":int(lp["cancellable"]),
            "eligible_outstanding_qty": int(lp["remaining_dispatch"]), "line_number":line.line_number,
            "ordered_qty_exact":str(line.ordered_qty),"supplier_approved_qty_exact":str(lp["approved"]),
            "cancelled_qty_exact":str(lp["cancelled"]),
            "procurement_route":line.procurement_route,"local_received_qty":int(lp.get("local_received",0)),
            "remaining_receipt":int(lp.get("remaining_receipt",0)),"eta":lp["eta"].isoformat() if lp.get("eta") else None})
    current_supplier = po.supplier
    from SIERRA_HEALTHCARE.app.modules.procurement.amendment_service import can_amend
    from SIERRA_HEALTHCARE.app.modules.procurement.placement import can_place, placement_form_token
    from SIERRA_HEALTHCARE.app.modules.procurement.email_workflow import current_version_has_sent_email
    place_allowed = can_place(current_user, po)
    from .amendment_eligibility import fully_cancelled_without_obligations
    amend_allowed = can_amend(current_user) and (po.status != PO_STATUS_CANCELLED or fully_cancelled_without_obligations(po.id))
    can_prepare = any(module_permissions(current_user,key).edit for key in ("procurement_pending_orders","procurement_purchase_orders"))
    return {"can_place":place_allowed,"place_url":url_for("procurement.place_order",po_id=po.id),"place_token":placement_form_token(po,current_user.id) if place_allowed else None,"can_prepare_email":can_prepare,"can_amend":amend_allowed,"amend_url":url_for("procurement_amendments.amend_po",po_id=po.id),"document_version":int(po.document_version),"issued_version":int(po.issued_version),"id":po.id,"id_exact":str(po.id),"po_ref":po.po_ref,"planned_etd":po.planned_etd.isoformat() if po.planned_etd else None,"planned_etd_display":format_business_date(po.planned_etd),"status":po.status,"status_label":_open_order_status_label(po,supplier_review.get("confirmation_summary")) if supplier_review.get("has_response") else po.status_label,"open_order_status_label":_open_order_status_label(po,supplier_review.get("confirmation_summary")),"email_status":po.email_status,"email_status_label":po.email_status_label,"supplier_id":po.supplier_id,"supplier_name":current_supplier.name,"supplier_email":current_supplier.email,"supplier_name_snapshot":po.supplier_name_snapshot,"supplier_email_snapshot":po.supplier_email_snapshot,"requester":po.requester.username if po.requester else "System / former user","created_at":format_business_date(po.created_at),"updated_at":format_business_date(po.updated_at),"line":line_payloads[0],"lines":line_payloads,"line_count":len(line_payloads),"progress":progress,"supplier_review":supplier_review,"dispatches":dispatch_rows,"cancellations":cancellation_rows,"cancellation_conversations":cancellation_conversations,"cancellation_summary":_cancellation_summary(po,progress),"pending_cancellation":pending,"can_edit":bool(can_edit),"can_line_adjust":bool(can_edit),"can_qty_adjust":bool(can_edit and module_permissions(current_user, "procurement_purchase_orders").edit),"can_ready_adjust":False,"can_send":bool(can_prepare and not current_version_has_sent_email(po) and po.status!=PO_STATUS_CANCELLED),"show_downstream":bool(supplier_review["downstream_visible"] and any(row["procurement_route"]=="INTERNATIONAL" for row in line_payloads)),"can_dispatch":bool(can_edit and supplier_review["downstream_visible"] and any(row["remaining_dispatch"]>0 for row in line_payloads)),"can_cancel":bool(can_edit and supplier_review["downstream_visible"] and any(row["cancellable_qty"]>0 for row in line_payloads) and po.status!=PO_STATUS_CANCELLED),"send_url":url_for("procurement.send_po",po_id=po.id),"email_url":url_for("procurement.po_email",po_id=po.id),"comments_url":url_for("procurement_comments.get_comments",po_id=po.id),"pdf_url":url_for("procurement.download_po_pdf",po_id=po.id),"direct_cancel_url":url_for("procurement.direct_cancellation",po_id=po.id),"direct_cancel_page_url":url_for("procurement.direct_cancellation_page",po_id=po.id)}

def _po_payload(po: PurchaseOrder, *, can_edit: bool, allow_dispatch_delete: bool = False) -> dict:
    from .factory_status import enrich_internal_status
    from .ready_service import has_stage_eligible_lines
    payload = enrich_internal_status(po, current_user, _build_po_payload(
        po, can_edit=can_edit, allow_dispatch_delete=allow_dispatch_delete))
    payload['can_stage_ready'] = bool(
        not is_sierra_supplier(po.supplier)
        and module_permissions(current_user, 'procurement_open_orders').edit
        and module_permissions(current_user, 'procurement_ready_to_ship').view
        and module_permissions(current_user, 'procurement_ready_stage').edit
        and has_stage_eligible_lines(current_user, po.id))
    payload['ready_stage_url'] = url_for('ready_to_ship.stage_page', po_id=po.id) if payload['can_stage_ready'] else None
    return _enrich_confirmation_payload(po, payload)


def _build_status_payload(po: PurchaseOrder, *, can_request: bool = True) -> dict:
    lines=list(po.lines or []);progress=po_progress(po.id);supplier_review=_supplier_review_payload(po,can_edit=False);line_progress={row["line_id"]:row for row in po_line_progress(po.id)}
    shipments=list(db.session.execute(
        select(Shipment)
        .join(ShipmentLine, ShipmentLine.shipment_id == Shipment.id)
        .where(ShipmentLine.purchase_order_id == po.id)
        .options(
            joinedload(Shipment.dispatch).selectinload(PurchaseOrderDispatch.lines).joinedload(PurchaseOrderDispatchLine.item),
            joinedload(Shipment.dispatch).selectinload(PurchaseOrderDispatch.lines).joinedload(PurchaseOrderDispatchLine.purchase_order),
            selectinload(Shipment.lines).joinedload(ShipmentLine.item),
            selectinload(Shipment.lines).joinedload(ShipmentLine.purchase_order),
            selectinload(Shipment.activities).joinedload(ShipmentActivity.actor),
        ).order_by(Shipment.created_at)
    ).unique().scalars());warehouse_receipt_map=_warehouse_receipt_map([shipment.id for shipment in shipments])
    shipment_rows=[]
    for shipment in shipments:
        # My Orders is a PO view.  A shared DSP/SHP reference remains visible,
        # but its Product and quantity payload is restricted to this PO only.
        dlines=_dispatch_line_payloads(shipment.dispatch,line_progress,purchase_order_id=po.id)
        first=dlines[0] if dlines else {"item_code":"","item_name":""}
        shipment_rows.append({"shipment_ref":shipment.shipment_ref,"dispatch_ref":shipment.dispatch.dispatch_ref,"bl_number":shipment.bl_number,"container_number":shipment.container_number,"purchase_order_line_id":shipment.dispatch.purchase_order_line_id,"item_code":first["item_code"],"item_name":first["item_name"],"quantity":sum(row["quantity"] for row in dlines),"product_count":len(dlines),"lines":dlines,"mode":shipment.transport_mode.title(),"status":shipment.status_label,"status_code":shipment.status,"dispatch_date":shipment.dispatch_date.isoformat() if shipment.dispatch_date else "","etd":shipment.dispatch_date.isoformat() if shipment.dispatch_date else "","etd_display":format_business_date(shipment.dispatch_date),"eta":shipment.expected_arrival_date.isoformat() if shipment.expected_arrival_date else "","actual_port_arrival_date":shipment.actual_port_arrival_date.isoformat() if shipment.actual_port_arrival_date else "","cleared_from_port_date":shipment.cleared_from_port_date.isoformat() if shipment.cleared_from_port_date else "","actual_warehouse_arrival_date":shipment.actual_warehouse_arrival_date.isoformat() if shipment.actual_warehouse_arrival_date else "","next_process":"Warehouse Receipt" if shipment.status in {SHIPMENT_CLEARED_PORT,SHIPMENT_ARRIVED_WAREHOUSE} else "","warehouse_receiving":_warehouse_receiving_payload(shipment,warehouse_receipt_map.get(shipment.id,[]),purchase_order_id=po.id) if shipment.status in {SHIPMENT_CLEARED_PORT,SHIPMENT_ARRIVED_WAREHOUSE,SHIPMENT_RECEIVED_WAREHOUSE} else None,"steps":_shipment_steps(shipment,shipment.activities)})
    from .comments import comments_by_identity
    po_comment_text, line_comment_text = comments_by_identity([po.id], line_ids=[line.id for line in lines])
    line_payloads=[]
    for line in lines:
        lp=line_progress[line.id];line_payloads.append({"id":line.id,"item_code":line.item.item_code,"item_name":line.item.item_name,"nupco_code":line.item.nupco_code,"ordered_qty":int(line.ordered_qty),"supplier_approved_qty":int(lp["approved"]),"supplier_shortfall_qty":int(lp["shortfall"]),"supplier_excess_confirmed_qty":int(lp.get("excess_confirmed",0)),"cancelled_qty":int(lp["cancelled"]),"remaining_ordered_qty":int(lp["remaining_ordered"]),"effective_qty":int(lp["effective"]),"dispatched_qty":int(lp["dispatched"]),"remaining_dispatch":int(lp["remaining_dispatch"]),"cancellable_qty":int(lp["cancellable"])})
    # The requester status view uses the same canonical routing/response fields
    # as Procurement. Previously show_downstream read a missing dictionary key
    # as soon as a response existed, raising HTTP500 for either supplier route.
    response_lines = {
        row.purchase_order_line_id: row
        for row in (po.supplier_response.lines if po.supplier_response else [])
    }
    for payload in line_payloads:
        lp = line_progress[payload["id"]]
        canonical_line = lp["line"]
        answer = response_lines.get(canonical_line.id)
        confirmation = line_confirmation(
            int(lp["remaining_ordered"]), int(lp["recorded_approved"]),
            responded=bool(lp["responded"]),
        )
        payload.update(
            purchase_order_line_id=str(canonical_line.id),
            po_line=canonical_line.line_number,
            item_id=str(canonical_line.item_id),
            procurement_route=canonical_line.procurement_route,
            response_recorded=bool(lp["responded"]),
            confirmed_qty=int(lp["recorded_approved"]) if lp["responded"] else None,
            eta=answer.eta.isoformat() if answer and answer.eta else None,
            remarks=answer.remarks or "" if answer else "",
            waiting_qty=int(lp["waiting"]),
            confirmation_status=confirmation["status"],
            confirmation_status_label=confirmation["status_label"],
        )
    first=line_payloads[0] if line_payloads else {}
    current_supplier = po.supplier
    return {"po_id":po.id,"po_ref":po.po_ref,"planned_etd":po.planned_etd.isoformat() if po.planned_etd else None,"planned_etd_display":format_business_date(po.planned_etd),"requester":po.requester.username if po.requester else "System / former user","item_code":first.get("item_code",""),"item_name":first.get("item_name",""),"supplier_id":po.supplier_id,"manufacturer":current_supplier.name if lines else "","supplier_email":current_supplier.email,"email_status":po.email_status_label,"original_ordered_qty":progress["original_ordered"],"supplier_approved_qty":progress["supplier_approved"],"supplier_shortfall_qty":progress["supplier_shortfall"],"supplier_review":supplier_review,"lines":line_payloads,"line_count":len(line_payloads),"cancelled_qty":progress["cancelled"],"effective_qty":progress["effective"],"dispatched_qty":progress["dispatched"],"remaining_dispatch":progress["remaining_dispatch"],"cancellable_qty":progress["cancellable"],"status":po.status_label,"request_date":format_business_date(po.created_at),"show_downstream":bool(supplier_review["downstream_visible"] and any(row["procurement_route"]=="INTERNATIONAL" for row in line_payloads)),"shipments":shipment_rows,"cancellations":_cancellation_rows(po),"cancellation_conversations":_cancellation_conversations(po,list(line_progress.values())),"cancellation_summary":_cancellation_summary(po,progress),"cancellation_entry_visible":bool(po.status!=PO_STATUS_CANCELLED),"can_request_cancellation":bool(can_request and any(row["cancellable_qty"]>0 for row in line_payloads) and po.status!=PO_STATUS_CANCELLED and not any(req.status==CANCEL_REQUEST_PENDING for req in po.cancellation_requests)),"can_update_po": bool(po.requester_id == current_user.id and module_permissions(current_user, "procurement_my_orders").edit and po.status != PO_STATUS_CANCELLED), "update_po_url": url_for("procurement_update.editor", po_id=po.id), "cancellation_request_url":url_for("procurement.request_cancellation",po_id=po.id),"cancellation_page_url":url_for("procurement.request_cancellation_page",po_id=po.id)}

def _status_payload(po: PurchaseOrder, *, can_request: bool = True) -> dict:
    from .factory_status import enrich_internal_status
    return _enrich_confirmation_payload(po,
        enrich_internal_status(po, current_user, _build_status_payload(po, can_request=can_request)))


@bp.get("/lookup/suppliers")
@login_required
@procurement_view_required
def lookup_suppliers():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify(results=[])
    pattern = f"%{q}%"
    product_counts = (
        select(Item.supplier_id, func.count(Item.id).label("product_count"))
        .where(Item.is_active.is_(True))
        .group_by(Item.supplier_id)
        .subquery()
    )
    rows = db.session.execute(
        select(Supplier.id, Supplier.name, Supplier.email, product_counts.c.product_count)
        .join(product_counts, product_counts.c.supplier_id == Supplier.id)
        .where(
            Supplier.is_active.is_(True),
            or_(Supplier.name.ilike(pattern), Supplier.email.ilike(pattern)),
        )
        .order_by(Supplier.name.asc(), Supplier.id.asc())
        .limit(LOOKUP_LIMIT)
    ).all()
    return jsonify(results=[{
        "supplier_id": row.id, "supplier_id_exact": str(row.id), "supplier_name": row.name, "supplier_email": row.email,
        "product_count": int(row.product_count), "text": row.name,
    } for row in rows])


@bp.get("/lookup/supplier-items")
@login_required
@procurement_view_required
def lookup_supplier_items():
    supplier_id = request.args.get("supplier_id", type=int)
    q = request.args.get("q", "").strip()
    if not supplier_id:
        return jsonify(results=[])
    supplier = db.session.get(Supplier, int(supplier_id))
    if supplier is None or not supplier.is_active:
        return jsonify(results=[], pagination={"page": 1, "pages": 1, "per_page": 10, "total": 0, "has_prev": False, "has_next": False, "page_numbers": [1]})
    stmt = select(Item).where(Item.is_active.is_(True), Item.supplier_id == supplier_id)
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), Item.nupco_code.ilike(pattern), Item.item_name.ilike(pattern)))
    page = paginate(
        stmt.options(joinedload(Item.supplier)).order_by(Item.item_name.asc(), Item.item_code.asc(), Item.id.asc()),
        request.args.get("page", 1), per_page=10, max_per_page=10,
    )
    return jsonify(
        results=[{
            "id": str(row.id), "item_code": row.item_code, "nupco_code": row.nupco_code,
            "item_name": row.item_name, "manufacturer": row.supplier.name, "email": row.supplier.email,
        } for row in page.items],
        pagination={
            "page": page.page, "pages": page.pages, "per_page": page.per_page, "total": page.total,
            "has_prev": page.has_prev, "has_next": page.has_next, "page_numbers": page.page_numbers,
        },
    )


@bp.get("/lookup/items")
@login_required
def lookup_items():
    q = request.args.get("q", "").strip()
    stmt = select(Item).options(joinedload(Item.supplier)).where(Item.is_active.is_(True))
    if q:
        pattern = f"%{q}%"
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), Item.item_name.ilike(pattern)))
    rows = list(db.session.execute(stmt.order_by(Item.item_code.asc()).limit(LOOKUP_LIMIT)).scalars())
    return jsonify(results=[{
        "id": row.id, "text": row.item_code, "item_code": row.item_code, "item_name": row.item_name,
        "manufacturer": row.supplier.name if row.supplier else row.manufacturer,
        "email": row.supplier.email if row.supplier else (row.email or ""),
    } for row in rows])

@bp.get("/")
@login_required
def procurement_home():
    candidates = (
        ("procurement_my_orders", "procurement.my_orders"),
        ("procurement_create_po", "procurement.new_order_request"),
        ("procurement_pending_orders", "procurement.pending_orders"),
        ("procurement_open_orders", "procurement.open_orders"),
        ("procurement_shortfall_orders", "procurement.shortfall_orders"),
        ("procurement_upcoming_shipments", "shipments.upcoming_shipments"),
        ("procurement_purchase_orders", "procurement.purchase_orders"),
    )
    for permission_key, endpoint in candidates:
        if module_permissions(current_user, permission_key).view:
            return redirect(url_for(endpoint))
    abort(403)


@bp.get("/new-order-request")
@login_required
@procurement_view_required
def new_order_request():
    if request.args.get("template") == "factory-lines":
        from .factory_lines import template
        return template()
    # Phase 2: Create PO is creation-only. Complete/history views live under the
    # centralized Purchase Orders page and are never appended below this wizard.
    return render_template(
        "procurement/new_order_request.html",
        procurement_permissions=module_permissions(current_user, "procurement_create_po"),
    )


@bp.post("/new-order-request/preview")
@login_required
@procurement_edit_required
def prepare_order_preview():
    if not request.is_json and request.form.get("action") == "factory_lines":
        if not module_permissions(current_user, "procurement_create_po").edit:
            abort(403)
        from .factory_lines import preview
        return preview(request.files.get("file"),request.form.get("supplier_id",type=int))
    payload = request.get_json(silent=True) if request.is_json else request.form
    try:
        if payload is None or not hasattr(payload, "get"):
            raise ProcurementValidationError("Submit a valid Purchase Order request.")
        if any(payload.get(key) not in (None, "") for key in ("po_ref", "po_number", "purchase_order_number")):
            raise ProcurementValidationError("New Healthcare PO numbers are system generated.")
        po = prepare_purchase_order(
            requester_id=current_user.id, actor_id=current_user.id,
            supplier_id=payload.get("supplier_id"), supplier_name=payload.get("supplier_name"), supplier_email=payload.get("supplier_email"),
            lines=payload.get("lines"), planned_etd=payload.get("planned_etd"),
            po_numbering_mode=payload.get("po_numbering_mode"),
            manual_po_number=payload.get("manual_po_number"), request_key=payload.get("request_key"),
        )
        if request.is_json or request.accept_mimetypes.best == "application/json":
            return jsonify(
                ok=True,
                message=f"Purchase Order {po.po_ref} created as Draft / Not Sent.",
                po_id=str(po.id),
                po_ref=po.po_ref,
                po_numbering_mode=po.po_numbering_mode,
                replayed=bool(getattr(po, "_creation_replayed", False)),
                supplier_name=po.supplier.name,
                product_count=len(po.lines),
                planned_etd=po.planned_etd.isoformat() if po.planned_etd else None,
                planned_etd_display=format_business_date(po.planned_etd),
            )
        flash(f"Purchase Order {po.po_ref} created as Draft / Not Sent.", "success")
        return redirect(url_for("procurement.new_order_request"))
    except ProcurementValidationError as exc:
        if request.is_json or request.accept_mimetypes.best == "application/json":
            return jsonify(ok=False, message=str(exc)), getattr(exc, "http_status", 400)
        flash(str(exc), "error")
        return redirect(url_for("procurement.new_order_request"))


@bp.get("/purchase-orders/<int:po_id>/pdf")
@login_required
@procurement_view_required
def download_po_pdf(po_id: int):
    try:
        pdf = generate_purchase_order_pdf(po_id)
    except PurchaseOrderPdfError as exc:
        if "not found" in str(exc).lower():
            abort(404)
        flash(str(exc), "error")
        return redirect(url_for("procurement.purchase_orders"))
    response = send_file(
        BytesIO(pdf.content),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=pdf.filename,
        max_age=0,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


def _po_email_workspace_context(po_id: int, *, submitted: dict | None = None, error: str | None = None) -> dict:
    """Build the one dedicated PO email workspace from current persisted data."""
    po = load_purchase_order_document(po_id)
    if po is None:
        abort(404)
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_service import current_sender
    _erp_sender = current_sender()
    try:
        supplier_order = current_supplier_order_snapshot(po.id, purchase_order=po)
        content = po_email_content(
            po,
            sender_name=(_erp_sender.display_name if _erp_sender else "APEX GEN2 ERP"),
            sender_email=(_erp_sender.sender_email if _erp_sender else None),
            supplier_order=supplier_order,
        )
    except (ProcurementValidationError, ValueError) as exc:
        supplier_order = current_supplier_order_snapshot(po.id, purchase_order=po)
        content = {
            "to": "",
            "subject": f"Purchase Order {po.po_ref}",
            "text": "",
            "supplier_name": po.supplier.name if po.supplier else (po.supplier_name_snapshot or "—"),
            "po_date": format_business_date(po.created_at),
            "product_count": int(supplier_order.product_count),
            "current_supplier_qty": int(supplier_order.active_qty),
            "supplier_order_state_token": supplier_order.state_token,
        }
        error = error or str(exc)

    submitted = submitted or {}
    current_recipient = str(content.get("to") or "")
    # Supplier Master is authoritative. A failed send re-renders with the latest
    # current Supplier email instead of preserving a client-side override.
    recipient_value = current_recipient

    subject_value = str(submitted.get("subject") or content.get("subject") or "")
    body_value = str(submitted.get("email_body") if "email_body" in submitted else content.get("text") or "")
    official_pdf_included = _form_bool(submitted.get("include_official_pdf"), default=True)
    from SIERRA_HEALTHCARE.app.modules.procurement.email_workflow import can_manage_po_email, current_document_version, current_version_is_issued, current_version_has_sent_email, current_email_is_blocked
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderEmailAttempt
    email_can_edit = can_manage_po_email(current_user)
    document_version = current_document_version(po)
    version_issued = current_version_is_issued(po)
    version_email_sent = current_version_has_sent_email(po)
    from SIERRA_HEALTHCARE.app.modules.email_connections.erp_service import sender_status
    email_sender, sender_error = sender_status()
    email_connection = None  # Personal connection is deliberately irrelevant here.
    email_connected = not bool(sender_error)
    has_active_quantity = bool(supplier_order.has_active_quantity)
    can_prepare = bool(email_can_edit and po.status != PO_STATUS_CANCELLED and has_active_quantity and not version_issued)
    active_email = current_email_is_blocked(po.id, document_version)
    can_place = bool(can_prepare and not version_email_sent and active_email is None)
    can_send = bool(can_place and email_connected)
    email_connection_required = False  # ERP transport is optional; external preparation remains available.
    if not has_active_quantity:
        blocked_message = "PO has been cancelled and has no active quantity to send."
    elif version_issued:
        blocked_message = "This PO version is already placed. Amend PO is available under Purchase Orders."
    elif version_email_sent:
        blocked_message = "A send is already recorded for this document version. Email/PDF preparation remains available for reference."
    elif po.status == PO_STATUS_CANCELLED:
        blocked_message = "This Purchase Order is cancelled and cannot be sent."
    elif not email_can_edit:
        blocked_message = "You have view-only access to this Purchase Order workspace and cannot send this Purchase Order."
    elif active_email is not None:
        blocked_message = "An ERP email is already queued, submitted, or awaiting reconciliation. Resolve that result before recording another send."
    else:
        blocked_message = ""

    history = list(db.session.execute(select(PurchaseOrderEmailAttempt).where(
        PurchaseOrderEmailAttempt.purchase_order_id == po.id).order_by(
        PurchaseOrderEmailAttempt.created_at.desc(), PurchaseOrderEmailAttempt.id.desc()).limit(10)).scalars())

    return {
        "po": po,
        "content": content,
        "supplier_order": supplier_order,
        "recipient_value": recipient_value,
        "subject_value": subject_value,
        "body_value": body_value,
        "can_send": can_send,
        "can_prepare": can_prepare,
        "can_place": can_place,
        "document_version": document_version,
        "version_issued": version_issued,
        "external_email_history": history,
        "embedded": request.args.get("embedded") == "1",
        "erp_sender_error": sender_error,
        "blocked_message": blocked_message,
        "email_connection": email_connection,
        "email_connected": email_connected,
        "email_connection_required": email_connection_required,
        "email_sender": email_sender,
        "cc_value": str(submitted.get("cc_recipients") or ""),
        "send_request_key": str(submitted.get("send_request_key") or __import__('uuid').uuid4()),
        "external_request_key": str(submitted.get("external_request_key") or __import__('uuid').uuid4()),
        "connect_email_url": url_for("notifications.email_delivery_admin") if current_user.is_admin else None,
        "error": error,
        "attachment_filename": purchase_order_pdf_filename(po.po_ref),
        "official_pdf_included": official_pdf_included,
        "back_url": url_for("procurement.pending_orders", open=po.id),
    }


@bp.get("/purchase-orders/<int:po_id>/email")
@login_required
@procurement_view_required
def po_email(po_id: int):
    return render_template("procurement/email_preview.html", **_po_email_workspace_context(po_id))


@bp.get("/purchase-orders/<int:po_id>/email-preview")
@login_required
@procurement_view_required
def email_preview(po_id: int):
    """Legacy URL compatibility; the dedicated PO Email page is the only workspace."""
    return redirect(url_for("procurement.po_email", po_id=po_id))


@bp.post("/purchase-orders/<int:po_id>/place-order")
@login_required
def place_order(po_id: int):
    from SIERRA_HEALTHCARE.app.modules.procurement.placement import place_without_email
    from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
    data = request.get_json(silent=True) or {}
    try:
        po, replayed = place_without_email(po_id=po_id, actor_id=current_user.id, state_token=data.get("state_token"))
        return jsonify(ok=True, replayed=replayed, po_id=str(po.id), po_ref=po.po_ref,
            message="Purchase Order was already placed." if replayed else "Purchase Order placed internally; its PDF is available to Factory.")
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/purchase-orders/<int:po_id>/send")
@login_required
@procurement_edit_required
def send_po(po_id: int):
    payload = (request.get_json(silent=True) or {}) if request.is_json else request.form
    try:
        supporting_attachments = [] if request.is_json else _validated_po_supporting_attachments(request.files.getlist("attachments"))
        include_official_pdf = _form_bool(payload.get("include_official_pdf"), default=True)
        po, attempt = send_purchase_order_email(
            po_id=po_id,
            actor_id=current_user.id,
            recipient_override=payload.get("recipient_email"),
            subject_override=payload.get("subject"),
            body_override=payload.get("email_body"),
            loaded_state_token=payload.get("loaded_state_token"),
            loaded_recipient_email=payload.get("loaded_recipient_email"),
            supporting_attachments=supporting_attachments,
            include_official_pdf=include_official_pdf,
            cc_recipients=payload.get("cc_recipients"),
            send_request_key=payload.get("send_request_key"),
            loaded_document_version=payload.get("loaded_document_version"),
        )
        supporting_count = len(supporting_attachments)
        if include_official_pdf and supporting_count:
            attachment_phrase = f"the official PDF plus {supporting_count} supporting attachment(s)"
        elif include_official_pdf:
            attachment_phrase = "the official PDF attached"
        elif supporting_count:
            attachment_phrase = f"{supporting_count} supporting attachment(s)"
        else:
            attachment_phrase = "no attachments"
        version = int(getattr(attempt, 'document_version', None) or 1)
        message = f"Purchase Order {po.po_ref}, document version {version}, submitted through the ERP sender with {attachment_phrase}. Provider acceptance is recorded; recipient delivery is not yet independently confirmed."
        if request.accept_mimetypes.best == "application/json" or request.is_json:
            return jsonify(ok=True, message=message, po_ref=po.po_ref, email_status=attempt.status, delivery_mode=attempt.delivery_mode, redirect_url=url_for("procurement.pending_orders", open=po.id))
        flash(message, "success")
        return redirect(url_for("procurement.pending_orders", open=po.id))
    except ProcurementValidationError as exc:
        if request.accept_mimetypes.best == "application/json" or request.is_json:
            return jsonify(ok=False, message=str(exc)), 400
        # Keep the professional Email workspace open and preserve explicit edits
        # after email-provider/validation failure. Current PO/Supplier data is re-fetched by
        # the context builder before rendering.
        return render_template(
            "procurement/email_preview.html",
            **_po_email_workspace_context(po_id, submitted=dict(request.form), error=str(exc)),
        ), 400


@bp.post("/purchase-orders/<int:po_id>/supplier-confirmations")
@login_required
@procurement_edit_required
def confirm_supplier_quantities_action(po_id: int):
    from .confirmation_service import confirm_supplier_quantities
    payload=request.get_json(silent=True)
    if not isinstance(payload,dict):
        return jsonify(ok=False,message="A valid confirmation form is required."),400
    try:
        result=confirm_supplier_quantities(po_id=po_id,actor_id=int(current_user.id),
            confirmations=payload.get("confirmations"),request_key=payload.get("request_key"),
            supplier_reference=payload.get("supplier_reference"),etd=payload.get("etd"),remarks=payload.get("remarks"))
        po=db.session.execute(po_statement_by_id(po_id).execution_options(populate_existing=True)).scalar_one()
        # A replay may occur after this PO has been dispatched or cancelled.
        # Return the real queue membership, never recreate/mislabel an open order.
        canonical_state = _confirmation_queue_state(po)
        open_eligible = canonical_state["open_eligible"]
        message=("This response was already saved; no duplicate response was created." if result.replayed
            else "Selected supplier responses saved." + (" Remaining lines are available in Pending Orders." if canonical_state["pending_eligible"]
                else " All required supplier responses are resolved."))
        return jsonify(ok=True,replayed=result.replayed,event_id=str(result.event.id),warnings=list(result.warnings),
            message=message,po=_po_payload(po,can_edit=True),
            canonical_state=canonical_state)
    except PermissionError as exc:
        return jsonify(ok=False,message=str(exc)),403
    except ConfirmationConflictError as exc:
        return jsonify(ok=False,message=str(exc),conflict=True),409
    except ConfirmationValidationError as exc:
        return jsonify(ok=False,message=str(exc)),400


@bp.get("/purchase-orders/<int:po_id>/supplier-confirmation-history")
@login_required
@procurement_view_required
def supplier_confirmation_history(po_id: int):
    from .confirmation_service import confirmation_history
    if db.session.get(PurchaseOrder,po_id) is None:abort(404)
    from .confirmation_models import SupplierConfirmationEvent
    total=int(db.session.scalar(select(func.count()).select_from(SupplierConfirmationEvent).where(SupplierConfirmationEvent.purchase_order_id==po_id)) or 0)
    pages=max(1,(total+9)//10)
    page=max(1,request.args.get("page",1,type=int) or 1)
    if page>pages:page=1
    rows=confirmation_history(po_id,page=page,per_page=10)
    data=[]
    for row in rows[:10]:
        data.append({"id":str(row.id),"actor":row.actor.username if row.actor else "Former user",
            "timestamp":format_business_datetime(row.created_at),"remarks":row.remarks or "",
            "status":row.status,"response_mode":row.response_mode,"supplier_reference":row.supplier_reference,
            "lines":[{"purchase_order_line_id":str(line.purchase_order_line_id),
                "previous_qty":str(line.previous_qty),"added_qty":str(line.added_qty),"current_qty":str(line.current_qty),
                "ordered_qty":str(line.ordered_qty),"waiting_qty":str(line.waiting_qty),"shortfall_qty":str(line.shortfall_qty),
                "previous_eta":line.previous_eta.isoformat() if line.previous_eta else None,
                "current_eta":line.current_eta.isoformat() if line.current_eta else None} for line in row.lines]})
    response=jsonify(ok=True,events=data,page=page,pages=pages,total=total,has_next=page<pages,has_prev=page>1)
    response.headers["Cache-Control"]="no-store"
    return response


@bp.post("/purchase-orders/<int:po_id>/supplier-response")
@login_required
@procurement_edit_required
def save_supplier_response(po_id: int):
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(ok=False, message="A valid supplier response form is required."), 400
    try:
        response = record_supplier_response(
            po_id=po_id,
            actor_id=current_user.id,
            approvals=payload.get("approvals"),
            approved_qty=payload.get("approved_qty"),
            supplier_reference=payload.get("supplier_reference"),
            etd=payload.get("etd"),
            remarks=payload.get("remarks"),
            edit_reason=payload.get("edit_reason"),
            request_key=payload.get("request_key"),
        )
        # record_supplier_response commits confirmation, SFL updates and the
        # system-derived PO status atomically. Reload once after COMMIT and return
        # the canonical queue/state so the browser can reconcile immediately.
        po = db.session.execute(po_statement_by_id(po_id)).scalar_one()
        canonical_state = _confirmation_queue_state(po)
        transition_message = "Supplier response saved." + (
            " Remaining lines are available in Pending Orders." if canonical_state["pending_eligible"] else " All required supplier responses are resolved.")
        return jsonify(
            ok=True,
            message=transition_message,
            response_ref=response.response_ref,
            replayed=bool(getattr(response, "_confirmation_replayed", False)),
            warnings=list(getattr(response, "_confirmation_warnings", ())),
            po=_po_payload(po, can_edit=True),
            canonical_state=canonical_state,
        )
    except PermissionError as exc:
        return jsonify(ok=False, message=str(exc)), 403
    except ConfirmationConflictError as exc:
        return jsonify(ok=False, message=str(exc), conflict=True), 409
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except ConfirmationValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/purchase-orders/<int:po_id>/retry-email")
@login_required
@procurement_edit_required
def retry_po_email(po_id: int):
    try:
        po, attempt = send_purchase_order_email(po_id=po_id, actor_id=current_user.id)
        return jsonify(ok=True, message="PO emailed successfully with the official PDF attached.", po_ref=po.po_ref, email_status=attempt.status, delivery_mode=attempt.delivery_mode)
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


def _po_list_aggregate_map(pos: list[PurchaseOrder]) -> dict[int, dict[str, int]]:
    """One page-scoped PostgreSQL aggregate for Product Count and list Total Quantity."""
    statement = purchase_order_list_aggregates_statement([po.id for po in pos])
    if statement is None:
        return {}
    return {
        int(row.purchase_order_id): {
            "product_count": int(row.product_count or 0),
            "ordered_qty": int(row.ordered_qty or 0),
            "effective_order_qty": int(row.effective_order_qty or 0),
            "confirmed_qty": int(row.confirmed_qty or 0),
            "display_confirmed_qty": int(row.display_confirmed_qty) if row.display_confirmed_qty is not None else None,
            "display_confirmed_qty_exact": str(row.display_confirmed_qty) if row.display_confirmed_qty is not None else None,
            "responded_lines": int(row.responded_lines or 0),
            "operational_qty": int(row.operational_qty or 0),
        }
        for row in db.session.execute(statement).all()
    }


def _po_product_count_map(pos: list[PurchaseOrder]) -> dict[int, int]:
    """Compatibility helper for callers that only need Product Count."""
    return {po_id: row["product_count"] for po_id, row in _po_list_aggregate_map(pos).items()}


def _open_order_status_label(po: PurchaseOrder, confirmation=None) -> str:
    """Do not replace cancellation/shipment lifecycle labels with confirmation."""
    if po.status in {"OPEN", "SUPPLIER_CONFIRMED", "SUPPLIER_PARTIALLY_CONFIRMED", "SUPPLIER_SHORTFALL", "SUPPLIER_NOT_CONFIRMED", "WAITING_SUPPLIER_REVIEW"}:
        if confirmation is not None:
            return confirmation["status_label"]
        if po.supplier_response is not None:
            return po.supplier_response.status_label
    return po.status_label


def _optional_bigint_argument(name):
    """Ignore malformed notification filters before binding PostgreSQL BIGINT."""
    raw = request.args.get(name, "")
    if not raw or len(raw) > 19 or not raw.isascii() or not raw.isdecimal():
        return None
    value = int(raw)
    return value if 0 < value <= 9223372036854775807 else None


def _render_po_workspace(*, statement, page_mode: str, title: str, description: str, show_po_table: bool = True, show_shortfalls: bool = False, multi_dispatch_enabled: bool = False):
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import procurement_facets
        return procurement_facets(current_user, mode=page_mode)
    q = request.args.get("q", "").strip()
    page = request.args.get("page", 1, type=int)
    from .open_progress import STATUS_LABELS as OPEN_PROGRESS_STATUSES
    status_filter = _filter_value("status", tuple(OPEN_PROGRESS_STATUSES) if page_mode == "open" else CONFIRMATION_FILTER_STATUSES if page_mode == "pending" else PO_FILTER_STATUSES)
    supplier_filter = request.args.get("supplier", "").strip()
    sort_filter = request.args.get("sort", "").strip().lower()
    if sort_filter not in {"newest", "oldest"}:
        sort_filter = ""
    if show_po_table:
        if page_mode == "all":
            stmt = statement(q, status=status_filter, supplier=supplier_filter, include_details=False)
        else:
            stmt = statement(q, status=status_filter, supplier=supplier_filter, sort=sort_filter, include_details=False)
        open_id = _optional_bigint_argument("open")
        if open_id:
            stmt = stmt.where(PurchaseOrder.id == open_id)
            page = 1
        po_page = paginate(stmt, page=page)
    else:
        po_page = None

    shortfall_q = request.args.get("shortfall_q", "").strip()
    shortfall_status = request.args.get("shortfall_status", "OPEN").strip().upper()
    if shortfall_status not in {"OPEN", "REORDERED", "CLOSED", ""}:
        shortfall_status = "OPEN"
    shortfall_page = None
    if show_shortfalls:
        shortfall_id = _optional_bigint_argument("open_shortfall")
        shortfall_number = request.args.get("shortfall_page", 1, type=int)
        if shortfall_id:
            shortfall_q, shortfall_status, shortfall_number = "", "", 1
        shortfall_stmt = purchase_order_shortfalls_statement(shortfall_q, status=shortfall_status)
        if shortfall_id:
            shortfall_stmt = shortfall_stmt.where(PurchaseOrderShortfall.id == shortfall_id)
        shortfall_page = paginate(shortfall_stmt, page=shortfall_number)

    from .open_order_view import open_order_totals, operational_label
    from SIERRA_HEALTHCARE.app.core.side_cards import configuration, definition
    card_key = {'all':'procurement.purchase_orders','pending':'procurement.pending_orders','open':'procurement.open_orders'}.get(page_mode)
    fields = set(configuration(current_user, definition(current_user, card_key))['fields']) if card_key else set()
    progress_needed = page_mode == 'open' or bool(fields & {'under_production_qty','ready_qty','in_transit_qty','received_qty','remaining_qty'})
    operational_totals = open_order_totals(po.id for po in po_page.items) if progress_needed and po_page else {}
    po_summaries = {}
    if po_page is not None:
        from .queries import pending_cancellation_po_ids
        pending_cancellations = pending_cancellation_po_ids(po.id for po in po_page.items)
        page_aggregates = _po_list_aggregate_map(po_page.items)
        confirmation_summaries = confirmation_summary_map(po.id for po in po_page.items)
        lifecycle = current_po_statuses(po.id for po in po_page.items)
        factory_states = factory_progress.card_states(po.id for po in po_page.items) if page_mode=='open' else {}
        for po in po_page.items:
            aggregate = page_aggregates.get(int(po.id), {})
            product_count = int(aggregate.get("product_count", 0))
            if page_mode == "open" and po.supplier_response is not None:
                po_summaries[po.id] = {
                    "operational_qty": int(aggregate.get("operational_qty", 0)),
                    "effective_order_qty": int(aggregate.get("effective_order_qty", 0)),
                    "product_count": product_count,
                    "open_status": _open_order_status_label(po, confirmation_summaries.get(int(po.id))),
                    "confirmation": confirmation_summaries.get(int(po.id), {}),
                    "cancellation_pending": po.id in pending_cancellations,
                }
            else:
                po_summaries[po.id] = {
                    "product_count": product_count,
                    "ordered_qty": int(aggregate.get("ordered_qty", 0)),
                    "confirmed_qty": int(aggregate.get("confirmed_qty", 0)),
                    "display_status":_open_order_status_label(po,confirmation_summaries.get(int(po.id))) if po.supplier_response is not None else po.status_label,
                    "cancellation_pending": po.id in pending_cancellations,
                }
            state = lifecycle.get(int(po.id), {})
            po_summaries[po.id].update(display_status=state.get("status_label", po.status_label),
                open_status=state.get("status_label", po.status_label), status_code=state.get("status", po.status),
                is_sierra_local=is_sierra_supplier(po.supplier),
                display_confirmed_qty=aggregate.get("display_confirmed_qty"),
                display_confirmed_qty_exact=aggregate.get("display_confirmed_qty_exact"))
            progress_values = operational_totals.get(int(po.id), {})
            po_summaries[po.id]['card_values'] = {
                'confirmed_qty': aggregate.get('display_confirmed_qty_exact'),
                **{field: str(progress_values.get(source, 0)) for field, source in (
                    ('under_production_qty', 'under_production'), ('ready_qty', 'ready'),
                    ('in_transit_qty', 'in_transit'), ('received_qty', 'received'), ('remaining_qty', 'remaining'))},
            }
            confirmation = confirmation_summaries.get(int(po.id), {})
            po_summaries[po.id]["confirmation"] = confirmation
            if page_mode == "pending":
                po_summaries[po.id].update(display_status=confirmation.get("status_label", po.status_label),
                    status_code=confirmation.get("status", po.status))
            if page_mode == 'open':
                po_summaries[po.id]['open_operational'] = operational_totals.get(int(po.id), {})
                progress = operational_totals.get(int(po.id), {})
                po_summaries[po.id]['open_status'] = progress.get('status_label', operational_label(state))
                po_summaries[po.id]['status_code'] = progress.get('status', state.get('status', po.status))
                po_summaries[po.id]['total_product_count'] = product_count
                factory = factory_states.get(po.id)
                if factory:
                    # An original factory PO also includes its unanswered lines.
                    po_summaries[po.id].update(factory_progress=True, open_status=factory['label'],
                        status_code=factory['status'])
                    po_summaries[po.id]['card_values']['under_production_qty'] = factory['started']
                else:
                    po_summaries[po.id]['product_count'] = int(progress.get('line_count', 0))
            if is_sierra_supplier(po.supplier):
                po_summaries[po.id]['ordered_qty'] = int(aggregate.get("effective_order_qty", 0))

    permission_key = {
        "pending": "procurement_pending_orders",
        "open": "procurement_open_orders",
        "shortfall": "procurement_shortfall_orders",
        "all": "procurement_purchase_orders",
    }.get(page_mode, "procurement_purchase_orders")
    permissions = module_permissions(current_user, permission_key)
    return render_template(
        "procurement/purchase_orders.html",
        po_page=po_page, shortfall_page=shortfall_page, po_summaries=po_summaries,
        q=q, status_filter=status_filter, status_options=OPEN_PROGRESS_STATUSES if page_mode == "open" else CURRENT_STATUS_LABELS, supplier_filter=supplier_filter, sort_filter=sort_filter,
        shortfall_q=shortfall_q, shortfall_status=shortfall_status,
        procurement_permissions=permissions,
        page_mode=page_mode, workspace_title=title, workspace_description=description,
        show_po_table=show_po_table, show_shortfalls=show_shortfalls,
        multi_dispatch_enabled=False,
        ready_can_stage=bool(module_permissions(current_user, "procurement_open_orders").edit and module_permissions(current_user, "procurement_ready_to_ship").view and module_permissions(current_user, "procurement_ready_stage").edit),
        workspace_endpoint={"pending":"procurement.pending_orders","open":"procurement.open_orders","shortfall":"procurement.shortfall_orders","all":"procurement.purchase_orders"}.get(page_mode,"procurement.purchase_orders"),
    )



@bp.get("/my-orders")
@login_required
def my_orders():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import my_procurement_facets
        return my_procurement_facets(current_user)
    """Requester/account-specific PO history from the centralized PO dataset."""
    q = request.args.get("q", "").strip()
    page = request.args.get("page", 1, type=int)
    status_filter = _filter_value("status", PO_FILTER_STATUSES)
    cancellation_filter = _filter_value("cancellation", PO_CANCELLATION_FILTERS)
    stmt = accessible_requester_orders_statement(current_user, q, status=status_filter, cancellation=cancellation_filter, summary_only=True)
    open_id = _optional_bigint_argument("open")
    if open_id:
        return redirect(url_for("procurement.my_order_details", po_id=open_id))
    factory_filter = request.args.get('factory','')
    if factory_filter:
        from ...core.timezone import business_today
        fp = factory_progress.Progress
        today = business_today()
        condition = {'pending':fp.pending, 'active':~fp.complete, 'completed':fp.complete,
            'risk':fp.shortage | (fp.next_date < today), 'upcoming':fp.next_date >= today}.get(factory_filter)
        if condition is not None:
            stmt = stmt.where(PurchaseOrder.id.in_(select(fp.po_id).where(condition)))
    po_page = paginate(stmt, page=page, per_page=10)
    summaries = {}
    page_aggregates = _po_list_aggregate_map(po_page.items)
    lifecycle = current_po_statuses(po.id for po in po_page.items)
    from .queries import pending_cancellation_po_ids
    pending_cancellations = pending_cancellation_po_ids(po.id for po in po_page.items)
    for po in po_page.items:
        aggregate = page_aggregates.get(int(po.id), {})
        # Preserve My Orders' existing quantity basis: operational confirmed qty
        # after Supplier response, otherwise the original ordered qty.
        total_qty = (
            int(aggregate.get("operational_qty", 0))
            if po.supplier_response
            else int(aggregate.get("ordered_qty", 0))
        )
        if is_sierra_supplier(po.supplier):
            total_qty = int(aggregate.get("effective_order_qty", 0))
        summaries[po.id] = {
            "display_status": lifecycle.get(int(po.id), {}).get("status_label", po.status_label),
            "product_count": int(aggregate.get("product_count", 0)),
            "qty": total_qty,
            "cancellation_pending": po.id in pending_cancellations,
        }
    return render_template(
        "procurement/my_orders.html",
        po_page=po_page,
        summaries=summaries,
        q=q,
        status_filter=status_filter,
        status_options=CURRENT_STATUS_LABELS,
        cancellation_filter=cancellation_filter,
        cancellation_options=CANCEL_STATE_LABELS,
    )


@bp.get("/my-orders/export.xlsx")
@login_required
def export_order_requests():
    """Read-only export using the same hierarchy as Procurement Order Request."""
    from .reporting_order_requests import order_request_workbook
    if not current_user.is_active or current_user.access_status != "ACTIVE":
        abort(403)
    output = order_request_workbook(current_user, request.args.get("q", "").strip(),
        status=_filter_value("status", PO_FILTER_STATUSES),
        cancellation=_filter_value("cancellation", PO_CANCELLATION_FILTERS))
    response = send_file(output, as_attachment=True,
        download_name=excel_report_filename("Procurement_Order_Requests"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/my-orders/<int:po_id>/view")
@login_required
def my_order_details(po_id: int):
    # Reuse the exact existing requester/hierarchy authorization and status data.
    response = order_status(po_id)
    customer_panel = factory_progress.panel(db.session.get(PurchaseOrder,po_id),'full')
    return render_template("procurement/order_request_details.html", status=response.get_json()["status"],
        customer_panel=customer_panel,
        factory_history_title=factory_progress.labels(current_user)['ft']('Order details and history') if customer_panel else '')


@bp.post("/my-orders/<int:po_id>/factory-decision")
@login_required
def factory_decision(po_id: int):
    return factory_progress.decision(po_id)


@bp.post("/my-orders/<int:po_id>/factory-language")
@login_required
def factory_language(po_id):
    from ..home.ui_preferences import save_preference
    if not 0 < po_id < 2**63:
        abort(404)
    po = db.session.get(PurchaseOrder,po_id)
    if not po or not can_access_order_request(current_user,po) or not module_permissions(current_user,'procurement_my_orders').view:
        abort(403)
    lang = request.form.get('language')
    if lang not in ('ar','en'):
        abort(400)
    save_preference(current_user,'customer_factory_language', lang)
    db.session.commit()
    if request.accept_mimetypes.best == 'application/json':
        g.factory_arabic = lang == 'ar'
        return jsonify(ok=True, html=factory_progress.panel(po, 'full'))
    return redirect(url_for('procurement.my_order_details',po_id=po_id,_anchor=f'factory-full-{po_id}'))


@bp.get("/my-orders/manufacturing.xlsx")
@login_required
def factory_export():
    if not module_permissions(current_user,"procurement_my_orders").view:
        abort(403)
    return factory_progress.export(current_user)


@bp.get("/my-orders/<int:po_id>/preview")
@login_required
def my_order_preview(po_id: int):
    if not 0 < po_id <= 9223372036854775807:
        abort(404)
    po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id).options(
        joinedload(PurchaseOrder.supplier), joinedload(PurchaseOrder.supplier_response),
        selectinload(PurchaseOrder.lines).joinedload(PurchaseOrderLine.item))).scalar_one_or_none()
    if po is None:
        abort(404)
    if not can_access_order_request(current_user, po):
        abort(403)
    from .request_preview import order_request_preview
    payload = order_request_preview(po)
    payload['factory_html'] = factory_progress.panel(po)
    response = jsonify(ok=True, status=payload)
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.get("/my-orders/<int:po_id>/request-cancellation")
@login_required
def request_cancellation_page(po_id: int):
    from uuid import uuid4
    from SIERRA_HEALTHCARE.app.modules.procurement.sierra_cancellation import cancellation_token
    if not 0 < po_id <= 9223372036854775807:
        abort(404)
    po = db.session.execute(po_statement_by_id(po_id).where(PurchaseOrder.requester_id == current_user.id)).scalar_one_or_none()
    if po is None:
        abort(404)
    if po.requester_id != current_user.id:
        abort(403)
    status = _status_payload(po, can_request=True)
    if not status["can_request_cancellation"]:
        flash("This Purchase Order currently has no quantity eligible for cancellation.", "warning")
        return redirect(url_for("procurement.my_orders", open=po.id))
    eligible_lines = [row for row in status["lines"] if int(row["cancellable_qty"]) > 0]
    return render_template(
        "procurement/request_cancellation.html",
        po=po,
        status=status,
        eligible_lines=eligible_lines,
        cancellation_token=cancellation_token(po, current_user.id),
        cancellation_request_key=uuid4().hex,
    )

@bp.get("/pending-orders")
@login_required
@procurement_view_required
def pending_orders():
    return _render_po_workspace(
        statement=pending_purchase_orders_statement, page_mode="pending", title="Pending Orders",
        description="Purchase Orders with lines awaiting supplier confirmation or a required purchaser decision.",
    )


@bp.get("/open-orders")
@login_required
@procurement_view_required
def open_orders():
    return _render_po_workspace(
        statement=open_purchase_orders_statement, page_mode="open", title="Open Orders",
        description="Confirmed PO lines with remaining dispatch or receiving work. Unresolved lines remain in Pending Orders.",
        multi_dispatch_enabled=False,
    )


def _require_confirmation_diagnostic_access():
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != "healthcare" or not any(module_permissions(current_user, key).view
        for key in ("procurement_pending_orders", "procurement_purchase_orders")):
        abort(403)


@bp.get("/supplier-confirmation-diagnostic")
@login_required
@procurement_view_required
def supplier_confirmation_diagnostic():
    _require_confirmation_diagnostic_access()
    from .confirmation_diagnostic import diagnostic_orders, diagnostic_rows
    page = max(1, request.args.get("page", 1, type=int) or 1)
    query = diagnostic_orders(request.args.get("q", ""), request.args.get("supplier", ""))
    total = int(db.session.scalar(select(func.count()).select_from(query.with_only_columns(PurchaseOrder.id).order_by(None).subquery())) or 0)
    orders = list(db.session.scalars(query.offset((page - 1) * 50).limit(50)))
    rows = diagnostic_rows(orders)
    response = jsonify(ok=True, read_only=True, workspace="healthcare", page=page,
        per_page=50, total_orders=total, has_next=page * 50 < total, lines=rows,
        explanation="Queue visibility is corrected from canonical line evidence. This diagnostic does not update historical records.")
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/supplier-confirmation-diagnostic.xlsx")
@login_required
@procurement_view_required
def supplier_confirmation_diagnostic_excel():
    _require_confirmation_diagnostic_access()
    from .confirmation_diagnostic import DIAGNOSTIC_COLUMNS, diagnostic_export_rows
    search, supplier = request.args.get("q", "").strip(), request.args.get("supplier", "").strip()
    output = xlsx_response_bytes([label for _, label in DIAGNOSTIC_COLUMNS], diagnostic_export_rows(search, supplier),
        report_name="Supplier Confirmation Diagnostic", sheet_name="Confirmation Diagnostic",
        filters={"Workspace": "Sierra Healthcare", "Mode": "Read only — no business data changes", "Search": search or None, "Supplier": supplier or None},
        text_columns=("PO Number", "PO Line", "Canonical PO ID", "Canonical PO Line ID"),
        wrap_columns=("Item", "Evidence", "Action / Reconciliation"),
        column_widths={"PO Number": 23, "PO Line": 12, "Item": 40, "Evidence": 55, "Action / Reconciliation": 65})
    response = send_file(output, as_attachment=True,
        download_name=excel_report_filename("Supplier_Confirmation_Diagnostic"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.get("/shortfall-orders")
@login_required
@procurement_view_required
def shortfall_orders():
    return _render_po_workspace(
        statement=purchase_orders_statement, page_mode="shortfall", title="Shortfall Orders",
        description="Line-level supplier shortages available for reorder.",
        show_po_table=False, show_shortfalls=True,
    )


@bp.get("/analytics")
@login_required
@procurement_view_required
def procurement_analytics():
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page=list_size()
    """Authorized supply pipeline overview, bounded at 10 rows per page."""
    from SIERRA_HEALTHCARE.app.modules.home.customization import validate_widget_spec
    from SIERRA_HEALTHCARE.app.modules.home.services import _dashboard_permission_map
    from SIERRA_HEALTHCARE.app.modules.home.planning_analytics import procurement_pipeline_statement, procurement_payload
    from SIERRA_HEALTHCARE.app.core.pagination import Page
    from math import ceil

    perms = _dashboard_permission_map(current_user)
    raw = {"widget_key": "procurement_pipeline"}
    raw.update({key: value for key in ("warehouse_id", "supplier_id", "item_type_id", "item_id")
                if (value := request.args.get(key, "").strip())})
    try:
        spec = validate_widget_spec(current_user, raw, 1, perms)
    except (PermissionError, ValueError):
        abort(403)
    stmt = procurement_pipeline_statement(current_user, spec)
    source = stmt.subquery("procurement_page_source")
    sorted_stmt = select(source).order_by(source.c.procurement_gap.desc(), source.c.item_name.asc(), source.c.item_id.asc())
    total = int(db.session.execute(select(func.count()).select_from(source)).scalar_one())
    pages = max(1, ceil(total / per_page))
    try:
        page_no = max(1, int(request.args.get("page", 1)))
    except (ValueError, TypeError):
        page_no = 1
    page_no = min(page_no, pages)
    rows = db.session.execute(sorted_stmt.limit(per_page).offset((page_no-1)*per_page)).all()
    page = Page(items=rows, page=page_no, per_page=per_page, total=total)
    summary = procurement_payload(current_user, spec)
    return render_template("procurement/analytics.html", pipeline_page=page, pipeline_summary=summary,
                           pipeline_spec=spec)


@bp.get("/analytics.xlsx")
@login_required
@procurement_view_required
def procurement_analytics_excel():
    from SIERRA_HEALTHCARE.app.modules.home.customization import validate_widget_spec
    from SIERRA_HEALTHCARE.app.modules.home.services import _dashboard_permission_map
    from SIERRA_HEALTHCARE.app.modules.home.analytics_excel import build_procurement_workbook

    perms = _dashboard_permission_map(current_user)
    raw = {"widget_key": "procurement_pipeline"}
    raw.update({key: value for key in ("warehouse_id", "supplier_id", "item_type_id", "item_id")
                if (value := request.args.get(key, "").strip())})
    try:
        spec = validate_widget_spec(current_user, raw, 1, perms)
    except (PermissionError, ValueError):
        abort(403)
    stream, filename = build_procurement_workbook(current_user, spec)
    return send_file(stream, as_attachment=True, download_name=filename,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.get("/purchase-orders")
@login_required
@procurement_view_required
def purchase_orders():
    return _render_po_workspace(
        statement=purchase_orders_statement, page_mode="all", title="Purchase Orders",
        description="Complete Purchase Order history from the centralized purchase_orders / purchase_order_lines dataset.",
    )


@bp.get("/open-orders/multi-dispatch")
@login_required
@permission_required("procurement_ready_to_ship", "view")
def multi_po_dispatch_page():
    return redirect(url_for("ready_to_ship.list_ready"), code=302)


@bp.get("/open-orders/multi-dispatch/suppliers")
@login_required
@permission_required("procurement_ready_to_ship", "view")
def multi_po_dispatch_suppliers():
    return jsonify(ok=False, message="Dispatch selection has moved to Ready to Ship.", redirect_url=url_for("ready_to_ship.list_ready")), 410


def _multi_po_dispatch_order_payloads(pos: list[PurchaseOrder]) -> list[dict]:
    """Build Open-PO line quantities in fixed-size aggregate queries.

    The selection UI can span several POs without issuing progress queries per PO.
    """
    all_lines = [line for po in pos for line in (po.lines or [])]
    if not all_lines:
        return []
    line_ids = [int(line.id) for line in all_lines]
    po_ids = [int(po.id) for po in pos]
    approved_map = {
        int(line_id): int(qty or 0)
        for line_id, qty in db.session.execute(
            select(SupplierResponseLine.purchase_order_line_id, SupplierResponseLine.approved_qty)
            .join(SupplierResponse, SupplierResponse.id == SupplierResponseLine.supplier_response_id)
            .where(
                SupplierResponse.purchase_order_id.in_(po_ids),
                SupplierResponseLine.purchase_order_line_id.in_(line_ids),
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
                PurchaseOrderCancellationAction.purchase_order_line_id.in_(line_ids),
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
                PurchaseOrderDispatchLine.purchase_order_line_id.in_(line_ids),
                PurchaseOrderDispatch.is_active.is_(True),
            )
            .group_by(PurchaseOrderDispatchLine.purchase_order_line_id)
        ).all()
    }
    results = []
    for po in pos:
        lines = []
        for line in po.lines or []:
            if line.procurement_route == "LOCAL_FACTORY":
                continue
            approved = approved_map.get(int(line.id), 0)
            cancelled = cancelled_map.get(int(line.id), 0)
            dispatched = dispatched_map.get(int(line.id), 0)
            remaining = max(0, approved - cancelled - dispatched)
            if approved <= 0 or remaining <= 0:
                continue
            lines.append({
                "purchase_order_line_id": line.id, "item_id": line.item_id,
                "item_code": line.item.item_code, "item_name": line.item.item_name,
                "nupco_code": line.item.nupco_code or "",
                "confirmed_qty": approved, "cancelled_qty": cancelled,
                "already_dispatched_qty": dispatched, "remaining_dispatch": remaining,
                "po_remaining_dispatch": remaining,
            })
        if lines:
            results.append({
                "po_id": po.id, "po_ref": po.po_ref, "lines": lines,
                "eligible_line_count": len(lines),
                "remaining_qty": sum(row["remaining_dispatch"] for row in lines),
            })
    return results


@bp.get("/open-orders/multi-dispatch/orders")
@login_required
@permission_required("procurement_ready_to_ship", "view")
def multi_po_dispatch_orders():
    return jsonify(ok=False, message="Select staged POs in Ready to Ship.", redirect_url=url_for("ready_to_ship.list_ready")), 410


@bp.get("/open-orders/multi-dispatch/lines")
@login_required
@permission_required("procurement_ready_to_ship", "view")
def multi_po_dispatch_lines():
    return jsonify(ok=False, message="Select staged lines in Ready to Ship.", redirect_url=url_for("ready_to_ship.list_ready")), 410


@bp.post("/open-orders/multi-dispatch")
@login_required
@permission_required("procurement_ready_multi_dispatch", "edit")
def confirm_multi_po_dispatch():
    return jsonify(ok=False, message="Review and confirm Dispatch from Ready to Ship. No Dispatch was created.", redirect_url=url_for("ready_to_ship.list_ready")), 410


@bp.get("/purchase-orders/<int:po_id>/details")
@login_required
@procurement_view_required
def po_details(po_id: int):
    if not 0 < po_id <= 9223372036854775807:
        abort(404)
    context = request.args.get("context", "").strip().lower()
    permission_key = {
        "pending": "procurement_pending_orders",
        "open": "procurement_open_orders",
    }.get(context, "procurement_purchase_orders")
    permissions = module_permissions(current_user, permission_key)
    if not permissions.view:
        abort(403)
    if (context == "open" and request.args.get('factory_preview') == '1'
            and request.headers.get('X-APEX-Preview') == 'record' and not request.args.get('workflow_stage')):
        # Same PO permissions and cache policy as the full detail. The approved
        # ledger and historical shipment evidence load only on expansion.
        record = db.session.execute(select(PurchaseOrder, factory_progress.Progress)
            .join(factory_progress.Progress, factory_progress.Progress.po_id == PurchaseOrder.id)
            .options(joinedload(PurchaseOrder.supplier), joinedload(PurchaseOrder.supplier_response))
            .where(PurchaseOrder.id == po_id)).one_or_none()
        if record:
            po, progress = record
            g.factory_supplier_preview = True
            payload = dict(id=str(po.id), id_exact=str(po.id), supplier_name=po.supplier.name,
                order_etd_display=format_business_date(resolve_order_planned_etd(po)[0]),
                factory_html=factory_progress.panel(po, progress=progress),
                factory_history=url_for("procurement.po_details",po_id=po.id,context='open'),
                full_po_url=url_for("procurement.purchase_orders",open=po.id)
                    if module_permissions(current_user, "procurement_purchase_orders").view else None)
            if module_permissions(current_user, "procurement_pending_orders").view and db.session.scalar(
                    select(pending_purchase_orders_statement().where(PurchaseOrder.id==po.id).order_by(None).exists())):
                payload.update(can_view_pending=True, confirmation_action_url=url_for("procurement.pending_orders",open=po.id))
            response = jsonify(ok=True, po=payload)
            response.headers["Cache-Control"] = "private, no-store"
            return response
    po = db.session.execute(po_statement_by_id(po_id)).scalar_one_or_none()
    if po is None:
        abort(404)
    payload = _po_payload(
        po,
        can_edit=permissions.edit,
        allow_dispatch_delete=(context == "open"),
    )
    if context == "pending":
        # Pending Orders remains pre-dispatch, but requester cancellation review
        # must stay visible here after the PO has been sent and before Supplier
        # Response. Never strand an unresolved PCR only on the requester side.
        payload["show_downstream"] = False
        payload["can_dispatch"] = False
        payload["can_cancel"] = False
        payload["dispatches"] = []
        payload["direct_cancel_url"] = None
    # New Procurement dispatches originate in the staged Ready to Ship queue.
    # Retain existing Dispatch history and correction/report access.
    payload["can_dispatch"] = False
    if context != "open":
        payload["can_stage_ready"] = False
        payload["ready_stage_url"] = None
    if context == "open":
        from .open_order_view import open_order_detail
        payload["operational_view"] = open_order_detail(po, payload)
        payload["open_order_status_label"] = payload["operational_view"]["status_label"]
        payload["full_po_url"] = (url_for("procurement.purchase_orders", open=po.id)
            if module_permissions(current_user, "procurement_purchase_orders").view else None)
        # Controlled revisions stay in the PO editor; never prompt for a generic
        # Factory resend from the operational fulfillment view.
        payload["can_resend_internal"] = False
    payload["can_amend"] = bool(payload.get("can_amend") and context not in {"open", "pending"})
    from .confirmation_eligibility import effective_issued_version
    if context != "pending" or effective_issued_version(po) > 0:
        payload["can_place"] = payload["can_send"] = payload["can_prepare_email"] = False
    payload['factory_html'] = factory_progress.panel(po)
    if payload['factory_html']:
        payload['can_stage_ready'] = False
        payload['ready_stage_url'] = None
    payload.update(_order_etd_context(po))
    response = jsonify(ok=True, po=payload)
    response.headers["Cache-Control"] = "no-store"
    return response




def _can_edit_order_planned_etd(po) -> bool:
    # My Orders edit permission alone covers requester actions, not PO changes.
    return po.status != PO_STATUS_CANCELLED and any(
        module_permissions(current_user, key).edit for key in (
            "procurement_purchase_orders", "procurement_open_orders", "procurement_pending_orders"
        )
    )


def _order_etd_context(po) -> dict:
    value, source = resolve_order_planned_etd(po)
    allowed = _can_edit_order_planned_etd(po)
    return {
        "order_etd": value.isoformat() if value else None,
        "order_etd_display": format_business_date(value),
        "order_etd_source": source,
        "order_etd_source_label": ORDER_ETD_SOURCE_LABELS[source],
        "planned_etd": po.planned_etd.isoformat() if po.planned_etd else None,
        "planned_etd_display": format_business_date(po.planned_etd),
        "can_edit_planned_etd": allowed,
        "planned_etd_update_url": url_for("procurement.update_order_etd", po_id=po.id) if allowed else None,
    }


@bp.post("/purchase-orders/<int:po_id>/planned-etd")
@login_required
@procurement_edit_required
def update_order_etd(po_id: int):
    # Check current permissions server-side, even when the button was visible.
    if not any(module_permissions(current_user, key).edit for key in (
        "procurement_purchase_orders", "procurement_open_orders", "procurement_pending_orders"
    )):
        abort(403)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict) or "planned_etd" not in payload or "expected_planned_etd" not in payload:
        return jsonify(ok=False, message="A Planned ETD and its original value are required. Reopen the order."), 400
    try:
        po = update_order_planned_etd(
            po_id=po_id, actor_id=current_user.id, planned_etd=payload["planned_etd"],
            expected_planned_etd=payload["expected_planned_etd"], remarks=payload.get("remarks"),
        )
        from SIERRA_HEALTHCARE.app.modules.factory.documents import internal_factory_actions
        response = jsonify(ok=True, message="Order-level Planned ETD saved.",
                           po_id=po.id, po_ref=po.po_ref, document_version=int(po.document_version),
                           issued_version=int(po.issued_version),
                           **_order_etd_context(po), **internal_factory_actions(po, current_user))
        response.headers["Cache-Control"] = "no-store"
        return response
    except OrderEtdConflictError as exc:
        return jsonify(ok=False, message=str(exc)), 409
    except OrderEtdValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/purchase-orders/<int:po_id>/update")
@login_required
@procurement_edit_required
def update_po(po_id: int):
    """Deprecated header adjustment. All PO Quantity changes use audited line edits."""
    return jsonify(ok=False, message="Open Purchase Orders → View → Edit Quantity to revise a Product quantity."), 400

@bp.post("/purchase-orders/<int:po_id>/lines/<int:line_id>/quantity")
@login_required
@procurement_edit_required
def revise_po_line(po_id: int, line_id: int):
    if not module_permissions(current_user, "procurement_purchase_orders").edit:
        abort(403)
    payload = request.get_json(silent=True) or {}
    try:
        revised = revise_po_line_quantity(po_id=po_id, line_id=line_id, actor_id=current_user.id,
            new_qty=payload.get("new_qty"), new_confirmed_qty=payload.get("new_confirmed_qty"),
            new_eta=payload.get("new_eta"),
            expected_po_qty=payload.get("expected_po_qty"),
            expected_confirmed_qty=payload.get("expected_confirmed_qty"),
            remarks=payload.get("remarks"))
        return jsonify(ok=True, new_qty=int(revised.ordered_qty),
            message="PO Product quantity revised. Shipment and Receipt history is unchanged.")
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/purchase-orders/<int:po_id>/lines/<int:line_id>/ready")
@login_required
@procurement_edit_required
def mark_po_line_ready(po_id: int, line_id: int):
    # Dormant endpoint retained for backward-compatible route resolution only.
    # Existing readiness events/history are deliberately kept untouched.
    return jsonify(ok=False, message="Use Factory Confirmed Orders for Sierra, or Ready to Ship for international suppliers.", redirect_url=url_for("ready_to_ship.list_ready")), 410


@bp.post("/shortfalls/reorder")
@login_required
@procurement_edit_required
def reorder_shortfalls():
    payload = request.get_json(silent=True) or {}
    ids = payload.get("shortfall_ids")
    if not isinstance(ids, list) or not ids:
        return jsonify(ok=False, message="Select at least one Open Shortfall."), 400
    try:
        po = create_purchase_order_from_shortfalls(shortfall_ids=ids, requester_id=current_user.id, actor_id=current_user.id)
        return jsonify(ok=True, message=f"{po.po_ref} created from selected Shortfalls.", po_ref=po.po_ref, po_id=po.id)
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/purchase-orders/<int:po_id>/dispatches")
@login_required
@procurement_edit_required
def add_dispatch(po_id: int):
    return jsonify(ok=False, message="Add eligible quantities to Ready to Ship, then review and confirm Dispatch there. No Dispatch was created.", redirect_url=url_for("ready_to_ship.list_ready")), 410



def _dispatch_payload(
    dispatch: PurchaseOrderDispatch,
    *,
    can_edit: bool,
    purchase_order_id: int | None = None,
) -> dict:
    shipment = dispatch.shipment
    receipt_map = _warehouse_receipt_map([shipment.id]) if shipment.status in {SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE} else {}
    po_ids=sorted({int(row.purchase_order_id) for row in (dispatch.lines or [])})
    progress_map={}
    progress_ids=[int(purchase_order_id)] if purchase_order_id is not None else po_ids
    for po_id in progress_ids:
        progress_map.update({row["line_id"]:row for row in po_line_progress(po_id)})
    lines=_dispatch_line_payloads(dispatch,progress_map,purchase_order_id=purchase_order_id)
    po_refs=[]
    for row in (dispatch.lines or []):
        po_ref = row.purchase_order.po_ref if row.purchase_order else ""
        if po_ref and po_ref not in po_refs:
            po_refs.append(po_ref)
    if not po_refs and dispatch.purchase_order:
        po_refs=[dispatch.purchase_order.po_ref]
    po_display=" · ".join(po_refs)
    first=lines[0] if lines else {"item_code":"","item_name":""}
    return {
        "id": dispatch.id, "dispatch_ref": dispatch.dispatch_ref, "po_ref": po_display,
        "po_refs": po_refs, "po_count": len(po_refs), "po_id": dispatch.purchase_order_id,
        "shipment_id": shipment.id, "shipment_ref": shipment.shipment_ref,
        "bl_number": shipment.bl_number, "container_number": shipment.container_number,
        "item_code": first["item_code"], "item_name": first["item_name"], "quantity": sum(row["quantity"] for row in lines),
        "product_count": len(lines), "lines": lines,
        # Editing rules belong to the real shared Dispatch, not to the
        # PO-filtered presentation slice returned to a PO-centric page.
        "quantity_editable": len(dispatch.lines or [])==1,
        "transport_mode": dispatch.transport_mode, "transport_label": dispatch.transport_label,
        "dispatch_date": dispatch.dispatch_date.isoformat(), "eta": dispatch.expected_arrival_date.isoformat(),
        "etd": shipment.dispatch_date.isoformat() if shipment.dispatch_date else "",
        "etd_display": format_business_date(shipment.dispatch_date) if shipment.dispatch_date else "—",
        "status": shipment.status, "status_label": shipment.status_label,
        "is_active": bool(dispatch.is_active and shipment.is_active),
        "voided": bool((not dispatch.is_active) or (not shipment.is_active)),
        "void_reason": dispatch.void_reason or shipment.void_reason,
        "voided_at": format_business_datetime(dispatch.voided_at) if dispatch.voided_at else None,
        "actual_port_arrival_date": shipment.actual_port_arrival_date.isoformat() if shipment.actual_port_arrival_date else "",
        "cleared_from_port_date": shipment.cleared_from_port_date.isoformat() if shipment.cleared_from_port_date else "",
        "actual_warehouse_arrival_date": shipment.actual_warehouse_arrival_date.isoformat() if shipment.actual_warehouse_arrival_date else "",
        "next_process": "Warehouse Receipt" if shipment.status in {SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE} else "",
        "warehouse_receiving": _warehouse_receiving_payload(shipment, receipt_map.get(shipment.id, []), purchase_order_id=purchase_order_id) if shipment.status in {SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE} else None,
        "steps": _shipment_steps(shipment, shipment.activities),
        "activities": [{"activity_ref": a.activity_ref,"type": a.activity_type.replace("_", " ").title(),"reason": a.reason,"performed_by": a.actor.username if a.actor else "System / former user","created_at": format_business_datetime(a.created_at),"old_status": a.old_status,"new_status": a.new_status} for a in shipment.activities],
        "can_edit": bool(can_edit and dispatch.is_active and shipment.is_active), "update_url": url_for("procurement.edit_dispatch", dispatch_id=dispatch.id),
        "shipment_operational_read_only": True,
    }


@bp.get("/dispatches/<int:dispatch_id>/details")
@login_required
@procurement_view_required
def dispatch_details(dispatch_id: int):
    if not 0 < dispatch_id <= 9223372036854775807:
        abort(404)
    dispatch = db.session.execute(
        select(PurchaseOrderDispatch)
        .where(PurchaseOrderDispatch.id == dispatch_id)
        .options(
            joinedload(PurchaseOrderDispatch.purchase_order).joinedload(PurchaseOrder.requester),
            joinedload(PurchaseOrderDispatch.line).joinedload(PurchaseOrderLine.item),
            selectinload(PurchaseOrderDispatch.lines).joinedload(PurchaseOrderDispatchLine.item),
            joinedload(PurchaseOrderDispatch.shipment).selectinload(Shipment.lines).joinedload(ShipmentLine.item),
            joinedload(PurchaseOrderDispatch.shipment).selectinload(Shipment.activities).joinedload(ShipmentActivity.actor),
        )
    ).scalar_one_or_none()
    if dispatch is None or dispatch.shipment is None:
        abort(404)
    po_id = request.args.get("po_id", type=int)
    if po_id is not None and not any(int(row.purchase_order_id) == po_id for row in (dispatch.lines or [])):
        abort(404)
    permissions = module_permissions(current_user, "procurement_open_orders")
    return jsonify(ok=True, dispatch=_dispatch_payload(dispatch, can_edit=permissions.edit, purchase_order_id=po_id))


@bp.post("/open-orders/dispatches/<int:dispatch_id>/delete")
@login_required
@procurement_edit_required
def delete_dispatch_from_open_orders(dispatch_id: int):
    payload = request.get_json(silent=True) or {}
    try:
        dispatch, shipment = void_dispatch(
            dispatch_id=dispatch_id,
            actor=current_user,
            current_password=payload.get("password"),
            reason=payload.get("reason"),
        )
        return jsonify(
            ok=True,
            message=f"Dispatch {dispatch.dispatch_ref} and Shipment {shipment.shipment_ref} were deleted from active operations.",
            dispatch_ref=dispatch.dispatch_ref,
            shipment_ref=shipment.shipment_ref,
        )
    except PermissionError as exc:
        return jsonify(ok=False, message=str(exc)), 403
    except DispatchVoidBlockedError as exc:
        return jsonify(ok=False, message=str(exc)), 409
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/dispatches/<int:dispatch_id>/update")
@login_required
@procurement_edit_required
def edit_dispatch(dispatch_id: int):
    if not 0 < dispatch_id <= 9223372036854775807:
        abort(404)
    payload = request.get_json(silent=True) or {}
    current_dispatch = db.session.get(PurchaseOrderDispatch, dispatch_id)
    if current_dispatch is None:
        abort(404)
    if current_dispatch.transport_mode == "LOCAL":
        return jsonify(ok=False, message="Local Factory Dispatch cannot be changed through the international Shipment editor."), 400
    movement_changes = []
    requested_mode = str(payload.get("transport_mode") or current_dispatch.transport_mode).strip().upper()
    if requested_mode != current_dispatch.transport_mode:
        movement_changes.append("Transport Mode")
    requested_dispatch_date = str(payload.get("dispatch_date") or current_dispatch.dispatch_date.isoformat()).strip()
    if requested_dispatch_date != current_dispatch.dispatch_date.isoformat():
        movement_changes.append("Dispatch Date")
    requested_eta = str(payload.get("expected_arrival_date") or current_dispatch.expected_arrival_date.isoformat()).strip()
    if requested_eta != current_dispatch.expected_arrival_date.isoformat():
        movement_changes.append("ETA")
    if movement_changes:
        shipment = current_dispatch.shipment
        return jsonify(
            ok=False,
            message=f"Shipment movement fields ({', '.join(movement_changes)}) can only be edited from Procurement → Shipments.",
            canonical_url=url_for("shipments.upcoming_shipments", open=shipment.id) if shipment else url_for("shipments.upcoming_shipments"),
        ), 403
    try:
        dispatch = update_dispatch(
            dispatch_id=dispatch_id,
            actor_id=current_user.id,
            dispatched_qty=payload.get("dispatched_qty"),
            transport_mode=payload.get("transport_mode"),
            dispatch_date=payload.get("dispatch_date"),
            expected_arrival_date=payload.get("expected_arrival_date"),
            edit_reason=payload.get("edit_reason"),
            bl_number=payload.get("bl_number") if "bl_number" in payload else None,
            container_number=payload.get("container_number") if "container_number" in payload else None,
        )
        return jsonify(ok=True, message=f"Dispatch {dispatch.dispatch_ref} updated successfully.")
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/orders/<int:po_id>/cancellation-request")
@login_required
def request_cancellation(po_id: int):
    if not 0 < po_id <= 9223372036854775807:
        abort(404)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(ok=False, message="Cancellation data must be an object."), 400
    po = db.session.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id,
        PurchaseOrder.requester_id == current_user.id)).scalar_one_or_none()
    if po is None:
        abort(404)
    from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
    local_factory = is_sierra_supplier(po.supplier)
    if local_factory and (not payload.get("request_key") or not payload.get("cancellation_token")):
        return jsonify(ok=False, message="Reopen the cancellation form before submitting this Factory order."), 400
    retry = {"request_key": payload.get("request_key"), "cancellation_token": payload.get("cancellation_token")}
    try:
        if isinstance(payload.get("lines"), list):
            req = create_multi_product_cancellation_request(
                po_id=po_id,
                requester_id=current_user.id,
                lines=payload.get("lines"), **retry,
            )
        else:
            req = create_cancellation_request(
                po_id=po_id,
                requester_id=current_user.id,
                cancellation_type=payload.get("cancellation_type"),
                purchase_order_line_id=payload.get("purchase_order_line_id"),
                requested_qty=payload.get("requested_qty"),
                remarks=payload.get("remarks"), **retry,
            )
        auto_approved = req.status == CANCEL_REQUEST_APPROVED and any(
            action.actor is None and str(action.remarks or "").startswith("Automatically approved")
            for action in (req.actions or [])
        )
        return jsonify(
            ok=True,
            message=(
                f"Cancellation request {req.request_ref} automatically approved before {'Factory acceptance' if local_factory else 'Supplier send'}."
                if auto_approved
                else f"Cancellation request {req.request_ref} submitted for Procurement review."
            ),
            request_ref=req.request_ref,
            automatic=auto_approved,
            redirect_url=url_for("procurement.my_orders", open=po_id),
        )
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.get("/open-orders/cancellation-requests/<int:request_id>/review")
@login_required
@procurement_edit_required
def review_cancellation_page(request_id: int):
    """Full-width Procurement review using the requester cancellation structure."""
    request_row = db.session.get(PurchaseOrderCancellationRequest, request_id)
    if request_row is None:
        abort(404)
    po = db.session.execute(po_statement_by_id(request_row.purchase_order_id)).scalar_one_or_none()
    if po is None:
        abort(404)
    progress_rows = po_line_progress(po.id)
    review = next(
        (row for row in _cancellation_conversations(po, progress_rows) if int(row["request_id"]) == int(request_id)),
        None,
    )
    if review is None:
        abort(404)
    review_return_endpoint = "procurement.pending_orders" if po.supplier_response is None else "procurement.open_orders"
    if not review["pending"]:
        flash("This cancellation request has already been reviewed.", "warning")
        return redirect(url_for(review_return_endpoint, open=po.id))
    return render_template(
        "procurement/review_cancellation.html",
        po=po,
        review=review,
        review_submit_url=url_for("procurement.review_cancellation", request_id=request_id),
        return_url=url_for(review_return_endpoint, open=po.id),
    )


@bp.post("/cancellation-requests/<int:request_id>/review")
@login_required
@procurement_edit_required
def review_cancellation(request_id: int):
    payload = request.get_json(silent=True) or {}
    try:
        has_normalized_lines = db.session.execute(
            select(PurchaseOrderCancellationRequestLine.id)
            .where(PurchaseOrderCancellationRequestLine.cancellation_request_id == request_id)
            .limit(1)
        ).scalar_one_or_none() is not None
        if has_normalized_lines:
            request_row, actions = review_multi_product_cancellation_request(
                request_id=request_id,
                actor_id=current_user.id,
                decision=payload.get("decision"),
                line_decisions=payload.get("lines"),
                remarks=payload.get("remarks"),
            )
            po_id = request_row.purchase_order_id
            action_refs = [action.action_ref for action in actions]
        else:
            action = review_cancellation_request(
                request_id=request_id,
                actor_id=current_user.id,
                decision=payload.get("decision"),
                approved_qty=payload.get("approved_qty"),
                remarks=payload.get("remarks"),
            )
            po_id = action.purchase_order_id
            action_refs = [action.action_ref]
        po = db.session.execute(po_statement_by_id(po_id)).scalar_one()
        return jsonify(
            ok=True,
            message="Cancellation decision saved successfully.",
            po=_po_payload(po, can_edit=True),
            action_refs=action_refs,
        )
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.get("/open-orders/<int:po_id>/cancel")
@login_required
@procurement_edit_required
def direct_cancellation_page(po_id: int):
    """Requester-style UI for Procurement's own direct cancellation action."""
    po = db.session.execute(po_statement_by_id(po_id)).scalar_one_or_none()
    if po is None:
        abort(404)
    status = _po_payload(po, can_edit=True)
    eligible_lines = [row for row in status["lines"] if int(row["cancellable_qty"]) > 0]
    if not status["can_cancel"] or not eligible_lines:
        flash("This Purchase Order currently has no quantity eligible for Procurement cancellation.", "warning")
        return redirect(url_for("procurement.open_orders", open=po.id))
    return render_template(
        "procurement/direct_cancellation.html",
        po=po,
        status=status,
        eligible_lines=eligible_lines,
    )


@bp.post("/purchase-orders/<int:po_id>/cancel")
@login_required
@procurement_edit_required
def direct_cancellation(po_id: int):
    payload = request.get_json(silent=True) or {}
    try:
        action = direct_cancel_purchase_order(
            po_id=po_id,
            actor_id=current_user.id,
            cancellation_type=payload.get("cancellation_type"),
            purchase_order_line_id=payload.get("purchase_order_line_id"),
            cancellation_qty=payload.get("cancellation_qty"),
            remarks=payload.get("remarks"),
        )
        po = db.session.execute(po_statement_by_id(action.purchase_order_id)).scalar_one()
        return jsonify(
            ok=True,
            message=f"Cancellation activity {action.action_ref} applied successfully.",
            po=_po_payload(po, can_edit=True),
            action_ref=action.action_ref,
            redirect_url=url_for("procurement.open_orders", open=po.id),
        )
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/purchase-orders/<int:po_id>/shipments/<int:shipment_id>/status")
@login_required
@procurement_edit_required
def update_po_shipment_status(po_id: int, shipment_id: int):
    # Deprecated Phase 4 compatibility endpoint. Shipment movement is deliberately
    # centralized under Procurement -> Shipments; PO/Open Order surfaces
    # are read-only for operational Shipment status.
    shipment = db.session.get(Shipment, shipment_id)
    if shipment is None:
        abort(404)
    linked_po = db.session.execute(
        select(ShipmentLine.id).where(
            ShipmentLine.shipment_id == shipment_id,
            ShipmentLine.purchase_order_id == po_id,
        ).limit(1)
    ).scalar_one_or_none()
    if linked_po is None:
        abort(404)
    return jsonify(
        ok=False,
        message="Shipment operational status can only be updated from Procurement → Shipments.",
        canonical_url=url_for("shipments.upcoming_shipments", open=shipment_id),
    ), 403


@bp.get("/orders/<int:po_id>/status")
@login_required
def order_status(po_id: int):
    if not 0 < po_id <= 9223372036854775807:
        abort(404)
    po = db.session.execute(po_statement_by_id(po_id)).scalar_one_or_none()
    if po is None:
        abort(404)
    if not can_access_order_request(current_user, po):
        abort(403)
    permissions = module_permissions(current_user, "procurement_my_orders")
    # Cancellation remains the requester's own action; Supervisor team visibility
    # must not silently grant cancellation authority over a direct report's PO.
    can_request = bool(permissions.edit and int(po.requester_id or 0) == int(current_user.id))
    payload = _status_payload(po, can_request=can_request)
    payload.update(_order_etd_context(po))
    response = jsonify(ok=True, status=payload)
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/purchase-orders.xlsx")
@login_required
@procurement_view_required
def export_purchase_orders():
    if request.args.get("view") == "open":
        from SIERRA_HEALTHCARE.app.modules.procurement.open_progress_report import export_open_orders
        return export_open_orders()
    q = request.args.get("q", "").strip()
    status_filter = _filter_value("status", PO_FILTER_STATUSES)
    email_filter = _filter_value("email", PO_EMAIL_FILTERS)
    cancellation_filter = _filter_value("cancellation", PO_CANCELLATION_FILTERS)
    supplier_filter = request.args.get("supplier", "").strip()
    view = request.args.get("view", "all")
    if view not in {"all", "open", "pending"}:
        abort(400, description="Choose a valid Procurement report scope.")
    if view == "open":
        from .open_progress import STATUS_LABELS as OPEN_PROGRESS_STATUSES
        status_filter = _filter_value("status", tuple(OPEN_PROGRESS_STATUSES))
        visible = open_purchase_orders_statement(q, status=status_filter, supplier=supplier_filter)
    elif view == "pending":
        visible = pending_purchase_orders_statement(q, status=_filter_value("status", CONFIRMATION_FILTER_STATUSES), supplier=supplier_filter)
    else:
        visible = purchase_orders_statement(q, status=status_filter, email_status=email_filter,
            cancellation=cancellation_filter, supplier=supplier_filter)
    visible_ids = visible.with_only_columns(PurchaseOrder.id).order_by(None)
    export_statement = purchase_orders_export_statement().where(PurchaseOrder.id.in_(visible_ids))
    if view == "open":
        from .confirmation_queries import confirmation_stage_lines_statement
        eligible = confirmation_stage_lines_statement().subquery("open_export_line_scope")
        export_statement = export_statement.where(PurchaseOrderLine.id.in_(select(eligible.c.line_id).where(eligible.c.accepted)))
    rows = db.session.execute(
        export_statement
        .execution_options(stream_results=True, max_row_buffer=1000)
    ).yield_per(1000)

    from itertools import islice
    from SIERRA_HEALTHCARE.app.modules.procurement.reporting import ProcurementReportSupplement, SUMMARY_HEADERS, summary_values
    supplement = ProcurementReportSupplement()
    def export_rows():
        cursor = iter(rows)
        while True:
            batch = list(islice(cursor, 350))
            if not batch:
                break
            po_map, line_map, ready_map = supplement.collect(
                [r.purchase_order_id for r in batch],
                line_ids=[r.purchase_order_line_id for r in batch])
            for row in batch:
                yield (
                row.po_ref,
                row.supplier_name or "—",
                row.requester_username or "System / former user",
                row.item_code,
                row.nupco_code,
                row.item_name,
                int(row.original_ordered_qty),
                int(row.cancelled_qty),
                int(row.effective_qty),
                int(row.dispatched_qty),
                max(0, int(row.remaining_qty)),
                row.current_status_label or canonical_po_status_label(row.status),
                row.email_status.replace("_", " ").title(),
                CANCEL_STATE_LABELS.get(row.cancellation_state, "No Cancellation"),
                row.pending_cancel_request_ref or row.action_request_ref or "",
                row.latest_cancel_action_ref or "",
                (
                    "Procurement Initiated"
                    if row.latest_cancel_action_ref and not row.action_request_ref
                    else ("Requester Request" if (row.pending_cancel_request_ref or row.action_request_ref) else "")
                ),
                row.pending_cancel_request_reason or row.action_request_reason or "",
                row.latest_cancel_action_remarks or "",
                row.latest_cancel_actor or "",
                format_business_datetime(row.created_at),
                int(row.current_ordered_qty),
                int(row.supplier_confirmed_qty) if row.supplier_response_recorded else "Not Yet Responded",
                int(row.supplier_shortfall_qty),
                int(row.waiting_confirmation_qty),
                row.supplier_confirmation_status_label,
                row.line_number,row.eta,"Local Factory" if row.procurement_route=="LOCAL_FACTORY" else "International",
                int(row.local_received_qty),int(row.document_version),int(row.issued_version),
                max(int(row.supplier_confirmed_qty)-int(row.current_ordered_qty),0) if row.supplier_response_recorded else 0,
                po_map.get(row.purchase_order_id, ""), line_map.get(row.purchase_order_line_id, ""),
                *summary_values(ready_map, row.purchase_order_line_id),
            )

    output = supplement.xlsx(
        [
            "PO ID", "Supplier Name", "Requested By", "Item Code", "NUPCO Code", "Item Name",
            "Original Ordered Quantity", "Cancelled Quantity", "Effective Quantity", "Dispatched Quantity", "Remaining Quantity",
            "PO Status", "Email Status", "Cancellation Status", "Cancellation Request ID", "Cancellation Action ID",
            "Cancellation Source", "Requester Reason", "Procurement Remarks", "Processed By", "Created Date",
            "Effective Ordered Quantity", "Supplier Responded Quantity", "Shortfall Quantity", "Waiting for Confirmation", "Confirmation Status",
            "PO Line", "ETA", "Procurement Workflow", "Local Received Quantity", "Document Version", "Issued Version",
            "Additional Confirmed Quantity", "PO Comments", "Line Comments", *SUMMARY_HEADERS,
        ],
        export_rows(),
        report_name={"all":"Purchase Orders Report", "open":"Open Orders Report", "pending":"Pending Orders Report"}[view],
        sheet_name={"all":"Purchase Orders", "open":"Open Orders", "pending":"Pending Orders"}[view],
        filters={
            "Queue": view.title(),
            "Search": q or None,
            "PO Status": canonical_po_status_label(status_filter) if status_filter else None,
            "Email Status": email_filter.replace("_", " ").title() if email_filter else None,
            "Cancellation": CANCEL_STATE_LABELS.get(cancellation_filter, cancellation_filter.replace("_", " ").title()) if cancellation_filter else None,
            "Supplier": supplier_filter or None,
        },
        summary_metrics=[
            ("PO PRODUCT LINES", EXCEL_RECORD_COUNT),
            ("TOTAL ORDERED QUANTITY", '=SUM(G9:G1048576)/2'),
            ("TOTAL REMAINING QUANTITY", '=SUM(K9:K1048576)/2'),
        ],
        total_columns=["Original Ordered Quantity", "Cancelled Quantity", "Effective Quantity", "Dispatched Quantity", "Remaining Quantity"],
    )
    response = send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename({"all":"Purchase_Orders_Report", "open":"Open_Orders_Report", "pending":"Pending_Orders_Report"}[view]),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@bp.post('/factory/<int:po_id>/request-delivery')
@login_required
def factory_delivery_request(po_id):
    return factory_delivery.submit(po_id)


@bp.get('/factory/<int:po_id>/delivery-view')
@login_required
def factory_delivery_view(po_id):
    from ..factory.proposals import authorized_proposal_po
    try:po=authorized_proposal_po(current_user,po_id)
    except (PermissionError,LookupError):abort(403)
    if request.args.get('warehouses')=='1':
        return jsonify(ok=False, message="Request Delivery for Sierra Life is currently unavailable."), 410
    progress=db.session.scalar(select(factory_progress.Progress).where(factory_progress.Progress.po_id==po_id))
    if not progress:abort(404)
    receipts=factory_progress.receipt_projection([po_id])[po_id]
    etag=factory_progress.panel_revision(progress,receipts)
    if request.if_none_match.contains(etag):return '',304
    response=jsonify(html=factory_progress.panel(po,request.args.get('mode'),progress=progress,receipts=receipts))
    response.set_etag(etag)
    response.headers['Cache-Control']='private, no-store'
    return response
