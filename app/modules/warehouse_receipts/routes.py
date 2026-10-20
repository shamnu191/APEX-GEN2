from __future__ import annotations

from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, send_file, url_for
import re
from flask_login import current_user, login_required
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import joinedload, selectinload

from app.core.audit import add_audit_event
from app.core.excel import excel_report_filename, xlsx_response_bytes, EXCEL_RECORD_COUNT
from app.core.pagination import paginate
from app.core.security import module_permissions, permission_required
from app.core.timezone import business_date_bounds, format_business_date, format_business_datetime
from app.extensions import db
from app.modules.locations.models import Location, LOCATION_KIND_PHYSICAL, LOCATION_KIND_UNALLOCATED
from app.modules.locations.display import format_location_display, location_display_name
from app.modules.warehouses.models import Warehouse
from app.modules.inventory.sfda import SFDA_CLEARED, SFDA_PENDING, sfda_status_label
from app.modules.inventory.balances import inventory_location_balance_subquery
from app.modules.inventory.models import InboundReceiptBatch, InventoryReceipt, InventoryReceiptLocation
from app.modules.shipments.models import SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_CLEARED_PORT, SHIPMENT_RECEIVED_WAREHOUSE, ShipmentLine, ShipmentLineBatch, WarehouseReceipt
from app.modules.warehouse_receipts.queries import (
    warehouse_receipt_export_statement,
    warehouse_receipt_queue_statement,
    warehouse_shipment_by_id_statement,
)
from app.modules.warehouse_receipts.services import (
    RECEIVING_ALLOCATED,
    RECEIVING_AWAITING,
    RECEIVING_AWAITING_ARRIVAL,
    RECEIVING_AWAITING_ALLOCATION,
    RECEIVING_STATUS_LABELS,
    WarehouseReceiptValidationError,
    allocate_receipt,
    confirm_warehouse_arrival,
    correct_shipment_batch_for_warehouse,
    define_shipment_batches_for_warehouse,
    receive_shipment,
    receive_shipment_batches,
    receive_shipment_lines,
    receive_shipment_batch_lines,
    receiving_progress_for_line,
    receiving_progress_for_shipment,
)

bp = Blueprint("warehouse_receipts", __name__, url_prefix="/warehouse-receipts", template_folder="templates")
warehouse_view_required = permission_required("warehouse_receipt", "view")
warehouse_receive_required = permission_required("warehouse_receipt", "edit")
VALID_FILTERS = {"", RECEIVING_AWAITING_ARRIVAL, RECEIVING_AWAITING, RECEIVING_AWAITING_ALLOCATION, RECEIVING_ALLOCATED}
LOOKUP_LIMIT = 10



def _unallocated_qty_by_inventory_receipt(receipts) -> dict[int, int]:
    from .services import current_unallocated_by_inventory
    return current_unallocated_by_inventory(receipts)

def _receipt_history(receipts, *, can_allocate: bool = False, live_unallocated=None) -> list[dict]:
    rows = []
    unallocated_by_inventory=live_unallocated if live_unallocated is not None else _unallocated_qty_by_inventory_receipt(receipts)
    # Historical multi-batch RCV rows have NULL legacy receipt-wide batch fields.
    # Resolve all linked real batches in a single eager-loaded query, rather
    # than displaying only the first scalar Inventory compatibility pointer.
    recovered_receipt_ids = tuple(int(r.id) for r in (receipts or [])
                                  if r.inventory_receipt_id is not None and r.batch is None)
    recovered_lots_by_wr = {}
    if recovered_receipt_ids:
        lot_rows = db.session.execute(
            select(InboundReceiptBatch)
            .where(InboundReceiptBatch.warehouse_receipt_id.in_(recovered_receipt_ids),
                   InboundReceiptBatch.inventory_receipt_id.is_not(None))
            .options(joinedload(InboundReceiptBatch.inventory_receipt)
                     .selectinload(InventoryReceipt.allocations)
                     .joinedload(InventoryReceiptLocation.location))
            .order_by(InboundReceiptBatch.id)
        ).scalars().all()
        for lot in lot_rows:
            recovered_lots_by_wr.setdefault(int(lot.warehouse_receipt_id), []).append(lot)
    for row in sorted(receipts or [], key=lambda r: (r.created_at, r.id)):
        damage = row.damage_report
        inv = row.inventory_receipt
        recovered_lots = recovered_lots_by_wr.get(int(row.id), [])
        recovered_inventory = [lot.inventory_receipt for lot in recovered_lots if lot.inventory_receipt is not None]
        active_inventory = recovered_inventory if len(recovered_lots) > 1 else ([inv] if inv else [])
        location_totals = {}
        location_labels = {}
        for inv_part in active_inventory:
            for allocation in inv_part.allocations:
                if int(allocation.quantity or 0) <= 0:
                    continue
                location_totals[int(allocation.location_id)] = location_totals.get(int(allocation.location_id), 0) + int(allocation.quantity)
                location_labels[int(allocation.location_id)] = location_display_name(allocation.location)
        pending_placement_qty = int(
            getattr(unallocated_by_inventory, 'by_warehouse_receipt', {}).get(
                int(row.id), unallocated_by_inventory.get(int(row.inventory_receipt_id or 0), 0)
            )
        )
        needs_allocation = bool(int(row.accepted_qty or 0) > 0 and pending_placement_qty > 0)
        shipment_line = row.shipment_line
        history_item = shipment_line.item if shipment_line is not None else row.shipment.item
        history_shipment_qty = int(row.shipment_line_batch.qty) if row.shipment_line_batch is not None else (int(shipment_line.shipped_qty) if shipment_line is not None else int(row.shipment.shipped_qty))
        rows.append({
            "id": row.id,
            "receipt_ref": row.receipt_ref,
            "po_ref": row.purchase_order.po_ref if row.purchase_order else None,
            "item_code": history_item.item_code if history_item else None,
            "item_name": history_item.item_name if history_item else None,
            "shipment_qty": history_shipment_qty,
            "inventory_ref": ", ".join(inventory.inventory_ref for inventory in recovered_inventory) if len(recovered_lots) > 1 else (inv.inventory_ref if inv else None),
            "accounted_qty": int(row.received_qty),
            "good_qty": int(row.accepted_qty),
            "damage_qty": int(row.damage_qty),
            "missing_qty": int(row.missing_qty or 0),
            "damage_ref": damage.damage_ref if damage else None,
            "shortage_ref": row.shortage_report.shortage_ref if row.shortage_report else None,
            "damage_remarks": damage.remarks if damage else None,
            "shipment_line_batch_id": row.shipment_line_batch_id,
            "batch": ", ".join(lot.batch for lot in recovered_lots) if len(recovered_lots) > 1 else row.batch,
            "mfg_date": row.mfg_date.isoformat() if row.mfg_date else None,
            "exp_date": row.exp_date.isoformat() if row.exp_date else None,
            "recovered_batches": [
                {"batch": lot.batch, "qty": int(lot.quantity), "mfg_date": lot.mfg_date.isoformat(),
                 "exp_date": lot.exp_date.isoformat(),
                 "inventory_ref": lot.inventory_receipt.inventory_ref if lot.inventory_receipt else None}
                for lot in recovered_lots
            ],
            "allocation_status": RECEIVING_AWAITING_ALLOCATION if needs_allocation else RECEIVING_ALLOCATED,
            "allocation_status_label": RECEIVING_STATUS_LABELS[RECEIVING_AWAITING_ALLOCATION if needs_allocation else RECEIVING_ALLOCATED],
            "needs_allocation": needs_allocation,
            "allocated_qty": max(0, int(row.accepted_qty or 0) - pending_placement_qty),
            "remaining_allocation_qty": pending_placement_qty,
            "allocate_url": f"/warehouse-receipts/receipts/{row.id}/allocate" if can_allocate and needs_allocation else None,
            "locations": [
                {"location_id": lid, "label": location_labels[lid], "quantity": location_totals[lid]}
                for lid in sorted(location_totals)
            ],
            "received_by": row.actor.username if row.actor else "System / former user",
            "received_at": format_business_date(row.created_at),
            "allocated_at": format_business_date(inv.updated_at) if inv and not needs_allocation else None,
            "sfda_status": row.sfda_status,
            "sfda_status_label": sfda_status_label(row.sfda_status),
        })
    return rows


def _warehouse_timeline(shipment) -> list[dict]:
    port_done = shipment.status in {SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}
    warehouse_done = shipment.status in {SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}
    return [
        {"key": "DISPATCHED", "label": "Dispatched", "done": True, "date": shipment.dispatch_date.isoformat() if shipment.dispatch_date else ""},
        {"key": "IN_TRANSIT", "label": "In Transit", "done": True, "date": ""},
        {"key": "PORT", "label": "Cleared from Port" if port_done else "Port", "done": port_done, "date": shipment.cleared_from_port_date.isoformat() if shipment.cleared_from_port_date else ""},
        {"key": "WAREHOUSE", "label": "Received in Warehouse" if shipment.status == SHIPMENT_RECEIVED_WAREHOUSE else "Arrived in Warehouse" if shipment.status == SHIPMENT_ARRIVED_WAREHOUSE else "Warehouse", "done": warehouse_done, "date": shipment.actual_warehouse_arrival_date.isoformat() if shipment.actual_warehouse_arrival_date else ""},
    ]


def _shipment_payload(shipment, *, can_receive: bool) -> dict:
    """One physical Shipment with all exact source lines on one receipt screen."""
    all_receipts = list(shipment.warehouse_receipts or [])
    live_unallocated = _unallocated_qty_by_inventory_receipt(all_receipts)
    progress = receiving_progress_for_shipment(shipment, live_unallocated=live_unallocated)
    ship_lines = list(shipment.lines or [])

    po_refs: list[str] = []
    line_rows: list[dict] = []
    for line in ship_lines:
        po_ref = line.purchase_order.po_ref if line.purchase_order else "—"
        if po_ref != "—" and po_ref not in po_refs:
            po_refs.append(po_ref)
        receipts = [row for row in all_receipts if row.shipment_line_id == line.id]
        lp = receiving_progress_for_line(line, receipts, live_unallocated=live_unallocated)
        line_rows.append({
            "id": line.id,
            "purchase_order_id": line.purchase_order_id,
            "po_ref": po_ref,
            "purchase_order_line_id": line.purchase_order_line_id,
            "item_id": line.item_id,
            "item_code": line.item.item_code,
            "item_name": line.item.item_name,
            "nupco_code": line.item.nupco_code or "",
            "shipment_qty": int(line.shipped_qty),
            "accounted_qty": lp.accounted_qty,
            "good_received_qty": lp.accepted_qty,
            "damage_qty": lp.damage_qty,
            "missing_qty": lp.missing_qty,
            "remaining_qty": lp.remaining_qty,
            "receiving_status": lp.status,
            "receiving_status_label": lp.status_label,
            "can_receive": bool(can_receive and shipment.status == SHIPMENT_ARRIVED_WAREHOUSE and lp.remaining_qty > 0),
            "batches": [
                {
                    "id": batch.id,
                    "batch_number": batch.batch_number,
                    "mfg_date": batch.mfg_date.isoformat() if batch.mfg_date else "",
                    "exp_date": batch.exp_date.isoformat() if batch.exp_date else "",
                    "qty": int(batch.qty or 0),
                    "received": any(int(r.shipment_line_batch_id or 0) == int(batch.id) for r in receipts),
                }
                for batch in (line.batches or [])
            ],
            "batch_add_url": f"/warehouse-receipts/{shipment.id}/lines/{line.id}/batches",
            "receipts": _receipt_history(receipts, can_allocate=False, live_unallocated=live_unallocated),
        })

    # Compatibility for historical single-line Shipments created before
    # shipment_lines existed. No PO selector is introduced for the new flow.
    if not line_rows and shipment.item is not None:
        po_ref = shipment.purchase_order.po_ref if shipment.purchase_order else "—"
        if po_ref != "—":
            po_refs = [po_ref]
        line_rows = [{
            "id": None,
            "purchase_order_id": shipment.purchase_order_id,
            "po_ref": po_ref,
            "purchase_order_line_id": shipment.dispatch.purchase_order_line_id,
            "item_id": shipment.item_id,
            "item_code": shipment.item.item_code,
            "item_name": shipment.item.item_name,
            "nupco_code": shipment.item.nupco_code or "",
            "shipment_qty": int(shipment.shipped_qty),
            "accounted_qty": progress.accounted_qty,
            "good_received_qty": progress.accepted_qty,
            "damage_qty": progress.damage_qty,
            "missing_qty": progress.missing_qty,
            "remaining_qty": progress.remaining_qty,
            "receiving_status": progress.status,
            "receiving_status_label": progress.status_label,
            "can_receive": False,
            "receipts": _receipt_history(all_receipts, can_allocate=False),
        }]

    unallocated_by_inventory=_unallocated_qty_by_inventory_receipt(all_receipts)
    pending_allocation=sum(int(unallocated_by_inventory.get(int(row.inventory_receipt_id or 0),0)) for row in all_receipts)
    receiving_label = (
        "Awaiting Warehouse Arrival" if shipment.status == SHIPMENT_CLEARED_PORT
        else "Awaiting Receipt" if progress.remaining_qty > 0
        else "Awaiting Allocation" if pending_allocation > 0
        else "Allocated"
    )
    # Presentation only: exact PO identities stay relational on Shipment Lines.
    po_display = " · ".join(po_refs) if po_refs else "—"
    supplier_name = ""
    for relational_line in ship_lines:
        if relational_line.purchase_order and relational_line.purchase_order.supplier_name_snapshot:
            supplier_name = relational_line.purchase_order.supplier_name_snapshot
            break
    if not supplier_name and shipment.purchase_order:
        supplier_name = shipment.purchase_order.supplier_name_snapshot or ""

    # Completion is derived from canonical per-line receiving progress, not from
    # the Shipment display status alone. Historical/partial receipts therefore
    # reopen correctly while a fully-accounted Shipment becomes history-only.
    fully_accounted = bool(line_rows) and all(int(row["remaining_qty"] or 0) == 0 for row in line_rows)
    receipt_sfda_values = {row.sfda_status for row in all_receipts if row.sfda_status in {SFDA_CLEARED, SFDA_PENDING}}
    if len(receipt_sfda_values) == 1:
        receipt_sfda_status = next(iter(receipt_sfda_values))
        receipt_sfda_label = sfda_status_label(receipt_sfda_status)
    elif len(receipt_sfda_values) > 1:
        receipt_sfda_status = "MIXED"
        receipt_sfda_label = "Mixed — see Receiving History"
    else:
        receipt_sfda_status = None
        receipt_sfda_label = "Not Recorded"
    return {
        "id": shipment.id,
        "shipment_ref": shipment.shipment_ref,
        "dispatch_ref": shipment.dispatch.dispatch_ref,
        "po_ref": po_display,
        "supplier": supplier_name,
        "bl_number": shipment.bl_number,
        "container_number": shipment.container_number,
        "po_refs": po_refs,
        "po_count": len(po_refs),
        "shipment_qty": int(shipment.shipped_qty),
        "accounted_qty": progress.accounted_qty,
        "good_received_qty": progress.accepted_qty,
        "damage_qty": progress.damage_qty,
        "missing_qty": progress.missing_qty,
        "remaining_qty": progress.remaining_qty,
        "shipment_status": shipment.status,
        "shipment_status_label": shipment.status_label,
        "receiving_status": progress.status,
        "receiving_status_label": receiving_label,
        "warehouse_arrival_date": shipment.actual_warehouse_arrival_date.isoformat() if shipment.actual_warehouse_arrival_date else None,
        "cleared_from_port_date": shipment.cleared_from_port_date.isoformat() if shipment.cleared_from_port_date else None,
        "sfda_status": shipment.sfda_status,
        "sfda_status_label": sfda_status_label(shipment.sfda_status),
        "port_sfda_status": shipment.sfda_status,
        "port_sfda_status_label": sfda_status_label(shipment.sfda_status),
        "receipt_sfda_status": receipt_sfda_status,
        "receipt_sfda_status_label": receipt_sfda_label,
        "fully_accounted": fully_accounted,
        "sfda_selection_required": bool(not fully_accounted and shipment.sfda_status not in {SFDA_CLEARED, SFDA_PENDING} and any(row["can_receive"] for row in line_rows)),
        "can_confirm_arrival": bool(can_receive and shipment.status == SHIPMENT_CLEARED_PORT),
        "can_receive": any(row["can_receive"] for row in line_rows),
        "next_action": "CONFIRM_ARRIVAL" if can_receive and shipment.status == SHIPMENT_CLEARED_PORT else "RECEIVE" if any(row["can_receive"] for row in line_rows) else "VIEW",
        "arrival_url": f"/warehouse-receipts/{shipment.id}/arrival",
        "steps": _warehouse_timeline(shipment),
        "lines": line_rows,
        "receive_url": f"/warehouse-receipts/{shipment.id}/receive",
        "details_url": f"/warehouse-receipts/{shipment.id}/details",
        "receipts": _receipt_history(all_receipts, can_allocate=False),
        "warehouses": [
            {"id": int(row.id), "code": row.warehouse_code, "name": row.warehouse_name}
            for row in db.session.execute(select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code.asc(),Warehouse.id.asc())).scalars()
        ],
    }


@bp.get("/")
@login_required
@warehouse_view_required
def list_receipts():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip().upper()
    if status not in VALID_FILTERS and status != "ACTION_REQUIRED":
        status = ""
    page = request.args.get("page", 1, type=int)
    receipt_page = paginate(warehouse_receipt_queue_statement(q, status=status), page=page)
    permissions = module_permissions(current_user, "warehouse_receipt")
    _, yesterday, tomorrow = business_date_bounds()
    return render_template(
        "warehouse_receipts/list.html",
        receipt_page=receipt_page,
        q=q,
        status=status,
        status_options=[
            ("", "All Statuses"),
            ("ACTION_REQUIRED", "Action Required"),
            (RECEIVING_AWAITING_ARRIVAL, "Awaiting Warehouse Arrival"),
            (RECEIVING_AWAITING, "Awaiting Receipt"),
            (RECEIVING_AWAITING_ALLOCATION, "Awaiting Allocation"),
            (RECEIVING_ALLOCATED, "Allocated"),
        ],
        warehouse_permissions=permissions,
        mfg_max=yesterday.isoformat(),
        exp_min=tomorrow.isoformat(),
    )


@bp.get("/lookup/locations")
@login_required
@warehouse_receive_required
def lookup_locations():
    """Browse physical destination Locations for an UNCONFIRMED Warehouse Receipt.

    This is deliberately Location Master only: no Inbound/Pending record and no
    Inventory source position exists when a user opens the draft Allocate modal.
    The warehouse_id is the receiving Warehouse selected in the Receipt UI.
    The POST confirmation service revalidates Location IDs before moving stock.
    """
    warehouse_id = request.args.get("warehouse_id", type=int)
    if warehouse_id is None or warehouse_id <= 0:
        return jsonify({"ok": False, "message": "Select a receiving Warehouse."}), 400
    warehouse = db.session.get(Warehouse, warehouse_id)
    if warehouse is None or not warehouse.is_active:
        return jsonify({"ok": False, "message": "Select an active receiving Warehouse."}), 400

    q = str(request.args.get("q", "") or "").strip()[:120]
    requested_page = max(1, request.args.get("page", 1, type=int) or 1)
    # Accept A01, L1, A01 L1, MW A01 L1 and MW-A01-L1.
    tokens = [part.casefold() for part in re.findall(r"[\w]+", q, flags=re.UNICODE)]
    warehouse_code = str(warehouse.warehouse_code or "").casefold()
    if tokens and tokens[0] == warehouse_code:
        tokens = tokens[1:]

    searchable = func.concat_ws(
        " ", func.coalesce(Location.location_ref, ""),
        func.coalesce(Location.rack, ""), func.coalesce(Location.level, ""),
        func.coalesce(Location.main_location, ""),
    )
    filters = [
        Location.warehouse_id == warehouse.id,
        Location.is_active.is_(True),
        Location.location_kind == LOCATION_KIND_PHYSICAL,
        Location.is_system.is_(False),
    ]
    if warehouse.is_rack_based:
        filters.extend((Location.rack.is_not(None), Location.level.is_not(None)))
    else:
        filters.extend((Location.rack.is_(None), Location.level.is_(None)))
    filters.extend(func.lower(searchable).contains(token) for token in tokens)

    total = int(db.session.execute(select(func.count(Location.id)).where(*filters)).scalar_one())
    pages = max(1, (total + LOOKUP_LIMIT - 1) // LOOKUP_LIMIT)
    page = requested_page if requested_page <= pages else 1
    stmt = (
        select(Location.id, Location.location_ref, Location.rack, Location.level)
        .where(*filters)
        .order_by(Location.rack.asc(), Location.level.asc(), Location.id.asc())
        .limit(LOOKUP_LIMIT)
        .offset((page - 1) * LOOKUP_LIMIT)
    )
    rows = db.session.execute(stmt).all()
    page_start = max(1, min(page - 5, pages - 10))
    page_end = min(pages, page_start + 10)
    return jsonify({
        "ok": True, "warehouse_id": int(warehouse.id),
        "page": page, "pages": pages, "total": total, "limit": LOOKUP_LIMIT,
        "has_prev": page > 1, "has_next": page < pages,
        "page_numbers": list(range(page_start, page_end + 1)),
        "results": [
            {"id": int(row.id), "label": format_location_display(warehouse.warehouse_code, row.rack, row.level),
             "location_ref": row.location_ref}
            for row in rows
        ],
    })


@bp.post("/<int:shipment_id>/arrival")
@login_required
@warehouse_receive_required
def confirm_arrival(shipment_id: int):
    data = request.get_json(silent=True) or {}
    try:
        confirm_warehouse_arrival(
            shipment_id=shipment_id,
            actor_id=current_user.id,
            warehouse_arrival_date=data.get("warehouse_arrival_date"),
        )
    except WarehouseReceiptValidationError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Warehouse arrival confirmation failed shipment_id=%s", shipment_id)
        return jsonify({"ok": False, "message": "Unable to confirm Warehouse arrival. No Shipment changes were saved."}), 500
    shipment = db.session.execute(warehouse_shipment_by_id_statement(shipment_id)).scalar_one()
    permissions = module_permissions(current_user, "warehouse_receipt")
    return jsonify({
        "ok": True,
        "message": f"Shipment {shipment.shipment_ref} confirmed Arrived in Warehouse.",
        "shipment": _shipment_payload(shipment, can_receive=permissions.edit),
    })


@bp.get("/<int:shipment_id>/details")
@login_required
@warehouse_view_required
def receipt_details(shipment_id: int):
    shipment = db.session.execute(warehouse_shipment_by_id_statement(shipment_id)).scalar_one_or_none()
    if shipment is None:
        abort(404)
    permissions = module_permissions(current_user, "warehouse_receipt")
    return jsonify({"ok": True, "shipment": _shipment_payload(shipment, can_receive=permissions.edit)})


@bp.post("/<int:shipment_id>/lines/<int:line_id>/batches")
@login_required
@warehouse_receive_required
def add_warehouse_shipment_batches(shipment_id: int, line_id: int):
    data = request.get_json(silent=True) or {}
    rows = data.get("batches")
    if not isinstance(rows, list):
        return jsonify({"ok": False, "message": "Batch rows are required."}), 400
    try:
        define_shipment_batches_for_warehouse(
            shipment_id=shipment_id, shipment_line_id=line_id, actor_id=current_user.id, batches=rows
        )
    except WarehouseReceiptValidationError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    shipment = db.session.execute(warehouse_shipment_by_id_statement(shipment_id)).scalar_one()
    permissions = module_permissions(current_user, "warehouse_receipt")
    return jsonify({"ok": True, "message": "Batch Details saved.", "shipment": _shipment_payload(shipment, can_receive=permissions.edit)})


@bp.post("/<int:shipment_id>/batches/<int:batch_id>/correct")
@login_required
@warehouse_receive_required
def correct_warehouse_shipment_batch(shipment_id: int, batch_id: int):
    data = request.get_json(silent=True) or {}
    try:
        correct_shipment_batch_for_warehouse(
            shipment_id=shipment_id, batch_id=batch_id, actor_id=current_user.id,
            batch_number=data.get("batch_number"), mfg_date=data.get("mfg_date"), exp_date=data.get("exp_date"),
            reason=data.get("reason"),
        )
    except WarehouseReceiptValidationError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    shipment = db.session.execute(warehouse_shipment_by_id_statement(shipment_id)).scalar_one()
    permissions = module_permissions(current_user, "warehouse_receipt")
    return jsonify({"ok": True, "message": "Batch correction saved.", "shipment": _shipment_payload(shipment, can_receive=permissions.edit)})


@bp.post("/<int:shipment_id>/receive")
@login_required
@warehouse_receive_required
def confirm_receipt(shipment_id: int):
    data = request.get_json(silent=True) or {}
    lines = data.get("lines")
    if not isinstance(lines, list):
        return jsonify({"ok": False, "message": "Shipment receipt lines are required."}), 400
    try:
        receipts, damage_reports, progress, inbound = receive_shipment_batch_lines(
            shipment_id=shipment_id,
            actor_id=current_user.id,
            lines=lines,
            sfda_status=data.get("sfda_status"),
            warehouse_id=data.get("warehouse_id"),
        )
    except WarehouseReceiptValidationError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Atomic Warehouse physical receipt failed for shipment_id=%s", shipment_id)
        return jsonify({"ok": False, "message": "Unable to confirm physical Warehouse Receipt. No lines were saved."}), 500

    shipment = db.session.execute(warehouse_shipment_by_id_statement(shipment_id)).scalar_one()
    total_good = sum(int(row.accepted_qty or 0) for row in receipts)
    from app.modules.warehouse_receipts.services import current_unallocated_by_inventory
    pending_positions=current_unallocated_by_inventory(receipts)
    total_pending=sum(pending_positions.values())
    total_damage = sum(int(row.damage_qty) for row in receipts)
    total_missing = sum(int(row.missing_qty or 0) for row in receipts)
    parts = [
        f"Shipment {shipment.shipment_ref} receipt confirmed across {len(receipts)} Batch line(s).",
        f"{total_good:,} good units received, {total_good-total_pending:,} physically placed and {total_pending:,} remaining Unallocated." if total_good else "No usable quantity requires placement.",
    ]
    if total_damage:
        parts.append(f"{total_damage:,} damaged units were recorded in {len(damage_reports)} Damage Report(s).")
    if total_missing:
        parts.append(f"{total_missing:,} missing units were recorded in Warehouse Shortage Report.")
    if progress.remaining_qty:
        parts.append(f"{progress.remaining_qty:,} Shipment units remain to be physically received.")
    return jsonify({
        "ok": True,
        "message": " ".join(parts),
        "receipt_refs": [row.receipt_ref for row in receipts],
        "inbound_receipt_ref": inbound.receipt_ref,
        "damage_refs": [row.damage_ref for row in damage_reports],
        "missing_qty": total_missing,
        "shipment_status": shipment.status,
        "shipment_status_label": shipment.status_label,
        "receiving_status": progress.status,
        "shipment": _shipment_payload(shipment, can_receive=True),
    })


@bp.post("/receipts/<int:receipt_id>/allocate")
@login_required
@warehouse_receive_required
def confirm_allocation(receipt_id: int):
    # Compatibility endpoint for historical receipts whose lot identity was
    # captured at physical receipt. New lot-less receipts must use the single
    # normalized Pending Allocation workflow so no second allocation engine is
    # created.
    physical = db.session.get(WarehouseReceipt, receipt_id)
    if physical is None:
        abort(404)
    if physical.batch is None or physical.mfg_date is None or physical.exp_date is None:
        return jsonify({
            "ok": False,
            "message": "Batch and Location allocation for this receipt must be completed from Warehouse → Pending Allocation.",
        }), 400
    data = request.get_json(silent=True) or {}
    allocations = data.get("allocations", [])
    if not isinstance(allocations, list):
        return jsonify({"ok": False, "message": "Location allocations are invalid."}), 400
    try:
        warehouse_receipt, inventory_receipt, progress = allocate_receipt(
            receipt_id=receipt_id,
            actor_id=current_user.id,
            allocations=allocations,
        )
    except WarehouseReceiptValidationError as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Warehouse allocation failed for receipt_id=%s", receipt_id)
        return jsonify({"ok": False, "message": "Unable to allocate Warehouse Receipt. No Inventory changes were saved."}), 500

    shipment = db.session.execute(warehouse_shipment_by_id_statement(warehouse_receipt.shipment_id)).scalar_one()
    return jsonify({
        "ok": True,
        "message": (
            f"{warehouse_receipt.receipt_ref} allocated successfully. "
            f"{int(warehouse_receipt.accepted_qty):,} good units are now active in Inventory {inventory_receipt.inventory_ref}."
        ),
        "receipt_ref": warehouse_receipt.receipt_ref,
        "receipt_refs": [warehouse_receipt.receipt_ref],
        "inbound_receipt_ref": None,
        "inventory_ref": inventory_receipt.inventory_ref,
        "receiving_status": progress.status,
        "shipment_status": shipment.status,
        "shipment_status_label": shipment.status_label,
        "shipment": _shipment_payload(shipment, can_receive=True),
    })


@bp.get("/export.xlsx")
@login_required
@warehouse_view_required
def export_receipts():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip().upper()
    if status not in VALID_FILTERS and status != "ACTION_REQUIRED":
        status = ""
    result = db.session.execute(warehouse_receipt_export_statement(q, status=status).execution_options(stream_results=True, max_row_buffer=1000)).yield_per(1000)
    rows = (
        (
            row.receipt_ref or "",
            row.po_ref,
            row.dispatch_ref,
            row.shipment_ref,
            row.bl_number or "",
            row.container_number or "",
            row.item_code,
            row.nupco_code or "",
            row.item_name,
            int(row.shipped_qty),
            int(row.accepted_qty) if row.accepted_qty is not None else "",
            int(row.damage_qty) if row.damage_qty is not None else "",
            int(row.missing_qty) if row.missing_qty is not None else "",
            int(row.accounted_qty) if row.accounted_qty is not None else "",
            row.batch or "",
            row.mfg_date.isoformat() if row.mfg_date else "",
            row.exp_date.isoformat() if row.exp_date else "",
            sfda_status_label(row.sfda_status) if row.sfda_status else "",
            row.locations or "",
            row.damage_ref or "",
            row.damage_remarks or "",
            row.received_by or "System / former user",
            format_business_datetime(row.created_at) if row.created_at else "",
            RECEIVING_STATUS_LABELS.get(row.receiving_status, row.receiving_status),
            RECEIVING_STATUS_LABELS.get(row.receipt_allocation_status, row.receipt_allocation_status),
        )
        for row in result
    )
    output = xlsx_response_bytes(
        [
            "Warehouse Receipt ID", "PO Number", "Dispatch ID", "Shipment ID", "BL No", "Container Number", "Item Code", "NUPCO Code",
            "Item Name", "Shipment Qty", "Good Qty", "Damage Qty", "Missing Qty", "Accounted Qty", "Batch", "MFG Date", "EXP Date",
            "SFDA Status At Receipt", "Locations", "Damage Report ID", "Damage Remarks", "Received By", "Received Date", "Current Receiving Status",
            "Receipt Allocation Status",
        ],
        rows,
        report_name="Warehouse Receipt Report",
        sheet_name="Warehouse Receipt",
        filters={"Search": q or None, "Status": RECEIVING_STATUS_LABELS.get(status, status) if status else None},
        summary_metrics=[
            ("RECEIPT LINES", EXCEL_RECORD_COUNT),
            ("TOTAL GOOD QTY", '=SUM(K9:K1048576)/2'),
            ("TOTAL DAMAGE QTY", '=SUM(L9:L1048576)/2'),
        ],
        total_columns=["Shipment Qty", "Good Qty", "Damage Qty", "Missing Qty", "Accounted Qty"],
    )
    add_audit_event(
        module="warehouse_receipt",
        action="warehouse_receipt_report_exported",
        summary="Warehouse Receipt Excel report was exported.",
        entity_type="warehouse_receipt_report",
        metadata={"search": q or None, "status": status or None},
        actor_id=current_user.id,
    )
    db.session.commit()
    return send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("Warehouse_Receipt_Report"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@bp.route('/admin/legacy-mw-batch-recovery', methods=['GET'])
@login_required
@warehouse_receive_required
def legacy_mw_batch_recovery():
    """Admin-only, OFF by default. Nothing is ever recovered on page load."""
    if not current_user.is_admin:
        abort(403)
    from .legacy_batch_recovery import is_enabled, pending_legacy_rows, mw_unallocated
    if not is_enabled():
        abort(404)
    warehouse, unallocated = mw_unallocated()
    rows = pending_legacy_rows()
    return render_template('warehouse_receipts/legacy_batch_recovery.html',
                           rows=rows, unallocated=unallocated, warehouse=warehouse)


@bp.route('/admin/legacy-mw-batch-recovery/<receipt_ref>', methods=['POST'])
@login_required
@warehouse_receive_required
def complete_legacy_mw_batch(receipt_ref):
    if not current_user.is_admin:
        abort(403)
    from .legacy_batch_recovery import is_enabled, recover_one, LegacyRecoveryError
    if not is_enabled():
        abort(404)
    if str(request.form.get('confirm_ref') or '').strip() != receipt_ref:
        flash('Receipt confirmation did not match. No data changed.', 'error')
        return redirect(url_for('warehouse_receipts.legacy_mw_batch_recovery'))
    if request.form.get('physically_verified') != 'yes':
        flash('Physical batch verification is required before creating stock.', 'error')
        return redirect(url_for('warehouse_receipts.legacy_mw_batch_recovery'))
    try:
        fields = [request.form.getlist(name) for name in ('batch', 'quantity', 'mfg_date', 'exp_date')]
        lengths = [len(rows) for rows in fields]
        if not lengths[0] or len(set(lengths)) != 1:
            raise LegacyRecoveryError('Batch rows are incomplete. No stock was created.')
        lot_rows = [
            {'batch':vals[0], 'quantity':vals[1], 'mfg_date':vals[2], 'exp_date':vals[3]}
            for vals in zip(*fields)
        ]
        result = recover_one(
            receipt_ref=receipt_ref,
            lots=lot_rows,
            operator_note=request.form.get('operator_note',''),
            actor_id=current_user.id,
        )
    except LegacyRecoveryError as exc:
        flash(f'Recovery was blocked: {exc}', 'error')
    except Exception:
        db.session.rollback()
        current_app.logger.exception('Legacy MW receipt recovery failed for %s', receipt_ref)
        flash('Recovery failed and was rolled back. Contact the administrator.', 'error')
    else:
        flash(f"Recovered {result['receipt_ref']}: {result['quantity']:,} pcs in {result['batch_count']} verified batch(es) at MW - Unallocated ({', '.join(result['inventory_refs'])}).", 'success')
    return redirect(url_for('warehouse_receipts.legacy_mw_batch_recovery'))
