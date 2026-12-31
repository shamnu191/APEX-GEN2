from __future__ import annotations

from . import flavours as receipt_flavours
from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_file, url_for
import re
from flask_login import current_user, login_required
from sqlalchemy import case, func, or_, select

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename, xlsx_response_bytes, EXCEL_RECORD_COUNT, excel_total_metric
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import business_date_bounds, format_business_date, format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_PHYSICAL, LOCATION_KIND_UNALLOCATED, LOCATION_KIND_AISLE
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display, location_display_name
from SIERRA_HEALTHCARE.app.modules.locations.selection import destination_location_clause, search_tokens
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.inventory.sfda import SFDA_CLEARED, SFDA_PENDING, sfda_status_label
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.shipments.models import SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_CLEARED_PORT, SHIPMENT_RECEIVED_WAREHOUSE, ShipmentLine, ShipmentLineBatch, WarehouseReceipt
from SIERRA_HEALTHCARE.app.modules.shipments.batch_corrections import (
    BatchCorrectionError, ManifestConflictError, manifest_version, line_receipts,
)
from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.queries import (
    warehouse_receipt_export_statement,
    warehouse_receipt_queue_statement,
    warehouse_shipment_by_id_statement,
)
from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.services import (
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
    inventory_ids=[int(row.inventory_receipt_id) for row in receipts or [] if row.inventory_receipt_id is not None]
    if not inventory_ids:
        return {}
    balances=inventory_location_balance_subquery("warehouse_receipt_unallocated_state", receipt_ids=inventory_ids)
    stmt=(select(balances.c.receipt_id,func.coalesce(func.sum(balances.c.remaining_qty),0).label("qty"))
          .select_from(balances).join(Location,Location.id==balances.c.location_id)
          .where(balances.c.receipt_id.in_(inventory_ids),Location.location_kind==LOCATION_KIND_UNALLOCATED)
          .group_by(balances.c.receipt_id))
    return {int(r.receipt_id):int(r.qty or 0) for r in db.session.execute(stmt)}

def _receipt_history(receipts, *, can_allocate: bool = False, live_unallocated=None, proofs=None) -> list[dict]:
    rows = []
    from .evidence import for_receipts
    if proofs is None:
        proofs = for_receipts(current_user,receipts)
    unallocated_by_inventory=live_unallocated if live_unallocated is not None else _unallocated_qty_by_inventory_receipt(receipts)
    for row in sorted(receipts or [], key=lambda r: (r.created_at, r.id)):
        damage = row.damage_report
        inv = row.inventory_receipt
        pending_placement_qty = int(unallocated_by_inventory.get(int(row.inventory_receipt_id or 0), 0))
        needs_allocation = bool(int(row.accepted_qty or 0) > 0 and pending_placement_qty > 0)
        shipment_line = row.shipment_line
        if row.incoming_batch_id is not None:
            incoming_line = row.incoming_batch.line
            history_item = incoming_line.item
            history_shipment_qty = int(row.incoming_batch.quantity)
            history_po_ref = incoming_line.source_po_reference
        else:
            history_item = shipment_line.item if shipment_line is not None else row.shipment.item
            history_shipment_qty = int(row.shipment_line_batch.qty) if row.shipment_line_batch is not None else (int(shipment_line.shipped_qty) if shipment_line is not None else int(row.shipment.shipped_qty))
            history_po_ref = row.purchase_order.po_ref if row.purchase_order else None
        rows.append({
            "id": str(row.id) if row.incoming_batch_id else row.id,
            "receipt_ref": row.receipt_ref, "evidence":proofs.get(row.id),
            "po_ref": history_po_ref,
            **receipt_flavours.labels(history_item, inv),
            "shipment_qty": history_shipment_qty,
            "inventory_ref": inv.display_reference if inv else None,
            "accounted_qty": int(row.received_qty),
            "good_qty": int(row.accepted_qty),
            "damage_qty": int(row.damage_qty),
            "missing_qty": int(row.missing_qty or 0),
            "damage_ref": damage.damage_ref if damage else None,
            "shortage_ref": row.shortage_report.shortage_ref if row.shortage_report else None,
            "damage_remarks": damage.remarks if damage else None,
            "shipment_line_batch_id": str(row.incoming_batch_id or row.shipment_line_batch_id) if row.incoming_batch_id or row.shipment_line_batch_id else None,
            "batch": row.batch,
            "mfg_date": row.mfg_date.isoformat() if row.mfg_date else None,
            "exp_date": row.exp_date.isoformat() if row.exp_date else None,
            "allocation_status": RECEIVING_AWAITING_ALLOCATION if needs_allocation else RECEIVING_ALLOCATED,
            "allocation_status_label": RECEIVING_STATUS_LABELS[RECEIVING_AWAITING_ALLOCATION if needs_allocation else RECEIVING_ALLOCATED],
            "needs_allocation": needs_allocation,
            "allocated_qty": max(0, int(row.accepted_qty or 0) - pending_placement_qty),
            "remaining_allocation_qty": pending_placement_qty,
            "allocate_url": f"/warehouse-receipts/receipts/{row.id}/allocate" if can_allocate and needs_allocation else None,
            "locations": [
                {
                    "location_id": allocation.location_id,
                    "label": location_display_name(allocation.location),
                    "quantity": int(allocation.quantity),
                }
                for allocation in (inv.allocations if inv else [])
                if int(allocation.quantity or 0) > 0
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


def _receipt_units(lines):
    """Use the issued unit, including verified label-only changes, in bounded reads."""
    from sqlalchemy import text
    from ..items.excel_units import display, valid_labels
    labels = valid_labels((line.item_id, line.stock_uom, line.item.stock_uom) for line in lines)
    codes = {line.id: (line.item.stock_uom if (line.item_id, line.stock_uom, line.item.stock_uom) in labels
                       else line.stock_uom or line.item.stock_uom) for line in lines}
    custom = {code for code in codes.values() if code and code.startswith('CUS-')}
    names = dict(db.session.execute(text('SELECT code, name FROM stock_custom_units WHERE code=ANY(:codes)'),
                                    {'codes': sorted(custom)}).all()) if custom else {}
    return {key: display(code, names) if code else "units" for key, code in codes.items()}


def _shipment_payload(shipment, *, can_receive: bool) -> dict:
    """One physical Shipment with all exact source lines on one receipt screen."""
    from .evidence import for_receipts
    all_receipts = list(shipment.warehouse_receipts or [])
    proofs = for_receipts(current_user,all_receipts)
    live_unallocated = _unallocated_qty_by_inventory_receipt(all_receipts)
    progress = receiving_progress_for_shipment(shipment, live_unallocated=live_unallocated)
    from ..shipments.queries import shipment_references
    ship_lines = list(shipment.lines or [])
    reference_map, reference_pairs, supplier_reference = shipment_references(shipment, ship_lines)
    receipt_units = _receipt_units(ship_lines)
    choices = receipt_flavours.line_choices(line.item_id for line in ship_lines) if can_receive else {}

    po_refs: list[str] = []
    line_rows: list[dict] = []
    for line in ship_lines:
        po_ref = line.purchase_order.po_ref if line.purchase_order else "—"
        if po_ref != "—" and po_ref not in po_refs:
            po_refs.append(po_ref)
        try:
            receipts = line_receipts(line, ship_lines, all_receipts)
        except BatchCorrectionError:
            receipts = [row for row in all_receipts if row.shipment_line_id == line.id]
        lp = receiving_progress_for_line(line, receipts, live_unallocated=live_unallocated)
        line_rows.append({
            "id": line.id,
            "purchase_order_id": line.purchase_order_id,
            "supplier_reference": reference_map.get(line.purchase_order_id, "—"),
            "po_ref": po_ref,
            "purchase_order_line_id": line.purchase_order_line_id,
            "item_id": line.item_id,
            "item_code": line.item.item_code,
            "receipt_uom": receipt_units[line.id],
            "flavours": choices.get(line.item_id),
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
                    "id": str(batch.id),
                    "batch_ref": batch.batch_ref,
                    "batch_number": batch.batch_number,
                    "mfg_date": batch.mfg_date.isoformat() if batch.mfg_date else "",
                    "exp_date": batch.exp_date.isoformat() if batch.exp_date else "",
                    "qty": str(batch.qty),
                    "correct_url": f"/warehouse-receipts/{shipment.id}/batches/{batch.id}/correct",
                    "received": any(int(r.shipment_line_batch_id or 0) == int(batch.id) for r in receipts),
                }
                for batch in (line.batches or []) if batch.is_active
            ],
            "batch_add_url": f"/warehouse-receipts/{shipment.id}/lines/{line.id}/batches",
            "receipts": _receipt_history(receipts, can_allocate=False, live_unallocated=live_unallocated, proofs=proofs),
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
            "supplier_reference": supplier_reference,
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
            "receipts": _receipt_history(all_receipts, can_allocate=False, live_unallocated=live_unallocated, proofs=proofs),
        }]

    unallocated_by_inventory=live_unallocated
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
        "manifest_version": manifest_version(shipment, lines=ship_lines, receipts=all_receipts),
        "document_id": str(shipment.id),
        "shipment_ref": shipment.shipment_ref,
        "dispatch_ref": shipment.dispatch.dispatch_ref,
        "po_ref": po_display,
        "supplier_reference": supplier_reference,
        "supplier_references": reference_pairs,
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
        "receipts": _receipt_history(all_receipts, can_allocate=False, live_unallocated=live_unallocated, proofs=proofs),
        "warehouses": [
            {"id": str(row.id), "code": row.warehouse_code, "name": row.warehouse_name}
            for row in db.session.execute(select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code.asc(),Warehouse.id.asc())).scalars()
        ],
    }


@bp.get("/")
@login_required
@warehouse_view_required
def list_receipts():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import receiving_facets
        return receiving_facets(current_user)
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip().upper()
    if status not in VALID_FILTERS and status != "ACTION_REQUIRED":
        status = ""
    page = request.args.get("page", 1, type=int)
    from .queue import receiving_queue_page
    receipt_page = receiving_queue_page(q, status=status, page=page,
                                       open_shipment=request.args.get("open_shipment", type=int),
                                       open_incoming=request.args.get("open_incoming", type=int))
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
    """Existing Location IDs only; no receipt or stock creation is needed."""
    from SIERRA_HEALTHCARE.app.modules.locations.lookup import location_lookup_page
    warehouse_id = request.args.get("warehouse_id", type=int)
    if warehouse_id is None or warehouse_id <= 0:
        return jsonify({"ok": False, "message": "Select a receiving Warehouse."}), 400
    warehouse = db.session.get(Warehouse, warehouse_id)
    if warehouse is None or not warehouse.is_active:
        return jsonify({"ok": False, "message": "Select an active receiving Warehouse."}), 400
    data = location_lookup_page(warehouse, query=request.args.get("q", ""),
                               page=request.args.get("page", 1, type=int), receipt=True)
    # Match the centralized receipt_locations cache on a live lookup fallback.
    # Parsing a BIGINT as a browser Number first can select a neighboring location.
    data["warehouse_id"] = str(warehouse.id)
    for location in data["results"]:
        location["id"] = str(location["id"])
        location["warehouse_id"] = str(location["warehouse_id"])
    response = jsonify(data)
    response.headers["Cache-Control"] = "no-store, private"
    return response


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


@bp.get("/intercompany/<int:handover_id>/details")
@login_required
@warehouse_view_required
def intercompany_details(handover_id: int):
    from .intercompany import incoming_payload
    try:
        response = jsonify(ok=True, shipment=incoming_payload(handover_id, actor_id=current_user.id))
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 404
    response.headers["Cache-Control"] = "no-store, private"
    return response


@bp.post("/intercompany/<int:handover_id>/arrival")
@login_required
@warehouse_receive_required
def intercompany_arrival(handover_id: int):
    from .intercompany import request_arrival, incoming_payload
    data = request.get_json(silent=True) or {}
    try:
        result = request_arrival(handover_id=handover_id, actor_id=current_user.id,
            warehouse_arrival_date=data.get("warehouse_arrival_date"), warehouse_id=data.get("warehouse_id"),
            expected_route_version=data.get("expected_route_version"), operation_id=data.get("operation_id"))
        shipment = incoming_payload(handover_id, actor_id=current_user.id)
    except (ValueError, PermissionError) as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 403 if isinstance(exc, PermissionError) else 400
    rejected = result.get("result") or {}
    if not rejected.get("ok", True):
        return jsonify(ok=False, message=rejected.get("error", "Arrival authorization was rejected."), shipment=shipment), 409
    return jsonify(ok=True, pending=bool(result.get("pending")), shipment=shipment,
        message="Arrival authorization is pending. Retry this same authorization after the synchronization issue is resolved."
        if shipment["arrival_pending"] else "Shipment confirmed Arrived in Warehouse. Arrival Location is locked.")


@bp.post("/intercompany/<int:handover_id>/receive")
@login_required
@warehouse_receive_required
def intercompany_receive(handover_id: int):
    from .intercompany import receive, incoming_payload
    data = request.get_json(silent=True) or {}
    try:
        result = receive(batch_version=data.get("batch_version"), evidence_id=data.get("evidence_id"),handover_id=handover_id, actor_id=current_user.id, lines=data.get("lines"),
            warehouse_id=data.get("warehouse_id"), sfda_status=data.get("sfda_status"),
            expected_route_version=data.get("expected_route_version"), operation_id=data.get("operation_id"))
    except (ValueError, PermissionError) as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 403 if isinstance(exc, PermissionError) else 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Incoming receipt save failed for handover %s", handover_id)
        return jsonify(ok=False, message="Unable to verify receipt. Retry the same submission to check its saved status."), 500

    # From this point only the optional display query can fail. In particular,
    # a permission change on refresh is not a denial of the earlier commit.
    try:
        shipment = incoming_payload(handover_id, actor_id=current_user.id)
    except Exception:
        return _committed_without_detail("Warehouse Receipt", handover_id, **result)
    return jsonify(ok=True, committed=True, shipment=shipment, **result,
        message="Warehouse Receipt saved. Sierra Life receiving synchronization is pending."
        if result.get("synchronization_pending") else "Warehouse Receipt saved and synchronized with the source Shipment.")


@bp.post("/intercompany/<int:handover_id>/lines/<int:line_id>/batches")
@login_required
@warehouse_receive_required
def intercompany_add_batches(handover_id: int, line_id: int):
    from .intercompany import define_batches, incoming_payload
    data = request.get_json(silent=True) or {}
    try:
        define_batches(handover_id=handover_id, line_id=line_id, actor_id=current_user.id,
            batches=data.get("batches"), expected_route_version=data.get("expected_route_version"))
        return jsonify(ok=True, message="Actual receiving Batch details saved.", shipment=incoming_payload(handover_id, actor_id=current_user.id))
    except (ValueError, PermissionError) as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 403 if isinstance(exc, PermissionError) else 400


@bp.post("/intercompany/<int:handover_id>/batches/<int:batch_id>/correct")
@login_required
@warehouse_receive_required
def intercompany_correct_batch(handover_id: int, batch_id: int):
    from apex_runtime.receipt_splits import StaleBatch
    from .intercompany import correct_batch, incoming_payload
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(ok=False, message="Invalid batch correction."), 400
    try:
        correct_batch(handover_id=handover_id, batch_id=batch_id, actor_id=current_user.id, values=data,
            expected_route_version=data.get("expected_route_version"))
        return jsonify(ok=True, message="Batch correction saved with its original source identity.", shipment=incoming_payload(handover_id, actor_id=current_user.id))
    except StaleBatch as exc:
        return jsonify(ok=False, message=str(exc), manifest_conflict=True), 409
    except (ValueError, PermissionError) as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 403 if isinstance(exc, PermissionError) else 400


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
            shipment_id=shipment_id, shipment_line_id=line_id, actor_id=current_user.id, batches=rows,
            expected_version=data.get("manifest_version"),
        )
    except ManifestConflictError as exc:
        return jsonify(ok=False, message=str(exc), manifest_conflict=True), 409
    except (WarehouseReceiptValidationError, BatchCorrectionError) as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    shipment = db.session.execute(warehouse_shipment_by_id_statement(shipment_id)).scalar_one()
    permissions = module_permissions(current_user, "warehouse_receipt")
    return jsonify({"ok": True, "message": "Batch Details saved.", "shipment": _shipment_payload(shipment, can_receive=permissions.edit)})


@bp.post("/<int:shipment_id>/batches/<int:batch_id>/correct")
@login_required
@warehouse_receive_required
def correct_warehouse_shipment_batch(shipment_id: int, batch_id: int):
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        return jsonify(ok=False, message="Invalid batch correction."), 400
    try:
        correct_shipment_batch_for_warehouse(
            shipment_id=shipment_id, batch_id=batch_id, actor_id=current_user.id,
            rows=data.get("batches"),
            reason=data.get("reason"),
            expected_version=data.get("manifest_version"),
        )
    except PermissionError as exc:
        return jsonify(ok=False, message=str(exc)), 403
    except ManifestConflictError as exc:
        return jsonify(ok=False, message=str(exc), manifest_conflict=True), 409
    except (WarehouseReceiptValidationError, BatchCorrectionError, ValueError) as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    shipment = db.session.execute(warehouse_shipment_by_id_statement(shipment_id).execution_options(populate_existing=True)).scalar_one()
    permissions = module_permissions(current_user, "warehouse_receipt")
    return jsonify({"ok": True, "message": "Batch correction saved.", "shipment": _shipment_payload(shipment, can_receive=permissions.edit)})


def _committed_without_detail(operation, record_id, **saved):
    """Return only the saved operation when a subsequent read is unavailable."""
    current_app.logger.exception("%s committed for %s, follow-up detail failed", operation, record_id)
    db.session.rollback()  # Only the follow-up read transaction.
    return jsonify(ok=True, committed=True, refresh_failed=True,
        next_url=url_for('warehouse_receipts.list_receipts'),
        message=f"{operation} saved. The details could not be refreshed. Check Warehouse Receipt history.", **saved)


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
            evidence_id=data.get("evidence_id"),
            shipment_id=shipment_id,
            actor_id=current_user.id,
            lines=lines,
            sfda_status=data.get("sfda_status"),
            warehouse_id=data.get("warehouse_id"),
            expected_version=data.get("manifest_version"),
        )
    except ManifestConflictError as exc:
        return jsonify(ok=False, message=str(exc), manifest_conflict=True), 409
    except (WarehouseReceiptValidationError, BatchCorrectionError) as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
    except Exception:
        current_app.logger.exception("Atomic Warehouse physical receipt failed for shipment_id=%s", shipment_id)
        return jsonify({"ok": False, "message": "Unable to confirm physical Warehouse Receipt. No lines were saved."}), 500

    try:
        return _confirmed_result(shipment_id, receipts, damage_reports, progress, inbound)
    except Exception:
        return _committed_without_detail("Warehouse Receipt", shipment_id)


def _confirmed_result(shipment_id, receipts, damage_reports, progress, inbound):
    replayed = bool(getattr(inbound, "_receipt_replayed", False))
    shipment = db.session.execute(warehouse_shipment_by_id_statement(shipment_id)).scalar_one()
    total_good = sum(int(row.accepted_qty or 0) for row in receipts)
    from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.services import current_unallocated_by_inventory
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
        "ok": True, "committed": True, "replayed": replayed,
        "message": ("Already saved. " if replayed else "") + " ".join(parts),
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

    try:
        return _allocated_result(warehouse_receipt, inventory_receipt, progress)
    except Exception:
        return _committed_without_detail("Warehouse allocation", receipt_id)


def _allocated_result(warehouse_receipt, inventory_receipt, progress):
    shipment = db.session.execute(warehouse_shipment_by_id_statement(warehouse_receipt.shipment_id)).scalar_one()
    return jsonify({
        "ok": True, "committed": True,
        "message": (
            f"{warehouse_receipt.receipt_ref} allocated successfully. "
            f"{int(warehouse_receipt.accepted_qty):,} good units are now active in Inventory {inventory_receipt.display_reference}."
        ),
        "receipt_ref": warehouse_receipt.receipt_ref,
        "receipt_refs": [warehouse_receipt.receipt_ref],
        "inbound_receipt_ref": None,
        "inventory_ref": inventory_receipt.display_reference,
        "receiving_status": progress.status,
        "shipment_status": shipment.status,
        "shipment_status_label": shipment.status_label,
        "shipment": _shipment_payload(shipment, can_receive=True),
    })


@bp.get("/export.xlsx")
@login_required
@warehouse_view_required
def export_receipts():
    from apex_runtime.report_filters import validate
    validate(ids=('open_shipment','open_incoming'), choices={'status': set(VALID_FILTERS) | {'ACTION_REQUIRED'}}, fields=())
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "").strip().upper()
    if status not in VALID_FILTERS and status != "ACTION_REQUIRED":
        status = ""
    from .queue import receiving_export_rows
    result = receiving_export_rows(q, status)
    from itertools import islice
    from SIERRA_HEALTHCARE.app.modules.procurement.reporting import ProcurementReportSupplement, SUMMARY_HEADERS, summary_values
    supplement = ProcurementReportSupplement()
    def report_rows():
        cursor = iter(result)
        while True:
            batch = list(islice(cursor, 350))
            if not batch:
                break
            po_map, line_map, ready_map = supplement.collect(
                (r.canonical_purchase_order_id for r in batch),
                line_ids=(r.canonical_purchase_order_line_id for r in batch))
            for row in batch:
                yield (
            row.receipt_ref or "",
            row.po_ref,
            row.dispatch_ref,
            row.shipment_ref,
            row.bl_number or "",
            row.container_number or "",
            row.item_code,
            row.nupco_code or "",
            row.item_name,
            int(row.shipment_qty),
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
            po_map.get(int(row.canonical_purchase_order_id), '') if row.canonical_purchase_order_id else '',
            line_map.get(int(row.canonical_purchase_order_line_id), '') if row.canonical_purchase_order_line_id else '',
            *summary_values(ready_map, row.canonical_purchase_order_line_id),
        )
    output = supplement.xlsx(
        [
            "Warehouse Receipt ID", "PO Number", "Dispatch ID", "Shipment ID", "BL No", "Container Number", "Item Code", "NUPCO Code",
            "Item Name", "Shipment Quantity", "Good Quantity", "Damage Quantity", "Missing Quantity", "Accounted Quantity", "Batch", "MFG Date", "EXP Date",
            "SFDA Status At Receipt", "Locations", "Damage Report ID", "Damage Remarks", "Received By", "Received Date", "Current Receiving Status",
            "Receipt Allocation Status", "PO Comments", "Line Comments", *SUMMARY_HEADERS,
        ],
        report_rows(),
        report_name="Warehouse Receipt Report",
        sheet_name="Warehouse Receipt",
        filters={"Search": q or None, "Status": RECEIVING_STATUS_LABELS.get(status, status) if status else None},
        summary_metrics=[
            ("RECEIPT LINES", EXCEL_RECORD_COUNT),
            ("TOTAL GOOD QUANTITY", '=SUM(K9:K1048576)/2'),
            ("TOTAL DAMAGE QUANTITY", '=SUM(L9:L1048576)/2'),
        ],
        total_columns=["Shipment Quantity", "Good Quantity", "Damage Quantity", "Missing Quantity", "Accounted Quantity"],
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
    response = send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("Warehouse_Receipt_Report"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response

@bp.post('/evidence/<kind>/<int:pk>')
@login_required
@warehouse_receive_required
def receipt_evidence(kind,pk):
    from .evidence import draft
    if kind not in ('shipment','incoming','local'):
        abort(404)
    try:
        return jsonify(ok=True,id=draft(current_user,kind,pk,request.get_json()))
    except (ValueError,PermissionError) as exc:
        db.session.rollback()
        return jsonify(ok=False,message=str(exc)),400


@bp.get('/history')
@login_required
@warehouse_view_required
def receiving_history():
    from .evidence import for_receipts
    from ..shipments.models import WarehouseReceipt as R
    from ..inventory.models import InboundReceiptLine, InboundReceipt, InventoryReceipt
    from ..items.models import Item, ItemFlavour
    from sqlalchemy.orm import joinedload
    from ...core.pagination import paginate
    q = (request.args.get('q') or '').strip()[:140]
    stmt = select(R).options(joinedload(R.damage_report), joinedload(R.inventory_receipt).joinedload(InventoryReceipt.flavour))
    if q:
        pattern = f'%{q}%'
        stmt = stmt.where(or_(R.receipt_ref.ilike(pattern),R.batch.ilike(pattern),
            R.inventory_receipt_id.in_(select(InventoryReceipt.id).join(ItemFlavour, ItemFlavour.id==InventoryReceipt.flavour_id)
                .where(or_(ItemFlavour.code.ilike(pattern), ItemFlavour.name.ilike(pattern)))),
            R.id.in_(select(InboundReceiptLine.warehouse_receipt_id).join(InboundReceipt,
                InboundReceipt.id==InboundReceiptLine.inbound_receipt_id).join(Item,Item.id==InboundReceiptLine.item_id)
                .where(or_(InboundReceipt.receipt_ref.ilike(pattern), Item.item_code.ilike(pattern),Item.item_name.ilike(pattern))))))
    page = paginate(stmt.order_by(R.created_at.desc(),R.id.desc()),request.args.get('page',1,type=int))
    details = {row[0]:row for row in db.session.execute(select(InboundReceiptLine.warehouse_receipt_id,
        InboundReceipt.receipt_ref,Item.item_name,Item.item_code).join(InboundReceipt,
        InboundReceipt.id==InboundReceiptLine.inbound_receipt_id).join(Item,Item.id==InboundReceiptLine.item_id)
        .where(InboundReceiptLine.warehouse_receipt_id.in_([r.id for r in page.items])))}
    for receipt in page.items:
        detail = details.get(receipt.id)
        if detail is not None:
            labels = receipt_flavours.labels(detail, receipt.inventory_receipt)
            details[receipt.id] = (detail[0], detail[1], labels["item_name"], labels["item_code"])
    return render_template('warehouse_receipts/history.html',history=page,q=q,
        evidence=for_receipts(current_user,page.items),details=details,stamp=format_business_datetime)


@bp.context_processor
def evidence_settings():
    from .evidence import policy
    return dict(proof_policy=policy(current_user))
