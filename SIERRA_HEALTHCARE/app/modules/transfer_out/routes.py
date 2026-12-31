from __future__ import annotations

import json
from uuid import uuid4
from ..items.flavours import stock_code, stock_name
from collections import OrderedDict

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename, xlsx_response_bytes, EXCEL_RECORD_COUNT, excel_total_metric
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required, verify_current_password
from SIERRA_HEALTHCARE.app.core.timezone import business_today, format_business_date, format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.transfer_out.queries import (
    active_batches_for_item_statement,
    active_item_lookup_statement,
    active_locations_for_inventory_statement,
    active_locations_for_inventory_ids_statement,
    active_return_location_lookup_statement,
    active_stock_lookup_statement,
    transferable_supplier_lookup_statement,
    item_master_supplier_lookup_statement,
    export_lines_statement,
    replacement_original_po_lines_statement,
    stock_sources_by_ids_statement,
    transfer_out_by_id_statement,
    transfer_out_list_statement,
    transfer_out_pdf_statement,
)
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut, TransferOutReturn
from SIERRA_HEALTHCARE.app.modules.transfer_out.navigation import history_source_filter, visible_transfer_statement
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display, location_display_name
from SIERRA_HEALTHCARE.app.modules.transfer_out.pdf import build_transfer_out_pdf, transfer_out_pdf_filename
from SIERRA_HEALTHCARE.app.modules.transfer_out.services import (
    DESTINATION_TYPES, EXPIRED_OR_DAMAGED_DESTINATION, TransferOutValidationError, confirm_transfer_out, confirm_transfer_return,
)

bp = Blueprint("transfer_out", __name__, url_prefix="/transfer-out", template_folder="templates")
transfer_out_view_required = permission_required("transfer_out", "view")
transfer_out_edit_required = permission_required("transfer_out", "edit")
LOOKUP_LIMIT = 20


def _submitted_lines() -> list[dict]:
    source_ids = request.form.getlist("allocation_id")
    quantities = request.form.getlist("transfer_qty")
    size = max(len(source_ids), len(quantities))
    return [
        {
            "allocation_id": source_ids[index] if index < len(source_ids) else "",
            "quantity": quantities[index] if index < len(quantities) else "",
        }
        for index in range(size)
        if (source_ids[index] if index < len(source_ids) else "") or (quantities[index] if index < len(quantities) else "")
    ]


def _submitted_replacement_original_lines() -> list[dict]:
    raw = request.form.get("replacement_original_payload", "").strip()
    if not raw:
        return []
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        raise TransferOutValidationError("Original Item selection is invalid. Review the Replacement reference items.") from None
    if not isinstance(payload, list):
        raise TransferOutValidationError("Original Item selection is invalid.")
    return payload


def _submitted_replacement_pairs() -> list[dict]:
    raw = request.form.get("replacement_pair_payload", "").strip()
    if not raw:
        return []
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        raise TransferOutValidationError("Replacement pair selection is invalid. Review each Original -> Replacement pair.") from None
    if not isinstance(payload, list):
        raise TransferOutValidationError("Replacement pair selection is invalid.")
    return payload


def _render_line_rows(lines: list[dict]) -> list[dict]:
    ids: list[int] = []
    for line in lines:
        try:
            value = int(line.get("allocation_id"))
            if value > 0:
                ids.append(value)
        except (TypeError, ValueError):
            pass
    details = {
        int(row.allocation_id): row
        for row in db.session.execute(stock_sources_by_ids_statement(ids))
    } if ids else {}
    result = []
    for line in lines:
        try:
            allocation_id = int(line.get("allocation_id"))
        except (TypeError, ValueError):
            allocation_id = None
        source = details.get(allocation_id)
        result.append({
            "allocation_id": allocation_id or "",
            "quantity": str(line.get("quantity") or ""),
            "inventory_id": int(source.inventory_id) if source else None,
            "inventory_ref": source.inventory_ref if source else "",
            "item_id": int(source.item_id) if source else None,
            "item_code": source.item_code if source else "",
            "nupco_code": source.nupco_code if source else "",
            "item_name": source.item_name if source else "",
            "batch": source.batch if source else "", "flavour": source.flavour if source else None,
            "base_code": source.base_code if source else "", "base_name":source.base_name if source else "",
            "mfg_date": format_business_date(source.mfg_date) if source else "",
            "exp_date": format_business_date(source.exp_date) if source else "",
            "location_id": int(source.location_id) if source else None,
            "main_location": source.main_location if source else "",
            "warehouse_code": source.warehouse_code if source else "",
            "rack": source.rack if source else "",
            "level": source.level if source else "",
            "location": format_location_display(source.warehouse_code, source.rack, source.level, location_kind=getattr(source, "location_kind", None), aisle_name=getattr(source, "aisle_name", None)) if source else "",
            "available_qty": int(source.available_qty) if source else 0,
        })
    return result


def _return_groups_payload(transfer) -> list[dict]:
    grouped: OrderedDict[int, dict] = OrderedDict()
    for line in transfer.lines:
        receipt = line.inventory_receipt
        group = grouped.setdefault(
            int(receipt.id),
            {
                "inventory_id": int(receipt.id),
                "inventory_ref": receipt.display_reference,
                "item_id": int(line.item_id),
                "item_code": stock_code(line.item, receipt.flavour),
                "nupco_code": line.item.nupco_code,
                "item_name": stock_name(line.item, receipt.flavour),
                "batch": line.batch,
                "mfg_date": format_business_date(line.mfg_date),
                "exp_date": format_business_date(line.exp_date),
                "transferred_qty": 0,
                "returned_qty": 0,
                "returnable_qty": 0,
            },
        )
        group["transferred_qty"] += int(line.quantity)
        group["returned_qty"] += int(line.returned_quantity)
        group["returnable_qty"] += int(line.returnable_quantity)
    return list(grouped.values())


def _detail_payload(transfer, *, can_return: bool = False) -> dict:
    from .presentation import transfer_delivery_details
    delivery_details = transfer_delivery_details(transfer)
    operations_booking = None
    if transfer.source_type == "Internal Transfer":
        # Exact reverse lineage comes from the booking's FK to this Transfer Out.
        # source_record_id remains an additional source pointer, but is not used
        # to infer lineage because other Internal Transfer workflows may coexist.
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
        operations_booking = db.session.execute(
            select(OperationsBooking).where(OperationsBooking.transfer_out_id == int(transfer.id)).limit(1)
        ).scalar_one_or_none()
    grouped: OrderedDict[int, dict] = OrderedDict()
    for line in transfer.lines:
        receipt = line.inventory_receipt
        group = grouped.setdefault(
            int(receipt.id),
            {
                "inventory_id": int(receipt.id),
                "inventory_ref": receipt.display_reference,
                "po_ref": receipt.purchase_order.po_ref if receipt.purchase_order else None,
                "shipment_ref": receipt.shipment.shipment_ref if receipt.shipment else None,
                "warehouse_receipt_ref": receipt.warehouse_receipt.receipt_ref if receipt.warehouse_receipt else None,
                "item_id": int(line.item_id),
                "item_code": stock_code(line.item, receipt.flavour),
                "nupco_code": line.item.nupco_code,
                "item_name": stock_name(line.item, receipt.flavour),
                "batch": line.batch,
                "mfg_date": format_business_date(line.mfg_date),
                "exp_date": format_business_date(line.exp_date),
                "quantity": 0,
                "returned_qty": 0,
                "still_out_qty": 0,
                "sources": [],
            },
        )
        returned = int(line.returned_quantity)
        group["quantity"] += int(line.quantity)
        group["returned_qty"] += returned
        group["still_out_qty"] += max(0, int(line.quantity) - returned)
        group["sources"].append({
            "line_id": int(line.id),
            "replacement_pair_id": int(line.replacement_pair_id) if line.replacement_pair_id else None,
            "allocation_id": int(line.inventory_receipt_location_id),
            "location_id": int(line.location_id),
            "main_location": line.location.main_location,
            "warehouse_code": line.location.warehouse_code,
            "rack": line.location.rack,
            "level": line.location.level,
            "location": location_display_name(line.location),
            "quantity": int(line.quantity),
            "returned_qty": returned,
            "still_out_qty": max(0, int(line.quantity) - returned),
        })

    return_history = [
        {
            "id": str(row.id),
            "return_ref": row.return_ref,
            "quantity": int(row.total_quantity),
            "location_count": int(row.location_count),
            "reason": row.reason,
            "performed_by": row.confirmer.username if row.confirmer else "System / former user",
            "date": format_business_date(row.confirmed_at),
        }
        for row in transfer.returns
        if row.status == "Confirmed"
    ]
    returnable = int(transfer.still_out_quantity)
    replacement_originals = [
        {
            "id": int(row.id),
            "purchase_order_id": int(row.purchase_order_id) if row.purchase_order_id else None,
            "purchase_order_line_id": int(row.purchase_order_line_id) if row.purchase_order_line_id else None,
            "po_ref": row.purchase_order.po_ref if row.purchase_order else "",
            "item_id": int(row.item_id),
            "item_ref": row.item.item_ref if row.item else "",
            "item_code": row.item.item_code if row.item else "",
            "nupco_code": row.item.nupco_code if row.item else "",
            "item_name": row.item.item_name if row.item else "",
            "reference_qty": int(row.reference_qty),
            "replacement_item_id": int(row.replacement_item_id) if row.replacement_item_id else None,
            "replacement_item_code": row.replacement_item.item_code if row.replacement_item else "",
            "replacement_item_name": row.replacement_item.item_name if row.replacement_item else "",
            "replacement_qty": int(row.replacement_qty) if row.replacement_qty is not None else None,
        }
        for row in transfer.replacement_original_lines
    ]
    return {
        "id": transfer.id,
        "connection_scope": "TRANSFER_OUT",
        "connection_management_allowed": bool(module_permissions(current_user, "transfer_out").edit and
            module_permissions(current_user, "invoices").view and transfer.destination_type in ("Customer", "Hospital")),
        "transfer_ref": transfer.transfer_ref,
        "replacement_mode": bool(transfer.replacement_mode),
        "type_label": transfer.type_label,
        "replacement_original_lines": replacement_originals,
        "status": transfer.return_status_label,
        "source_type": transfer.source_type,
        "destination_type": transfer.destination_type,
        "destination_name": transfer.destination_name,
        "destination_display": transfer.destination_label,
        "delivery_details": delivery_details,
        "is_expired_or_damaged": transfer.is_expired_or_damaged,
        "external_reference": transfer.external_reference,
        "operations_booking": ({
            "booking_ref": operations_booking.booking_ref,
            "operations_id": int(operations_booking.operations_entry_id),
            "po_number": operations_booking.operations_entry.order.external_po_number if operations_booking.operations_entry and operations_booking.operations_entry.order else "",
            "line_number": operations_booking.operations_entry.line_number if operations_booking.operations_entry else "",
        } if operations_booking is not None else None),
        "transfer_date": format_business_date(transfer.transfer_date),
        "remarks": transfer.remarks,
        "created_by": transfer.creator.username if transfer.creator else "System / former user",
        "created_at": format_business_datetime(transfer.created_at),
        "confirmed_by": transfer.confirmer.username if transfer.confirmer else "System / former user",
        "confirmed_at": format_business_datetime(transfer.confirmed_at),
        "item_count": transfer.unique_item_count,
        "batch_count": transfer.batch_count,
        "location_count": transfer.location_count,
        "total_quantity": int(transfer.total_quantity),
        "returned_quantity": int(transfer.returned_quantity),
        "still_out_quantity": returnable,
        "returnable_quantity": returnable,
        "return_action_url": url_for("transfer_out.return_transfer", transfer_id=transfer.id) if can_return and returnable > 0 else None,
        "pdf_url": url_for("transfer_out.download_transfer_pdf", transfer_id=transfer.id),
        "returns": return_history,
        "batches": list(grouped.values()),
    }


@bp.get("/")
@login_required
@transfer_out_view_required
def list_transfers():
    q = request.args.get("q", "").strip()
    page = request.args.get("page", 1, type=int)
    try:
        source_filter = history_source_filter(current_user, request.args)
    except ValueError as exc:
        abort(400, description=str(exc))
    except PermissionError as exc:
        abort(403, description=str(exc))
    stmt = visible_transfer_statement(current_user, transfer_out_list_statement(q, include_details=False))
    if source_filter is not None:
        stmt = stmt.where(TransferOut.id.in_(source_filter['transfer_ids']))
    if 'quick_jump' in request.args:
        from apex_runtime.quick_jump import transfer_filter
        stmt = transfer_filter(stmt, TransferOut)
    open_id = request.args.get("open_transfer", type=int)
    if open_id:
        if source_filter is not None and open_id not in source_filter['transfer_ids']:
            abort(404)
        if db.session.scalar(visible_transfer_statement(current_user,
            select(TransferOut.id).where(TransferOut.id == open_id))) is None:
            abort(404)
        stmt = stmt.where(TransferOut.id == open_id)
        page = 1
    transfer_page = paginate(stmt, page=page, per_page=10)
    from .queries import transfer_card_rows
    from SIERRA_HEALTHCARE.app.core.pagination import Page
    transfer_page = Page(transfer_card_rows(transfer_page.items), transfer_page.page, transfer_page.per_page, transfer_page.total)
    permissions = module_permissions(current_user, "transfer_out")
    return render_template(
        "transfer_out/list.html",
        transfer_page=transfer_page,
        q=q,
        transfer_out_permissions=permissions,
        source_filter=source_filter,
    )


def _json_requested() -> bool:
    return request.accept_mimetypes.best == "application/json" or request.headers.get("X-Requested-With") == "XMLHttpRequest"


@bp.route("/new", methods=["GET", "POST"])
@login_required
@transfer_out_edit_required
def new_transfer():
    if request.method == "GET" and request.args.get("internal") != "1":
        source_kind = request.args.get("source_kind") or {"Invoice": "INVOICE", "Delivery Note": "DELIVERY_NOTE"}.get(request.args.get("source_type"))
        return redirect(url_for("customer_delivery.prepare", source_kind=source_kind,
            source_id=request.args.get("source_id") or request.args.get("source_record_id")))
    from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
    internal_destinations = list(db.session.scalars(select(Warehouse).where(Warehouse.is_active.is_(True))
        .order_by(Warehouse.warehouse_code, Warehouse.id)))
    values = {
        "destination_type": request.form.get("destination_type", ""),
        "destination_name": request.form.get("destination_name", ""),
        "external_reference": request.form.get("external_reference", ""),
        "transfer_date": request.form.get("transfer_date", business_today().isoformat()),
        "remarks": request.form.get("remarks", ""),
        "replacement_mode": "normal",
        "destination_warehouse_id": request.form.get("destination_warehouse_id", ""),
    }
    lines = _submitted_lines() if request.method == "POST" else []
    original_lines = []
    replacement_pairs = []
    if request.method == "POST":
        try:
            if values["destination_type"] not in {"Branch", "Other Warehouse", EXPIRED_OR_DAMAGED_DESTINATION}:
                raise TransferOutValidationError("Connect an Invoice or Delivery Note through Customer Delivery before confirming a customer Transfer Out.")
            special_destination = values["destination_type"] == EXPIRED_OR_DAMAGED_DESTINATION
            destination_id = None
            if not special_destination:
                raw_destination = values["destination_warehouse_id"]
                if not raw_destination.isascii() or not raw_destination.isdigit():
                    raise TransferOutValidationError("Select an existing active destination Warehouse or Branch.")
                destination_id = int(raw_destination)
                destination = next((row for row in internal_destinations if row.id == destination_id), None)
                if destination is None:
                    raise TransferOutValidationError("The selected destination is not an active Warehouse or Branch.")
                values["destination_name"] = destination.warehouse_name
            if special_destination:
                values["destination_name"] = ""
                values["replacement_mode"] = ""
            elif values["replacement_mode"] not in {"normal", "replacement"}:
                raise TransferOutValidationError("Select No Replacement or Replacement before continuing.")
            if not special_destination and values["replacement_mode"] == "replacement":
                replacement_pairs = _submitted_replacement_pairs()
                if not replacement_pairs:
                    original_lines = _submitted_replacement_original_lines()
            transfer = confirm_transfer_out(
                actor_id=current_user.id,
                destination_type=values["destination_type"],
                destination_name=values["destination_name"],
                external_reference=values["external_reference"],
                transfer_date=values["transfer_date"],
                remarks=values["remarks"],
                lines=lines,
                replacement_mode=(not special_destination and values["replacement_mode"] == "replacement"),
                original_lines=original_lines,
                replacement_pairs=replacement_pairs,
                _internal_destination_id=destination_id,
                verification_key=request.form.get("verification_key"),
            )
            success_message = f"{transfer.transfer_ref} confirmed successfully. {transfer.total_quantity:,} units transferred out."
            redirect_url = url_for("transfer_out.list_transfers", open_transfer=transfer.id)
            if _json_requested():
                return jsonify({
                    "ok": True,
                    "message": success_message,
                    "transfer_ref": transfer.transfer_ref,
                    "transfer_id": int(transfer.id),
                    "total_quantity": int(transfer.total_quantity),
                    "replacement_mode": bool(transfer.replacement_mode),
                    "type_label": transfer.type_label,
                    "redirect_url": redirect_url,
                })
            flash(success_message, "success")
            return redirect(redirect_url)
        except TransferOutValidationError as exc:
            if _json_requested():
                return jsonify({"ok": False, "message": str(exc), **_return_error_context(str(exc))}), 400
            flash(str(exc), "error")
        except Exception:
            current_app.logger.exception("Transfer Out confirmation failed")
            message = "Unable to create Transfer Out. No stock was deducted."
            if _json_requested():
                return jsonify({"ok": False, "message": message, "step": 4}), 500
            flash(message, "error")
    item_type_rows = db.session.execute(
        select(ItemType).where(ItemType.is_active.is_(True)).order_by(ItemType.code.asc(), ItemType.id.asc())
    ).scalars().all()
    item_type_options = [{"id": int(row.id), "code": row.code, "name": row.name} for row in item_type_rows]
    return render_template(
        "transfer_out/new.html",
        values=values,
        line_rows=_render_line_rows(lines),
        replacement_original_rows=original_lines,
        replacement_pair_rows=replacement_pairs,
        destination_types=("Branch", "Other Warehouse", EXPIRED_OR_DAMAGED_DESTINATION),
        item_type_options=item_type_options, internal_transfer=True, internal_destinations=internal_destinations,
    )


@bp.get("/lookup/replacement-original-lines")
@login_required
@transfer_out_edit_required
def lookup_replacement_original_lines():
    q = request.args.get("q", "").strip()
    supplier = request.args.get("supplier", "").strip()
    supplier_id = request.args.get("supplier_id", type=int)
    if supplier_id is not None:
        if supplier_id <= 0:
            return jsonify({"ok": False, "message": "Selected Supplier is invalid."}), 400
        supplier_row = db.session.get(Supplier, int(supplier_id))
        if supplier_row is None or not supplier_row.is_active:
            return jsonify({"ok": False, "message": "Selected Supplier is no longer active."}), 400
    item_type = request.args.get("item_type", "").strip().upper()
    item_type_id = request.args.get("item_type_id", type=int)
    if item_type_id is not None:
        if item_type_id <= 0:
            return jsonify({"ok": False, "message": "Item Type filter is invalid."}), 400
        item_type_row = db.session.get(ItemType, int(item_type_id))
        if item_type_row is None or not item_type_row.is_active:
            return jsonify({"ok": False, "message": "Selected Item Type is no longer active."}), 400
    elif item_type not in {"", "GF", "FL", "LP", "NA"}:
        return jsonify({"ok": False, "message": "Item Type filter is invalid."}), 400
    destination_name = request.args.get("destination_name", "").strip()
    excluded_item_ids = tuple(sorted({
        int(value) for value in request.args.getlist("exclude_item_id")
        if str(value).isdigit() and int(value) > 0
    }))
    page = max(1, request.args.get("page", 1, type=int) or 1)
    per_page = 10
    if not (q or supplier_id is not None or item_type_id is not None or supplier or item_type):
        return jsonify({
            "ok": True, "search_required": True, "destination_name": destination_name,
            "source": "ITEM_MASTER", "inventory_restricted": False, "shipment_restricted": False,
            "results": [], "page": 1, "per_page": per_page, "total": 0, "start": 0, "end": 0,
            "has_prev": False, "has_next": False,
        })
    rows = list(db.session.execute(replacement_original_po_lines_statement(
        q, supplier=supplier, supplier_id=supplier_id, item_type=item_type, item_type_id=item_type_id, exclude_item_ids=excluded_item_ids, page=page, limit=per_page
    )))
    if not rows and page > 1:
        page = 1
        rows = list(db.session.execute(replacement_original_po_lines_statement(
            q, supplier=supplier, supplier_id=supplier_id, item_type=item_type, item_type_id=item_type_id, exclude_item_ids=excluded_item_ids, page=page, limit=per_page
        )))
    total = int(rows[0].total_count) if rows else 0
    results = [
        {
            "purchase_order_id": None,
            "purchase_order_line_id": None,
            "po_ref": None,
            "item_id": int(row.item_id),
            "item_ref": row.item_ref,
            "item_code": row.item_code,
            "nupco_code": row.nupco_code,
            "item_name": row.item_name,
            "item_type": row.item_type or "NA",
            "item_type_id": int(row.item_type_id),
            "manufacturer": row.manufacturer,
            "supplier_id": int(row.supplier_id),
            "supplier_name": row.supplier_name,
            "supplier_email": row.supplier_email or "",
        }
        for row in rows
    ]
    start = ((page - 1) * per_page + 1) if total else 0
    end = min((page - 1) * per_page + len(results), total) if total else 0
    return jsonify({
        "ok": True,
        "destination_name": destination_name,
        "source": "ITEM_MASTER",
        "inventory_restricted": False,
        "shipment_restricted": False,
        "results": results,
        "page": page,
        "per_page": per_page,
        "total": total,
        "start": start,
        "end": end,
        "has_prev": page > 1,
        "has_next": page * per_page < total,
    })


@bp.get("/lookup/suppliers")
@login_required
@transfer_out_edit_required
def lookup_suppliers():
    q = request.args.get("q", "").strip()
    scope = request.args.get("scope", "stock").strip().lower()
    allow_expired = request.args.get("destination_type", "").strip() == EXPIRED_OR_DAMAGED_DESTINATION
    if scope == "reference":
        rows = list(db.session.execute(item_master_supplier_lookup_statement(q, limit=10)))
    else:
        rows = list(db.session.execute(transferable_supplier_lookup_statement(q, today=business_today(), limit=10, allow_expired=allow_expired)))
    return jsonify({
        "ok": True,
        "results": [
            {
                "supplier_id": int(row.supplier_id),
                "supplier_name": row.supplier_name,
                "supplier_email": row.supplier_email or "",
                "item_count": int(row.item_count or 0),
            }
            for row in rows
        ],
    })


@bp.get("/lookup/items")
@login_required
@transfer_out_edit_required
def lookup_items():
    q = request.args.get("q", "").strip()
    supplier = request.args.get("supplier", "").strip()
    supplier_id = request.args.get("supplier_id", type=int)
    replacement_mode = request.args.get("replacement", "").strip() == "1"
    if supplier_id is not None:
        if supplier_id <= 0:
            return jsonify({"ok": False, "message": "Selected Supplier is invalid."}), 400
        supplier_row = db.session.get(Supplier, int(supplier_id))
        if supplier_row is None or not supplier_row.is_active:
            return jsonify({"ok": False, "message": "Selected Supplier is no longer active."}), 400
    allow_expired = request.args.get("destination_type", "").strip() == EXPIRED_OR_DAMAGED_DESTINATION
    item_type = request.args.get("item_type", "").strip().upper()
    item_type_id = request.args.get("item_type_id", type=int)
    if item_type_id is not None:
        if item_type_id <= 0:
            return jsonify({"ok": False, "message": "Item Type filter is invalid."}), 400
        item_type_row = db.session.get(ItemType, int(item_type_id))
        if item_type_row is None or not item_type_row.is_active:
            return jsonify({"ok": False, "message": "Selected Item Type is no longer active."}), 400
    elif item_type not in {"", "GF", "FL", "LP", "NA"}:
        return jsonify({"ok": False, "message": "Item Type filter is invalid."}), 400
    excluded_item_ids = tuple(sorted({
        int(value) for value in request.args.getlist("exclude_item_id")
        if str(value).isdigit() and int(value) > 0
    }))
    page = max(1, request.args.get("page", 1, type=int) or 1)
    per_page = 10
    if not (q or supplier_id is not None or item_type_id is not None or supplier or item_type):
        return jsonify({
            "ok": True, "search_required": True, "results": [], "page": 1, "per_page": per_page,
            "total": 0, "start": 0, "end": 0, "has_prev": False, "has_next": False,
            "replacement_mode": replacement_mode,
        })
    rows = list(db.session.execute(active_item_lookup_statement(
        q, today=business_today(), supplier=supplier, supplier_id=supplier_id, item_type=item_type, item_type_id=item_type_id,
        exclude_item_ids=excluded_item_ids, page=page, limit=10, allow_expired=allow_expired
    )))
    if not rows and page > 1:
        page = 1
        rows = list(db.session.execute(active_item_lookup_statement(
            q, today=business_today(), supplier=supplier, supplier_id=supplier_id, item_type=item_type, item_type_id=item_type_id,
            exclude_item_ids=excluded_item_ids, page=page, limit=10, allow_expired=allow_expired
        )))
    total = int(rows[0].total_count) if rows else 0
    results = [
        {
            "item_id": int(row.item_id),
            "item_code": row.item_code,
            "nupco_code": row.nupco_code,
            "item_name": row.item_name,
            "item_type": row.item_type,
            "item_type_id": int(row.item_type_id),
            "supplier_id": int(row.supplier_id),
            "supplier_name": row.supplier_name,
            "supplier_email": row.supplier_email,
            "available_qty": int(row.available_qty),
            "batch_count": int(row.batch_count),
        }
        for row in rows
    ]
    start = ((page - 1) * per_page + 1) if total else 0
    end = min((page - 1) * per_page + len(results), total) if total else 0
    return jsonify({
        "ok": True,
        "results": results,
        "page": page,
        "per_page": per_page,
        "total": total,
        "start": start,
        "end": end,
        "has_prev": page > 1,
        "has_next": page * per_page < total,
    })


@bp.get("/lookup/replacement-pair-stock")
@login_required
@transfer_out_edit_required
def lookup_replacement_pair_stock():
    item_id = request.args.get("item_id", type=int)
    if not item_id or item_id <= 0:
        return jsonify({"ok": False, "message": "Select a valid Replacement Item."}), 400
    batch_rows = list(db.session.execute(active_batches_for_item_statement(item_id, today=business_today(), allow_expired=False)))
    inventory_ids = [int(row.inventory_id) for row in batch_rows]
    location_rows = list(db.session.execute(active_locations_for_inventory_ids_statement(inventory_ids, today=business_today(), allow_expired=False))) if inventory_ids else []
    return jsonify({
        "ok": True,
        "item_id": int(item_id),
        "results": [
            {
                "allocation_id": int(row.allocation_id),
                "inventory_id": int(row.inventory_id),
                "inventory_ref": row.inventory_ref,
                "item_id": int(row.item_id),
                "item_code": row.item_code,
                "nupco_code": row.nupco_code,
                "item_name": row.item_name,
                "batch": row.batch, "flavour": getattr(row, "flavour", None),
                "mfg_date": format_business_date(row.mfg_date),
                "exp_date": format_business_date(row.exp_date),
                "location_id": int(row.location_id),
                "main_location": row.main_location,
                "warehouse_code": row.warehouse_code,
                "rack": row.rack,
                "level": row.level,
                "location": format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)),
                "available_qty": int(row.available_qty),
            }
            for row in location_rows
        ],
    })


@bp.get("/lookup/items/<int:item_id>/batches")
@login_required
@transfer_out_edit_required
def lookup_batches(item_id: int):
    allow_expired = request.args.get("destination_type", "").strip() == EXPIRED_OR_DAMAGED_DESTINATION
    rows = list(db.session.execute(active_batches_for_item_statement(item_id, today=business_today(), allow_expired=allow_expired)))
    results = []
    for index, row in enumerate(rows):
        results.append({
            "inventory_id": int(row.inventory_id),
            "inventory_ref": row.inventory_ref,
            "item_id": int(row.item_id),
            "item_code": row.item_code,
            "nupco_code": row.nupco_code,
            "item_name": row.item_name,
            "batch": row.batch, "flavour": getattr(row, "flavour", None),
            "mfg_date": format_business_date(row.mfg_date),
            "exp_date": format_business_date(row.exp_date),
            "available_qty": int(row.available_qty),
            "location_count": int(row.location_count),
            "recommended": index == 0,
        })
    return jsonify({"ok": True, "results": results})


@bp.get("/lookup/batches/<int:inventory_id>/locations")
@login_required
@transfer_out_edit_required
def lookup_locations(inventory_id: int):
    allow_expired = request.args.get("destination_type", "").strip() == EXPIRED_OR_DAMAGED_DESTINATION
    rows = list(db.session.execute(active_locations_for_inventory_statement(inventory_id, today=business_today(), allow_expired=allow_expired)))
    results = [
        {
            "allocation_id": int(row.allocation_id),
            "inventory_id": int(row.inventory_id),
            "inventory_ref": row.inventory_ref,
            "item_id": int(row.item_id),
            "item_code": row.item_code,
            "nupco_code": row.nupco_code,
            "item_name": row.item_name,
            "batch": row.batch, "flavour": getattr(row, "flavour", None),
            "mfg_date": format_business_date(row.mfg_date),
            "exp_date": format_business_date(row.exp_date),
            "location_id": int(row.location_id),
            "main_location": row.main_location,
            "warehouse_code": row.warehouse_code,
            "rack": row.rack,
            "level": row.level,
            "location": format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)),
            "available_qty": int(row.available_qty),
        }
        for row in rows
    ]
    return jsonify({"ok": True, "results": results})


@bp.get("/lookup/batch-locations")
@login_required
@transfer_out_edit_required
def lookup_batch_locations():
    raw_ids = request.args.getlist("inventory_id")
    if not raw_ids:
        raw_csv = str(request.args.get("inventory_ids") or "").strip()
        raw_ids = [part.strip() for part in raw_csv.split(",") if part.strip()]
    inventory_ids: list[int] = []
    for raw in raw_ids[:20]:
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value > 0 and value not in inventory_ids:
            inventory_ids.append(value)
    if not inventory_ids:
        return jsonify({"ok": False, "message": "Select at least one valid Batch."}), 400

    allow_expired = request.args.get("destination_type", "").strip() == EXPIRED_OR_DAMAGED_DESTINATION
    rows = list(db.session.execute(active_locations_for_inventory_ids_statement(inventory_ids, today=business_today(), allow_expired=allow_expired)))
    groups: dict[str, list[dict]] = {str(value): [] for value in inventory_ids}
    for row in rows:
        groups.setdefault(str(int(row.inventory_id)), []).append({
            "allocation_id": int(row.allocation_id),
            "inventory_id": int(row.inventory_id),
            "inventory_ref": row.inventory_ref,
            "item_id": int(row.item_id),
            "item_code": row.item_code,
            "nupco_code": row.nupco_code,
            "item_name": row.item_name,
            "batch": row.batch, "flavour": getattr(row, "flavour", None),
            "mfg_date": format_business_date(row.mfg_date),
            "exp_date": format_business_date(row.exp_date),
            "location_id": int(row.location_id),
            "main_location": row.main_location,
            "warehouse_code": row.warehouse_code,
            "rack": row.rack,
            "level": row.level,
            "location": format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)),
            "available_qty": int(row.available_qty),
        })
    return jsonify({"ok": True, "results": groups})


@bp.get("/lookup/stock")
@login_required
@transfer_out_edit_required
def lookup_stock():
    """Legacy exact-source endpoint kept for compatibility; new UI is hierarchical."""
    q = request.args.get("q", "").strip()
    allow_expired = request.args.get("destination_type", "").strip() == EXPIRED_OR_DAMAGED_DESTINATION
    stmt = active_stock_lookup_statement(q, today=business_today(), limit=LOOKUP_LIMIT, allow_expired=allow_expired)
    if stmt is None:
        return jsonify({"ok": True, "results": []})
    results = []
    for row in db.session.execute(stmt):
        results.append({
            "allocation_id": int(row.allocation_id),
            "inventory_id": int(row.inventory_id),
            "inventory_ref": row.inventory_ref,
            "item_id": int(row.item_id),
            "item_code": row.item_code,
            "nupco_code": row.nupco_code,
            "item_name": row.item_name,
            "batch": row.batch, "flavour": getattr(row, "flavour", None),
            "mfg_date": format_business_date(row.mfg_date),
            "exp_date": format_business_date(row.exp_date),
            "location_id": int(row.location_id),
            "main_location": row.main_location,
            "warehouse_code": row.warehouse_code,
            "rack": row.rack,
            "level": row.level,
            "location": format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)),
            "available_qty": int(row.available_qty),
        })
    return jsonify({"ok": True, "results": results})


@bp.get("/lookup/return-locations")
@login_required
@transfer_out_edit_required
def lookup_return_locations():
    q = request.args.get("q", "").strip()
    rows = list(db.session.execute(active_return_location_lookup_statement(q, limit=LOOKUP_LIMIT)))
    return jsonify({
        "ok": True,
        "results": [
            {
                "location_id": int(row.id),
                "location_ref": row.location_ref,
                "main_location": row.main_location,
                "warehouse_code": row.warehouse_code,
                "rack": row.rack,
                "level": row.level,
                "label": format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)),
            }
            for row in rows
        ],
    })


@bp.get("/<int:transfer_id>/details")
def transfer_details(transfer_id: int):
    """JSON-only Transfer Out detail endpoint used by the History/View popup."""
    if not current_user.is_authenticated or not current_user.is_active:
        return jsonify({"ok": False, "message": "Authentication is required to view Transfer Out details."}), 401
    if not (module_permissions(current_user, "transfer_out").view or module_permissions(current_user, "transfer_return").view):
        return jsonify({"ok": False, "message": "You do not have permission to view Transfer Out details."}), 403
    try:
        transfer = db.session.execute(visible_transfer_statement(current_user,
            transfer_out_by_id_statement(transfer_id))).scalar_one_or_none()
        if transfer is None:
            return jsonify({"ok": False, "message": "Transfer Out was not found."}), 404
        # A Booking-origin Transfer Out remains protected by the exact linked
        # Operations line scope even if a Sales account is later granted
        # Transfer Out module permission. A transfer_out_id may not bypass the
        # Booked Qty row-level authorization boundary.
        from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import can_access_operations_line, sales_profile_for_user
        if sales_profile_for_user(current_user) is not None and transfer.source_type == "Internal Transfer":
            from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
            linked_booking = db.session.execute(
                select(OperationsBooking).where(OperationsBooking.transfer_out_id == int(transfer.id)).limit(1)
            ).scalar_one_or_none()
            if linked_booking is not None and not can_access_operations_line(current_user, linked_booking.operations_entry):
                return jsonify({"ok": False, "message": "Transfer Out was not found."}), 404
        return_permissions = module_permissions(current_user, "transfer_return")
        return jsonify({"ok": True, "transfer": {**_detail_payload(transfer, can_return=return_permissions.edit), "verification_access": bool(module_permissions(current_user,"transfer_out").view)}})
    except Exception:
        current_app.logger.exception("Transfer Out details failed for transfer_id=%s", transfer_id)
        return jsonify({"ok": False, "message": "Transfer Out details could not be loaded."}), 500


def _submitted_return_groups() -> list[dict]:
    raw = request.form.get("return_payload", "").strip()
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        raise TransferOutValidationError("Return stock selection is invalid. Review the selected lines and Locations.") from None
    if not isinstance(value, list):
        raise TransferOutValidationError("Return stock selection is invalid.")
    return value


def _submitted_return_coverage() -> list[dict]:
    raw = request.form.get("coverage_adjustments", "").strip()
    if not raw:
        return []
    try:
        rows = json.loads(raw)
    except json.JSONDecodeError:
        raise TransferOutValidationError("Original coverage correction is invalid. Review the selected source lines.") from None
    if not isinstance(rows, list) or len(rows) > 2000 or any(not isinstance(row, dict) for row in rows):
        raise TransferOutValidationError("Original coverage correction is invalid.")
    return rows


def _return_error_context(message: str) -> dict:
    text = str(message or "").lower()
    if "password" in text:
        return {"step": 3, "field": "current_password"}
    if "coverage" in text:
        return {"step": 3, "field": "coverage_adjustments"}
    if "reason for return" in text or text.startswith("reason"):
        return {"step": 3, "field": "reason"}
    if "location" in text or "allocation" in text:
        return {"step": 2}
    if "returnable" in text or "return quantity" in text or "return item" in text:
        return {"step": 1}
    return {"step": 4}


@bp.post("/<int:transfer_id>/return/authorize")
@login_required
@transfer_out_edit_required
def authorize_transfer_return(transfer_id: int):
    """Validate the protected-action password before revealing Return Step 04.

    This is UX validation only. The final Return POST verifies the same current
    user's password again immediately before the atomic stock transaction.
    """
    transfer = db.session.execute(
        select(TransferOut.id).where(TransferOut.id == int(transfer_id))
    ).scalar_one_or_none()
    if transfer is None:
        return jsonify({"ok": False, "message": "The original Transfer Out could not be found.", "step": 3}), 404

    password = request.form.get("current_password")
    if not password:
        return jsonify({
            "ok": False,
            "message": "Current Password is required.",
            "step": 3,
            "field": "current_password",
        }), 400
    if not verify_current_password(current_user, password):
        return jsonify({
            "ok": False,
            "message": "Incorrect password. Please try again.",
            "step": 3,
            "field": "current_password",
        }), 400
    return jsonify({"ok": True})


@bp.get("/<int:transfer_id>/return-request-status")
@login_required
@transfer_out_edit_required
def return_request_status(transfer_id):
    token = str(request.args.get("request_id", ""))[:36]
    result = db.session.scalar(select(TransferOutReturn).where(TransferOutReturn.transfer_out_id == transfer_id,
        TransferOutReturn.created_by == current_user.id, TransferOutReturn.idempotency_key == token))
    return jsonify(ok=True, confirmed=result is not None, return_ref=result.return_ref if result else None,
        redirect_url=url_for("transfer_out.list_transfers", open_transfer=transfer_id))


@bp.route("/<int:transfer_id>/return", methods=["GET", "POST"])
@login_required
@transfer_out_edit_required
def return_transfer(transfer_id: int):
    transfer = db.session.execute(transfer_out_by_id_statement(transfer_id)).scalar_one_or_none()
    if transfer is None:
        abort(404)
    return_groups = _return_groups_payload(transfer)
    if request.method == "GET" and not any(int(group["returnable_qty"]) > 0 for group in return_groups):
        message = f"{transfer.transfer_ref} is fully returned; no further quantity is returnable."
        if _json_requested():
            return jsonify({"ok": False, "message": message}), 409
        flash(message, "warning")
        return redirect(url_for("transfer_out.list_transfers", open_transfer=transfer.id))

    submitted_payload = request.form.get("return_payload", "") if request.method == "POST" else ""
    reason = request.form.get("reason", "") if request.method == "POST" else ""
    coverage_payload = request.form.get("coverage_adjustments", "") if request.method == "POST" else ""
    coverage_reason = request.form.get("coverage_reason", "") if request.method == "POST" else ""
    if request.method == "POST":
        try:
            groups = _submitted_return_groups()
            if not verify_current_password(current_user, request.form.get("current_password")):
                raise TransferOutValidationError("Incorrect password. Please try again.")
            return_txn = confirm_transfer_return(
                transfer_out_id=transfer.id,
                actor_id=current_user.id,
                reason=reason,
                groups=groups,
                idempotency_key=request.form.get("idempotency_key"),
                coverage_adjustments=_submitted_return_coverage(),
                coverage_reason=coverage_reason,
            )
            success_message = f"{return_txn.return_ref} confirmed successfully. {return_txn.total_quantity:,} units returned to Inventory."
            redirect_url = url_for("transfer_out.list_transfers", open_transfer=transfer.id)
            if _json_requested():
                return jsonify({
                    "ok": True,
                    "message": success_message,
                    "return_ref": return_txn.return_ref,
                    "return_id": int(return_txn.id),
                    "total_quantity": int(return_txn.total_quantity),
                    "redirect_url": redirect_url,
                })
            flash(success_message, "success")
            return redirect(redirect_url)
        except TransferOutValidationError as exc:
            if _json_requested():
                return jsonify({"ok": False, "message": str(exc), **_return_error_context(str(exc))}), 400
            flash(str(exc), "error")
        except Exception:
            current_app.logger.exception("Transfer Return confirmation failed for transfer_id=%s", transfer.id)
            message = "Unable to confirm Transfer Return. No Inventory balance was changed."
            if _json_requested():
                return jsonify({"ok": False, "message": message, "step": 4}), 500
            flash(message, "error")

    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import replacement_return_coverage_options
    coverage_options = replacement_return_coverage_options(current_user, transfer.id)
    return render_template(
        "transfer_out/return.html",
        transfer=transfer,
        return_groups=return_groups,
        initial_return_payload=submitted_payload,
        initial_reason=reason,
        return_coverage_options=coverage_options,
        initial_coverage_payload=coverage_payload,
        initial_coverage_reason=coverage_reason,
        initial_return_request_id=request.form.get("idempotency_key") or str(uuid4()),
    )


def _celiac_transfer_pdf_contexts(transfer_id):
    """One bounded relational query for Celiac origins of this actual transfer.

    Collective fulfillment may place the Transfer Out FK on its owner booking;
    the member links and coverage rows retain the original PO-line identities.
    Never infer a Delivery Request from a human-readable reference or item name.
    """
    from sqlalchemy import or_
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsOrder, OperationsOrderLine, SalesArea
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestLine
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOutReplacementOriginalLine

    owners = select(OperationsBooking.id).where(OperationsBooking.transfer_out_id == transfer_id)
    coverage = select(TransferOutReplacementOriginalLine.operations_booking_id).where(
        TransferOutReplacementOriginalLine.transfer_out_id == transfer_id,
        TransferOutReplacementOriginalLine.operations_booking_id.is_not(None),
    )
    rows = db.session.execute(select(
        DeliveryRequest.id.label('request_id'), DeliveryRequest.request_ref,
        SalesArea.name.label('area_name'), DeliveryRequest.hospital_name,
        DeliveryRequest.number_of_breads, DeliveryRequest.number_of_meals, DeliveryRequest.replacement_allowed,
        OperationsOrder.external_po_number.label('po_number'),
        OperationsOrderLine.line_number, Item.item_code, Item.item_name,
        OperationsBooking.booked_qty.label('covered_qty'),
    ).select_from(OperationsBooking)
      .join(DeliveryRequestLine, DeliveryRequestLine.id == OperationsBooking.source_delivery_request_line_id)
      .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestLine.delivery_request_id)
      .join(SalesArea, SalesArea.id == DeliveryRequest.celiac_area_id)
      .join(OperationsOrderLine, OperationsOrderLine.id == OperationsBooking.operations_entry_id)
      .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
      .join(Item, Item.id == OperationsBooking.item_id)
      .where(DeliveryRequest.request_type == 'CELIAC', or_(
          OperationsBooking.transfer_out_id == transfer_id,
          OperationsBooking.fulfillment_owner_booking_id.in_(owners),
          OperationsBooking.id.in_(coverage),
      )).order_by(DeliveryRequest.id, OperationsBooking.id)).mappings()
    contexts = OrderedDict()
    for row in rows:
        context = contexts.setdefault(row['request_id'], {
            key: row[key] for key in ('request_ref', 'area_name', 'hospital_name',
                                      'number_of_breads', 'number_of_meals', 'replacement_allowed', 'po_number')
        })
        context.setdefault('lines', []).append({
            key: row[key] for key in ('po_number', 'line_number', 'item_code', 'item_name', 'covered_qty')
        })
    return list(contexts.values())


@bp.get("/<int:transfer_id>/pdf")
@login_required
@transfer_out_view_required
def download_transfer_pdf(transfer_id: int):
    """Generate the official Transfer Out PDF from persisted PostgreSQL data."""
    transfer = db.session.execute(visible_transfer_statement(current_user,
        transfer_out_pdf_statement(transfer_id))).scalar_one_or_none()
    if transfer is None:
        abort(404)

    try:
        output = build_transfer_out_pdf(transfer, celiac_contexts=_celiac_transfer_pdf_contexts(transfer.id))
        filename = transfer_out_pdf_filename(transfer)
    except Exception:
        current_app.logger.exception("Transfer Out PDF generation failed for transfer_id=%s", transfer_id)
        flash("Unable to generate Transfer Out PDF.", "error")
        return redirect(url_for("transfer_out.list_transfers", open_transfer=transfer_id))

    # PDF downloads are auditable, but an audit-write problem must not corrupt or
    # block the already-confirmed Transfer Out or its generated document.
    try:
        add_audit_event(
            module="transfer_out",
            action="transfer_out_pdf_downloaded",
            summary=f"{transfer.transfer_ref} Transfer Out PDF was downloaded.",
            entity_type="transfer_out",
            entity_id=transfer.id,
            metadata={"transfer_ref": transfer.transfer_ref, "replacement_mode": bool(transfer.replacement_mode)},
            actor_id=current_user.id,
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Transfer Out PDF audit logging failed for transfer_id=%s", transfer_id)

    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype="application/pdf",
        max_age=0,
    )


@bp.get("/export.xlsx")
@login_required
@transfer_out_view_required
def export_transfers():
    from apex_runtime.report_filters import validate
    validate(ids=('open_transfer', 'source_id'))
    q = request.args.get("q", "").strip()
    try:
        source_filter = history_source_filter(current_user, request.args)
    except ValueError as exc:
        abort(400, description=str(exc))
    except PermissionError as exc:
        abort(403, description=str(exc))
    statement = visible_transfer_statement(current_user, export_lines_statement(q))
    if 'quick_jump' in request.args:
        from apex_runtime.quick_jump import transfer_filter
        statement = transfer_filter(statement, TransferOut)
    if source_filter is not None:
        statement = statement.where(TransferOut.id.in_(source_filter['transfer_ids']))
    open_id = request.args.get('open_transfer', type=int)
    if open_id:
        if source_filter is not None and open_id not in source_filter['transfer_ids']:
            abort(404)
        statement = statement.where(TransferOut.id == open_id)
    # Avoid PostgreSQL compilation overhead on the filtered workbook query only.
    db.session.connection().exec_driver_sql("SET LOCAL jit = off")
    result = db.session.execute(statement.execution_options(stream_results=True, max_row_buffer=1000)).yield_per(1000)
    rows = (
        (
            row.transfer_ref,
            row.destination_type,
            row.destination_name,
            row.external_reference or "",
            row.transfer_date.isoformat(),
            row.item_code,
            row.nupco_code,
            row.item_name,
            row.batch,
            format_location_display(row.warehouse_code, row.rack, row.level, location_kind=getattr(row, "location_kind", None), aisle_name=getattr(row, "aisle_name", None)),
            row.rack,
            int(row.quantity),
            int(row.returned_qty or 0),
            int(row.net_out_qty or 0),
            row.status,
            row.created_by_username or "System / former user",
            format_business_datetime(row.created_at),
        )
        for row in result
    )
    output = xlsx_response_bytes(
        [
            "Transfer Out ID", "Destination Type", "Destination Name", "External Reference", "Transfer Date",
            "Item Code", "NUPCO Code", "Item Name", "Batch", "Location", "Rack", "Transfer Out Quantity", "Returned Quantity", "Current Net Out",
            "Status", "Created By", "Created Date",
        ],
        rows,
        report_name="Transfer Out Report",
        sheet_name="Transfer Out",
        filters={"Search": q or None, "Source Document": source_filter['source_label'] if source_filter else None},
        summary_metrics=[
            ("TRANSFER LINES", EXCEL_RECORD_COUNT),
            ("TOTAL TRANSFER QUANTITY", '=SUM(L9:L1048576)/2'),
            ("TOTAL RETURNED QUANTITY", '=SUM(M9:M1048576)/2'),
        ],
        total_columns=["Transfer Out Quantity", "Returned Quantity", "Current Net Out"],
    )
    add_audit_event(
        module="transfer_out",
        action="transfer_out_exported",
        summary="Transfer Out Excel report was exported.",
        entity_type="transfer_out_report",
        metadata={"search": q or None},
        actor_id=current_user.id,
    )
    db.session.commit()
    return send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("Transfer_Out_Report"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.post('/verification/review')
@login_required
@transfer_out_edit_required
def review_verification():
    from . import verification
    from ...core.workflow_actions import authorize
    from ..customer_delivery.services import _prepare_delivery
    try:
        authorize(current_user, 'transfer_out', edit=True)
        if request.is_json:
            authorize(current_user, 'customer_delivery', edit=True)
            data = request.get_json()
            if not isinstance(data, dict):
                raise ValueError('Review the selected delivery records.')
            sheets = verification.customer(_prepare_delivery(current_user, data))
        else:
            data = request.form
            sheets = verification.manual(data, _submitted_lines())
        rows = verification.review(current_user, data.get('verification_key'), sheets)
        db.session.commit()
        return jsonify(ok=True, sheets=rows)
    except (ValueError, PermissionError) as exc:
        db.session.rollback()
        return jsonify(ok=False, error=str(exc)), 403 if isinstance(exc, PermissionError) else 400


@bp.post('/verification/saved/<int:transfer_id>')
@login_required
@transfer_out_view_required
def saved_verification(transfer_id):
    from . import verification
    sheet = verification.saved(current_user, transfer_id)
    db.session.commit()
    return jsonify(ok=True, sheets=[sheet])


@bp.get('/verification/<int:pk>/pdf')
@login_required
@transfer_out_view_required
def verification_pdf(pk):
    from . import verification
    return _verification_response(*verification.document(current_user, pk))


@bp.get('/verification/saved/<int:transfer_id>/pdf')
@login_required
@transfer_out_view_required
def history_verification_pdf(transfer_id):
    from . import verification
    return _verification_response(*verification.historical_document(current_user, transfer_id))


def _verification_response(ref, data):
    from io import BytesIO
    from .verification_pdf import build
    db.session.rollback()
    response = send_file(BytesIO(build(ref, data)), mimetype='application/pdf',
                         as_attachment=True, download_name=f'{ref}-Verification.pdf')
    response.headers['Cache-Control'] = 'private, no-store'
    return response
