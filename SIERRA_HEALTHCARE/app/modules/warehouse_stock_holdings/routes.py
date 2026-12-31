"""Holding endpoints backed by atomic canonical Inventory movement services."""
from __future__ import annotations

from math import ceil
from flask import Blueprint, send_file, url_for, abort, jsonify, render_template, request, current_app
from flask_login import current_user, login_required
from ..transfer_out.stock_labels import FLAVOUR_ON, STOCK_NAME, STOCK_CODE, ItemFlavour
from ..items.flavours import stock_code, stock_name
from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.pagination import Page, paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import business_today, format_business_date, format_business_datetime
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display, location_display_name
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut, TransferOutLine
from SIERRA_HEALTHCARE.app.modules.transfer_out.services import TransferOutValidationError
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .accounting import HoldingError, whole, holding_status
from .models import (WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line,
                     WarehouseStockHoldingPosition as Position, WarehouseStockHoldingTransfer as TransferLink,
                     WarehouseHoldingAction as Action, WarehouseHoldingActionLine as ActionLine)
from .queries import holding_totals_subquery, current_line_balances, celiac_status_label
from .reporting import holding_filter_values, apply_holding_filters, holding_order, holding_identity_statement
from .services import create_holding, release_holding, cancel_holding, transfer_holding, exact_transfer_allowed, request_definitely_not_applied
from . import booked, celiac

bp = Blueprint("warehouse_stock_holdings", __name__, url_prefix="/warehouse/holdings", template_folder="templates")
view_required = permission_required("warehouse_stock_holdings", "view")
STATES = ("ACTIVE", "PARTIALLY RELEASED", "PARTIALLY TRANSFERRED", "PARTIALLY COMPLETED",
          "PARTIALLY USED", "FULLY USED", "RELEASED", "TRANSFERRED OUT", "COMPLETED", "CANCELLED")


def _rights():
    rights = {key: module_permissions(current_user, f"warehouse_holding_{key}").edit
              for key in ("create", "release", "cancel", "transfer")}
    rights["transfer"] = rights["transfer"] and exact_transfer_allowed(current_user)
    return rights


def _page_rows(stmt):
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    per_page = list_size()
    """One count + one bounded query, including joined/grouped read-only rows."""
    total = int(db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    page = max(1, request.args.get("page", 1, type=int) or 1)
    if page > max(1, ceil(total / per_page)):
        page = 1
    rows = list(db.session.execute(stmt.limit(per_page).offset((page - 1) * per_page)).mappings())
    return Page(rows, page, per_page, total)


def _page_json(page, rows):
    return dict(ok=True, rows=rows, page=page.page, pages=page.pages, total=page.total,
                page_numbers=page.page_numbers, has_prev=page.has_prev, has_next=page.has_next)


def _sid(value):
    return str(value) if value is not None else None


def _date(value):
    return value.isoformat() if value is not None else ""


def _user_name(user):
    return getattr(user, "full_name", None) or getattr(user, "username", "") or "—"


@bp.get("/")
@login_required
@view_required
def list_holdings():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import holding_facets
        return holding_facets(current_user)
    try:
        filters = holding_filter_values(request.args)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    q, status, warehouse_id = filters["q"], filters["status"], filters["warehouse_id"]
    sort, direction = filters["sort"], filters["direction"]
    identity_page = paginate(holding_identity_statement(filters, include_celiac=True), request.args.get('page', 1), per_page=10)
    ids = identity_page.items
    totals = holding_totals_subquery(holding_ids=ids, include_celiac=True)
    stmt = (select(Holding, totals.c.total_items, totals.c.original, totals.c.released,
                   totals.c.transferred, totals.c.cancelled, totals.c.remaining, totals.c.effective_status,
                   totals.c.used_qty, totals.c.pending_qty)
            .join(totals, totals.c.holding_id == Holding.id).where(Holding.id.in_(ids))
            .options(joinedload(Holding.warehouse), joinedload(Holding.creator))
            .order_by(*holding_order(totals, filters)))
    from SIERRA_HEALTHCARE.app.core.queue_sort import chronological
    stmt = chronological(stmt, Holding.created_at, Holding.id)
    rows = [dict(row) for row in db.session.execute(stmt).mappings()] if ids else []
    for row in rows:
        row['status_label'] = row['effective_status']
        if row['WarehouseStockHolding'].purpose == 'CELIAC':
            used, pending = int(row['used_qty']), int(row['pending_qty'])
            row.update(held_qty=int(row['original']), used_qty=used, released_qty=int(row['released']) - used,
                cancelled_qty=int(row['cancelled']), remaining_qty=int(row['remaining']),
                pending_qty=pending, available_qty=int(row['remaining']) - pending)
            try:
                row['status_label'] = celiac_status_label(row)
            except HoldingError:
                row['status_label'] = 'REVIEW REQUIRED'
    page = Page(rows, identity_page.page, identity_page.per_page, identity_page.total)
    contexts = booked.holding_context_by_ids(current_user, [row["WarehouseStockHolding"].id for row in page.items])
    warehouses = list(db.session.scalars(select(Warehouse).order_by(Warehouse.warehouse_code)))
    return render_template("warehouse_stock_holdings/list.html", holdings_page=page, q=q, status=status,
                           statuses=STATES, warehouse_id=warehouse_id, warehouses=warehouses,
                           holding_contexts=contexts, rights=_rights(), sort=sort,
                           direction=direction, report_filters=filters, today=business_today().isoformat())


@bp.get("/export.xlsx")
@login_required
@view_required
def export_holdings():
    from flask import send_file
    from SIERRA_HEALTHCARE.app.core.excel import excel_report_filename
    from .reporting import holding_workbook
    try:
        filters = holding_filter_values(request.args)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    output = holding_workbook(filters)
    return send_file(output, as_attachment=True, download_name=excel_report_filename("APEX_Warehouse_Holdings"),
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)


@bp.get("/<int:holding_id>/picking.pdf")
@login_required
@view_required
def picking_pdf(holding_id):
    """Export current held stock, including any quantities committed to pending responses."""
    from types import SimpleNamespace
    from .picking_pdf import picking_sheet
    holding = db.session.scalar(select(Holding).where(Holding.id == holding_id, Holding.purpose == 'CELIAC')
                                .options(joinedload(Holding.warehouse)))
    if holding is None:
        abort(404)
    query = (select(Item.id.label('item_id'), STOCK_NAME, STOCK_CODE,
                    InventoryReceipt.batch, InventoryReceipt.mfg_date, InventoryReceipt.exp_date,
                    Location.rack, Location.level, Location.location_kind, Location.aisle_name, Location.holding_name,
                    func.sum(Position.allocated_qty).label('quantity'))
             .select_from(Position)
             .join(Line, Line.id == Position.holding_line_id)
             .join(Item, Item.id == Line.item_id)
             .join(InventoryReceipt, InventoryReceipt.id == Position.inventory_receipt_id)
             .outerjoin(ItemFlavour, FLAVOUR_ON)
             .join(Location, Location.id == Position.location_id)
             .where(Line.holding_id == holding_id, Position.allocated_qty > 0)
             .group_by(Item.id, InventoryReceipt.id, ItemFlavour.id, InventoryReceipt.batch, InventoryReceipt.mfg_date, InventoryReceipt.exp_date, Location.id)
             .order_by(Item.item_name, Item.id, InventoryReceipt.batch, InventoryReceipt.exp_date, Location.id))
    warehouse = holding.warehouse.warehouse_code
    positions = [SimpleNamespace(**row, location=format_location_display(
        warehouse, row.rack, row.level, location_kind=row.location_kind, aisle_name=row.aisle_name,
        holding_name=row.holding_name)) for row in db.session.execute(query).mappings()]
    ref = holding.display_reference
    output = picking_sheet(ref, warehouse, format_business_date(holding.created_at), positions)
    return send_file(output, mimetype='application/pdf', as_attachment=True, download_name=f'{ref}.pdf', max_age=0)


@bp.get("/<int:holding_id>/details")
@login_required
@view_required
def details(holding_id):
    return holding_details_response(holding_id, _rights())


def holding_details_response(holding_id, rights):
    """Shared read projection; each entry route authorizes its own scope first."""
    holding = db.session.scalar(select(Holding).where(Holding.id == holding_id)
              .options(joinedload(Holding.warehouse), joinedload(Holding.creator)))
    if holding is None:
        return jsonify(ok=False, message="Holding was not found."), 404
    balances = current_line_balances(holding_id)
    lines = list(db.session.scalars(select(Line).where(Line.holding_id == holding_id).order_by(Line.id)
                 .options(joinedload(Line.item), joinedload(Line.receipt),
                          joinedload(Line.original_location).joinedload(Location.warehouse))))
    positions = list(db.session.scalars(select(Position).join(Line, Line.id == Position.holding_line_id)
                     .where(Line.holding_id == holding_id,
                            or_(Position.allocated_qty > 0, holding.purpose == 'CELIAC')).order_by(Position.id)
                     .options(joinedload(Position.location).joinedload(Location.warehouse))))
    return_ids = {int(p.return_location_id) for p in positions if p.return_location_id}
    return_rows = {int(l.id): l for l in db.session.scalars(select(Location).where(Location.id.in_(return_ids))
                   .options(joinedload(Location.warehouse)))} if return_ids else {}
    in_place = holding.reservation_mode == 'IN_PLACE'
    is_celiac = holding.purpose == 'CELIAC'
    pending, staged, position_events = celiac.pool_detail_quantities(holding_id, positions) if is_celiac else ({}, {}, {})
    booked_by_position = celiac.booked_quantities([p.id for p in positions]) if is_celiac else {}
    physical_ready = (all(p.physical_moved_at is None and p.movement_activity_id is None for p in positions)
                      if in_place else all(p.physical_moved_at is not None and p.movement_activity_id is not None for p in positions))
    by_line = {}
    position_quantities_valid = True
    for pos in positions:
        position = {"id": _sid(pos.id), "allocation_id": _sid(pos.inventory_allocation_id),
            "inventory_id": _sid(pos.inventory_receipt_id), "holding_line_id": _sid(pos.holding_line_id),
            "location_id": _sid(pos.location_id), "location": location_display_name(pos.location), "quantity": str(pos.allocated_qty),
            "pending_qty": str(pending.get(int(pos.id), 0)),
            "release_available_qty": str(max(0, int(pos.allocated_qty) - pending.get(int(pos.id), 0))),
            "return_location_id": _sid(pos.return_location_id),
            "return_location": location_display_name(return_rows[pos.return_location_id]) if pos.return_location_id in return_rows else "",
            "physical": pos.physical_moved_at is not None}
        if is_celiac:
            event = position_events.get(int(pos.id), {})
            used, all_released, cancelled = (int(event.get(key, 0)) for key in ('used_qty', 'all_released_qty', 'cancelled_qty'))
            left, committed = int(pos.allocated_qty), int(pending.get(int(pos.id), 0))
            confirmed = booked_by_position.get(int(pos.id), 0)
            position['booked_qty'] = str(confirmed)
            position['booking_status'] = ('Unbooked' if not confirmed else
                                          'Partially booked' if left else 'Fully booked')
            position.update({key: str(value) for key, value in {
                'held_qty': left + all_released + cancelled, 'used_qty': used,
                'released_qty': all_released - used, 'cancelled_qty': cancelled,
                'remaining_qty': left, 'pending_qty': committed, 'available_qty': left - committed}.items()})
            try:
                position['status_label'] = celiac_status_label(position)
            except HoldingError:
                position['status_label'] = 'REVIEW REQUIRED'
                position_quantities_valid = False
        by_line.setdefault(pos.holding_line_id, []).append(position)
    output, totals = [], {k: 0 for k in ("original", "released", "transferred", "cancelled", "remaining")}
    valid = bool(lines) and position_quantities_valid
    for line in lines:
        bal = balances[line.id]
        values = {k: int(bal[k] or 0) for k in totals}
        try:
            state = holding_status(**values)
        except HoldingError:
            valid, state = False, "REVIEW REQUIRED"
        for key in totals:
            totals[key] += values[key]
        output.append({"id": _sid(line.id), "item_id": _sid(line.item_id), "item_code": stock_code(line.item, line.receipt.flavour),
                       "booking_line_id": _sid(line.operations_booking_id),
                       "offer_line_id": _sid(line.delivery_request_offer_line_id),
                       "inventory_receipt_id": _sid(line.inventory_receipt_id),
                       "original_allocation_id": _sid(line.original_allocation_id),
                       "item_name": stock_name(line.item, line.receipt.flavour), "nupco_code": line.item.nupco_code,
                       "uom": getattr(line.item, 'uom', None) or getattr(line.item, 'unit', None) or 'PCS',
                       "batch": line.receipt.batch, "mfg_date": _date(line.receipt.mfg_date), "exp_date": _date(line.receipt.exp_date),
                       "original_location": location_display_name(line.original_location), "original_location_id": _sid(line.original_location_id),
                       "positions": by_line.get(line.id, []) if is_celiac or values["remaining"] else [],
                       "status": state, "legacy_cancellation": bool(bal["legacy_cancellation"]),
                       **{k: str(v) for k, v in values.items()}})
        if is_celiac:
            line_pending = sum(pending.get(int(p["id"]), 0) for p in by_line.get(line.id, []))
            output[-1].update(held_qty=str(values['original']), used_qty=str(staged.get(int(line.id), 0)),
                released_qty=str(values['released'] - staged.get(int(line.id), 0)), cancelled_qty=str(values['cancelled']),
                remaining_qty=str(values['remaining']), pending_qty=str(line_pending),
                available_qty=str(values['remaining'] - line_pending),
                accepted_staged_qty=str(staged.get(int(line.id), 0)),
                unused_released_qty=str(values['released'] - staged.get(int(line.id), 0)))
            try:
                output[-1]['status_label'] = celiac_status_label(output[-1])
            except HoldingError:
                valid, output[-1]['status_label'] = False, 'REVIEW REQUIRED'
    try:
        state = holding_status(**totals)
    except HoldingError:
        valid, state = False, "REVIEW REQUIRED"
    rights = dict(rights)
    for key in ("release", "cancel", "transfer"):
        rights[key] = rights[key] and valid and physical_ready and totals["remaining"] > 0
    context = dict(booked.holding_context(current_user, holding_id) or {}) if holding.reservation_mode == "BOOKED" else {}
    # The source projection has its own identity. The Holding API must retain
    # its permanent Holding ID, including when the booking header has another ID.
    context.pop("id", None)
    context.pop("kind", None)
    if holding.reservation_mode == "BOOKED":
        # Reservation lifecycle belongs to the original booking. This screen
        # returns physical stock or opens that booking's delivery workflow.
        rights["cancel"] = False
        rights["release"] = rights["release"] and bool(context.get("source_id"))
        rights["transfer"] = rights["transfer"] and bool(context.get("booking_active") and context.get("transfer_url"))
    pool = {}
    if is_celiac:
        committed = sum(pending.values())
        rights['transfer'] = False
        rights['manage_celiac'] = bool((rights['release'] or rights['cancel']) and valid and totals['remaining'] > 0)
        rights['release'] = rights['release'] and totals['remaining'] > committed
        pool = {'review_version': celiac.review_version(positions, pending, booked_by_position),
            'pdf_url': url_for('warehouse_stock_holdings.picking_pdf', holding_id=holding.id),
            'booked_qty': str(sum(booked_by_position.values())),
            'pending_qty': str(committed), 'available_qty': str(max(0, totals['remaining'] - committed)),
            'accepted_staged_qty': str(sum(staged.values())),
            'unused_released_qty': str(totals['released'] - sum(staged.values())),
            'held_qty': str(totals['original']), 'used_qty': str(sum(staged.values())),
            'released_qty': str(totals['released'] - sum(staged.values())),
            'cancelled_qty': str(totals['cancelled']), 'remaining_qty': str(totals['remaining']),
            'can_cancel_all': bool(rights['cancel'] and committed == 0),
            'cancel_blocked_reason': (f'{committed:,} units are committed to active Celiac responses. '
                'Correct or cancel those response allocations through their authorized workflow before cancelling the entire remaining Holding.' if committed else ''),
            'commitments': celiac.pending_commitments(current_user, positions) if committed else []}
        try:
            pool['status_label'] = celiac_status_label(pool)
        except HoldingError:
            valid, pool['status_label'] = False, 'REVIEW REQUIRED'
            rights.update(release=False, cancel=False, manage_celiac=False)
    return jsonify(ok=True, holding={"id": _sid(holding.id), "holding_ref": holding.display_reference, "physical_ready": physical_ready,
        "reservation_mode": holding.reservation_mode, "purpose": holding.purpose,
        "warehouse": holding.warehouse.warehouse_code, "warehouse_id": _sid(holding.warehouse_id),
        "held_for": holding.held_for, "remarks": holding.remarks, "created_at": format_business_datetime(holding.created_at),
        "created_by": _user_name(holding.creator), "cancel_reason": holding.cancel_reason or "",
        "status": state, "rights": rights, "lines": output, "balanced": valid, **context,
        **{k: str(v) for k, v in totals.items()}, **pool})


@bp.get("/<int:holding_id>/history")
@login_required
@view_required
def history(holding_id):
    return holding_history_response(holding_id)


def holding_history_response(holding_id):
    # Transfer links created by Version A before action history remain visible
    # through the separately paginated transfer lineage tab; no backfill.
    if db.session.get(Holding, holding_id) is None:
        return jsonify(ok=False, message="Holding was not found."), 404
    if request.args.get("kind") == "transfers":
        # Build explicit joins rather than guessing text/batch lineage.
        stmt = (select(TransferLink, TransferOut.transfer_ref, TransferOut.transfer_date, STOCK_CODE,
                       InventoryReceipt.batch, Location.rack, Location.level, Location.location_kind, Location.aisle_name, Location.holding_name, Warehouse.warehouse_code)
                .join(Line, Line.id == TransferLink.holding_line_id)
                .join(TransferOut, TransferOut.id == TransferLink.transfer_out_id)
                .join(Item, Item.id == Line.item_id)
                .join(InventoryReceipt, InventoryReceipt.id == Line.inventory_receipt_id)
                .outerjoin(ItemFlavour, FLAVOUR_ON)
                .join(TransferOutLine, TransferOutLine.id == TransferLink.transfer_out_line_id)
                .join(Location, Location.id == TransferOutLine.location_id)
                .join(Warehouse, Warehouse.id == Location.warehouse_id)
                .where(Line.holding_id == holding_id).order_by(TransferLink.created_at.desc(), TransferLink.id.desc()))
        page = _page_rows(stmt)
        rows = [{"id": _sid(r["WarehouseStockHoldingTransfer"].id), "kind": "TRANSFER", "reference": r["transfer_ref"],
                 "transfer_out_id": _sid(r["WarehouseStockHoldingTransfer"].transfer_out_id),
                 "date": _date(r["transfer_date"]), "item": r["item_code"], "batch": r["batch"],
                 "location": format_location_display(r["warehouse_code"], r["rack"], r["level"], location_kind=r["location_kind"], aisle_name=r.get("aisle_name"), holding_name=r.get("holding_name")),
                 "quantity": str(r["WarehouseStockHoldingTransfer"].quantity)} for r in page.items]
        return jsonify(**_page_json(page, rows))
    stmt = (select(Action).where(Action.holding_id == holding_id).options(joinedload(Action.actor))
            .order_by(Action.created_at.desc(), Action.id.desc()))
    page = _page_rows(stmt)
    actions = [r["WarehouseHoldingAction"] for r in page.items]
    action_ids = [a.id for a in actions]
    from SIERRA_HEALTHCARE.app.modules.inventory.models import StockActivity
    event_rows = list(db.session.execute(select(ActionLine, STOCK_CODE, InventoryReceipt.batch,
        StockActivity.activity_metadata['movement_type'].astext.label('movement_type'),
        StockActivity.activity_metadata['delivery_request_id'].astext.label('request_identity'),
        Location.rack, Location.level, Location.location_kind, Location.aisle_name, Location.holding_name, Warehouse.warehouse_code)
        .join(Line, Line.id == ActionLine.holding_line_id).join(Item, Item.id == Line.item_id)
        .join(InventoryReceipt, InventoryReceipt.id == ActionLine.inventory_receipt_id)
        .outerjoin(ItemFlavour, FLAVOUR_ON)
        .outerjoin(StockActivity, StockActivity.id == ActionLine.movement_activity_id)
        .join(Location, Location.id == ActionLine.location_id).join(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(ActionLine.action_id.in_(action_ids)).order_by(ActionLine.id)).mappings()) if action_ids else []
    destination_ids = {row["WarehouseHoldingActionLine"].destination_location_id for row in event_rows
                       if row["WarehouseHoldingActionLine"].destination_location_id}
    destination_labels = {location.id: location_display_name(location) for location in db.session.scalars(
        select(Location).where(Location.id.in_(destination_ids)).options(joinedload(Location.warehouse)))} if destination_ids else {}
    accepted_ids = {int(row['request_identity']) for row in event_rows
        if row['movement_type'] == 'CELIAC_ACCEPTED_HOLDING' and str(row['request_identity'] or '').isdigit()}
    request_links = celiac.authorized_request_links(current_user, accepted_ids) if accepted_ids else {}
    accepted_actions = set()
    action_request_links = {}
    details_by_action = {}
    for r in event_rows:
        e = r["WarehouseHoldingActionLine"]
        if r['movement_type'] == 'CELIAC_ACCEPTED_HOLDING':
            accepted_actions.add(e.action_id)
            if str(r['request_identity'] or '').isdigit() and int(r['request_identity']) in request_links:
                action_request_links[e.action_id] = request_links[int(r['request_identity'])]
        details_by_action.setdefault(e.action_id, []).append({"id": _sid(e.id), "line_id": _sid(e.holding_line_id), "item": r["item_code"],
            "batch": r["batch"], "location": format_location_display(r["warehouse_code"], r["rack"], r["level"], location_kind=r["location_kind"], aisle_name=r.get("aisle_name"), holding_name=r.get("holding_name")),
            "destination_location": destination_labels.get(e.destination_location_id),
            "source_location_id": _sid(e.location_id), "destination_location_id": _sid(e.destination_location_id),
            "source_allocation_id": _sid(e.inventory_allocation_id), "destination_allocation_id": _sid(e.destination_allocation_id),
            "movement_activity_id": _sid(e.movement_activity_id),
            "quantity": str(e.quantity), "before": str(e.held_before_qty), "after": str(e.held_after_qty)})
    from .queries import reconciliation_history
    for event in reconciliation_history([holding_id]):
        if event['action_id'] in action_ids:
            details_by_action.setdefault(event['action_id'], []).append(event)
    rows = [{"id": _sid(a.id), "kind": a.kind,
             "kind_label": 'Celiac Delivery Accepted' if a.id in accepted_actions else a.kind,
             "date": format_business_datetime(a.created_at), "actor": _user_name(a.actor),
             "reason": a.reason, "lines": details_by_action.get(a.id, []),
             **action_request_links.get(a.id, {})} for a in actions]
    return jsonify(**_page_json(page, rows))


@bp.get("/lookup/<kind>")
@login_required
@view_required
@permission_required("warehouse_holding_create", "edit")
def lookup(kind):
    # The previous free-inventory picker is no longer an entry point for new
    # Warehouse Holdings. Historical actions and Operations Holding are separate.
    return jsonify(ok=False, message="Select an active booking to retrieve its actual allocated stock."), 410


@bp.get('/celiac/stock')
@login_required
@view_required
@permission_required('warehouse_holding_create', 'edit')
def celiac_stock():
    try:
        result = celiac.available_sources(current_user, warehouse_id=request.args.get('warehouse_id'),
            preview=request.args.get('preview') == '1',
            item_id=request.args.get('item_id'), required_qty=request.args.get('required_qty'),
            query=request.args.get('q', ''), page=request.args.get('page', 1, type=int))
        return jsonify(ok=True, **result)
    except (HoldingError, ValueError) as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except PermissionError as exc:
        return jsonify(ok=False, message=str(exc)), 403


@bp.get('/celiac/items')
@login_required
@view_required
@permission_required('warehouse_holding_create', 'edit')
def celiac_items():
    try:
        return jsonify(ok=True, **celiac.available_items(current_user, query=request.args.get('q', ''),
            page=request.args.get('page', 1, type=int)))
    except (HoldingError, ValueError) as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except PermissionError as exc:
        return jsonify(ok=False, message=str(exc)), 403


def _booking_read(service, **values):
    try:
        result = service(current_user, q=str(request.args.get("q", "")).strip()[:255],
                         page=max(1, request.args.get("page", 1, type=int) or 1),
                         warehouse_id=request.args.get("warehouse_id") or None, **values)
        return jsonify(ok=True, **{key: value for key, value in result.items() if key != "ok"})
    except (HoldingError, ValueError) as exc:
        return jsonify(ok=False, message=str(exc)), 400
    except PermissionError as exc:
        return jsonify(ok=False, message=str(exc)), 403


@bp.get("/bookings")
@login_required
@view_required
@permission_required("warehouse_holding_create", "edit")
def booking_choices():
    return _booking_read(booked.booking_choices)


@bp.get("/bookings/<source_kind>/<int:source_id>/stock")
@login_required
@view_required
@permission_required("warehouse_holding_create", "edit")
def booking_stock(source_kind, source_id):
    return _booking_read(booked.booking_stock, source_kind=source_kind, source_id=source_id)


@bp.get("/<int:holding_id>/return-locations")
@login_required
@view_required
def lookup_release_destinations(holding_id):
    return holding_return_locations_response(holding_id, _rights())


def holding_return_locations_response(holding_id, rights):
    if not (rights["release"] or rights["cancel"]):
        return jsonify(ok=False, message="Release or Cancel permission is required."), 403
    holding = db.session.get(Holding, holding_id)
    if holding is None:
        return jsonify(ok=False, message="Holding was not found."), 404
    q = str(request.args.get("q", "")).strip()[:120]
    if not q:
        return jsonify(ok=True, rows=[])
    from sqlalchemy import and_
    from SIERRA_HEALTHCARE.app.modules.locations.selection import approved_aisle_clause
    warehouse = db.session.get(Warehouse, holding.warehouse_id)
    physical = and_(Location.location_kind == "PHYSICAL", Location.is_system.is_(False))
    if warehouse.is_rack_based:
        physical = and_(physical, Location.rack.is_not(None), Location.level.is_not(None))
    stmt = select(Location).where(Location.warehouse_id == holding.warehouse_id,
        Location.is_active.is_(True), or_(physical, approved_aisle_clause()),
        func.concat_ws(" ", Location.location_ref, Location.main_location, Location.rack, Location.level,
                       Location.aisle_name).ilike("%" + q.replace("%", "\\%").replace("_", "\\_") + "%", escape="\\"))
    rows = db.session.scalars(stmt.options(joinedload(Location.warehouse))
        .order_by(Location.rack, Location.level, Location.aisle_name, Location.id).limit(20))
    return jsonify(ok=True, rows=[{"id": str(l.id), "label": location_display_name(l)} for l in rows])


def _write(service, holding_id=None):
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(ok=False, message="A valid JSON request is required."), 400
    try:
        common = {"actor_id": current_user.id, "idempotency_key": data.get("idempotency_key")}
        if service is booked.create_booked_holding:
            result = service(**common, source_kind=data.get("source_kind"), source_id=data.get("source_id"),
                             warehouse_id=data.get("warehouse_id"), holding_location_id=data.get("holding_location_id"),
                             remarks=data.get("remarks"), lines=data.get("lines"))
        elif service is booked.return_booked_holding:
            destinations = data.get("return_locations") or {}
            if not isinstance(destinations, dict) or not isinstance(data.get("lines"), list):
                raise ValueError("Select the staged stock and an eligible return location.")
            lines = []
            for line in data["lines"]:
                if not isinstance(line, dict):
                    raise ValueError("Each return must identify its actual Holding position.")
                lines.append({**line, "return_location_id": destinations.get(str(line.get("position_id"))) or line.get("return_location_id")})
            result = service(**common, holding_id=holding_id, reason=data.get("reason"), lines=lines)
        elif service in (create_holding, celiac.create_celiac_holding):
            result = service(**common, warehouse_id=data.get("warehouse_id"), held_for=data.get("held_for"),
                             remarks=data.get("remarks"), lines=data.get("lines"),
                             **({'required_items': data.get('required_items')} if service is celiac.create_celiac_holding else {}))
        else:
            common.update(holding_id=holding_id, reason=data.get("reason"), return_locations=data.get("return_locations"))
            if service in (release_holding, cancel_holding):
                common["reviewed"] = data.get("review_version")
            if service is not cancel_holding:
                common["lines"] = data.get("lines")
            if service is transfer_holding:
                common["transfer_date"] = data.get("transfer_date") or business_today().isoformat()
            result = service(**common)
        return jsonify(ok=True, result=result, message=f"{result['holding_ref']}: {result['kind'].lower()} confirmed.")
    except (HoldingError, TransferOutValidationError, ValueError) as exc:
        db.session.rollback()
        not_applied = request_definitely_not_applied(current_user.id, data.get("idempotency_key"))
        # A position may have disappeared or been exhausted before the review
        # comparison. Refresh all changed rows even if plan validation failed first.
        if not_applied and service in (release_holding, cancel_holding):
            holding = db.session.get(Holding, holding_id)
            if holding and holding.purpose == 'CELIAC':
                fresh = holding_details_response(holding_id, _rights()).get_json()['holding']
                if fresh['review_version'] != data.get('review_version'):
                    return jsonify(ok=False, not_applied=True, holding=fresh,
                        message='Holding quantities changed. Review the updated amounts and confirm again.'), 409
        return jsonify(ok=False, message=str(exc), not_applied=not_applied), 400
    except PermissionError as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc)), 403
    except Exception as exc:
        db.session.rollback()
        # Do not put SQL text, connection URLs or credentials into logs/responses.
        current_app.logger.error("Warehouse Holding action failed (%s); transaction rolled back.", type(exc).__name__)
        return jsonify(ok=False, message="The Holding action was not completed. Retry the same request, or ask an administrator to check migration/schema compatibility."), 409


@bp.post("/create")
@login_required
@view_required
@permission_required("warehouse_holding_create", "edit")
def new_holding():
    payload = request.get_json(silent=True)
    if isinstance(payload, dict) and not payload.get("source_kind") and not payload.get("source_id"):
        # Old browser versions can resolve a dispatched, unverified request.
        # The legacy service only replays committed identities; it refuses new
        # arbitrary-stock Warehouse Holdings after this upgrade.
        return _write(create_holding)
    return _write(booked.create_booked_holding)


@bp.post('/celiac/create')
@login_required
@view_required
@permission_required('warehouse_holding_create', 'edit')
def new_celiac_holding():
    return _write(celiac.create_celiac_holding)


@bp.post("/<int:holding_id>/release")
@login_required
@view_required
@permission_required("warehouse_holding_release", "edit")
def release(holding_id):
    holding = db.session.get(Holding, holding_id)
    return _write(booked.return_booked_holding if holding and holding.reservation_mode == "BOOKED" else release_holding, holding_id)


@bp.post("/<int:holding_id>/cancel")
@login_required
@view_required
@permission_required("warehouse_holding_cancel", "edit")
def cancel(holding_id):
    holding = db.session.get(Holding, holding_id)
    if holding and holding.reservation_mode == "BOOKED":
        return jsonify(ok=False, message="Return the staged stock to storage or manage the original booking. A Holding movement does not cancel its booking.", not_applied=True), 400
    return _write(cancel_holding, holding_id)


@bp.post("/<int:holding_id>/transfer")
@login_required
@view_required
@permission_required("warehouse_holding_transfer", "edit")
def transfer(holding_id):
    holding = db.session.get(Holding, holding_id)
    if holding and holding.reservation_mode == "BOOKED":
        return jsonify(ok=False, message="Use the original booking's Transfer Out action to consume its current allocated stock.", not_applied=True), 400
    return _write(transfer_holding, holding_id)
