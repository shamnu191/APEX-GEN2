from __future__ import annotations

from apex_runtime.inventory_batches import bounded_read
from apex_runtime.stock_units import label as stock_unit_caption
from apex_runtime.placement_details import placement_details
from SIERRA_HEALTHCARE.app.core.timezone import business_today

import json
import re
import secrets
import time
from datetime import date
from math import ceil
from pathlib import Path

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import joinedload
from werkzeug.utils import secure_filename

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from ..items import flavours as stock_flavours
from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename, inventory_template_bytes, xlsx_multi_sheet_response_bytes, xlsx_response_bytes
from SIERRA_HEALTHCARE.app.core.pagination import Page, paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required, verify_current_password
from SIERRA_HEALTHCARE.app.core.timezone import business_date_bounds, format_business_date, format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery, load_current_inventory_snapshot, nonexpired_stock_predicate
from SIERRA_HEALTHCARE.app.modules.inventory.procurement_cycle import CYCLE_COLUMNS, CYCLE_SORT_KEYS, COLUMN_BY_KEY, parse_cycle_columns, CYCLE_SCOPE_NOTE
from SIERRA_HEALTHCARE.app.modules.inventory.forms import DirectAllocationForm, DirectReceiptForm, InventoryReceiptForm, InventoryUploadForm
from SIERRA_HEALTHCARE.app.modules.inventory.models import INBOUND_SOURCE_DIRECT, INBOUND_SOURCE_PURCHASE, InboundReceiptBatch, InboundReceiptLine, InventoryReceipt, InventoryStockRemoval, StockActivity, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_CLEAR, STOCK_ISSUE_RESOLVED
from SIERRA_HEALTHCARE.app.modules.inventory.movements import movement_row, movement_statement
from SIERRA_HEALTHCARE.app.modules.inventory.item_analysis import (
    ITEM_STATUS_KEYS, REQUIREMENT_STATUS_KEYS, SORT_DIRECTIONS, SORT_KEYS, STOCK_STATUS_KEYS,
    item_analysis_detail_for_items_statement, item_analysis_detail_statement, item_analysis_statement,
)
from SIERRA_HEALTHCARE.app.modules.inventory.sfda import SFDA_CLEARED, SFDA_PENDING, sfda_status_label
from SIERRA_HEALTHCARE.app.modules.inventory.queries import (
    inventory_by_id_statement, inventory_list_statement, inventory_stock_report_location_statement,
    inventory_stock_report_statement, inventory_summary_detail_statement, inventory_summary_statement,
    inventory_summary_item_commitments_statement, inventory_summary_position_commitment_totals_statement,
    pending_allocation_batches_statement, pending_allocation_lines_statement,
)
from SIERRA_HEALTHCARE.app.modules.inventory.services import (
    ImportPreview,
    ImportRow,
    InventoryValidationError,
    allocate_direct_batch,
    allocate_inbound_line,
    unallocated_placement_state_for_batches,
    create_direct_physical_receipt,
    create_receipt,
    import_valid_rows,
    update_receipt,
    mark_sfda_cleared,
    flag_stock_issue,
    resolve_stock_issue,
    relocate_inventory_location,
    validate_import_file,
)
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_PHYSICAL, LOCATION_KIND_AISLE
from SIERRA_HEALTHCARE.app.modules.locations.selection import destination_location_clause, search_tokens, normalized_location_key
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display, location_display_name
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.warehouses.services import active_warehouses

bp = Blueprint("inventory", __name__, url_prefix="/inventory", template_folder="templates")
inventory_view_required = permission_required("inventory", "view")
inventory_edit_required = permission_required("inventory", "edit")
LOOKUP_LIMIT = 20
LOCATION_LOOKUP_LIMIT = 10


@bp.after_request
def current_stock_no_cache(response):
    response.headers['Cache-Control'] = 'no-store, private'
    return response


def _flag_status_label(value: str | None) -> str:
    normalized = str(value or STOCK_ISSUE_CLEAR).strip().upper()
    return {
        STOCK_ISSUE_ACTIVE: "Issue",
        STOCK_ISSUE_RESOLVED: "Resolved",
        STOCK_ISSUE_CLEAR: "Clear",
    }.get(normalized, "Clear")


def _selected_filter_records(model, identity, *, active_only=False):
    """Saved labels render immediately; existing facets retrieve choices on demand."""
    if not identity:return []
    row=db.session.get(model,int(identity))
    return [row] if row is not None and (not active_only or row.is_active) else []


def _expired_upload():
    return request.blueprint == "expired_stock"


def _preview_dir() -> Path:
    from SIERRA_HEALTHCARE.app.independent.database import target
    path = Path(current_app.instance_path) / target() / ("expired_import_previews" if _expired_upload() else "inventory_import_previews")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _cleanup_old_previews(max_age_seconds: int = 24 * 60 * 60) -> None:
    cutoff = time.time() - max_age_seconds
    for path in _preview_dir().glob("*.json"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink(missing_ok=True)
        except OSError:
            pass


def _preview_path(token: str) -> Path:
    if len(token) != 48 or any(ch not in "0123456789abcdef" for ch in token):
        raise InventoryValidationError("Invalid or expired import preview.")
    return _preview_dir() / f"{token}.json"


def _save_preview(rows: tuple[ImportRow, ...], *, imported_count=None) -> str:
    _cleanup_old_previews()
    token = secrets.token_hex(24)
    from SIERRA_HEALTHCARE.app.modules.inventory_reset.cache_epoch import inventory_preview_epoch
    preview = {"version": 2, "expired": _expired_upload(), "actor_id": int(current_user.id),
               "reset_epoch": inventory_preview_epoch(), "rows": [row.as_dict() for row in rows],
               "imported_count": imported_count}
    _preview_path(token).write_text(json.dumps(preview, ensure_ascii=False), encoding="utf-8")
    return token


def _load_preview(token: str, *, metadata=False):
    path = _preview_path(token)
    if not path.is_file():
        raise InventoryValidationError("This import preview has expired. Upload the Excel file again.")
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise InventoryValidationError("This import preview could not be read. Upload the Excel file again.") from None
    from SIERRA_HEALTHCARE.app.modules.inventory_reset.cache_epoch import inventory_preview_epoch
    epoch = inventory_preview_epoch()
    if isinstance(value, list) and not _expired_upload():
        if epoch:
            raise InventoryValidationError("This inventory preview predates an administrative reset. Upload and review a new file.")
        return (value,None) if metadata else value  # compatible pre-0197 preview, before any reset
    if (not isinstance(value, dict) or value.get("version") != 2
            or value.get("expired", False) is not _expired_upload()
            or value.get("actor_id") != int(current_user.id)
            or value.get("reset_epoch") != epoch or not isinstance(value.get("rows"), list)):
        raise InventoryValidationError("This inventory preview is no longer valid for your current session or inventory state. Upload and review a new file.")
    if metadata:return value['rows'],value.get('imported_count')
    if value.get('imported_count') is not None:
        raise InventoryValidationError('This import has already been confirmed.')
    return value["rows"]


def _combined_location_label(main_location, rack, level=None, *, location_kind=None, aisle_name=None, separator: str = " - ") -> str:
    label = format_location_display(main_location, rack, level, location_kind=location_kind, aisle_name=aisle_name)
    return label if separator == " - " else separator.join(part.strip() for part in label.split(" - ") if part.strip())

def _storage_summary(current_locations: list[dict]) -> tuple[str, str]:
    labels = [
        f"{_combined_location_label(row.get('warehouse_code') or row['main_location'], row['rack'], row.get('level'), location_kind=row.get('location_kind'), aisle_name=row.get('aisle_name'))} · On Hand {int(row['remaining_qty']):,} · Booked {int(row.get('booking_allocated_qty') or 0):,} · Held Stock {int(row.get('held_stock_qty') or 0):,} · Direct Reserved {int(row.get('direct_allocated_qty') or 0):,} · Available {int(row.get('available_qty') or 0):,}"
        for row in current_locations
        if int(row.get("remaining_qty") or 0) > 0
    ]
    if not labels:
        return "No current stock", ""
    if len(labels) == 1:
        first = current_locations[0]
        short = _combined_location_label(first.get('warehouse_code') or first['main_location'], first['rack'], first.get('level'), location_kind=first.get('location_kind'), aisle_name=first.get('aisle_name'))
        return short, labels[0]
    return f"{len(labels)} Locations", "\n".join(labels)


def _receipt_payload(receipt: InventoryReceipt, *, can_edit: bool, snapshot: dict | None = None) -> dict:
    from .queries import incoming_inventory_sources
    incoming = (incoming_inventory_sources([receipt.id]).get(receipt.id)
        if receipt.purchase_order_id is None and receipt.warehouse_receipt_id is not None else None)
    snapshot = snapshot or load_current_inventory_snapshot([receipt.id], operational=True, display=True).get(receipt.id, {})
    current_locations = [] if snapshot.get("stock_removed") else list(snapshot.get("locations") or [])
    if not current_locations and getattr(current_user,'warehouse_ids',None) is not None:
        abort(404)
    summary, tooltip = _storage_summary(current_locations)
    received_qty = int(snapshot.get("received_qty", receipt.received_qty or 0))
    transferred_out_qty = int(snapshot.get("transferred_out_qty", 0))
    returned_qty = int(snapshot.get("returned_qty", 0))
    remaining_qty = int(snapshot.get("remaining_qty", 0 if receipt.stock_removed else receipt.received_qty or 0))
    booking_allocated_qty = int(snapshot.get("booking_allocated_qty", 0))
    on_hold_qty = int(snapshot.get("on_hold_qty", 0))
    warehouse_held_qty = int(snapshot.get("warehouse_held_qty", 0))
    allocated_qty = int(snapshot.get("allocated_qty", 0))
    available_qty = int(snapshot.get("available_qty", 0))
    return {
        "id": receipt.id,
        "inventory_ref": receipt.display_reference,
        "item_id": receipt.item_id,
        "item_code": receipt.stock_code,
        "item_name": receipt.stock_name, "stock_uom":receipt.item.stock_uom or receipt.stock_uom,
        "batch": receipt.batch,
        "received_qty": str(received_qty),
        "transferred_out_qty": transferred_out_qty,
        "returned_qty": returned_qty,
        "remaining_qty": remaining_qty,
        "booking_allocated_qty": booking_allocated_qty,
        "direct_allocated_qty": int(snapshot.get("direct_allocated_qty") or 0),
        "on_hold_qty": on_hold_qty,
        "warehouse_held_qty": warehouse_held_qty,
        "held_stock_qty": int(snapshot.get("held_stock_qty", 0)),
        "allocated_qty": allocated_qty,
        "available_qty": available_qty,
        "mfg_date": receipt.mfg_date.isoformat(),
        "exp_date": receipt.exp_date.isoformat(),
        "storage_summary": summary,
        "storage_tooltip": tooltip,
        "allocations": [
            {
                "id": int(row["allocation_id"]),
                "location_id": int(row["location_id"]),
                "warehouse_id": int(row["warehouse_id"]) if row.get("warehouse_id") is not None else None,
                "warehouse_code": row.get("warehouse_code"),
                "main_location": row["main_location"],
                "rack": row["rack"],
                "level": row.get("level"),
                "location_kind": row.get("location_kind"),
                "aisle_name": row.get("aisle_name"),
                "location_label": _combined_location_label(row.get("warehouse_code") or row["main_location"], row["rack"], row.get("level"), location_kind=row.get("location_kind"), aisle_name=row.get("aisle_name")),
                # In Inventory View, quantity is the CURRENT physical rack balance.
                # Original allocated quantity remains preserved in PostgreSQL/history.
                "quantity": str(int(row["remaining_qty"])),
                "received_location_quantity": str(int(row["received_location_qty"])),
                "booking_allocated_quantity": str(int(row.get("booking_allocated_qty") or 0)),
                "on_hold_quantity": str(int(row.get("on_hold_qty") or 0)),
                "warehouse_held_quantity": str(int(row.get("warehouse_held_qty") or 0)),
                "held_stock_quantity": str(int(row.get("held_stock_qty") or 0)),
                "allocated_quantity": str(int(row.get("allocated_qty") or 0)),
                "available_quantity": str(int(row.get("available_qty") or 0)),
                "can_relocate": bool(
                    can_edit
                    and not receipt.stock_removed
                    and bool(row.get("location_is_active", True))
                    and int(row.get("remaining_qty") or 0) > 0
                ),
                "relocation_blocked_message": (
                    "This location is inactive." if not bool(row.get("location_is_active", True)) else ""
                ),
                "transferred_out_quantity": str(int(row["transferred_out_qty"])),
                "returned_quantity": str(int(row.get("returned_qty") or 0)),
            }
            for row in current_locations
            if int(row.get("remaining_qty") or 0) > 0
        ],
        "created_at": format_business_date(receipt.created_at),
        "updated_at": format_business_date(receipt.updated_at),
        "created_by": receipt.creator.username if receipt.creator else "System / former user",
        "po_ref": receipt.purchase_order.po_ref if receipt.purchase_order else incoming['po_ref'] if incoming else None,
        "movement_history_url": url_for("inventory.movement_history", inventory_id=receipt.id),
        "relocate_url": url_for("inventory.relocate_inventory_api") if can_edit and not receipt.stock_removed else None,
        "shipment_ref": receipt.shipment.shipment_ref if receipt.shipment else incoming['shipment_ref'] if incoming else None,
        "dispatch_ref": receipt.dispatch.dispatch_ref if receipt.dispatch else incoming['dispatch_ref'] if incoming else None,
        "source_workspace": "life" if incoming else "healthcare",
        "incoming_source": incoming,
        "warehouse_receipt_ref": receipt.warehouse_receipt.receipt_ref if receipt.warehouse_receipt else None,
        "damage_report_ref": (receipt.warehouse_receipt.damage_report.damage_ref if receipt.warehouse_receipt and receipt.warehouse_receipt.damage_report else None),
        "damage_qty": (int(receipt.warehouse_receipt.damage_report.damage_qty) if receipt.warehouse_receipt and receipt.warehouse_receipt.damage_report else 0),
        "sfda_status": receipt.sfda_status,
        "sfda_status_label": sfda_status_label(receipt.sfda_status),
        "can_mark_sfda_cleared": bool(can_edit and not receipt.stock_removed and receipt.sfda_status == SFDA_PENDING),
        "stock_issue_status": receipt.stock_issue_status or STOCK_ISSUE_CLEAR,
        "stock_issue_label": "Flagged / Issue" if receipt.stock_issue_status == STOCK_ISSUE_ACTIVE else ("Resolved" if receipt.stock_issue_status == STOCK_ISSUE_RESOLVED else "No Issue"),
        "stock_issue_reason": receipt.stock_issue_reason or "",
        "can_flag_stock_issue": bool(can_edit and not receipt.stock_removed and remaining_qty > 0 and receipt.stock_issue_status != STOCK_ISSUE_ACTIVE),
        "flag_stock_issue_blocked": bool(allocated_qty > 0),
        "flag_blocked_allocated_qty": booking_allocated_qty,
        "flag_blocked_on_hold_qty": on_hold_qty,
        "can_resolve_stock_issue": bool(can_edit and not receipt.stock_removed and receipt.stock_issue_status == STOCK_ISSUE_ACTIVE),
        "stock_issue_flag_url": f"/inventory/{receipt.id}/stock-issue/flag" if can_edit and not receipt.stock_removed else None,
        "stock_issue_resolve_url": f"/inventory/{receipt.id}/stock-issue/resolve" if can_edit and not receipt.stock_removed else None,
        "allocated_breakdown_url": f"/inventory/{receipt.id}/allocated-breakdown" if booking_allocated_qty > 0 else None,
        "on_hold_breakdown_url": f"/inventory/{receipt.id}/on-hold-breakdown" if on_hold_qty > 0 else None,
        "sfda_clear_url": f"/inventory/{receipt.id}/sfda/clear" if can_edit and not receipt.stock_removed and receipt.sfda_status == SFDA_PENDING else None,
        "stock_status": "Stock Removed" if receipt.stock_removed else ("FLAGGED / ISSUE" if receipt.stock_issue_status == STOCK_ISSUE_ACTIVE else ("SFDA Pending" if receipt.sfda_status == SFDA_PENDING else ("No Free Stock" if remaining_qty > 0 and available_qty == 0 else ("Partially Reserved" if allocated_qty > 0 or int(snapshot.get("held_stock_qty") or 0) > 0 else "Available")))),
        "stock_removed": bool(receipt.stock_removed),
        "removal": (
            {
                "removal_ref": receipt.stock_removal.removal_ref,
                "quantity_removed": int(receipt.stock_removal.quantity_removed),
                "reason": receipt.stock_removal.reason,
                "removed_by": receipt.stock_removal.actor.username if receipt.stock_removal.actor else "System / former user",
                "removed_at": format_business_date(receipt.stock_removal.removed_at),
            }
            if receipt.stock_removal else None
        ),
        # Metadata correction remains available after partial/multiple Transfer Outs.
        # Movement quantities and source IDs are immutable; only Batch/MFG/EXP may change.
        "can_edit": bool(can_edit and not receipt.stock_removed),
        "edit_unavailable_reason": (
            "Editing is unavailable because this Inventory receipt has been removed."
            if can_edit and receipt.stock_removed else None
        ),
    }


def _movement_filters(args=None) -> dict:
    from werkzeug.datastructures import MultiDict
    args = MultiDict(request.args if args is None else args)
    return {
        "inventory_id": args.get("inventory_id", type=int),
        "po": args.get("po", "").strip(),
        "item": args.get("item", "").strip(),
        "batch": args.get("batch", "").strip(),
        "warehouse_id": args.get("warehouse_id", type=int),
        "supplier_id": args.get("supplier_id", type=int),
        "movement_type": args.get("movement_type", "").strip().upper(),
        "current_state": args.get("current_state", "").strip().upper(),
        "reference": args.get("reference", "").strip(),
        "user": args.get("user", "").strip(),
        "date_from": args.get("date_from", "").strip(),
        "date_to": args.get("date_to", "").strip(),
    }


def _bind_authoritative_item_id(form: InventoryReceiptForm) -> None:
    """Bind the single submitted Item PK, with safe recovery for one stale legacy duplicate field.

    Older cached Inventory pages rendered item_id twice (an empty hidden_tag copy plus
    the JavaScript-controlled copy). The corrected template renders it once, but this
    recovery lets a user submit one already-open stale page without losing the Item.
    Ambiguous duplicate non-empty IDs are deliberately not accepted.
    """
    if request.method != "POST":
        return
    values = [str(value).strip() for value in request.form.getlist("item_id") if str(value).strip()]
    unique_values = list(dict.fromkeys(values))
    if len(unique_values) == 1:
        form.item_id.data = unique_values[0]
    elif len(unique_values) > 1:
        form.item_id.data = ""


def _parse_item_selection(form: InventoryReceiptForm):
    try:
        return db.session.get(Item, int(form.item_id.data)) if form.item_id.data else None
    except (TypeError, ValueError):
        return None


def _allocation_payload_from_form() -> list[dict]:
    location_ids = request.form.getlist("allocation_location_id")
    quantities = request.form.getlist("allocation_quantity")
    size = max(len(location_ids), len(quantities))
    return [
        {
            "location_id": location_ids[index] if index < len(location_ids) else "",
            "quantity": quantities[index] if index < len(quantities) else "",
        }
        for index in range(size)
    ]


def _validate_allocation_warehouse(*, warehouse_id: int | None, allocations: list[dict]) -> Warehouse:
    if not warehouse_id:
        raise InventoryValidationError("Select a Warehouse.")
    warehouse = db.session.get(Warehouse, int(warehouse_id))
    if warehouse is None or not warehouse.is_active:
        raise InventoryValidationError("Select an active Warehouse.")

    location_ids: set[int] = set()
    for row in allocations or []:
        try:
            location_ids.add(int(row.get("location_id")))
        except (TypeError, ValueError, AttributeError):
            continue
    if not location_ids:
        raise InventoryValidationError("At least one Location allocation is required.")

    locations = db.session.execute(
        select(Location.id, Location.warehouse_id, Location.is_active).where(Location.id.in_(location_ids))
    ).all()
    if len(locations) != len(location_ids):
        raise InventoryValidationError("One or more selected Locations no longer exist.")
    if any(not bool(row.is_active) for row in locations):
        raise InventoryValidationError("One or more selected Locations are inactive.")
    if any(int(row.warehouse_id or 0) != int(warehouse.id) for row in locations):
        raise InventoryValidationError("All selected Locations must belong to the selected Warehouse.")
    return warehouse


def _nested_allocation_rows(batches: list[dict]) -> list[dict]:
    rows: list[dict] = []
    for batch in batches or []:
        if isinstance(batch, dict):
            allocations = batch.get("allocations")
            if isinstance(allocations, list):
                rows.extend(row for row in allocations if isinstance(row, dict))
    return rows


def _allocation_rows_for_render(payload: list[dict]) -> list[dict]:
    payload = payload or [{"location_id": "", "quantity": ""}]
    ids: set[int] = set()
    for row in payload:
        try:
            ids.add(int(row.get("location_id")))
        except (TypeError, ValueError):
            pass
    locations = {
        location.id: location
        for location in db.session.execute(select(Location).where(Location.id.in_(ids))).scalars()
    } if ids else {}
    result = []
    for row in payload:
        try:
            location_id = int(row.get("location_id"))
        except (TypeError, ValueError):
            location_id = None
        location = locations.get(location_id)
        result.append({
            "location_id": location_id or "",
            "location_label": _combined_location_label(location.main_location, location.rack, location.level, location_kind=location.location_kind, aisle_name=location.aisle_name) if location else "",
            "quantity": row.get("quantity") or "",
        })
    return result


@bp.get("/")
@login_required
@inventory_view_required
def list_inventory():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import inventory_facets
        return inventory_facets(current_user)
    q = request.args.get("q", "").strip()
    sfda_status = request.args.get("sfda_status", "").strip().upper()
    if sfda_status not in {"", SFDA_CLEARED, SFDA_PENDING}:
        sfda_status = ""
    flag_status = request.args.get("flag_status", "").strip().upper()
    if flag_status not in {"", STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED}:
        flag_status = ""
    warehouse_id = request.args.get("warehouse_id", type=int)
    warehouse_rows = _selected_filter_records(Warehouse,warehouse_id,active_only=True)
    active_ids = {int(row.id) for row in warehouse_rows}
    if warehouse_id not in active_ids:
        warehouse_id = None
    page = request.args.get("page", 1, type=int)
    stmt = inventory_list_statement(q, sfda_status=sfda_status, flag_status=flag_status, warehouse_id=warehouse_id)
    open_id = request.args.get("open_inventory", type=int)
    if open_id:
        stmt = stmt.where(InventoryReceipt.id == open_id)
        page = 1
    if request.args.get("_folio") == "stock":
        from apex_runtime.mobile_stock import stock_view
        return stock_view("healthcare", dict(search="", warehouse_id=warehouse_id, sfda_status=sfda_status,
                          flag_status=flag_status), receipt_scope=stmt.with_only_columns(InventoryReceipt.id).order_by(None))
    inventory_page = paginate(stmt, page=page)
    from .queries import incoming_inventory_sources
    incoming = incoming_inventory_sources([receipt.id for receipt in inventory_page.items
        if receipt.purchase_order_id is None and receipt.warehouse_receipt_id is not None])
    snapshots = load_current_inventory_snapshot([receipt.id for receipt in inventory_page.items], operational=True, display=True)
    for receipt in inventory_page.items:
        receipt.incoming_source = incoming.get(receipt.id)
        snapshot = snapshots.get(receipt.id, {
            "received_qty": int(receipt.received_qty or 0),
            "transferred_out_qty": 0,
            "remaining_qty": 0,
            "booking_allocated_qty": 0,
            "on_hold_qty": 0,
            "allocated_qty": 0,
            "available_qty": 0,
            "locations": [],
        })
        visible_locations = list(snapshot.get("locations") or [])
        if warehouse_id:
            visible_locations = [row for row in visible_locations if int(row.get("warehouse_id") or 0) == int(warehouse_id)]
            receipt.current_received_qty = sum(int(row.get("received_location_qty") or 0) for row in visible_locations)
            receipt.current_transferred_out_qty = sum(int(row.get("transferred_out_qty") or 0) for row in visible_locations)
            receipt.current_remaining_qty = sum(int(row.get("remaining_qty") or 0) for row in visible_locations)
            receipt.current_booking_allocated_qty = sum(int(row.get("booking_allocated_qty") or 0) for row in visible_locations)
            receipt.current_on_hold_qty = sum(int(row.get("on_hold_qty") or 0) for row in visible_locations)
            receipt.current_warehouse_held_qty = sum(int(row.get("warehouse_held_qty") or 0) for row in visible_locations)
            receipt.current_allocated_qty = sum(int(row.get("allocated_qty") or 0) for row in visible_locations)
            receipt.current_available_qty = sum(int(row.get("available_qty") or 0) for row in visible_locations)
        else:
            receipt.current_received_qty = int(snapshot.get("received_qty") or 0)
            receipt.current_transferred_out_qty = int(snapshot.get("transferred_out_qty") or 0)
            receipt.current_remaining_qty = int(snapshot.get("remaining_qty") or 0)
            receipt.current_booking_allocated_qty = int(snapshot.get("booking_allocated_qty") or 0)
            receipt.current_on_hold_qty = int(snapshot.get("on_hold_qty") or 0)
            receipt.current_warehouse_held_qty = int(snapshot.get("warehouse_held_qty") or 0)
            receipt.current_allocated_qty = int(snapshot.get("allocated_qty") or 0)
            receipt.current_available_qty = int(snapshot.get("available_qty") or 0)
        receipt.current_held_stock_qty = sum(int(row.get("held_stock_qty") or 0) for row in visible_locations)
        receipt.current_locations = visible_locations
    permissions = module_permissions(current_user, "inventory")
    _, yesterday, tomorrow = business_date_bounds()
    return render_template(
        "inventory/list.html",
        inventory_page=inventory_page,
        q=q,
        sfda_status=sfda_status,
        sfda_status_options=[("", "All SFDA Status"), (SFDA_CLEARED, "SFDA Cleared"), (SFDA_PENDING, "SFDA Pending")],
        flag_status=flag_status,
        flag_status_options=[
            ("", "All Flag Status"),
            (STOCK_ISSUE_CLEAR, "Clear"),
            (STOCK_ISSUE_ACTIVE, "Issue"),
            (STOCK_ISSUE_RESOLVED, "Resolved"),
        ],
        warehouses=warehouse_rows,
        warehouse_id=warehouse_id,
        inventory_permissions=permissions,
        direct_stock_entry_permissions=module_permissions(current_user, "direct_stock_entry"),
        auto_open_inventory=request.args.get("open_inventory", type=int),
        mfg_max=yesterday.isoformat(),
        exp_min=tomorrow.isoformat(),
    )


def _inventory_summary_filter_values(args=None) -> dict:
    from werkzeug.datastructures import MultiDict
    args = request.args if args is None else MultiDict(args)
    op = str(args.get("expiry_operator") or "").strip().upper()
    if op not in {"", "ON", "BEFORE", "AFTER", "BETWEEN"}:
        raise InventoryValidationError("Expiry Date operator is invalid.")

    def _parsed_date(name: str):
        raw = str(args.get(name) or "").strip()
        if not raw:
            return None
        try:
            return date.fromisoformat(raw)
        except ValueError:
            raise InventoryValidationError("Expiry Date is invalid.") from None

    expiry_from = _parsed_date("expiry_from")
    expiry_to = _parsed_date("expiry_to")
    if op in {"ON", "BEFORE", "AFTER"} and expiry_from is None:
        raise InventoryValidationError("Choose an Expiry Date.")
    if op == "BETWEEN":
        if expiry_from is None or expiry_to is None:
            raise InventoryValidationError("Between requires both Expiry From and Expiry To dates.")
        if expiry_from > expiry_to:
            raise InventoryValidationError("Expiry From cannot be after Expiry To.")
    sort = str(args.get("sort") or "ITEM_NAME").strip().upper()
    direction = str(args.get("direction") or "ASC").strip().upper()
    # Old bookmarks using the removed Allocated sort fall back gracefully.
    if sort == "ALLOCATED_QTY":
        sort = "ITEM_NAME"
    if sort not in {"ITEM_CODE", "ITEM_NAME", "TOTAL_QTY", "AVAILABLE_QTY", "BOOKED_QTY", "ON_HOLD_QTY"}:
        raise InventoryValidationError("Inventory Summary sort is invalid.")
    if direction not in {"ASC", "DESC"}:
        raise InventoryValidationError("Inventory Summary sort direction is invalid.")
    from decimal import Decimal, InvalidOperation
    import re
    metric = args.get('qty_metric') or 'on_hand'
    comparison = args.get('qty_compare') or 'eq'
    raw = (args.get('qty_value') or '').strip()
    if metric not in ('on_hand','available') or comparison not in ('lt','gt','eq'):
        raise InventoryValidationError("Choose a quantity and comparison.")
    try:
        if raw and (len(raw)>36 or not re.fullmatch(r'[0-9]+(?:[.][0-9]+)?',raw)):
            raise InvalidOperation
        threshold = Decimal(raw) if raw else None
    except InvalidOperation:
        raise InventoryValidationError("Enter a non-negative quantity.") from None
    return {
        'qty_metric':metric, 'qty_compare':comparison, 'qty_value':threshold,
        "sort": sort,
        "direction": direction,
        "search": str(args.get("q") or "").strip(),
        "warehouse_id": args.get("warehouse_id", type=int),
        "supplier_id": args.get("supplier_id", type=int),
        "item_type_id": args.get("item_type_id", type=int),
        "batch": str(args.get("batch") or "").strip(),
        "sfda_status": str(args.get("sfda_status") or "").strip().upper(),
        "flag_status": str(args.get("flag_status") or "").strip().upper(),
        "location": str(args.get("location") or "").strip(),
        "expiry_operator": op,
        "expiry_from": expiry_from,
        "expiry_to": expiry_to,
    }


@bp.get("/summary")
@login_required
@inventory_view_required
def inventory_summary():
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page = list_size()
    args = request.args
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import inventory_summary_facets
        return inventory_summary_facets(current_user)
    try:
        filters = _inventory_summary_filter_values()
    except InventoryValidationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("inventory.inventory_summary"))

    if filters["sfda_status"] not in {"", SFDA_CLEARED, SFDA_PENDING}:
        filters["sfda_status"] = ""
    if filters["flag_status"] not in {"", STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED}:
        filters["flag_status"] = ""

    operations_metrics_visible = module_permissions(current_user, "operations_order_tracking").view
    if args.get("_folio") == "summary":
        from apex_runtime.mobile_stock import stock_view
        return stock_view("healthcare", filters, size=per_page)
    from .registers import summary_page as load_summary_page, summary_totals
    if args.get("_summary") == "1":
        totals=summary_totals(current_user,filters,include_booked=operations_metrics_visible)
        if not operations_metrics_visible:
            totals["booked_qty"]=totals["on_hold_qty"]=None
        metrics=[{"label":label,"value":totals[key] if visible else None} for label,key,visible in (
            ("Held Stock","held_stock",True),("Matching Items","total_items",True),
            ("Physical Stock Quantity","total_qty",True),("Available Quantity","available_qty",True),
            ("Booked Quantity","booked_qty",operations_metrics_visible))]
        return jsonify(ok=True,metrics=metrics,totals=totals)
    summary_page=load_summary_page(current_user,filters,include_booked=operations_metrics_visible,
        page=args.get("page",1,type=int),per_page=per_page)
    grand_totals={key:None for key in ("total_qty","available_qty","booked_qty","on_hold_qty","held_stock")}

    warehouses = _selected_filter_records(Warehouse,filters['warehouse_id'],active_only=True)
    suppliers = _selected_filter_records(Supplier,filters['supplier_id'],active_only=True)
    item_types = _selected_filter_records(ItemType,filters['item_type_id'],active_only=True)
    return render_template(
        "inventory/summary.html", stock_unit_caption=stock_unit_caption,
        summary_page=summary_page, grand_totals=grand_totals, filters=filters,
        summary_url=url_for("inventory.inventory_summary",**{**args.to_dict(),"_summary":"1"}),
        operations_metrics_visible=operations_metrics_visible,
        export_url=url_for("inventory.export_inventory_summary", **{k: v for k, v in args.items() if k != "page"}),
        warehouses=warehouses, suppliers=suppliers, item_types=item_types,
        sfda_status_options=[("", "All SFDA Status"), (SFDA_CLEARED, "SFDA Cleared"), (SFDA_PENDING, "SFDA Pending")],
        flag_status_options=[("", "All Flag Status"), (STOCK_ISSUE_CLEAR, "Clear"), (STOCK_ISSUE_ACTIVE, "Issue"), (STOCK_ISSUE_RESOLVED, "Resolved")],
    )


@bp.get("/summary.xlsx")
@login_required
@inventory_view_required
def export_inventory_summary():
    """Export full filtered Inventory Summary via the SAME per-item SQL view.

    Streaming rows avoid loading the full filtered dataset into application
    memory. Total columns are calculated by the shared Excel exporter over all
    rows (rather than the current ten-row browser page).
    """
    from apex_runtime.report_filters import validate
    validate(ids=('warehouse_id', 'supplier_id', 'item_type_id'), dates=('expiry_from','expiry_to'),
        choices={'action_required': (), 'sfda_status': (SFDA_CLEARED, SFDA_PENDING),
        'flag_status': (STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED)},
        fields=('batch','location','sort','direction','expiry_operator','qty_metric','qty_compare','qty_value'))
    try:
        filters = _inventory_summary_filter_values()
    except InventoryValidationError as exc:
        abort(400, description=str(exc))
    if filters["sfda_status"] not in {"", SFDA_CLEARED, SFDA_PENDING}:
        filters["sfda_status"] = ""
    if filters["flag_status"] not in {"", STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED}:
        filters["flag_status"] = ""
    can_view_booked = module_permissions(current_user, "operations_order_tracking").view
    stmt = inventory_summary_statement(
        **filters, booked_user=current_user, include_booked=can_view_booked,
    )

    def export_rows():
        result = db.session.execute(
            stmt.execution_options(stream_results=True, max_row_buffer=1000)
        ).yield_per(1000)
        for row in result:
            yield (
                row.item_code, row.nupco_code or "", row.item_name,
                row.supplier_name or "", row.item_type_name or "",
                int(row.total_qty or 0),
                int(row.booked_qty or 0) if can_view_booked else "",
                int(row.on_hold_qty or 0) if can_view_booked else "",
                int(row.available_qty or 0), int(row.held_stock or 0),
                row.shared_code or "", stock_unit_caption(row.stock_unit) if row.stock_unit else "",
            )

    from .queries import summary_receipts_for_export
    from itertools import chain
    child_rows = db.session.execute(summary_receipts_for_export(stmt, filters, booked_user=current_user if can_view_booked else None)
                                    .execution_options(yield_per=500))
    first = next(child_rows,None)
    sheets = [dict(name="Inventory Summary", headers=["ITEM CODE", "NUPCO", "ITEM NAME", "SUPPLIER", "ITEM TYPE",
         "ON HAND QUANTITY", "BOOKED QUANTITY", "SALES PO ON HOLD QUANTITY", "AVAILABLE QUANTITY", "HELD STOCK", "NUPCO CODE", "STOCK UOM"],
        rows=export_rows(),total_columns=["ON HAND QUANTITY", "AVAILABLE QUANTITY", "HELD STOCK"] + (["BOOKED QUANTITY", "SALES PO ON HOLD QUANTITY"] if can_view_booked else []))]
    if first is not None:
        sheets.append(dict(name="Flavour Stock",headers=["BASE ITEM CODE","ITEM CODE","ITEM NAME",
            "FLAVOUR","BATCH","MFG DATE","EXP DATE","ON HAND QUANTITY","BOOKED QUANTITY",
            "HELD STOCK","AVAILABLE QUANTITY","NUPCO CODE","NUPCO TRADE CODE","STOCK UOM"],
            rows=((*row[:-1],stock_unit_caption(row.stock_uom) if row.stock_uom else "")
                  for row in chain([first],child_rows)),
            total_columns=["ON HAND QUANTITY","HELD STOCK","AVAILABLE QUANTITY"] +
                          (["BOOKED QUANTITY"] if can_view_booked else [])))
    output = xlsx_multi_sheet_response_bytes(sheets,
        report_name="Inventory Summary",
        filters={
            "Item Search": "Filtered" if re.search(r"\b(?:INT|INV)-", filters["search"], re.I) else filters["search"] or "All",
            "Warehouse": filters["warehouse_id"] or "All",
            "Supplier": filters["supplier_id"] or "All",
            "Item Type": filters["item_type_id"] or "All",
            "Batch": filters["batch"] or "All",
            "Location": filters["location"] or "All",
            "SFDA": filters["sfda_status"] or "All",
            "Flag": filters["flag_status"] or "All",
            "Expiry": filters["expiry_operator"] or "All",
            "Expiry From": filters["expiry_from"] or "",
            "Expiry To": filters["expiry_to"] or "",
            "Booked/Hold Scope": "Physical Booked: authorized committed sources within stock filters; Sales PO On Hold: authorized PO commitments" if can_view_booked else "Not authorized",
        },
    )
    return send_file(
        output, as_attachment=True,
        download_name=excel_report_filename("APEX_Inventory_Summary"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.get("/summary/items/<int:item_id>/details")
@login_required
@inventory_view_required
@bounded_read(db.session)
def inventory_summary_details(item_id: int):
    """Item → complete batch totals → explicitly expanded physical positions."""
    from apex_runtime.inventory_batches import read_page
    from . import flavour_stock as fs, product_scope as products
    from ..items.stock_match import conflicts
    try:
        filters = _inventory_summary_filter_values()
    except InventoryValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    if filters["sfda_status"] not in {"", SFDA_CLEARED, SFDA_PENDING}:
        filters["sfda_status"] = ""
    if filters["flag_status"] not in {"", STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED}:
        filters["flag_status"] = ""
    item = db.session.execute(select(Item.id, Item.item_code, Item.item_name, Item.stock_uom)
        .where(Item.id == item_id, products.item_scope(current_user))).one_or_none()
    if item is None:
        abort(404)
    endpoint = 'inventory.inventory_summary_details'
    query = request.args.to_dict()
    stock_url = url_for(endpoint, item_id=item_id, **{**query, '_stock':'1', '_detail_page':1})
    operations_visible = module_permissions(current_user, "operations_order_tracking").view
    exact = lambda value: str(int(value or 0))
    metrics = {'visible':bool(operations_visible), 'booked_qty':None, 'on_hold_qty':None}
    summary_rows = []
    # The parent preview owns PO metrics. Expanding each subgroup needs only its own rows.
    expanding = '_batch_id' in request.args
    choosing = request.args.get('_sources') == '1'
    if operations_visible and not expanding and '_flavour' not in request.args:
        commitments = db.session.execute(inventory_summary_item_commitments_statement(item_id, current_user)).one()
        metrics = {'visible':True, 'booked_qty':exact(commitments.booked_qty),
                   'on_hold_qty':exact(commitments.on_hold_qty)}
    base = dict(ok=True, item_id=str(item.id), item_code=item.item_code,
                item_name=item.item_name, metrics=metrics, summary_rows=summary_rows,
                hierarchy='batch', stock_url=stock_url)
    base.update(workspace='healthcare',other_stock_units=not expanding and bool(conflicts([item_id])),
        unit=fs.label(item.stock_uom) if item.stock_uom else '')
    assignable = set()
    scoped = {k:v for k,v in filters.items() if k not in {'sort','direction','qty_metric','qty_compare','qty_value'}}
    flavour = request.args.get('_flavour',type=int)
    if '_flavour' in request.args and (flavour is None or flavour<0 or flavour>=2**63):
        abort(400)
    if choosing and (not expanding or flavour != 0 or not fs.may_assign()):
        abort(403)
    if flavour is None and not expanding:
        base.update(fs.describe(item,query,scoped))
        if base.get('flavour_groups'):
            return jsonify(**base,rows=[],stock_deferred=True)
    if flavour is not None:
        base['flavour_id']=str(flavour)
        options = fs.product_flavours(item_id)
        if not options or (flavour and not any(f.id==flavour for f in options)):
            abort(404)
        display=next((f for f in options if f.id==flavour),None)
        base.update(flavour_name=display.name if display else 'Unassigned Flavour',
            flavour_code=display.code if display else '',unit=fs.label(item.stock_uom) if item.stock_uom else '')
        if (not flavour and (not expanding or choosing) and any(f.is_active for f in options)
                and fs.may_assign()):
            assignable = set(db.session.scalars(select(Item.id).where(
                Item.id.in_({f.item_id for f in options if f.is_active}), fs.item_scope(current_user))))
            base['can_assign']=bool(assignable)
    if request.args.get('_stock') == '0':
        return jsonify(**base, rows=[], stock_deferred=True)
    # Expansion is anchored by a real receipt ID, never a client batch name.
    anchor = request.args.get('_batch_id', type=int)
    if expanding and (not anchor or anchor < 1 or anchor > 9223372036854775807):
        abort(400)
    if choosing and not assignable:
        abort(403)
    statement = inventory_summary_detail_statement(item_id, **scoped,
        booked_user=current_user if operations_visible else None, include_booked=operations_visible and not choosing,
        group_batches=not expanding or choosing, flavour_group=flavour, receipt_key=anchor,
        reconcile=not expanding and flavour is None,
        assignable_items=assignable if not expanding else (),
        assignment_sources=assignable if choosing else None)
    selected_rows, page = read_page(db.session, statement, request.args, location=expanding and not choosing)
    if expanding and not selected_rows:
        abort(404)
    rows = []
    for record in selected_rows:
        row = dict(id=str(record['position_id']), receipt_id=str(record['receipt_id']),
                   batch=record['batch'] or '—', qty=exact(record['qty'] or 0),
                   mfg_date=record['mfg_date'].isoformat() if record['mfg_date'] else '',
                   exp_date=record['exp_date'].isoformat() if record['exp_date'] else '')
        row.update(available_qty=exact(record['available_qty']), held_stock=exact(record['held_stock']),
                   booked_qty=exact(record['booked_qty']) if operations_visible else None,
                   on_hold_qty=exact(record['on_hold_qty']) if operations_visible else None)
        row['stock_uom'] = fs.label(record['stock_uom']) if record['stock_uom'] else ''
        if record['receipt_count'] == 1:
            row['source_item_id'] = str(record['source_item_id'])
            if record['source_item_id'] in assignable:
                row['assign_url'] = url_for('inventory.assign_flavour',
                    item_id=record['source_item_id'], receipt_id=record['receipt_id'])
        if choosing:
            row.update(source_code=record['source_code'], received=format_business_datetime(record['created_at']))
        elif not expanding:
            params = {**query, '_stock':'1', '_batch_id':row['receipt_id'],
                      '_location_page':1, '_detail_size':page['per_page']}
            row.update(location_count=int(record['location_count']),
                       locations_url=url_for(endpoint, item_id=item_id, **params))
            if record['receipt_count'] > 1 and record.get('can_assign'):
                row['sources_url'] = url_for(endpoint, item_id=item_id,
                    **{**params, '_sources':'1', '_detail_page':1, '_detail_size':10})
        else:
            row.update(location_id=str(record['location_id']), warehouse=record['warehouse_code'] or '',
                       location=format_location_display(record['warehouse_code'] or record['main_location'],
                           record['rack'], record['level'], location_kind=record['location_kind'],
                           aisle_name=record['aisle_name']))
        rows.append(row)
    if operations_visible and not expanding and flavour is None:
        booked_total, hold_total = int(commitments.booked_qty or 0), int(commitments.on_hold_qty or 0)
        if selected_rows:
            assigned_booked = int(selected_rows[0]['_assigned_booked'])
            assigned_hold = int(selected_rows[0]['_assigned_hold'])
        else:
            assigned = db.session.execute(inventory_summary_position_commitment_totals_statement(item_id, current_user)).one()
            assigned_booked, assigned_hold = int(assigned.booked_qty or 0), int(assigned.on_hold_qty or 0)
        for kind, label, booked, hold in (
            ('outside_filters', 'Outside Current Stock View', max(0, assigned_booked-int(page['booked'])), max(0, assigned_hold-int(page['hold']))),
            ('unassigned', 'Not Yet Assigned', max(0, booked_total-assigned_booked), max(0, hold_total-assigned_hold))):
            if booked or hold:
                summary_rows.append(dict(kind=kind, label=label, booked_qty=str(booked), on_hold_qty=str(hold)))
        metrics['reconciliation_issue'] = assigned_booked > booked_total or assigned_hold > hold_total
    page_key = '_location_page' if expanding and not choosing else '_detail_page'
    def page_url(number):
        return url_for(endpoint, item_id=item_id, **{**query, '_stock':'1', page_key:number, '_detail_size':page['per_page']})
    return jsonify(**{**base, 'hierarchy':'sources' if choosing else 'locations' if expanding else 'batch'},
        batch_id=str(anchor) if anchor else None, rows=rows, total=page['total'],
        page=page['page'], per_page=page['per_page'], pages=page['pages'],
        page_url=page_url(1), next_url=page_url(page['page']+1) if page['page'] < page['pages'] else None,
        previous_url=page_url(page['page']-1) if page['page'] > 1 else None)



@bp.route("/summary/items/<int:item_id>/receipts/<int:receipt_id>/flavour", methods=["GET","POST"])
@login_required
def assign_flavour(item_id,receipt_id):
    from .flavour_stock import assignment
    try:
        data=request.get_json() if request.method=='POST' else None
        if request.method=='POST' and not isinstance(data,dict):abort(400)
        return jsonify(ok=True,**assignment(item_id,receipt_id,data))
    except ValueError as exc:
        db.session.rollback()
        return jsonify(ok=False,message=str(exc)),409


def _item_analysis_filter_values(args=None) -> dict:
    args = request.args if args is None else args

    def optional_id(key):
        try:
            return int(args.get(key))
        except (TypeError, ValueError):
            return None
    item_status = str(args.get("item_status") or "").strip().upper()
    stock_status = str(args.get("stock_status") or "").strip().upper()
    requirement_status = str(args.get("requirement_status") or "").strip().upper()
    sort_key = str(args.get("sort") or "ITEM_NAME").strip().upper()
    if sort_key in {"PRODUCT_READY", "READY_FOR_DISPATCH"}:
        sort_key = "ITEM_NAME"  # Retired saved Item Analysis sort keys.
    direction = str(args.get("direction") or "ASC").strip().upper()
    if item_status not in ITEM_STATUS_KEYS:
        raise InventoryValidationError("Item Status filter is invalid.")
    if stock_status not in STOCK_STATUS_KEYS:
        raise InventoryValidationError("Stock Status filter is invalid.")
    if requirement_status not in REQUIREMENT_STATUS_KEYS:
        raise InventoryValidationError("Requirement Status filter is invalid.")
    if sort_key not in (SORT_KEYS | CYCLE_SORT_KEYS):
        raise InventoryValidationError("Item Analysis sort is invalid.")
    if direction not in SORT_DIRECTIONS:
        raise InventoryValidationError("Item Analysis sort direction is invalid.")
    try:
        lifecycle_columns = parse_cycle_columns(args.get("cycle") or "")
    except ValueError as exc:
        raise InventoryValidationError(str(exc)) from None
    return {
        "lifecycle_columns": lifecycle_columns,
        "search": str(args.get("q") or "").strip(),
        "warehouse_id": optional_id("warehouse_id"),
        "supplier_id": optional_id("supplier_id"),
        "item_type_id": optional_id("item_type_id"),
        "item_status": item_status,
        "stock_status": stock_status,
        "requirement_status": requirement_status,
        "sort": sort_key,
        "direction": direction,
    }


@bp.get("/item-analysis")
@login_required
@inventory_view_required
def item_analysis():
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page = list_size()
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import item_analysis_facets
        return item_analysis_facets(current_user)
    from SIERRA_HEALTHCARE.app.modules.inventory.analysis_preferences import configuration, canonical_filters, metric_options, normalize, FILTER_KEYS
    personal = configuration(current_user)
    # A bare visit restores this user's committed selections; explicit links remain explicit.
    if not any(key in request.args for key in FILTER_KEYS):
        saved = personal["values"]
        defaults = normalize(current_user,{})
        if saved != defaults:
            return redirect(url_for("inventory.item_analysis", **saved, **{k:v for k,v in request.args.items() if k not in FILTER_KEYS}))
    try:
        filters = canonical_filters(current_user,request.args)
    except InventoryValidationError as exc:
        flash(str(exc), "error")
        return redirect(url_for("inventory.item_analysis", q=""))
    personal["rendered_values"] = normalize(current_user,request.args)

    operations_metrics_visible = module_permissions(current_user, "operations_order_tracking").view
    procurement_metrics_visible = module_permissions(current_user, "procurement_purchase_orders").view
    if not procurement_metrics_visible:
        filters["lifecycle_columns"] = ()
    if filters.get("sort") in CYCLE_SORT_KEYS and (not procurement_metrics_visible or filters["sort"] not in filters["lifecycle_columns"]):
        filters["sort"] = "ITEM_NAME"
        filters["direction"] = "ASC"
    if not operations_metrics_visible:
        filters["requirement_status"] = ""
        if filters.get("sort") in {"BOOKED_QTY", "ON_HOLD_QTY", "REMAINING_REQUIREMENT", "SHORTFALL", "SURPLUS"}:
            filters["sort"] = "ITEM_NAME"
            filters["direction"] = "ASC"
    from .registers import analysis_page as load_analysis_page, analysis_totals
    if request.args.get("_summary") == "1":
        totals=analysis_totals(current_user,filters,include_operations=operations_metrics_visible)
        if not operations_metrics_visible:
            for key in ("booked_qty","on_hold_qty","remaining_requirement","shortfall","surplus"):
                totals[key]=None
        metrics=[{"label":label,"value":totals[key] if visible else None} for label,key,visible in (
            ("Held Stock","held_stock",True),("Matching Items","total_items",True),
            ("On Hand Quantity","inventory_qty",True),("Available Quantity","available_qty",True),
            ("Shortfall","shortfall",operations_metrics_visible))]
        return jsonify(ok=True,metrics=metrics,totals=totals)
    analysis_page=load_analysis_page(current_user,filters,include_operations=operations_metrics_visible,
        page=request.args.get("page",1,type=int),per_page=per_page)
    summary={key:None for key in ("inventory_qty","available_qty","booked_qty","on_hold_qty",
        "remaining_requirement","shortfall","surplus","held_stock")}
    summary["total_items"]=analysis_page.total
    return render_template(
        "inventory/item_analysis.html", stock_unit_caption=stock_unit_caption,
        analysis_preferences=personal, overview_options=metric_options(current_user),
        overview_selected=personal["rendered_values"]["overview"].split(","),
        analysis_page=analysis_page, summary=summary, filters=filters, operations_metrics_visible=operations_metrics_visible,
        summary_url=url_for("inventory.item_analysis",**{**request.args.to_dict(),"_summary":"1"}),
        procurement_metrics_visible=procurement_metrics_visible,
        cycle_column_options=CYCLE_COLUMNS, cycle_column_lookup=COLUMN_BY_KEY, cycle_scope_note=CYCLE_SCOPE_NOTE,
        warehouses=_selected_filter_records(Warehouse,filters['warehouse_id'],active_only=True),
        suppliers=_selected_filter_records(Supplier,filters['supplier_id']),
        item_types=_selected_filter_records(ItemType,filters['item_type_id']),
        export_url=url_for("inventory.export_item_analysis", export_scope="filtered", **{k: v for k, v in request.args.items() if k not in {"page", "export_scope"}}),
        full_export_url=url_for("inventory.export_item_analysis", export_scope="full", sort=filters["sort"], direction=filters["direction"]),
    )


@bp.get("/item-analysis/items/<int:item_id>/details")
@login_required
@inventory_view_required
def item_analysis_details(item_id: int):
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed, is_delivery_cost_item
    try:
        filters = _item_analysis_filter_values()
    except InventoryValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    from SIERRA_HEALTHCARE.app.modules.inventory.analysis_preferences import canonical_filters, overview
    filters = canonical_filters(current_user,request.args)
    operations_visible = module_permissions(current_user,"operations_order_tracking").view
    record = db.session.execute(item_analysis_statement(current_user, filters=filters,
        include_operations=operations_visible, lifecycle_columns=filters["lifecycle_columns"],item_ids=[item_id])).one_or_none()
    if record is None:
        abort(404)
    if request.args.get('_stock')=='0':
        return jsonify(ok=True,item_id=str(item_id),item_code=record.item_code,item_name=record.item_name,
            rows=[],overview_metrics=overview(current_user,record,filters,request.args),stock_deferred=True,
            stock_url=url_for('inventory.item_analysis_details',item_id=item_id,**{**request.args.to_dict(),'_stock':'1','_detail_page':1}),
            scope_note="Physical On Hand and stock locations exclude expired batches. Warehouse filters apply to stock; Sales Order commitments retain your authorized scope.",
            cycle_scope_note=CYCLE_SCOPE_NOTE if filters['lifecycle_columns'] else '')
    from apex_runtime.stock_units import label as unit_label
    rows = []
    detail_page=max(1,request.args.get('_detail_page',1,type=int) or 1)
    detail_statement=item_analysis_detail_statement(item_id,warehouse_id=filters.get('warehouse_id'),include_operations=operations_visible)
    total=int(db.session.scalar(select(func.count()).select_from(detail_statement.order_by(None).subquery())) or 0)
    for row in db.session.execute(detail_statement.limit(100).offset((detail_page-1)*100)):
        rows.append({
            'id':str(row.position_id),
            "batch": row.batch or "—", "source_item_id": str(row.item_id),
            "source_code": row.item_code, "receipt_id": str(row.receipt_id),
            "stock_uom": unit_label(row.stock_uom) if row.stock_uom else "",
            "inventory_lots": list(row.inventory_lots or []),
            "mfg_date": row.mfg_date.isoformat() if row.mfg_date else "",
            "exp_date": row.exp_date.isoformat() if row.exp_date else "",
            "warehouse": row.warehouse_code or "",
            "location": format_location_display(row.warehouse_code or row.main_location, row.rack, row.level, location_kind=row.location_kind, aisle_name=row.aisle_name),
            "on_hand_qty": int(row.on_hand_qty or 0),
            "available_qty": int(row.available_qty or 0),
            "held_stock": int(row.held_stock or 0),
            "stock_classification": "Held Stock" if row.held_stock else "Inventory",
            "booked_qty": int(row.booked_qty or 0),
            "on_hold_qty": int(row.on_hold_qty or 0),
            "sfda_status": sfda_status_label(row.sfda_status),
            "flag_status": _flag_status_label(row.flag_status),
        })
    if not operations_visible:
        for row in rows:
            row["booked_qty"] = row["on_hold_qty"] = None
    return jsonify(ok=True, item_id=str(item_id), item_code=record.item_code, item_name=record.item_name,
        total=total,next_url=url_for('inventory.item_analysis_details',item_id=item_id,
            **{**request.args.to_dict(),'_stock':'1','_detail_page':detail_page+1}) if detail_page*100<total else None,
        rows=rows, overview_metrics=overview(current_user,record,filters,request.args),
        scope_note="Physical On Hand and stock locations exclude expired batches; see Inventory → Expired Stock for their actual physical positions. Warehouse filters apply to current stock and batch locations. Supplier filters select matching Item Master products and their procurement lines. Booked, On Hold and Remaining Requirement retain your authorized Sales Order scope across warehouses.",
        cycle_scope_note=CYCLE_SCOPE_NOTE if filters["lifecycle_columns"] else "")


@bp.post("/item-analysis/preferences")
@login_required
@inventory_view_required
def save_item_analysis_preferences():
    from SIERRA_HEALTHCARE.app.modules.inventory.analysis_preferences import save_configuration
    from SIERRA_HEALTHCARE.app.core.presentation_preferences import PreferenceConflict
    try:
        state = save_configuration(current_user,request.get_json(silent=True))
        db.session.commit()
        return jsonify(ok=True,configuration=state)
    except (ValueError,InventoryValidationError) as exc:
        db.session.rollback()
        return jsonify(ok=False,message=str(exc)), 409 if isinstance(exc,PreferenceConflict) else 400



@bp.get("/item-analysis.xlsx")
@login_required
@inventory_view_required
def export_item_analysis():
    from apex_runtime.report_filters import validate
    validate(ids=('warehouse_id', 'supplier_id', 'item_type_id', 'item_id'))
    from SIERRA_HEALTHCARE.app.modules.inventory.item_analysis_export import export_arguments, applied_item_filters
    procurement_metrics_visible = module_permissions(current_user, "procurement_purchase_orders").view
    try:
        export_scope, export_args = export_arguments(request.args, procurement_visible=procurement_metrics_visible)
        from .analysis_preferences import canonical_filters
        filters = canonical_filters(current_user, export_args)
        for key in ('supplier_id', 'warehouse_id', 'item_type_id', 'requirement_status'):
            if export_args.get(key) and not filters.get(key):
                abort(400, description='A selected Item Analysis filter is unavailable. Reapply Search.')
    except (InventoryValidationError, ValueError) as exc:
        abort(400, description=str(exc))
    operations_metrics_visible = module_permissions(current_user, "operations_order_tracking").view
    if not procurement_metrics_visible:
        filters["lifecycle_columns"] = ()
    if filters.get("sort") in CYCLE_SORT_KEYS and (not procurement_metrics_visible or filters["sort"] not in filters["lifecycle_columns"]):
        filters["sort"] = "ITEM_NAME"
        filters["direction"] = "ASC"
    if not operations_metrics_visible:
        if filters.get('requirement_status'):
            abort(403, description='Access to this requirement filter is unavailable.')
        filters["requirement_status"] = ""
        if filters.get("sort") in {"BOOKED_QTY", "ON_HOLD_QTY", "REMAINING_REQUIREMENT", "SHORTFALL", "SURPLUS"}:
            filters["sort"] = "ITEM_NAME"
            filters["direction"] = "ASC"
    stmt = item_analysis_statement(current_user, filters=filters, include_operations=operations_metrics_visible,
                                   lifecycle_columns=filters["lifecycle_columns"])
    filtered = stmt.order_by(None).subquery("item_analysis_export_items")
    def analysis_rows():
        main_rows = report_connection.execute(
            stmt.execution_options(stream_results=True, max_row_buffer=1000)
        ).yield_per(1000)
        for row in main_rows:
            coverage = "No Current Requirement" if row.coverage_pct is None else round(float(row.coverage_pct), 1)
            yield (
                row.item_code, row.nupco_code, row.item_name, row.supplier_name or "", row.item_type_name or "",
                "Active" if row.is_active else "Inactive", int(row.inventory_qty or 0),
                *((int(row.booked_qty or 0), int(row.on_hold_qty or 0)) if operations_metrics_visible else ()),
                int(row.available_qty or 0), int(row.held_stock or 0),
                *((int(row.remaining_requirement or 0), int(row.shortfall or 0), int(row.surplus or 0), coverage)
                  if operations_metrics_visible else ()) ,
                *(int(getattr(row, COLUMN_BY_KEY[key][1]) or 0) for key in filters["lifecycle_columns"]),
                row.shared_code or "", stock_unit_caption(row.stock_uom) if row.stock_uom else "",
            )

    def detail_rows():
        detail_result = report_connection.execute(
            item_analysis_detail_for_items_statement(filtered, warehouse_id=filters.get("warehouse_id"),include_operations=operations_metrics_visible)
            .execution_options(stream_results=True, max_row_buffer=1000)
        ).yield_per(1000)
        for row in detail_result:
            full_location = format_location_display(row.warehouse_code, row.rack, row.level, location_kind=row.location_kind, aisle_name=row.aisle_name)
            yield (
                row.item_code, row.nupco_code, row.item_name, row.batch or "", row.mfg_date, row.exp_date,
                row.warehouse_code or "", row.rack or "", row.level or "", full_location, int(row.on_hand_qty or 0),
                *((int(row.booked_qty or 0),) if operations_metrics_visible else ()),
                int(row.available_qty or 0), int(row.held_stock or 0), sfda_status_label(row.sfda_status), _flag_status_label(row.flag_status), row.inventory_references or "", row.nupco_shared_code or "", stock_unit_caption(row.stock_uom) if row.stock_uom else "",
            )

    filter_labels = applied_item_filters(filters)
    from SIERRA_HEALTHCARE.app.core.timezone import business_now
    report_metadata = {
        "export_type": "Full Data" if export_scope == "full" else "Filtered Data",
        "optional_columns": ", ".join(COLUMN_BY_KEY[key][0] for key in filters["lifecycle_columns"]) or "None",
        "sort": f"{filters.get('sort')} {filters.get('direction')}",
        "generated_at": business_now().strftime("%d %b %Y, %H:%M:%S %Z"),
        "scope_note": CYCLE_SCOPE_NOTE if filters["lifecycle_columns"] else "Authorized Item Master dataset; no Procurement / Shipment columns selected.",
    }
    sheets = [
        {
            "name": "Item Analysis",
            "headers": ["ITEM CODE", "NUPCO", "ITEM NAME", "SUPPLIER", "ITEM TYPE", "STATUS", "ON HAND QUANTITY"]
                       + (["BOOKED QUANTITY", "SALES PO ON HOLD QUANTITY"] if operations_metrics_visible else [])
                       + ["AVAILABLE QUANTITY", "HELD STOCK"]
                       + (["REMAINING REQUIREMENT", "SHORTFALL", "SURPLUS", "COVERAGE %"] if operations_metrics_visible else [])
                       + [COLUMN_BY_KEY[key][0].upper() for key in filters["lifecycle_columns"]] + ["NUPCO CODE","STOCK UOM"],
            "report_metadata": report_metadata,
            "rows": analysis_rows(),
        },
        {
            "name": "Batch Location Detail",
            "headers": ["ITEM CODE", "NUPCO", "ITEM NAME", "BATCH", "MFG", "EXP", "WAREHOUSE", "RACK", "LEVEL", "FULL LOCATION", "ON HAND"]
                       + (["BOOKED"] if operations_metrics_visible else []) + ["AVAILABLE", "HELD STOCK", "SFDA", "FLAG", "INVENTORY REFERENCES / RECORD IDS","NUPCO CODE","STOCK UOM"],
            "rows": detail_rows(),
        },
    ]
    if filters["lifecycle_columns"]:
        def review_rows():
            from SIERRA_HEALTHCARE.app.modules.inventory.procurement_cycle import REVIEW_COLUMNS
            source = stmt.order_by(None).subquery("ia_export_review")
            review = select(source).where(or_(*[source.c[key] > 0 for key in REVIEW_COLUMNS])).order_by(source.c.item_code, source.c.item_id)
            for row in report_connection.execute(review.execution_options(stream_results=True, max_row_buffer=1000)).yield_per(1000):
                yield (row.item_code, row.nupco_code, row.item_name,
                       *(int(getattr(row, key) or 0) for key in REVIEW_COLUMNS))
        sheets.append({"name": "Procurement Review", "headers": ["ITEM CODE", "NUPCO", "ITEM NAME", "DISPATCH ABOVE CONFIRMATION", "DISPATCH / SHIPMENT MISMATCH", "LEGACY OPERATIONAL CONFIRMATION", "RECEIPT ABOVE SHIPPED"], "rows": review_rows()})
    from SIERRA_HEALTHCARE.app.core.report_snapshot import report_snapshot
    # Authorization and filter reads are complete. Return their connection to
    # the central pool before acquiring the report's own read-only snapshot;
    # a small pool must not need two connections for a single Excel download.
    # This GET route has no pending operational writes.
    db.session.rollback()
    with report_snapshot() as report_connection:
        output = xlsx_multi_sheet_response_bytes(sheets, report_name="Item Analysis", filters=filter_labels)
    return send_file(
        output, as_attachment=True, download_name=excel_report_filename("APEX_Item_Analysis"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.route("/add", methods=["GET", "POST"])
@login_required
@inventory_view_required
def add_receipt():
    """Direct Physical Receipt only. Batch/MFG/EXP/Location are deliberately later."""
    form = DirectReceiptForm()
    _bind_authoritative_item_id(form)
    if form.validate_on_submit():
        try:
            inbound, damage_report = create_direct_physical_receipt(
                actor_id=current_user.id,
                item_id=form.item_id.data,
                received_qty=form.received_qty.data,
                good_qty=form.good_qty.data,
                damage_qty=form.damage_qty.data,
                missing_qty=form.missing_qty.data,
                damage_remarks=form.damage_remarks.data,
            )
            message = f"Direct physical receipt {inbound.receipt_ref} saved."
            if int(form.good_qty.data or 0) > 0:
                message += " Good Quantity is awaiting Batch and Location allocation."
            if damage_report is not None:
                message += f" Damage Report {damage_report.damage_ref} was created."
            if int(form.missing_qty.data or 0) > 0:
                message += " Missing Quantity was recorded in Warehouse Shortage Report."
            flash(message, "success")
            return redirect(url_for("inventory.pending_allocation"))
        except InventoryValidationError as exc:
            flash(str(exc), "error")
    selected_item = _parse_item_selection(form)
    active_item_types = list(db.session.execute(
        select(ItemType).where(ItemType.is_active.is_(True)).order_by(ItemType.code.asc(), ItemType.id.asc())
    ).scalars())
    return render_template(
        "inventory/form.html",
        form=form,
        selected_item=selected_item,
        item_types=active_item_types,
        item_types_payload=[{"id": row.id, "code": row.code, "name": row.name} for row in active_item_types],
        direct_stock_permissions=module_permissions(current_user, "direct_stock_entry"),
    )


@bp.route("/direct-batches/<int:batch_id>/allocate", methods=["GET", "POST"])
@login_required
@inventory_edit_required
def allocate_direct_batch_route(batch_id: int):
    batch=db.session.get(InboundReceiptBatch, batch_id)
    if batch is None or batch.line.receipt.source_type != INBOUND_SOURCE_DIRECT:
        abort(404)
    if batch.inventory_receipt_id is not None:
        flash("This Direct receipt Batch has already been allocated.", "error")
        return redirect(url_for("inventory.pending_allocation"))
    form=DirectAllocationForm()
    allocations=_allocation_payload_from_form() if request.method=="POST" else []
    selected_warehouse_id = request.form.get("warehouse_id", type=int) if request.method == "POST" else None
    if form.validate_on_submit():
        try:
            _validate_allocation_warehouse(warehouse_id=selected_warehouse_id, allocations=allocations)
            _, receipt=allocate_direct_batch(batch_id=batch.id, actor_id=current_user.id, allocations=allocations, flavour_id=request.form.get("flavour_id"))
            flash(f"Direct Batch {batch.batch} allocated to active Inventory {receipt.display_reference}.", "success")
            return redirect(url_for("inventory.pending_allocation"))
        except InventoryValidationError as exc:
            flash(str(exc), "error")
    return render_template(
        "inventory/direct_allocate.html", form=form, batch=batch, batch_flavours=stock_flavours.choices_for([batch.line.item_id],active_only=False).get(batch.line.item_id,()), allocation_rows=_allocation_rows_for_render(allocations),
        location_lookup_url=url_for("inventory.lookup_locations"), warehouses=active_warehouses(),
        selected_warehouse_id=selected_warehouse_id,
    )


def _life_placement_rows(lines):
    """Limit the placement-only presentation to Sierra Life physical receipts."""
    from ..procurement.models import PurchaseOrder
    from ..procurement.local_routing import sierra_supplier_condition
    from ..procurement.factory_progress import Progress
    from ..suppliers.models import Supplier

    local = {line.id:line.receipt.purchase_order_id for line in lines
             if line.receipt.source_type == INBOUND_SOURCE_PURCHASE and not line.receipt.shipment_id
             and line.receipt.purchase_order_id and line.warehouse_receipt_id}
    approved = set(db.session.scalars(
        select(PurchaseOrder.id).join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .outerjoin(Progress, Progress.po_id == PurchaseOrder.id)
        .where(PurchaseOrder.id.in_(set(local.values())),
               db.or_(sierra_supplier_condition(), Progress.po_id.is_not(None))))) if local else set()
    return {line.id for line in lines if line.receipt.incoming_handover_id or local.get(line.id) in approved}


@bp.get("/pending-allocation")
@login_required
@permission_required("pending_allocation", "view")
def pending_allocation():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import pending_facets
        return pending_facets(current_user)
    q=request.args.get("q", "").strip()
    source=request.args.get("source", "").strip().upper()
    if source not in {"", "PURCHASE", "DIRECT"}:
        source=""
    page=request.args.get("page", 1, type=int)
    allocation_page=paginate(pending_allocation_lines_statement(q, source_type=source), page=page)
    purchase_batch_ids = [
        int(batch.id)
        for line in allocation_page.items
        if line.receipt.source_type == "PURCHASE"
        for batch in line.batches
        if batch.inventory_receipt_id is not None
    ]
    placement_states = unallocated_placement_state_for_batches(purchase_batch_ids, operational=True) if purchase_batch_ids else {}
    life_ids = _life_placement_rows(allocation_page.items)
    return render_template(
        "inventory/pending_allocation.html",
        placement_details=placement_details(allocation_page.items, life_placement_ids=life_ids), life_placement_ids=life_ids, allocation_page=allocation_page, q=q, source_filter=source,
        placement_states=placement_states,
        inventory_permissions=module_permissions(current_user, "pending_allocation"),
    )


@bp.route("/pending-allocation/lines/<int:line_id>/allocate", methods=["GET", "POST"])
@login_required
@permission_required("pending_allocation", "edit")
def allocate_pending_line(line_id: int):
    from sqlalchemy.orm import selectinload
    options = [selectinload(InboundReceiptLine.batches).joinedload(
        InboundReceiptBatch.inventory_receipt).joinedload(InventoryReceipt.flavour)] if request.method == "GET" else []
    line = db.session.get(InboundReceiptLine, line_id, options=options)
    if line is None or int(line.good_qty or 0) <= 0:
        abort(404)

    if request.method == "POST":
        # These scalars are needed after the allocation service COMMIT. Do not
        # access an uninitialised ORM variable while constructing the response:
        # that previously produced HTTP 500 despite successfully moved stock.
        inbound_source_type = str(line.receipt.source_type)
        confirmed_good_qty = int(line.good_qty or 0)
        success_redirect_url = url_for("inventory.pending_allocation")
        data = request.get_json(silent=True) or {}
        batches = data.get("batches")
        if not isinstance(batches, list):
            return jsonify({"ok": False, "message": "Batch allocation rows are required."}), 400
        try:
            _validate_allocation_warehouse(
                warehouse_id=data.get("warehouse_id"),
                allocations=_nested_allocation_rows(batches),
            )
            _, inventory_receipts = allocate_inbound_line(line_id=line.id, actor_id=current_user.id, batches=batches, free_locations_only=bool(data.get("free_locations_only")), placement_token=data.get("placement_token"))
        except InventoryValidationError as exc:
            return jsonify({"ok": False, "message": str(exc)}), 400
        except Exception:
            db.session.rollback()
            current_app.logger.exception("Pending Allocation transaction failed for inbound_receipt_line_id=%s", line_id)
            return jsonify({"ok": False, "message": "Allocation could not be committed. Please contact the administrator if this persists."}), 500
        # The service has already committed. Response decoration must never
        # convert a successful stock move into a retry-inducing HTTP 500.
        already_processed = bool(getattr(line, "_placement_already_processed", False))
        try:
            refs = [row.display_reference for row in inventory_receipts]
        except Exception:
            current_app.logger.exception("Allocation committed but reference display failed for receipt line %s", line_id)
            refs = []
        # A display-only quantity is never allowed to turn a successful
        # placement into a second POST.
        try:
            placed_total = sum(int(row.get("quantity") or 0) for row in _nested_allocation_rows(batches))
        except (TypeError, ValueError):
            placed_total = None
        return jsonify({
            "ok": True, "committed": True,
            "message": ("This allocation request was already saved. No duplicate stock movement was created."
                        if already_processed else "Allocation saved." if placed_total is None else
                        f"{placed_total:,} units successfully moved from Unallocated to physical Location(s)."
                        if inbound_source_type == INBOUND_SOURCE_PURCHASE else
                        f"{confirmed_good_qty:,} Good units allocated across {len(refs)} Batch(es)."),
            "inventory_refs": refs,
            "redirect_url": success_redirect_url,
            "already_processed": already_processed,
        })

    # Force-load relationships while the request session is active. Purchase
    # receipts already exist in Inventory at the protected Unallocated position;
    # Pending Allocation now moves only the currently available quantity.
    inbound = line.receipt
    existing_batches = list(line.batches)
    if inbound.source_type == 'PURCHASE' and existing_batches and all(b.inventory_receipt_id is not None for b in existing_batches):
        existing_batches = list(db.session.scalars(select(InboundReceiptBatch)
            .join(InventoryReceipt, InventoryReceipt.id == InboundReceiptBatch.inventory_receipt_id)
            .where(InboundReceiptBatch.inbound_receipt_line_id == line.id, nonexpired_stock_predicate())
            .order_by(InboundReceiptBatch.id)))
        if not existing_batches:
            flash('No current non-expired stock remains. Review expired lots in Inventory → Expired Stock.', 'info')
            return redirect(url_for('inventory.pending_allocation'))
    placement_states = {}
    placement_target_qty = int(line.good_qty or 0)
    placement_warehouse_id = None
    if inbound.source_type == "PURCHASE" and existing_batches and all(batch.inventory_receipt_id is not None for batch in existing_batches):
        placement_states = unallocated_placement_state_for_batches([batch.id for batch in existing_batches], operational=True)
        placement_target_qty = sum(int(state.get("placeable_qty") or 0) for state in placement_states.values())
        warehouse_ids = {int(state["warehouse_id"]) for state in placement_states.values() if state.get("warehouse_id")}
        if len(warehouse_ids) == 1:
            placement_warehouse_id = next(iter(warehouse_ids))
        if not any(int(state.get("on_hand_qty") or 0) > 0 for state in placement_states.values()):
            flash("This Good receipt line has no stock remaining at the Unallocated position.", "success")
            return redirect(url_for("inventory.pending_allocation"))
    _, yesterday, tomorrow = business_date_bounds()
    life_ids = _life_placement_rows([line])
    from flask import g
    g.life_receipt_placement = bool(life_ids)
    return render_template(
        "inventory/pending_allocate.html",
        placement_details=placement_details([line], life_placement_ids=life_ids), life_placement=bool(life_ids),
        line=line, inbound=inbound, existing_batches=existing_batches,
        batch_flavours=stock_flavours.choices_for([line.item_id],active_only=False).get(line.item_id,()) if inbound.source_type=="DIRECT" else (),
        placement_states=placement_states, placement_target_qty=placement_target_qty,
        placement_warehouse_id=placement_warehouse_id,
        location_lookup_url=url_for("inventory.lookup_locations"),
        warehouses=active_warehouses(),
        mfg_max=yesterday.isoformat(), exp_min=tomorrow.isoformat(),
    )


@bp.route("/pending-allocation/<int:batch_id>/allocate", methods=["GET", "POST"])
@login_required
@permission_required("pending_allocation", "edit")
def allocate_pending_batch(batch_id: int):
    batch=db.session.get(InboundReceiptBatch, batch_id)
    if batch is None or batch.inventory_receipt_id is not None:
        abort(404)
    inbound=batch.line.receipt
    form=DirectAllocationForm()
    allocations=_allocation_payload_from_form() if request.method=="POST" else []
    selected_warehouse_id = request.form.get("warehouse_id", type=int) if request.method == "POST" else None
    if form.validate_on_submit():
        try:
            _validate_allocation_warehouse(warehouse_id=selected_warehouse_id, allocations=allocations)
            if inbound.source_type == INBOUND_SOURCE_DIRECT:
                _, inventory_receipt=allocate_direct_batch(batch_id=batch.id, actor_id=current_user.id, allocations=allocations)
            elif inbound.source_type == INBOUND_SOURCE_PURCHASE and batch.warehouse_receipt_id:
                from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.services import WarehouseReceiptValidationError, allocate_receipt
                try:
                    _, inventory_receipt, _=allocate_receipt(receipt_id=batch.warehouse_receipt_id, actor_id=current_user.id, allocations=allocations)
                except WarehouseReceiptValidationError as exc:
                    raise InventoryValidationError(str(exc)) from None
            else:
                raise InventoryValidationError("Pending allocation source is invalid.")
            flash(f"Batch {batch.batch} allocated to active Inventory {inventory_receipt.display_reference}.", "success")
            return redirect(url_for("inventory.pending_allocation"))
        except InventoryValidationError as exc:
            flash(str(exc), "error")
    elif request.method == "POST":
        flash("Check the batch, location and quantity before submitting again.", "error")
    # Legacy batch bookmarks must open the complete, current line form.
    return redirect(url_for("inventory.allocate_pending_line", line_id=batch.inbound_receipt_line_id))


@bp.get("/lookup/item-suppliers")
@login_required
def lookup_item_suppliers():
    direct_edit = module_permissions(current_user, "direct_stock_entry").edit
    inventory_edit = module_permissions(current_user, "inventory").edit
    if not (direct_edit or inventory_edit):
        abort(403)
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"ok": True, "results": []})
    pattern = f"%{q}%"
    stmt = (
        select(Supplier.id, Supplier.name, Supplier.email)
        .where(
            Supplier.is_active.is_(True),
            or_(Supplier.name.ilike(pattern), Supplier.email.ilike(pattern), Supplier.rep_name.ilike(pattern), Supplier.supplier_ref.ilike(pattern)),
        )
        .order_by(Supplier.name.asc(), Supplier.id.asc())
        .limit(20)
    )
    return jsonify({
        "ok": True,
        "results": [
            {"supplier_id": row.id, "supplier_name": row.name, "supplier_email": row.email}
            for row in db.session.execute(stmt)
        ],
    })


@bp.get("/lookup/picker-items")
@login_required
def lookup_picker_items():
    direct_edit = module_permissions(current_user, "direct_stock_entry").edit
    inventory_edit = module_permissions(current_user, "inventory").edit
    if not (direct_edit or inventory_edit):
        abort(403)
    q = request.args.get("q", "").strip()
    supplier_id = request.args.get("supplier_id", type=int)
    item_type_id = request.args.get("item_type_id", type=int)
    page = max(1, request.args.get("page", 1, type=int) or 1)
    per_page = 10
    if not (q or supplier_id is not None or item_type_id is not None):
        return jsonify({
            "ok": True, "search_required": True, "results": [], "page": 1, "per_page": per_page,
            "total": 0, "start": 0, "end": 0, "has_prev": False, "has_next": False,
        })
    if supplier_id is not None:
        supplier_row = db.session.get(Supplier, int(supplier_id)) if supplier_id > 0 else None
        if supplier_row is None or not supplier_row.is_active:
            return jsonify({"ok": False, "message": "Selected Supplier is no longer active."}), 400
    if item_type_id is not None:
        item_type_row = db.session.get(ItemType, int(item_type_id)) if item_type_id > 0 else None
        if item_type_row is None or not item_type_row.is_active:
            return jsonify({"ok": False, "message": "Selected Item Type is no longer active."}), 400

    def _statement(page_number: int):
        stmt = (
            select(
                Item.id, Item.item_code, Item.item_name, Item.nupco_code, Item.nupco_shared_code,
                Item.supplier_id, Supplier.name.label("supplier_name"),
                Item.item_type_id, ItemType.code.label("item_type"),
                func.count().over().label("total_count"),
            )
            .join(Supplier, Supplier.id == Item.supplier_id)
            .join(ItemType, ItemType.id == Item.item_type_id)
            .where(Item.is_active.is_(True), Supplier.is_active.is_(True), ItemType.is_active.is_(True))
        )
        if q:
            pattern = f"%{q}%"
            F = stock_flavours.ItemFlavour
            stmt = stmt.where(or_(Item.item_code.ilike(pattern), Item.item_name.ilike(pattern), Item.nupco_code.ilike(pattern),
                                  Item.nupco_shared_code.ilike(pattern), Item.flavours.any(F.is_active & (F.code.ilike(pattern) | F.name.ilike(pattern)))))
        if supplier_id is not None:
            stmt = stmt.where(Item.supplier_id == int(supplier_id))
        if item_type_id is not None:
            stmt = stmt.where(Item.item_type_id == int(item_type_id))
        normalized = q.casefold()
        return stmt.order_by(
            case((func.lower(Item.item_code) == normalized, 0), else_=1) if q else Item.item_name.asc(),
            Item.item_name.asc(), Item.item_code.asc(), Item.id.asc(),
        ).limit(per_page).offset((page_number - 1) * per_page)

    rows = list(db.session.execute(_statement(page)))
    if not rows and page > 1:
        page = 1
        rows = list(db.session.execute(_statement(page)))
    total = int(rows[0].total_count) if rows else 0
    results = [{
        "id": str(row.id), "item_id": str(row.id), "item_code": row.item_code, "item_name": row.item_name,
        "nupco_code": row.nupco_code or "", "nupco_shared_code":row.nupco_shared_code or "", "supplier_id": int(row.supplier_id), "supplier_name": row.supplier_name,
        "item_type_id": int(row.item_type_id), "item_type": row.item_type,
    } for row in rows]
    start_index = ((page - 1) * per_page + 1) if total else 0
    end_index = min((page - 1) * per_page + len(results), total) if total else 0
    return jsonify({
        "ok": True, "results": results, "page": page, "per_page": per_page, "total": total,
        "start": start_index, "end": end_index, "has_prev": page > 1, "has_next": page * per_page < total,
    })


@bp.get("/lookup/items")
@login_required
@inventory_edit_required
def lookup_items():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify({"ok": True, "results": []})
    from ...core.delivery_cost_access import item_cost_visibility_predicate
    normalized = q.casefold()
    prefix = normalized + "%"
    stmt = (
        select(Item.id, Item.item_code, Item.item_name,Item.nupco_code,Item.nupco_shared_code)
        .where(item_cost_visibility_predicate(current_user))
        .where(Item.is_active.is_(True), or_(func.lower(Item.item_code).like(prefix),func.lower(Item.nupco_code).like(prefix),func.lower(Item.nupco_shared_code).like(prefix)))
        .order_by(case((func.lower(Item.item_code) == normalized, 0), else_=1), Item.item_code.asc(), Item.id.asc())
        .limit(LOOKUP_LIMIT)
    )
    return jsonify({
        "ok": True,
        "results": [
            {"id": str(row.id), "nupco_code":row.nupco_code or "", "nupco_shared_code":row.nupco_shared_code or "", "item_code": row.item_code, "item_name": row.item_name}
            for row in db.session.execute(stmt)
        ],
    })


def _location_search_key(*parts) -> str:
    return re.sub(r"[^A-Z0-9]+", "", "".join(str(part or "").upper() for part in parts))


@bp.get("/lookup/locations")
@login_required
def lookup_locations():
    if not (module_permissions(current_user, "pending_allocation").edit or module_permissions(current_user, "inventory").edit or module_permissions(current_user, "warehouse_receipt").edit):
        abort(403)
    from SIERRA_HEALTHCARE.app.modules.locations.lookup import location_lookup_page
    warehouse_id = request.args.get("warehouse_id", type=int)
    if not warehouse_id:
        return jsonify({"ok": True, "results": [], "message": "Select a Warehouse."})
    warehouse = db.session.get(Warehouse, warehouse_id)
    if warehouse is None or not warehouse.is_active:
        return jsonify({"ok": False, "message": "Select an active Warehouse."}), 400
    truthy = {"1", "true", "yes", "on"}
    data = location_lookup_page(warehouse, query=request.args.get("q", ""),
        page=request.args.get("page", 1, type=int),
        source_location_id=request.args.get("source_location_id", type=int),
        relocation=str(request.args.get("relocation", "")).strip().lower() in truthy,
        free_only=str(request.args.get("free_only", "")).strip().lower() in truthy)
    response = jsonify(data)
    response.headers["Cache-Control"] = "no-store, private"
    return response


@bp.get("/<int:receipt_id>/details")
@login_required
@inventory_view_required
def inventory_details(receipt_id: int):
    receipt = db.session.execute(inventory_by_id_statement(receipt_id).where(nonexpired_stock_predicate())).scalar_one_or_none()
    if receipt is None:
        return jsonify(ok=False, message="No current non-expired stock record. Expired lots are available in Inventory → Expired Stock."), 404
    permissions = module_permissions(current_user, "inventory")
    return jsonify({"ok": True, "inventory": _receipt_payload(receipt, can_edit=permissions.edit)})


@bp.post("/relocate")
@login_required
@inventory_edit_required
def relocate_inventory_api():
    payload = request.get_json(silent=True) or {}
    try:
        result = relocate_inventory_location(
            inventory_allocation_id=payload.get("inventory_allocation_id"),
            destination_location_id=payload.get("destination_location_id"),
            quantity=payload.get("quantity"),
            request_id=payload.get("request_id"),
            actor_id=current_user.id,
            reason=payload.get("reason"),
            expected_source_location_id=payload.get("source_location_id"),
            expected_warehouse_id=payload.get("warehouse_id"),
        )
    except InventoryValidationError as exc:
        message = str(exc)
        conflict_tokens = ("changed", "active commitments", "no longer", "already has stock history", "already used")
        status = 409 if any(token in message.lower() for token in conflict_tokens) else 400
        return jsonify({"ok": False, "message": message}), status
    except Exception:
        current_app.logger.exception("Inventory relocation failed")
        return jsonify({"ok": False, "message": "Relocation could not be completed. No stock was moved."}), 500

    # The canonical service has already committed. Refresh is best-effort only.
    message = f"{int(result['quantity']):,} pcs relocated from {result['source_location']} to {result['destination_location']}."
    try:
        receipt = db.session.execute(inventory_by_id_statement(int(result["inventory_receipt_id"]))).scalar_one_or_none()
        inventory = _receipt_payload(receipt, can_edit=True) if receipt is not None else None
    except Exception:
        db.session.rollback()
        current_app.logger.warning("Relocation committed; Inventory details refresh failed for receipt_id=%s", result["inventory_receipt_id"])
        return jsonify(ok=True, relocation=result, message=message + " Refresh Inventory to see the updated details.", refresh_required=True)
    return jsonify(ok=True, relocation=result, inventory=inventory, message=message)


@bp.get("/movements")
@login_required
@inventory_view_required
def movement_history():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import movement_facets
        return movement_facets(current_user)
    filters = _movement_filters()
    page_number = request.args.get("page", 1, type=int)
    activity_id = request.args.get("open_activity", type=int)
    if activity_id:
        filters, page_number = {}, 1
    statement = movement_statement(filters=filters,include_current=False,
        activity_ids=[activity_id] if activity_id else None)
    identity_page = paginate(statement.with_only_columns(StockActivity.id,maintain_column_froms=True),page=page_number)
    identities=identity_page.items
    records={row.id:row for row in db.session.scalars(movement_statement(filters=filters,activity_ids=identities)).unique()} if identities else {}
    movement_page=Page(items=[records[i] for i in identities if i in records],page=identity_page.page,
        per_page=identity_page.per_page,total=identity_page.total)
    rows = [movement_row(activity) for activity in movement_page.items]
    scoped_inventory = None
    if filters.get("inventory_id"):
        scoped_inventory = db.session.execute(
            inventory_by_id_statement(int(filters["inventory_id"]))
        ).unique().scalar_one_or_none()
        if scoped_inventory is None:
            abort(404)
    return render_template(
        "inventory/movement_history.html",
        movement_page=movement_page,
        movement_rows=rows,
        filters=filters,
        scoped_inventory=scoped_inventory,
        warehouses=_selected_filter_records(Warehouse,filters['warehouse_id'],active_only=True),
        suppliers=_selected_filter_records(Supplier,filters['supplier_id']),
        movement_export_url=url_for("inventory.export_movement_history", **{key: value for key, value in request.args.items() if key != "page"}),
    )


@bp.get("/movements/<int:activity_id>/details")
@login_required
@inventory_view_required
def movement_history_details(activity_id: int):
    activity = db.session.execute(
        movement_statement(filters={},activity_ids=[activity_id]).where(StockActivity.id == int(activity_id)).limit(1)
    ).unique().scalar_one_or_none()
    if activity is None:
        abort(404)
    payload = movement_row(activity)
    payload["date"] = format_business_datetime(payload["date"])
    return jsonify({"ok": True, "movement": payload})


@bp.get("/movements.xlsx")
@login_required
@inventory_view_required
def export_movement_history():
    from apex_runtime.report_filters import validate, ordered
    from ...core.queue_sort import preference
    validate(ids=('inventory_id', 'warehouse_id', 'supplier_id', 'open_activity'), dates=('date_from', 'date_to'),
             choices={'action_required': ()}, fields=('po', 'item', 'batch', 'movement_type', 'current_state', 'reference', 'user', 'sort'))
    # Match the list when a movement is opened via a record link.
    activity_id = request.args.get('open_activity', type=int)
    filters = _movement_filters({}) if activity_id else _movement_filters()
    if filters['date_from'] and filters['date_to'] and filters['date_from'] > filters['date_to']:
        abort(400, description='The movement start date must not follow the end date.')
    statement = ordered(movement_statement(filters=filters, activity_ids=[activity_id] if activity_id else None),
                        StockActivity, preference, 'inventory.movement_history')
    result = db.session.execute(statement.execution_options(stream_results=True, max_row_buffer=1000)).unique().scalars().yield_per(1000)

    def rows():
        for activity in result:
            row = movement_row(activity)
            yield (
                format_business_datetime(row["date"]),
                row["po"],
                row["item_code"],
                row["nupco"],
                row["item_name"],
                row["batch"],
                row["from"],
                row["to"],
                row["movement_type"],
                row["current_state"],
                row["move_qty"] if row["move_qty"] is not None else "",
                row["qty_in"] if row["qty_in"] is not None else "",
                row["qty_out"] if row["qty_out"] is not None else "",
                row["reference"],
                row["done_by"],
                row["remark"], row["inventory_ref"], str(row["inventory_id"] or ""),
            )

    output = xlsx_response_bytes(
        ["DATE", "PO", "ITEM CODE", "NUPCO", "ITEM NAME", "BATCH", "FROM", "TO", "MOVEMENT TYPE", "CURRENT STATE", "MOVE QUANTITY", "QUANTITY IN", "QUANTITY OUT", "REFERENCE", "DONE BY", "REMARK / REASON", "INVENTORY REFERENCE", "INVENTORY RECORD ID"],
        rows(),
        report_name="Inventory Movement History",
        sheet_name="Inventory Movements",
        filters={key.replace("_", " ").title(): value for key, value in filters.items() if value},
        total_columns=["QUANTITY IN", "QUANTITY OUT"],
    )
    return send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("Inventory Movement History"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.post("/<int:receipt_id>/update")
@login_required
@inventory_edit_required
def update_inventory_popup(receipt_id: int):
    receipt = db.session.execute(inventory_by_id_statement(receipt_id)).scalar_one_or_none()
    if receipt is None:
        abort(404)
    data = request.get_json(silent=True) or {}
    edit_enabled = str(data.get("edit_enabled", "")).strip().lower() in {"1", "true", "yes", "on"}
    if not edit_enabled:
        return jsonify({"ok": False, "message": "Enable Edit before saving changes."}), 400
    allocations = data.get("allocations")
    try:
        update_receipt(
            receipt,
            actor_id=current_user.id,
            item_id=data.get("item_id"),
            allocations=allocations,
            batch=data.get("batch"),
            received_qty=data.get("received_qty"),
            mfg_date=data.get("mfg_date"),
            exp_date=data.get("exp_date"),
            edit_reason=data.get("edit_reason"),
        )
    except InventoryValidationError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Inventory update failed for receipt_id=%s", receipt_id)
        return jsonify({"ok": False, "message": "Unable to save Inventory receipt due to an internal server error."}), 500
    refreshed = db.session.execute(inventory_by_id_statement(receipt_id)).scalar_one()
    return jsonify({
        "ok": True,
        "message": f"Inventory receipt {refreshed.display_reference} updated successfully.",
        "inventory": _receipt_payload(refreshed, can_edit=True),
    })


@bp.post("/<int:receipt_id>/sfda/clear")
@login_required
@inventory_edit_required
def clear_inventory_sfda(receipt_id: int):
    data = request.get_json(silent=True) or request.form
    try:
        mark_sfda_cleared(
            receipt_id=receipt_id,
            actor_id=current_user.id,
            remark_reference=data.get("remark_reference"),
        )
    except InventoryValidationError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    except Exception:
        current_app.logger.exception("SFDA inventory clearance failed receipt_id=%s", receipt_id)
        return jsonify({"ok": False, "message": "Unable to mark SFDA Cleared. No changes were saved."}), 500
    refreshed = db.session.execute(inventory_by_id_statement(receipt_id)).scalar_one()
    return jsonify({
        "ok": True,
        "message": f"Inventory {refreshed.display_reference} marked SFDA Cleared.",
        "inventory": _receipt_payload(refreshed, can_edit=True),
    })


@bp.get("/<int:receipt_id>/allocated-breakdown")
@login_required
@inventory_view_required
def allocated_breakdown(receipt_id: int):
    receipt = db.session.execute(inventory_by_id_statement(receipt_id).where(nonexpired_stock_predicate())).unique().scalar_one_or_none()
    if receipt is None:
        abort(404)
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBatchAllocation, OperationsBatchAllocationLine, OperationsBooking
    rows = list(db.session.execute(
        select(OperationsBatchAllocationLine)
        .join(OperationsBatchAllocation, OperationsBatchAllocation.id == OperationsBatchAllocationLine.allocation_id)
        .where(OperationsBatchAllocationLine.inventory_receipt_id == receipt.id, OperationsBatchAllocation.status == "ACTIVE")
        .options(
            joinedload(OperationsBatchAllocationLine.allocation).joinedload(OperationsBatchAllocation.booking),
            joinedload(OperationsBatchAllocationLine.inventory_receipt).joinedload(InventoryReceipt.item),
            joinedload(OperationsBatchAllocationLine.location).joinedload(Location.warehouse),
        )
        .order_by(OperationsBatchAllocation.created_at.desc(), OperationsBatchAllocationLine.id.desc())
    ).scalars().unique())
    return jsonify({
        "ok": True,
        "kind": "allocated",
        "inventory_ref": receipt.display_reference,
        "total_qty": sum(int(row.allocated_qty or 0) for row in rows),
        "rows": [
            {
                "source": "Delivery Schedule",
                "reference": row.allocation.booking.booking_ref if row.allocation and row.allocation.booking else row.allocation.allocation_ref,
                "item": row.inventory_receipt.stock_name if row.inventory_receipt and row.inventory_receipt.item else receipt.stock_name,
                "batch": row.inventory_receipt.batch if row.inventory_receipt else receipt.batch,
                "location": location_display_name(row.location) if row.location else "—",
                "qty": int(row.allocated_qty or 0),
                "created_date": format_business_date(row.allocation.created_at if row.allocation else row.created_at),
                "status": "Active Allocation",
            }
            for row in rows
        ],
    })


@bp.get("/<int:receipt_id>/on-hold-breakdown")
@login_required
@inventory_view_required
def on_hold_breakdown(receipt_id: int):
    receipt = db.session.execute(inventory_by_id_statement(receipt_id).where(nonexpired_stock_predicate())).unique().scalar_one_or_none()
    if receipt is None:
        abort(404)
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
        DeliveryRequestOffer, DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine, OFFER_ACTIVE_ALLOCATION_STATUSES, active_offer_stock_predicate
    )
    rows = list(db.session.execute(
        select(DeliveryRequestOfferAllocationLine)
        .join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.id == DeliveryRequestOfferAllocationLine.offer_line_id)
        .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .where(
            DeliveryRequestOfferAllocationLine.inventory_receipt_id == receipt.id,
            active_offer_stock_predicate(),
        )
        .options(
            joinedload(DeliveryRequestOfferAllocationLine.offer_line)
                .joinedload(DeliveryRequestOfferLine.offer)
                .joinedload(DeliveryRequestOffer.delivery_request),
            joinedload(DeliveryRequestOfferAllocationLine.inventory_receipt).joinedload(InventoryReceipt.item),
            joinedload(DeliveryRequestOfferAllocationLine.location).joinedload(Location.warehouse),
        )
        .order_by(DeliveryRequestOffer.created_at.desc(), DeliveryRequestOfferAllocationLine.id.desc())
    ).scalars().unique())
    return jsonify({
        "ok": True,
        "kind": "on_hold",
        "inventory_ref": receipt.display_reference,
        "total_qty": sum(int(row.allocated_qty or 0) for row in rows),
        "rows": [
            {
                "source": "Delivery Request",
                "reference": (row.offer_line.offer.delivery_request.request_ref if row.offer_line and row.offer_line.offer and row.offer_line.offer.delivery_request else row.offer_line.offer.offer_ref),
                "item": row.inventory_receipt.stock_name if row.inventory_receipt and row.inventory_receipt.item else receipt.stock_name,
                "batch": row.inventory_receipt.batch if row.inventory_receipt else receipt.batch,
                "location": location_display_name(row.location) if row.location else "—",
                "qty": int(row.allocated_qty or 0),
                "created_date": format_business_date(row.offer_line.offer.created_at if row.offer_line and row.offer_line.offer else row.created_at),
                "status": "On Hold",
            }
            for row in rows
        ],
    })


@bp.post("/<int:receipt_id>/stock-issue/flag")
@login_required
@inventory_edit_required
def flag_inventory_stock_issue(receipt_id: int):
    data = request.get_json(silent=True) or {}
    try:
        receipt = flag_stock_issue(receipt_id=receipt_id, actor_id=current_user.id, reason=data.get("reason"))
        snapshot = load_current_inventory_snapshot([receipt.id], operational=True, display=True).get(receipt.id)
        return jsonify({"ok": True, "message": "Stock lot flagged. Physical stock remains visible but operational Available is now 0.", "inventory": _receipt_payload(receipt, can_edit=True, snapshot=snapshot)})
    except InventoryValidationError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400


@bp.post("/<int:receipt_id>/stock-issue/resolve")
@login_required
@inventory_edit_required
def resolve_inventory_stock_issue(receipt_id: int):
    data = request.get_json(silent=True) or {}
    try:
        receipt = resolve_stock_issue(receipt_id=receipt_id, actor_id=current_user.id, resolution_remark=data.get("remark"))
        snapshot = load_current_inventory_snapshot([receipt.id], operational=True, display=True).get(receipt.id)
        return jsonify({"ok": True, "message": "Stock issue resolved. Availability now follows SFDA and normal allocation rules.", "inventory": _receipt_payload(receipt, can_edit=True, snapshot=snapshot)})
    except InventoryValidationError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400


@bp.post("/<int:receipt_id>/remove-stock")
@login_required
@inventory_edit_required
def remove_inventory_stock(receipt_id: int):
    # Keep stale bookmarks and cached clients fail-closed, including admins.
    return jsonify(ok=False, message="Submit a Stock Adjustment for approval."), 410


@bp.get("/template.xlsx")
@login_required
@inventory_view_required
def download_template():
    from ...core.delivery_cost_access import item_cost_visibility_predicate
    items = list(db.session.execute(
        select(Item)
        .options(joinedload(Item.supplier), joinedload(Item.item_type_master))
        .where(Item.is_active.is_(True),item_cost_visibility_predicate(current_user))
        .order_by(Item.item_code.asc(), Item.id.asc())
    ).scalars())
    locations = list(db.session.execute(
        select(Location)
        .options(joinedload(Location.warehouse))
        .where(Location.is_active.is_(True), Location.warehouse_id.is_not(None))
        .order_by(Location.main_location.asc(), Location.rack.asc(), Location.level.asc(), Location.id.asc())
    ).scalars())
    options = stock_flavours.choices_for([i.id for i in items],active_only=False)
    output = inventory_template_bytes(
        items=[{
            "item_id": str(row.id), "item_code":stock_flavours.stock_code(row,child), "nupco_code": row.nupco_code or "",
            "nupco_shared_code":row.nupco_shared_code, "item_name":stock_flavours.stock_name(row,child),
            "flavour_id":str(child.id) if child else "",
            "supplier": row.supplier.name if row.supplier else row.manufacturer,
            "item_type": row.item_type_master.code if row.item_type_master else row.item_type,
        } for row in items for child in options.get(row.id,(None,)) if child is None or child.is_active],
        locations=[{
            "location_id": row.id, "main_location": row.warehouse_code, "rack": row.rack, "level": row.level or "",
            "display": location_display_name(row),
        } for row in locations],
    )
    return send_file(
        output,
        as_attachment=True,
        download_name="Inventory_Upload_Template.xlsx",
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.route("/upload", methods=["GET", "POST"])
@login_required
@inventory_edit_required
def upload_inventory():
    form = InventoryUploadForm()
    if form.validate_on_submit():
        upload = form.file.data
        safe_name = secure_filename(upload.filename or "inventory.xlsx")
        token = secrets.token_hex(24)
        temp_path = _preview_dir() / f"upload-{token}-{safe_name}"
        upload.save(temp_path)
        try:
            preview = validate_import_file(temp_path, expired=_expired_upload())
            preview_token = _save_preview(preview.rows)
        except InventoryValidationError as exc:
            flash(str(exc), "error")
            return render_template("inventory/upload.html", form=form)
        finally:
            temp_path.unlink(missing_ok=True)
        return redirect(url_for('.upload_preview',token=preview_token))
    return render_template("inventory/upload.html", form=form)


@bp.get('/upload/preview/<token>')
@login_required
@inventory_edit_required
def upload_preview(token):
    try:
        raw,imported_count=_load_preview(token,metadata=True)
        rows=tuple(ImportRow(**row) for row in raw)
    except InventoryValidationError as exc:
        flash(str(exc),'error');return redirect(url_for('.upload_inventory'))
    # Group identities and receipt validation use the complete upload. Only the
    # requested summary page is materialized into display dictionaries/HTML.
    groups={}
    for row in rows:
        key = row.inventory_group if _expired_upload() else (row.item_code or row.item_name, row.batch)
        groups.setdefault(key, []).append(row)
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page=list_size()
    total=len(groups);page=max(1,request.args.get('page',1,type=int) or 1)
    if (page-1)*per_page>=total:page=1
    keys=list(groups)[(page-1)*per_page:page*per_page]
    display=[]
    for key in keys:
        group=dict(ImportPreview(tuple(groups[key])).display_group_summaries(include_locations=False)[0])
        group.pop('locations',None);group.pop('rows',None)
        group['id']=groups[key][0].excel_row
        display.append(group)
    window=Page(display,page,per_page,total)
    return render_template('inventory/preview.html',preview=ImportPreview(rows),preview_page=window,
        preview_token=token,import_complete=imported_count is not None,imported_count=imported_count)


@bp.get('/upload/preview/<token>/groups/<int:group_id>/locations')
@login_required
@inventory_edit_required
def upload_preview_locations(token,group_id):
    try:rows,_=_load_preview(token,metadata=True)
    except InventoryValidationError as exc:return jsonify(ok=False,message=str(exc)),400
    first=next((row for row in rows if row['excel_row']==group_id),None)
    if first is None:return jsonify(ok=False,message='This upload group no longer exists.'),404
    key=(first.get('item_code') or first.get('item_name'),first.get('batch'))
    if _expired_upload():
        matches=[row for row in rows if row["inventory_group"] == first["inventory_group"]]
    else:
        matches=[row for row in rows if (row.get('item_code') or row.get('item_name'),row.get('batch'))==key]
    per_page=100;page=max(1,request.args.get('page',1,type=int) or 1)
    if (page-1)*per_page>=len(matches):page=1
    return jsonify(ok=True,rows=matches[(page-1)*per_page:page*per_page],total=len(matches),page=page,
        next_url=url_for('.upload_preview_locations',token=token,group_id=group_id,page=page+1) if page*per_page<len(matches) else None)


@bp.post("/upload/confirm")
@login_required
@inventory_edit_required
def confirm_upload():
    token = request.form.get("preview_token", "")
    try:
        rows = _load_preview(token)
        if any(row.get("errors") for row in rows):
            raise InventoryValidationError("Inventory import contains validation errors. No Inventory rows were imported. Correct the file and upload it again.")
        valid_rows = rows
        created = import_valid_rows(valid_rows, actor_id=current_user.id,
                                    expired_token=token if _expired_upload() else None)
        if _expired_upload():
            try:
                _preview_path(token).unlink(missing_ok=True)
            except OSError:
                pass  # The durable database claim already prevents reuse.
            flash(f"Imported {len(created)} expired receipts. Pending to Clear.", "success")
            return redirect(url_for("expired_stock.index", status="pending"))
        preview_rows = tuple(
            ImportRow(
                excel_row=int(row.get("excel_row") or 0),
                inventory_group=str(row.get("inventory_group") or ""),
                item_code=str(row.get("item_code") or ""),
                batch=str(row.get("batch") or ""),
                received_qty=str(row.get("received_qty") or ""),
                mfg_date=str(row.get("mfg_date") or ""),
                exp_date=str(row.get("exp_date") or ""),
                main_location=str(row.get("main_location") or ""),
                rack=str(row.get("rack") or ""),
                location_qty=str(row.get("location_qty") or ""),
                legacy_received_qty=str(row.get("legacy_received_qty") or ""),
                select_item_by=str(row.get("select_item_by") or ""),
                select_item=str(row.get("select_item") or ""),
                nupco_code=str(row.get("nupco_code") or ""),
                item_name=str(row.get("item_name") or ""),
                location=str(row.get("location") or ""),
                errors=tuple(row.get("errors") or ()),
            )
            for row in valid_rows
        )
        _preview_path(token).unlink(missing_ok=True)
        result_token=_save_preview(preview_rows,imported_count=len(created))
        return redirect(url_for('.upload_preview',token=result_token))
    except InventoryValidationError as exc:
        db.session.rollback()
        if _expired_upload() and re.fullmatch(r"[0-9a-f]{48}", token):
            # A committed import may have consumed its preview before the client
            # received the redirect. Only acknowledge the same actor's claim.
            from hashlib import sha256
            from sqlalchemy import text
            posted = db.session.scalar(text(
                "SELECT id FROM hc_expired_imports WHERE token_hash=:digest AND actor_id=:actor"
            ), {"digest": sha256(token.encode()).hexdigest(), "actor": current_user.id})
            if posted:
                flash("This upload was already posted. No quantities were added again.", "success")
                return redirect(url_for("expired_stock.index", status="pending"))
        flash(str(exc), "error")
        return redirect(url_for(".upload_inventory"))


@bp.get("/export.xlsx")
@login_required
@inventory_view_required
def export_inventory():
    from apex_runtime.report_filters import validate
    validate(ids=('warehouse_id', 'open_inventory'), choices={
        'action_required': ('inventory.sfda', 'inventory.issue'), 'sfda_status': (SFDA_CLEARED, SFDA_PENDING),
        'flag_status': (STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED)}, fields=())
    from .physical_export import shelf_life_fraction
    report_date = business_today()
    q = request.args.get("q", "").strip()
    sfda_status = request.args.get("sfda_status", "").strip().upper()
    if sfda_status not in {"", SFDA_CLEARED, SFDA_PENDING}:
        sfda_status = ""
    flag_status = request.args.get("flag_status", "").strip().upper()
    if flag_status not in {"", STOCK_ISSUE_CLEAR, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED}:
        flag_status = ""
    warehouse_id = request.args.get("warehouse_id", type=int)
    selected_warehouse = db.session.get(Warehouse, warehouse_id) if warehouse_id else None
    if warehouse_id and (selected_warehouse is None or not selected_warehouse.is_active):
        abort(400, description='The selected warehouse is unavailable. Reapply Search.')

    def summary_rows():
        stmt = inventory_stock_report_statement(
            q, sfda_status=sfda_status, flag_status=flag_status, warehouse_id=warehouse_id, physical_export=True, as_of=report_date
        )
        result = db.session.execute(stmt.execution_options(stream_results=True, max_row_buffer=1000)).yield_per(1000)
        for row in result:
            yield (
                row.item_code, row.nupco_code, row.item_name, row.item_type or "", row.supplier_name or "",
                row.batch, row.mfg_date, row.exp_date, shelf_life_fraction(row.mfg_date, row.exp_date, report_date), row.po_ref or "",
                int(row.total_quantity or 0), int(row.booking_allocated_qty or 0), int(row.held_stock_qty or 0),
                int(row.available_qty or 0), sfda_status_label(row.sfda_status),
                "Issue" if row.stock_issue_status == STOCK_ISSUE_ACTIVE else ("Resolved" if row.stock_issue_status == STOCK_ISSUE_RESOLVED else "Clear"),
                (row.stock_issue_reason or "") if row.stock_issue_status in {STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED} else "",
                row.inventory_references or "",
            )

    def location_rows():
        stmt = inventory_stock_report_location_statement(
            q, sfda_status=sfda_status, flag_status=flag_status, warehouse_id=warehouse_id, physical_export=True, as_of=report_date
        )
        result = db.session.execute(stmt.execution_options(stream_results=True, max_row_buffer=1000)).yield_per(1000)
        for row in result:
            full_location = format_location_display(row.warehouse_code, row.rack, row.level, location_kind=row.location_kind, aisle_name=row.aisle_name)
            yield (
                row.item_code, row.nupco_code, row.item_name, row.item_type or "", row.supplier_name or "",
                row.batch, row.mfg_date, row.exp_date, shelf_life_fraction(row.mfg_date, row.exp_date, report_date), row.po_ref or "",
                row.warehouse_code or "", row.rack or "", row.level or "", full_location,
                int(row.location_qty or 0), int(row.booking_allocated_qty or 0), int(row.held_stock_qty or 0),
                int(row.available_qty or 0), sfda_status_label(row.sfda_status),
                "Issue" if row.stock_issue_status == STOCK_ISSUE_ACTIVE else ("Resolved" if row.stock_issue_status == STOCK_ISSUE_RESOLVED else "Clear"),
                (row.stock_issue_reason or "") if row.stock_issue_status in {STOCK_ISSUE_ACTIVE, STOCK_ISSUE_RESOLVED} else "",
                row.inventory_references or "",
            )

    export_filters = {
        "Search": q,
        "SFDA": sfda_status_label(sfda_status) if sfda_status else "All",
        "Flag": (
            "Issue" if flag_status == STOCK_ISSUE_ACTIVE
            else "Resolved" if flag_status == STOCK_ISSUE_RESOLVED
            else "Clear" if flag_status == STOCK_ISSUE_CLEAR
            else "All"
        ),
        "Warehouse": selected_warehouse.warehouse_code if selected_warehouse else "All",
    }

    output = xlsx_multi_sheet_response_bytes([
        {
            "name": "Inventory Summary",
            "headers": [
                "Item Code", "NUPCO Code", "Item Name", "Item Type", "Supplier", "Batch",
                "MFG Date", "EXP Date", "Shelf Life Percentage", "PO", "On Hand Quantity", "Booked Quantity", "Held Stock",
                "Available Quantity", "SFDA Status", "Flag Status", "Flag Reason", "Inventory References / Record IDs",
            ],
            "rows": summary_rows(),
            "number_formats": {"Shelf Life Percentage": "0.00%"},
        },
        {
            "name": "Inventory by Location",
            "headers": [
                "Item Code", "NUPCO Code", "Item Name", "Item Type", "Supplier", "Batch",
                "MFG Date", "EXP Date", "Shelf Life Percentage", "PO", "Warehouse", "Rack", "Level", "Full Location",
                "Location Quantity", "Booked Quantity", "Held Stock", "Available Quantity",
                "SFDA Status", "Flag Status", "Flag Reason", "Inventory References / Record IDs",
            ],
            "rows": location_rows(),
            "number_formats": {"Shelf Life Percentage": "0.00%"},
        },
    ], report_name="Inventory Report", filters={**export_filters, "Business Date": report_date}, generated_date=report_date)
    return send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("APEX_Inventory_Report"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

