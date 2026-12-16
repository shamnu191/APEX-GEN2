from __future__ import annotations
from SIERRA_LIFE.app.core.identity_presentation import actor_label

from functools import wraps

from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import select

from SIERRA_LIFE.app.core.excel import excel_report_filename, xlsx_response_bytes, EXCEL_RECORD_COUNT, excel_total_metric
from SIERRA_LIFE.app.core.pagination import paginate
from SIERRA_LIFE.app.core.security import ModulePermissions, module_permissions
from SIERRA_LIFE.app.core.timezone import format_business_date, format_business_datetime
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.shipments.models import (
    SHIPMENT_ARRIVED,
    SHIPMENT_ARRIVED_WAREHOUSE,
    SHIPMENT_CLEARED_PORT,
    SHIPMENT_IN_TRANSIT,
    SHIPMENT_RECEIVED_WAREHOUSE,
    SHIPMENT_STATUS_LABELS,
    Shipment,
)
from SIERRA_LIFE.app.modules.shipments.queries import shipment_by_id_statement, shipment_export_statement, upcoming_shipments_statement
from SIERRA_LIFE.app.modules.shipments.services import ShipmentValidationError, progress_shipment_status, update_shipment, update_shipment_eta
from SIERRA_LIFE.app.modules.shipments.arrival_routing import arrival_payload
from SIERRA_LIFE.app.modules.shipments.comments import list_comments, add_comment, edit_comment, remove_comment
from SIERRA_LIFE.app.modules.inventory.sfda import sfda_status_label
from SIERRA_LIFE.app.modules.procurement.services import po_line_progress

bp = Blueprint("shipments", __name__, url_prefix="/shipments", template_folder="templates")


def shipment_workspace_permissions(user) -> ModulePermissions:
    """Resolve the exact Shipments page permission."""
    return module_permissions(user, "procurement_upcoming_shipments").normalized()

def shipment_workspace_required(capability: str):
    if capability not in {"view", "edit"}:
        raise ValueError("Unsupported Shipment workspace capability")

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                abort(401)
            permissions = shipment_workspace_permissions(current_user)
            if not getattr(permissions, capability):
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


shipment_view_required = shipment_workspace_required("view")
shipment_edit_required = shipment_workspace_required("edit")
SHIPMENT_FILTER_STATUSES = {"DISPATCHED", "IN_TRANSIT", "ARRIVED_AT_PORT", "CLEARED_FROM_PORT", "ARRIVED_AT_WAREHOUSE", "RECEIVED_IN_WAREHOUSE", "ACTION_REQUIRED"}
SHIPMENT_FILTER_TRANSPORT = {"AIR", "SEA"}


def _filter_value(name: str, allowed: set[str]) -> str:
    value = str(request.args.get(name, "") or "").strip().upper()
    return value if value in allowed else ""


def _shipment_steps(shipment: Shipment) -> list[dict]:
    """Four visual movement nodes with Port/Warehouse labels updating in place.

    Event history remains separate in ShipmentActivity and the persisted date
    columns; this helper deliberately does not create extra visual nodes for
    port clearance or physical receipt.
    """
    activity_dates = {a.new_status: format_business_date(a.created_at) for a in shipment.activities if a.new_status}

    dispatched_done = True
    in_transit_done = shipment.status in {
        SHIPMENT_IN_TRANSIT, SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT,
        SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE,
    }
    port_done = shipment.status in {
        SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE,
        SHIPMENT_RECEIVED_WAREHOUSE,
    }
    warehouse_done = shipment.status in {SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}

    port_label = "Cleared from Port" if shipment.status in {
        SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE,
    } else "Arrived at Port" if shipment.status == SHIPMENT_ARRIVED else "Port"
    warehouse_label = (
        "Received in Warehouse" if shipment.status == SHIPMENT_RECEIVED_WAREHOUSE
        else "Arrived in Warehouse" if shipment.status == SHIPMENT_ARRIVED_WAREHOUSE
        else "Warehouse"
    )

    return [
        {"key": "DISPATCHED", "label": "Dispatched", "done": dispatched_done,
         "date": shipment.dispatch_date.isoformat() if shipment.dispatch_date else ""},
        {"key": "IN_TRANSIT", "label": "In Transit", "done": in_transit_done,
         "date": activity_dates.get("IN_TRANSIT", "")},
        {"key": "PORT", "label": port_label, "done": port_done,
         "date": (shipment.cleared_from_port_date.isoformat() if shipment.cleared_from_port_date
                  else shipment.actual_port_arrival_date.isoformat() if shipment.actual_port_arrival_date else "")},
        {"key": "WAREHOUSE", "label": warehouse_label, "done": warehouse_done,
         "date": (activity_dates.get("RECEIVED_IN_WAREHOUSE", "") if shipment.status == SHIPMENT_RECEIVED_WAREHOUSE
                  else shipment.actual_warehouse_arrival_date.isoformat() if shipment.actual_warehouse_arrival_date else "")},
    ]


def _shipment_line_limits(shipment: Shipment) -> dict[int, dict]:
    """Edit ceilings from canonical Procurement dispatch quantities.

    This is computed only for one opened Shipment modal, grouped by PO rather
    than one query per product line. Final save still revalidates under locks.
    """
    limits = {}
    progress_by_line = {}
    for po_id in sorted({int(row.purchase_order_id) for row in (shipment.lines or [])}):
        for progress in po_line_progress(po_id):
            progress_by_line[int(progress["line_id"])] = progress
    for row in shipment.lines or []:
        progress = progress_by_line.get(int(row.purchase_order_line_id))
        if progress is None:
            continue
        current = int(row.shipped_qty or 0)
        other = max(0, int(progress["dispatched"]) - current)
        limits[int(row.id)] = {
            "effective_po_qty": int(progress["effective"]),
            "other_shipped_qty": other,
            "max_shipped_qty": max(0, int(progress["effective"]) - other),
        }
    return limits


def _payload(shipment: Shipment, *, can_edit: bool, line_limits: dict[int, dict] | None = None) -> dict:
    """Serialize one Shipment without assuming a single PO or populated legacy header fields."""
    line_rows = list(shipment.lines or [])
    from SIERRA_LIFE.app.modules.procurement.ready_models import ReadyDispatchAllocation, ReadyToShip, ReadyToShipLine
    from SIERRA_LIFE.app.modules.procurement.dispatch_cancellation import international_delete_state
    allocation_ids = {int(batch.ready_dispatch_allocation_id) for line in line_rows for batch in (line.batches or [])
        if batch.ready_dispatch_allocation_id is not None}
    ready_sources = {int(row.id): row for row in db.session.execute(select(ReadyDispatchAllocation.id,
        ReadyToShip.ready_ref, ReadyToShipLine.id.label('ready_line_id'))
        .join(ReadyToShipLine, ReadyToShipLine.id == ReadyDispatchAllocation.ready_line_id)
        .join(ReadyToShip, ReadyToShip.id == ReadyToShipLine.ready_id)
        .where(ReadyDispatchAllocation.id.in_(tuple(allocation_ids))))} if allocation_ids else {}
    can_delete, delete_reason = international_delete_state(shipment, current_user)
    lines = []
    for row in line_rows:
        item = row.item
        po = row.purchase_order
        limit = (line_limits or {}).get(int(row.id), {})
        lines.append({
            "id": row.id,
            "purchase_order_id": row.purchase_order_id,
            "po_ref": po.po_ref if po else "",
            "purchase_order_line_id": row.purchase_order_line_id,
            "item_id": row.item_id,
            "item_code": item.item_code if item else "",
            "item_name": item.item_name if item else "",
            "nupco_code": (item.nupco_code or "") if item else "",
            "shipped_qty": int(row.shipped_qty or 0),
            "effective_po_qty": int(limit.get("effective_po_qty", 0)),
            "other_shipped_qty": int(limit.get("other_shipped_qty", 0)),
            "max_shipped_qty": int(limit.get("max_shipped_qty", row.shipped_qty or 0)),
            "batches": [{
                "id": batch.id, "batch_number": batch.batch_number, "qty": int(batch.qty or 0),
                "mfg_date": batch.mfg_date.isoformat() if batch.mfg_date else "",
                "exp_date": batch.exp_date.isoformat() if batch.exp_date else "",
                "ready_ref": (ready_sources[batch.ready_dispatch_allocation_id].ready_ref
                    if batch.ready_dispatch_allocation_id in ready_sources else None),
                "ready_line_id": (str(ready_sources[batch.ready_dispatch_allocation_id].ready_line_id)
                    if batch.ready_dispatch_allocation_id in ready_sources else None),
            } for batch in (row.batches or [])],
        })

    po_refs = []
    for row in lines:
        if row["po_ref"] and row["po_ref"] not in po_refs:
            po_refs.append(row["po_ref"])
    if not po_refs and shipment.purchase_order:
        po_refs = [shipment.purchase_order.po_ref]
    # Display is derived from the already eager-loaded normalized Shipment Lines.
    # Keep every distinct PO visible; never collapse relational linkage into "+N more".
    po_display = " · ".join(po_refs)

    if lines:
        first = lines[0]
    elif shipment.item is not None:
        first = {
            "item_id": shipment.item_id,
            "item_code": shipment.item.item_code,
            "item_name": shipment.item.item_name,
            "nupco_code": shipment.item.nupco_code or "",
            "shipped_qty": int(shipment.shipped_qty or 0),
            "po_ref": po_display,
        }
    else:
        # Legacy/header-only rows may not have a line/item relationship. Keep the
        # details modal readable rather than failing the whole request.
        first = {
            "item_id": shipment.item_id,
            "item_code": "",
            "item_name": "Legacy Shipment Item",
            "nupco_code": "",
            "shipped_qty": int(shipment.shipped_qty or 0),
            "po_ref": po_display,
        }

    dispatch = shipment.dispatch
    transport_mode = str(shipment.transport_mode or "")
    # Every name is resolved by ShipmentLine.purchase_order_id ->
    # PurchaseOrder.supplier_id -> Supplier.name (BIGINT FKs, eagerly loaded).
    # Some dispatches span POs: show all unique real Suppliers, not just first.
    names = list(dict.fromkeys(
        row.purchase_order.supplier.name
        for row in (shipment.lines or [])
        if row.purchase_order and row.purchase_order.supplier
    ))
    if not names and shipment.purchase_order and shipment.purchase_order.supplier:
        names = [shipment.purchase_order.supplier.name]
    supplier_name = " · ".join(names)
    return {
        "id": shipment.id,
        "shipment_ref": shipment.shipment_ref,
        "purchase_order_id": shipment.purchase_order_id,
        "po_ref": po_display,
        "po_refs": po_refs,
        "po_count": len(po_refs),
        "dispatch_id": shipment.dispatch_id,
        "dispatch_ref": dispatch.dispatch_ref if dispatch else "",
        "supplier": supplier_name,
        "bl_number": shipment.bl_number,
        "container_number": shipment.container_number,
        "item_id": first["item_id"],
        "item_code": first["item_code"],
        "item_name": first["item_name"],
        "shipped_qty": sum(int(row["shipped_qty"]) for row in lines) if lines else int(shipment.shipped_qty or 0),
        "product_count": len(lines) if lines else (1 if shipment.item_id else 0),
        "lines": lines or [first],
        "transport_mode": transport_mode,
        "transport_label": transport_mode.title() if transport_mode else "—",
        "dispatch_date": shipment.dispatch_date.isoformat() if shipment.dispatch_date else "",
        "expected_arrival_date": shipment.expected_arrival_date.isoformat() if shipment.expected_arrival_date else "",
        "actual_port_arrival_date": shipment.actual_port_arrival_date.isoformat() if shipment.actual_port_arrival_date else "",
        "cleared_from_port_date": shipment.cleared_from_port_date.isoformat() if shipment.cleared_from_port_date else "",
        "sfda_status": shipment.sfda_status,
        "sfda_status_label": sfda_status_label(shipment.sfda_status),
        "actual_warehouse_arrival_date": shipment.actual_warehouse_arrival_date.isoformat() if shipment.actual_warehouse_arrival_date else "",
        "status": shipment.status,
        "status_label": shipment.status_label,
        "next_process": (
            "Awaiting Warehouse Arrival" if shipment.status == SHIPMENT_CLEARED_PORT
            else "Warehouse Receiving" if shipment.status == SHIPMENT_ARRIVED_WAREHOUSE
            else ""
        ),
        "steps": _shipment_steps(shipment),
        "created_at": format_business_date(shipment.created_at) if shipment.created_at else "",
        "updated_at": format_business_date(shipment.updated_at) if shipment.updated_at else "",
        "can_edit": bool(can_edit and shipment.status not in {SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}),
        "can_edit_eta": bool(can_edit and shipment.status == "IN_TRANSIT"),
        "can_edit_qty_batches": bool(can_edit and not allocation_ids and shipment.status in {"DISPATCHED", "IN_TRANSIT", "ARRIVED_AT_PORT"}),
        "ready_batches_locked": bool(allocation_ids),
        "can_delete_dispatch": can_delete,
        "delete_dispatch_reason": delete_reason,
        "delete_dispatch_url": url_for('shipments.delete_dispatch_route', shipment_id=shipment.id) if can_delete else None,
        "comments_url": f"/shipments/{shipment.id}/comments",
        "can_comment": bool(can_edit),
        "arrival": arrival_payload(shipment, actor_id=current_user.id, can_edit=can_edit),
        "status_url": f"/shipments/{shipment.id}/status",
        "activities": [{
            "activity_ref": activity.activity_ref,
            "type": str(activity.activity_type or "Activity").replace("_", " ").title(),
            "old_status": activity.old_status,
            "new_status": activity.new_status,
            "reason": activity.reason,
            "old_eta": (activity.activity_metadata or {}).get("old_eta") if activity.activity_type in {"ETA_UPDATED", "DATES_UPDATED"} else "",
            "old_etd": (activity.activity_metadata or {}).get("old_etd") if activity.activity_type == "DATES_UPDATED" else "",
            "new_etd": (activity.activity_metadata or {}).get("new_etd") if activity.activity_type == "DATES_UPDATED" else "",
            "new_eta": (activity.activity_metadata or {}).get("new_eta") if activity.activity_type in {"ETA_UPDATED", "DATES_UPDATED"} else "",
            "performed_by": actor_label(activity.actor) if activity.actor else "System / former user",
            "created_at": format_business_datetime(activity.created_at) if activity.created_at else "",
        } for activity in shipment.activities],
    }


@bp.get("/")
@login_required
@shipment_view_required
def upcoming_shipments():
    if request.args.get("_facets") == "1":
        from SIERRA_LIFE.app.core.facets import shipment_facets
        return shipment_facets(current_user)
    q = request.args.get("q", "").strip()
    status_filter = _filter_value("status", SHIPMENT_FILTER_STATUSES)
    transport_filter = _filter_value("transport", SHIPMENT_FILTER_TRANSPORT)
    arrival_workspace_filter = str(request.args.get("arrival_workspace") or "").lower()
    receiving_readiness_filter = str(request.args.get("receiving_readiness") or "").lower()
    page = request.args.get("page", 1, type=int)
    stmt = upcoming_shipments_statement(q, status=status_filter, transport=transport_filter, include_details=False,
        arrival_workspace=arrival_workspace_filter, receiving_readiness=receiving_readiness_filter)
    open_id = request.args.get("open", type=int)
    if open_id:
        stmt = stmt.where(Shipment.id == open_id)
        page = 1
    shipment_page = paginate(stmt, page=page)
    from .queries import prepare_shipment_cards
    prepare_shipment_cards(shipment_page.items)
    permissions = shipment_workspace_permissions(current_user)
    return render_template(
        "shipments/upcoming.html",
        shipment_page=shipment_page,
        q=q,
        status_filter=status_filter,
        transport_filter=transport_filter,
        arrival_workspace_filter=arrival_workspace_filter,
        receiving_readiness_filter=receiving_readiness_filter,
        shipment_permissions=permissions,
    )


@bp.get("/<int:shipment_id>/details")
@login_required
@shipment_view_required
def shipment_details(shipment_id: int):
    try:
        shipment = db.session.execute(shipment_by_id_statement(shipment_id)).scalar_one_or_none()
    except Exception:
        current_app.logger.exception("shipment details query failed shipment_id=%s", shipment_id)
        return jsonify(
            ok=False,
            message="Shipment Details could not be queried. The ERP server log contains the exact traceback.",
        ), 500


    if shipment is None:
        abort(404)
    permissions = shipment_workspace_permissions(current_user)
    try:
        return jsonify(ok=True, shipment=_payload(shipment, can_edit=permissions.edit, line_limits=_shipment_line_limits(shipment)))
    except Exception:
        # Keep the full traceback in the ERP server log while still returning JSON
        # so the modal can display a precise server-side failure instead of the
        # generic fetch-layer "Request failed (HTTP 500)" message.
        current_app.logger.exception(
            "shipment details serialization failed shipment_id=%s shipment_ref=%s",
            shipment.id, shipment.shipment_ref,
        )
        return jsonify(
            ok=False,
            message=(
                f"Shipment {shipment.shipment_ref} details could not be loaded. "
                "The ERP server log contains the exact traceback."
            ),
        ), 500


@bp.post('/<int:shipment_id>/delete-dispatch')
@login_required
@shipment_view_required
def delete_dispatch_route(shipment_id):
    """Same protected canonical cancellation available from Shipment View."""
    from SIERRA_LIFE.app.modules.procurement.services import void_dispatch, ProcurementValidationError, DispatchVoidBlockedError
    values = request.get_json(silent=True)
    if not isinstance(values, dict):
        return jsonify(ok=False, message='Enter the Dispatch cancellation details.'), 400
    try:
        # Require the protected business permission before revealing a target.
        from SIERRA_LIFE.app.modules.procurement.dispatch_cancellation import fresh_dispatch_actor
        actor = fresh_dispatch_actor(current_user, local=False)
        dispatch_id = db.session.scalar(select(Shipment.dispatch_id).where(Shipment.id == shipment_id))
        if dispatch_id is None:
            return jsonify(ok=False, message='Shipment was not found.'), 404
        dispatch, shipment = void_dispatch(dispatch_id=dispatch_id, actor=actor,
            current_password=values.get('password'), reason=values.get('reason'))
        return jsonify(ok=True, dispatch_ref=dispatch.dispatch_ref, shipment_ref=shipment.shipment_ref,
            message=f'{dispatch.dispatch_ref} cancelled. Its original Ready balances are restored; historical batches are retained.',
            redirect_url=url_for('shipments.upcoming_shipments'))
    except PermissionError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 403
    except DispatchVoidBlockedError as exc:
        return jsonify(ok=False, message=str(exc)), 409
    except ProcurementValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.post("/<int:shipment_id>/update")
@login_required
@shipment_edit_required
def update_shipment_route(shipment_id: int):
    payload = request.get_json(silent=True) or {}
    existing = db.session.get(Shipment, shipment_id)
    if existing is None:
        abort(404)
    if existing.status in {SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE}:
        return jsonify(ok=False, message="Shipment is read-only in Procurement after Cleared from Port. Warehouse now owns arrival and physical receiving."), 400
    try:
        shipment = update_shipment(
            shipment_id=shipment_id,
            actor_id=current_user.id,
            transport_mode=payload.get("transport_mode"),
            dispatch_date=payload.get("dispatch_date"),
            expected_arrival_date=payload.get("expected_arrival_date"),
            bl_number=payload.get("bl_number") if "bl_number" in payload else None,
            container_number=payload.get("container_number") if "container_number" in payload else None,
            edit_reason=payload.get("edit_reason"),
            expected_old_etd=payload.get("old_etd"), expected_old_eta=payload.get("old_eta"),
            line_updates=payload.get("lines") or [],
        )
        # The service has committed the business change. A detail-render failure
        # must not report a false failed Save or provoke a duplicate attempt.
        try:
            refreshed = db.session.execute(shipment_by_id_statement(shipment.id)).scalar_one()
            view = _payload(refreshed, can_edit=True, line_limits=_shipment_line_limits(refreshed))
        except Exception:
            current_app.logger.exception("Shipment saved but response refresh failed shipment_id=%s", shipment_id)
            return jsonify(ok=True, message="Shipment changes saved. Refresh to view the latest details.", refresh_required=True)
        return jsonify(ok=True, message=f"Shipment {shipment.shipment_ref} updated successfully.", shipment=view)
    except ShipmentValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception:
        current_app.logger.exception("Shipment edit failed shipment_id=%s", shipment_id)
        return jsonify(ok=False, message="Unable to update the Shipment. No changes were saved."), 500


@bp.get("/<int:shipment_id>/comments")
@login_required
@shipment_view_required
def shipment_comments_list(shipment_id: int):
    try:
        rows = list_comments(shipment_id=shipment_id, viewer=current_user,
                             can_edit=shipment_workspace_permissions(current_user).edit,
                             page=request.args.get("page", 1, type=int))
        return jsonify(ok=True, **rows)
    except ShipmentValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 404


@bp.post("/<int:shipment_id>/comments")
@login_required
@shipment_edit_required
def shipment_comments_add(shipment_id: int):
    values = request.get_json(silent=True) or {}
    try:
        comment_id = add_comment(shipment_id=shipment_id, viewer=current_user, value=values.get("comment"))
        return jsonify(ok=True, comment_id=comment_id, message="Comment saved."), 201
    except ShipmentValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Shipment comment create failed shipment_id=%s", shipment_id)
        return jsonify(ok=False, message="Unable to save Shipment comment."), 500


@bp.post("/<int:shipment_id>/comments/<int:comment_id>/edit")
@login_required
@shipment_edit_required
def shipment_comments_edit(shipment_id: int, comment_id: int):
    values = request.get_json(silent=True) or {}
    try:
        edit_comment(shipment_id=shipment_id, comment_id=comment_id, viewer=current_user,
                     value=values.get("comment"), reason=values.get("reason"), version=values.get("version"))
        return jsonify(ok=True, message="Comment updated.")
    except PermissionError:
        db.session.rollback()
        abort(403)
    except ShipmentValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Shipment comment edit failed shipment_id=%s", shipment_id)
        return jsonify(ok=False, message="Unable to edit Shipment comment."), 500


@bp.post("/<int:shipment_id>/comments/<int:comment_id>/remove")
@login_required
@shipment_edit_required
def shipment_comments_remove(shipment_id: int, comment_id: int):
    values = request.get_json(silent=True) or {}
    try:
        remove_comment(shipment_id=shipment_id, comment_id=comment_id, viewer=current_user,
                       reason=values.get("reason"), version=values.get("version"), password=values.get("password"))
        return jsonify(ok=True, message="Comment removed from the active list.")
    except PermissionError:
        db.session.rollback()
        abort(403)
    except ShipmentValidationError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 400
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Shipment comment remove failed shipment_id=%s", shipment_id)
        return jsonify(ok=False, message="Unable to remove Shipment comment."), 500


@bp.post("/<int:shipment_id>/eta")
@login_required
@shipment_edit_required
def update_shipment_eta_route(shipment_id: int):
    payload = request.get_json(silent=True) or {}
    try:
        updated = update_shipment_eta(
            shipment_id=shipment_id, actor_id=current_user.id,
            new_eta=payload.get("new_eta"), remarks=payload.get("remarks"),
            expected_old_eta=payload.get("old_eta"),
        )
        # The change is already committed. A presentation failure must never
        # claim the ETA did not save and encourage an unsafe retry.
        try:
            refreshed = db.session.execute(shipment_by_id_statement(shipment_id)).scalar_one()
            return jsonify(ok=True, message="Shipment ETA updated successfully.", shipment=_payload(
                refreshed, can_edit=True, line_limits=_shipment_line_limits(refreshed)))
        except Exception:
            current_app.logger.exception("Shipment ETA committed, but detail reload failed shipment_id=%s", shipment_id)
            return jsonify(ok=True, message="ETA saved. Refresh to view updated Shipment details.", refresh_required=True)
    except ShipmentValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except Exception:
        current_app.logger.exception("Shipment ETA update failed shipment_id=%s", shipment_id)
        return jsonify(ok=False, message="Unable to update ETA. Check the server log."), 500


@bp.post("/<int:shipment_id>/status")
@login_required
@shipment_edit_required
def progress_shipment_status_route(shipment_id: int):
    payload = request.get_json(silent=True) or {}
    existing = db.session.get(Shipment, shipment_id)
    if existing is None:
        abort(404)
    current_app.logger.info(
        "shipment status HTTP request shipment_id=%s po_id=%s dispatch_id=%s current=%s target=%s",
        shipment_id, existing.purchase_order_id, existing.dispatch_id, existing.status, payload.get("status"),
    )
    target = str(payload.get("status") or "").strip().upper()
    if existing.status == SHIPMENT_CLEARED_PORT or target == SHIPMENT_ARRIVED_WAREHOUSE:
        return jsonify(ok=False, message="Procurement Shipment movement stops at Cleared from Port. Confirm Warehouse arrival from Warehouse → Warehouse Receipt."), 400
    try:
        shipment = progress_shipment_status(
            shipment_id=shipment_id,
            actor_id=current_user.id,
            requested_status=payload.get("status"),
            actual_port_arrival_date=payload.get("actual_port_arrival_date"),
            cleared_from_port_date=payload.get("cleared_from_port_date"),
            actual_warehouse_arrival_date=payload.get("actual_warehouse_arrival_date"),
            sfda_status=payload.get("sfda_status"),
            expected_po_id=existing.purchase_order_id,
            expected_dispatch_id=existing.dispatch_id,
            arrival_workspace=payload.get("arrival_workspace"),
            expected_route_version=payload.get("expected_route_version"),
        )
        arrival_event_id = getattr(shipment, "_arrival_event_id", None)
        if arrival_event_id:
            from .arrival_routing import deliver_after_commit
            deliver_after_commit(arrival_event_id)
            db.session.expire_all()
        activity_ref = getattr(shipment, "_transition_activity_ref", None)
        persisted_status = shipment.status
        try:
            shipment = db.session.execute(shipment_by_id_statement(shipment.id)).scalar_one()
            return jsonify(
                ok=True,
                message=f"Shipment {shipment.shipment_ref} updated to {shipment.status_label}.",
                persisted_status=persisted_status,
                activity_ref=activity_ref,
                shipment_id=shipment.id,
                shipment=_payload(shipment, can_edit=True, line_limits=_shipment_line_limits(shipment)),
            )
        except Exception:
            current_app.logger.exception(
                "shipment status committed but Shipment presentation reload failed shipment_id=%s status=%s",
                shipment_id, persisted_status,
            )
            return jsonify(
                ok=True,
                message=f"Shipment status updated to {persisted_status.replace('_', ' ').title()}. Refresh the page to reload details.",
                persisted_status=persisted_status,
                activity_ref=activity_ref,
                shipment_id=shipment_id,
                refresh_required=True,
            )
    except ShipmentValidationError as exc:
        current_app.logger.warning("shipment status validation rejected shipment_id=%s error=%s", shipment_id, exc)
        return jsonify(ok=False, message=str(exc)), 400
    except Exception:
        current_app.logger.exception("shipment status HTTP failure shipment_id=%s target=%s", shipment_id, payload.get("status"))
        return jsonify(ok=False, message="Unable to update the Shipment status. No changes were saved. Check the ERP console log for the exact failing stage."), 500


def _arrival_action(shipment_id, operation):
    from .arrival_routing import arrival_payload, run_remote_action
    values = request.get_json(silent=True) or {}
    try:
        shipment, delivered = run_remote_action(shipment_id=shipment_id, actor_id=current_user.id, operation=operation, values=values)
        result = delivered.get("result") or {}
        failed = result.get("ok", True) is False
        message = result.get("error") if failed else "Verification is pending. Port clearance remains available." if delivered.get("pending") else "Shipment verification updated."
        return jsonify(ok=not failed, message=message, pending=bool(delivered.get("pending")),
            arrival=arrival_payload(shipment, actor_id=current_user.id, can_edit=shipment_workspace_permissions(current_user).edit),
            verification=result.get("verification", result)), int(result.get("status", 400)) if failed else 202 if delivered.get("pending") else 200
    except PermissionError as exc:
        db.session.rollback(); return jsonify(ok=False, message=str(exc)), 403
    except ShipmentValidationError as exc:
        db.session.rollback(); return jsonify(ok=False, message=str(exc)), 400
    except (RuntimeError, ConnectionError, TimeoutError) as exc:
        db.session.rollback()
        current_app.logger.warning("Shipment verification unavailable shipment_id=%s error=%s", shipment_id, exc)
        return jsonify(ok=False, pending=True, message="Healthcare verification is unavailable. Port clearance can still be confirmed. Retry verification before warehouse arrival."), 503


@bp.post("/<int:shipment_id>/arrival/verify")
@login_required
@shipment_view_required
def arrival_verify(shipment_id):
    return _arrival_action(shipment_id, "shipment.verify")


@bp.post("/<int:shipment_id>/arrival/map")
@login_required
@shipment_view_required
def arrival_map(shipment_id):
    return _arrival_action(shipment_id, "shipment.map")


@bp.post("/<int:shipment_id>/arrival/create")
@login_required
@shipment_view_required
def arrival_create(shipment_id):
    return _arrival_action(shipment_id, "shipment.create")


@bp.post("/<int:shipment_id>/arrival/retry")
@login_required
@shipment_view_required
def arrival_retry(shipment_id):
    shipment = db.session.get(Shipment, shipment_id)
    if shipment is None:
        abort(404)
    operation = "shipment.route" if shipment.status == SHIPMENT_CLEARED_PORT and shipment.arrival_routing_status in {"PENDING", "FAILED"} else "shipment.verify"
    return _arrival_action(shipment_id, operation)


@bp.post("/<int:shipment_id>/arrival/change")
@login_required
@shipment_edit_required
def arrival_change(shipment_id):
    from .arrival_routing import arrival_payload, change_destination
    values = request.get_json(silent=True) or {}
    try:
        shipment, delivery = change_destination(shipment_id=shipment_id, actor_id=current_user.id,
            arrival_workspace=values.get("arrival_workspace"), expected_route_version=values.get("expected_route_version"), reason=values.get("reason"))
        return jsonify(ok=True, message="Arrival Location updated. Shipment remains Cleared from Port.",
            pending=bool(delivery.get("pending")), arrival=arrival_payload(shipment, actor_id=current_user.id, can_edit=True),
            verification=delivery.get("result") or {})
    except PermissionError as exc:
        db.session.rollback(); return jsonify(ok=False, message=str(exc)), 403
    except ShipmentValidationError as exc:
        db.session.rollback(); return jsonify(ok=False, message=str(exc)), 400


def _arrival_lookup(shipment_id, operation):
    from .arrival_routing import remote_lookup
    try:
        result = remote_lookup(shipment_id=shipment_id, actor_id=current_user.id, operation=operation, values=request.args)
        return jsonify(**result)
    except PermissionError as exc:
        return jsonify(ok=False, message=str(exc)), 403
    except ShipmentValidationError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except (RuntimeError, ConnectionError, TimeoutError):
        return jsonify(ok=False, message="Healthcare Item Master lookup is unavailable. Retry when communication is restored."), 503


@bp.get("/<int:shipment_id>/arrival/search")
@login_required
@shipment_view_required
def arrival_search(shipment_id):
    return _arrival_lookup(shipment_id, "shipment.search/items")


@bp.get("/<int:shipment_id>/arrival/options")
@login_required
@shipment_view_required
def arrival_options(shipment_id):
    return _arrival_lookup(shipment_id, "shipment.search/suppliers" if request.args.get("kind") == "suppliers" else "shipment.options")


@bp.get("/export.xlsx")
@login_required
@shipment_view_required
def export_shipments():
    from apex_runtime.report_filters import validate
    validate(ids=('open',), choices={'status': SHIPMENT_FILTER_STATUSES, 'transport': SHIPMENT_FILTER_TRANSPORT,
        'arrival_workspace': ('healthcare', 'life'), 'receiving_readiness': ('pending', 'ready', 'routingpending')}, fields=())
    q = request.args.get("q", "").strip()
    status_filter = _filter_value("status", SHIPMENT_FILTER_STATUSES)
    transport_filter = _filter_value("transport", SHIPMENT_FILTER_TRANSPORT)
    arrival_workspace_filter = str(request.args.get("arrival_workspace") or "").lower()
    receiving_readiness_filter = str(request.args.get("receiving_readiness") or "").lower()
    rows = db.session.execute(shipment_export_statement(q, status=status_filter, transport=transport_filter,
        arrival_workspace=arrival_workspace_filter, receiving_readiness=receiving_readiness_filter).execution_options(stream_results=True, max_row_buffer=1000)).yield_per(1000)
    output = xlsx_response_bytes(
        [
            "PO ID", "Dispatch ID", "Shipment ID", "BL No", "Container Number", "Item Code", "Item Name", "Dispatch Quantity",
            "Transport Mode", "Dispatch Date", "ETA", "Actual Port Arrival",
            "Actual Warehouse Arrival", "Current Status", "Supplier",
            "Arrival Location", "Item Verification", "Routing Synchronization",
        ],
        ((
            row.po_ref, row.dispatch_ref, row.shipment_ref, row.bl_number or "", row.container_number or "", row.item_code, row.item_name,
            int(row.shipped_qty), row.transport_mode.title(), row.dispatch_date,
            row.expected_arrival_date, row.actual_port_arrival_date or "",
            row.actual_warehouse_arrival_date or "", SHIPMENT_STATUS_LABELS.get(row.status, row.status.replace("_", " ").title()), row.supplier_name,
            {"life": "Sierra Life Warehouse", "healthcare": "Sierra Healthcare Warehouse"}.get(row.arrival_workspace, "Destination Required"),
            (row.arrival_verification_status or "DESTINATION_REQUIRED").replace("_", " ").title(),
            (row.arrival_routing_status or "NOT_ROUTED").replace("_", " ").title(),
        ) for row in rows),
        report_name="Shipments Report",
        sheet_name="Shipments",
        filters={
            "Search": q or None,
            "Status": SHIPMENT_STATUS_LABELS.get(status_filter, status_filter.replace("_", " ").title()) if status_filter else None,
            "Transport": transport_filter.title() if transport_filter else None,
            "Arrival Location": arrival_workspace_filter or None,
            "Receiving Readiness": receiving_readiness_filter or None,
        },
        summary_metrics=[
            ("SHIPMENT LINES", EXCEL_RECORD_COUNT),
            ("TOTAL DISPATCH QUANTITY", '=SUM(H9:H1048576)/2'),
        ],
        total_columns=["Dispatch Quantity"],
    )
    return send_file(
        output,
        as_attachment=True,
        download_name=excel_report_filename("Upcoming_Shipments_Report"),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
