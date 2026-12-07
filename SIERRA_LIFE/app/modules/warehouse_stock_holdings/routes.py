"""Holding endpoints backed by atomic canonical Inventory movement services."""
from __future__ import annotations

from math import ceil
from flask import Blueprint, jsonify, render_template, request, current_app
from flask_login import current_user, login_required
from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload

from SIERRA_LIFE.app.core.models import User
from SIERRA_LIFE.app.core.pagination import Page, paginate
from SIERRA_LIFE.app.core.security import module_permissions, permission_required
from SIERRA_LIFE.app.core.timezone import business_today, format_business_date, format_business_datetime
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.inventory.models import InventoryReceipt
from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.item_types.models import ItemType
from SIERRA_LIFE.app.modules.locations.models import Location
from SIERRA_LIFE.app.modules.locations.display import format_location_display, location_display_name
from SIERRA_LIFE.app.modules.suppliers.models import Supplier
from SIERRA_LIFE.app.modules.transfer_out.models import TransferOut, TransferOutLine
from SIERRA_LIFE.app.modules.transfer_out.queries import _active_source_statement
from SIERRA_LIFE.app.modules.transfer_out.services import TransferOutValidationError
from SIERRA_LIFE.app.modules.warehouses.models import Warehouse
from .accounting import HoldingError, whole, holding_status
from .models import (WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line,
                     WarehouseStockHoldingPosition as Position, WarehouseStockHoldingTransfer as TransferLink,
                     WarehouseHoldingAction as Action, WarehouseHoldingActionLine as ActionLine)
from .queries import holding_totals_subquery, current_line_balances
from .reporting import holding_filter_values, apply_holding_filters, holding_order, holding_identity_statement
from .services import create_holding, release_holding, cancel_holding, transfer_holding, exact_transfer_allowed, request_definitely_not_applied

bp = Blueprint("warehouse_stock_holdings", __name__, url_prefix="/warehouse/holdings", template_folder="templates")
view_required = permission_required("warehouse_stock_holdings", "view")
STATES = ("ACTIVE", "PARTIALLY RELEASED", "PARTIALLY TRANSFERRED", "PARTIALLY COMPLETED",
          "RELEASED", "TRANSFERRED OUT", "COMPLETED", "CANCELLED")


def _rights():
    rights = {key: module_permissions(current_user, f"warehouse_holding_{key}").edit
              for key in ("create", "release", "cancel", "transfer")}
    rights["transfer"] = rights["transfer"] and exact_transfer_allowed(current_user)
    return rights


def _page_rows(stmt):
    from SIERRA_LIFE.app.core.list_pagination import list_size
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
        from SIERRA_LIFE.app.core.facets import holding_facets
        return holding_facets(current_user)
    try:
        filters = holding_filter_values(request.args)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    q, status, warehouse_id = filters["q"], filters["status"], filters["warehouse_id"]
    sort, direction = filters["sort"], filters["direction"]
    from SIERRA_LIFE.app.core.queue_sort import chronological
    identities = chronological(holding_identity_statement(filters), Holding.created_at, Holding.id)
    identity_page = paginate(identities, request.args.get('page', 1), per_page=10)
    ids = identity_page.items
    totals = holding_totals_subquery(holding_ids=ids)
    stmt = (select(Holding, totals.c.total_items, totals.c.original, totals.c.remaining, totals.c.effective_status)
            .join(totals, totals.c.holding_id == Holding.id).where(Holding.id.in_(ids))
            .options(joinedload(Holding.warehouse), joinedload(Holding.creator))
            .order_by(*holding_order(totals, filters)))
    stmt = chronological(stmt, Holding.created_at, Holding.id)
    page = Page(list(db.session.execute(stmt).mappings()) if ids else [], identity_page.page,
                identity_page.per_page, identity_page.total)
    warehouses = list(db.session.scalars(select(Warehouse).where(Warehouse.id == warehouse_id))) if warehouse_id else []
    return render_template("warehouse_stock_holdings/list.html", holdings_page=page, q=q, status=status,
                           statuses=STATES, warehouse_id=warehouse_id, warehouses=warehouses,
                           suppliers=(), item_types=(), rights=_rights(), sort=sort,
                           direction=direction, report_filters=filters, today=business_today().isoformat())


@bp.get("/options")
@login_required
@view_required
@permission_required("warehouse_holding_create", "edit")
def create_options():
    """Creation metadata is read only after the existing Holding dialog opens."""
    warehouses = db.session.execute(select(Warehouse.id, Warehouse.warehouse_code, Warehouse.warehouse_name)
        .where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code, Warehouse.id))
    suppliers = db.session.execute(select(Supplier.id, Supplier.name)
        .where(Supplier.is_active.is_(True)).order_by(Supplier.name, Supplier.id))
    types = db.session.execute(select(ItemType.id, ItemType.name)
        .where(ItemType.is_active.is_(True)).order_by(ItemType.name, ItemType.id))
    return jsonify(ok=True, warehouses=[{'id': str(row.id), 'label': f'{row.warehouse_code} · {row.warehouse_name}'} for row in warehouses],
                   suppliers=[{'id': str(row.id), 'label': row.name} for row in suppliers],
                   item_types=[{'id': str(row.id), 'label': row.name} for row in types])


@bp.get("/export.xlsx")
@login_required
@view_required
def export_holdings():
    from flask import send_file
    from SIERRA_LIFE.app.core.excel import excel_report_filename
    from .reporting import holding_workbook
    try:
        filters = holding_filter_values(request.args)
    except ValueError as exc:
        return jsonify(ok=False, message=str(exc)), 400
    output = holding_workbook(filters)
    return send_file(output, as_attachment=True, download_name=excel_report_filename("APEX_Warehouse_Holdings"),
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", max_age=0)


@bp.get("/<int:holding_id>/details")
@login_required
@view_required
def details(holding_id):
    holding = db.session.scalar(select(Holding).where(Holding.id == holding_id)
              .options(joinedload(Holding.warehouse), joinedload(Holding.creator)))
    if holding is None:
        return jsonify(ok=False, message="Holding was not found."), 404
    balances = current_line_balances(holding_id)
    lines = list(db.session.scalars(select(Line).where(Line.holding_id == holding_id).order_by(Line.id)
                 .options(joinedload(Line.item), joinedload(Line.receipt),
                          joinedload(Line.original_location).joinedload(Location.warehouse))))
    positions = list(db.session.scalars(select(Position).join(Line, Line.id == Position.holding_line_id)
                     .where(Line.holding_id == holding_id, Position.allocated_qty > 0).order_by(Position.id)
                     .options(joinedload(Position.location).joinedload(Location.warehouse))))
    return_ids = {int(p.return_location_id) for p in positions if p.return_location_id}
    return_rows = {int(l.id): l for l in db.session.scalars(select(Location).where(Location.id.in_(return_ids))
                   .options(joinedload(Location.warehouse)))} if return_ids else {}
    physical_ready = all(p.physical_moved_at is not None and p.movement_activity_id is not None for p in positions)
    by_line = {}
    for pos in positions:
        by_line.setdefault(pos.holding_line_id, []).append({"id": _sid(pos.id), "allocation_id": _sid(pos.inventory_allocation_id),
            "location_id": _sid(pos.location_id), "location": location_display_name(pos.location), "quantity": str(pos.allocated_qty),
            "return_location_id": _sid(pos.return_location_id),
            "return_location": location_display_name(return_rows[pos.return_location_id]) if pos.return_location_id in return_rows else "",
            "physical": pos.physical_moved_at is not None})
    output, totals = [], {k: 0 for k in ("original", "released", "transferred", "cancelled", "remaining")}
    valid = bool(lines)
    for line in lines:
        bal = balances[line.id]
        values = {k: int(bal[k] or 0) for k in totals}
        try:
            state = holding_status(**values)
        except HoldingError:
            valid, state = False, "REVIEW REQUIRED"
        for key in totals:
            totals[key] += values[key]
        output.append({"id": _sid(line.id), "item_id": _sid(line.item_id), "item_code": line.item.item_code,
                       "item_name": line.item.item_name, "nupco_code": line.item.nupco_code,
                       "batch": line.receipt.batch, "mfg_date": _date(line.receipt.mfg_date), "exp_date": _date(line.receipt.exp_date),
                       "original_location": location_display_name(line.original_location), "original_location_id": _sid(line.original_location_id),
                       "positions": by_line.get(line.id, []) if values["remaining"] else [],
                       "status": state, "legacy_cancellation": bool(bal["legacy_cancellation"]),
                       **{k: str(v) for k, v in values.items()}})
    try:
        state = holding_status(**totals)
    except HoldingError:
        valid, state = False, "REVIEW REQUIRED"
    rights = _rights()
    for key in ("release", "cancel", "transfer"):
        rights[key] = rights[key] and valid and physical_ready and totals["remaining"] > 0
    return jsonify(ok=True, holding={"id": _sid(holding.id), "holding_ref": holding.holding_ref, "physical_ready": physical_ready,
        "warehouse": holding.warehouse.warehouse_code, "warehouse_id": _sid(holding.warehouse_id),
        "held_for": holding.held_for, "remarks": holding.remarks, "created_at": format_business_datetime(holding.created_at),
        "created_by": _user_name(holding.creator), "cancel_reason": holding.cancel_reason or "",
        "status": state, "rights": rights, "lines": output, "balanced": valid,
        **{k: str(v) for k, v in totals.items()}})


@bp.get("/<int:holding_id>/history")
@login_required
@view_required
def history(holding_id):
    # Transfer links created by Version A before action history remain visible
    # through the separately paginated transfer lineage tab; no backfill.
    if db.session.get(Holding, holding_id) is None:
        return jsonify(ok=False, message="Holding was not found."), 404
    if request.args.get("kind") == "transfers":
        # Build explicit joins rather than guessing text/batch lineage.
        stmt = (select(TransferLink, TransferOut.transfer_ref, TransferOut.transfer_date, Item.item_code,
                       InventoryReceipt.batch, Location.rack, Location.level, Location.location_kind, Location.aisle_name, Warehouse.warehouse_code)
                .join(Line, Line.id == TransferLink.holding_line_id)
                .join(TransferOut, TransferOut.id == TransferLink.transfer_out_id)
                .join(Item, Item.id == Line.item_id)
                .join(InventoryReceipt, InventoryReceipt.id == Line.inventory_receipt_id)
                .join(TransferOutLine, TransferOutLine.id == TransferLink.transfer_out_line_id)
                .join(Location, Location.id == TransferOutLine.location_id)
                .join(Warehouse, Warehouse.id == Location.warehouse_id)
                .where(Line.holding_id == holding_id).order_by(TransferLink.created_at.desc(), TransferLink.id.desc()))
        page = _page_rows(stmt)
        rows = [{"id": _sid(r["WarehouseStockHoldingTransfer"].id), "kind": "TRANSFER", "reference": r["transfer_ref"],
                 "date": _date(r["transfer_date"]), "item": r["item_code"], "batch": r["batch"],
                 "location": format_location_display(r["warehouse_code"], r["rack"], r["level"], location_kind=r["location_kind"], aisle_name=r.get("aisle_name")),
                 "quantity": str(r["WarehouseStockHoldingTransfer"].quantity)} for r in page.items]
        return jsonify(**_page_json(page, rows))
    stmt = (select(Action).where(Action.holding_id == holding_id).options(joinedload(Action.actor))
            .order_by(Action.created_at.desc(), Action.id.desc()))
    page = _page_rows(stmt)
    actions = [r["WarehouseHoldingAction"] for r in page.items]
    action_ids = [a.id for a in actions]
    event_rows = list(db.session.execute(select(ActionLine, Item.item_code, InventoryReceipt.batch,
        Location.rack, Location.level, Location.location_kind, Location.aisle_name, Warehouse.warehouse_code)
        .join(Line, Line.id == ActionLine.holding_line_id).join(Item, Item.id == Line.item_id)
        .join(InventoryReceipt, InventoryReceipt.id == ActionLine.inventory_receipt_id)
        .join(Location, Location.id == ActionLine.location_id).join(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(ActionLine.action_id.in_(action_ids)).order_by(ActionLine.id)).mappings()) if action_ids else []
    details_by_action = {}
    for r in event_rows:
        e = r["WarehouseHoldingActionLine"]
        details_by_action.setdefault(e.action_id, []).append({"line_id": _sid(e.holding_line_id), "item": r["item_code"],
            "batch": r["batch"], "location": format_location_display(r["warehouse_code"], r["rack"], r["level"], location_kind=r["location_kind"], aisle_name=r.get("aisle_name")),
            "quantity": str(e.quantity), "before": str(e.held_before_qty), "after": str(e.held_after_qty)})
    rows = [{"id": _sid(a.id), "kind": a.kind, "date": format_business_datetime(a.created_at),
             "actor": _user_name(a.actor), "reason": a.reason, "lines": details_by_action.get(a.id, [])} for a in actions]
    return jsonify(**_page_json(page, rows))


@bp.get("/lookup/<kind>")
@login_required
@view_required
@permission_required("warehouse_holding_create", "edit")
def lookup(kind):
    try:
        if kind not in {"items", "batches", "locations"}:
            return jsonify(ok=False, message="Unknown selector."), 404
        wid = whole(request.args.get("warehouse_id"), "Warehouse")
        selected_item = whole(request.args.get("item_id"), "Item") if kind != "items" else None
        stmt = _active_source_statement(today=business_today(), item_ids=[selected_item] if selected_item else None).where(Location.warehouse_id == wid)
        # The canonical selector already revalidates Item/Location/lot status.
        supplier_id = request.args.get("supplier_id", type=int)
        type_id = request.args.get("item_type_id", type=int)
        if supplier_id:
            stmt = stmt.where(Item.supplier_id == supplier_id)
        if type_id:
            stmt = stmt.where(Item.item_type_id == type_id)
        active = stmt.subquery("holding_eligible_sources")
        c = active.c
        if kind == "items":
            query = select(c.item_id, c.item_code, c.item_name, c.nupco_code, c.supplier_name,
                           func.sum(c.available_qty).label("available_qty")).group_by(
                           c.item_id, c.item_code, c.item_name, c.nupco_code, c.supplier_name)
            q = request.args.get("q", "").strip()[:255]
            if q:
                query = query.where(or_(c.item_code.ilike(f"%{q}%"), c.item_name.ilike(f"%{q}%"), c.nupco_code.ilike(f"%{q}%")))
            page = _page_rows(query.order_by(c.item_code, c.item_id))
        elif kind == "batches":
            iid = whole(request.args.get("item_id"), "Item")
            # One receipt/batch identity; identical batch text across lots is
            # never merged, preserving PO/Shipment lineage and dates.
            query = select(c.inventory_id, c.inventory_ref, c.batch, c.mfg_date, c.exp_date,
                           func.sum(c.available_qty).label("available_qty")).where(c.item_id == iid).group_by(
                           c.inventory_id, c.inventory_ref, c.batch, c.mfg_date, c.exp_date)
            page = _page_rows(query.order_by(c.exp_date, c.batch, c.inventory_id))
        elif kind == "locations":
            iid = whole(request.args.get("item_id"), "Item")
            rid = whole(request.args.get("inventory_id"), "Inventory lot")
            page = _page_rows(select(*c).where(c.item_id == iid, c.inventory_id == rid)
                             .order_by(c.warehouse_code, c.rack, c.level, c.allocation_id))
        else:
            return jsonify(ok=False, message="Unknown selector."), 404
        rows = []
        for r in page.items:
            row = {k: (_sid(v) if k.endswith("_id") or k.endswith("_qty") else _date(v) if k in ("mfg_date", "exp_date") else v)
                   for k, v in r.items()}
            if kind == "locations":
                row["location"] = format_location_display(r["warehouse_code"], r["rack"], r["level"], location_kind=r["location_kind"], aisle_name=r.get("aisle_name"))
                # Supplier email is not needed by this module.
                row.pop("supplier_email", None)
            rows.append(row)
        return jsonify(**_page_json(page, rows))
    except HoldingError as exc:
        return jsonify(ok=False, message=str(exc)), 400


@bp.get("/<int:holding_id>/return-locations")
@login_required
@view_required
def lookup_release_destinations(holding_id):
    if not (_rights()["release"] or _rights()["cancel"]):
        return jsonify(ok=False, message="Release or Cancel permission is required."), 403
    holding = db.session.get(Holding, holding_id)
    if holding is None:
        return jsonify(ok=False, message="Holding was not found."), 404
    q = str(request.args.get("q", "")).strip()[:120]
    if not q:
        return jsonify(ok=True, rows=[])
    from sqlalchemy import and_
    from SIERRA_LIFE.app.modules.locations.selection import approved_aisle_clause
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
        if service is create_holding:
            result = service(**common, warehouse_id=data.get("warehouse_id"), held_for=data.get("held_for"),
                             remarks=data.get("remarks"), lines=data.get("lines"))
        else:
            common.update(holding_id=holding_id, reason=data.get("reason"), return_locations=data.get("return_locations"))
            if service is not cancel_holding:
                common["lines"] = data.get("lines")
            if service is transfer_holding:
                common["transfer_date"] = data.get("transfer_date") or business_today().isoformat()
            result = service(**common)
        return jsonify(ok=True, result=result, message=f"{result['holding_ref']}: {result['kind'].lower()} confirmed.")
    except (HoldingError, TransferOutValidationError, ValueError) as exc:
        db.session.rollback()
        return jsonify(ok=False, message=str(exc), not_applied=request_definitely_not_applied(current_user.id, data.get("idempotency_key"))), 400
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
    return _write(create_holding)


@bp.post("/<int:holding_id>/release")
@login_required
@view_required
@permission_required("warehouse_holding_release", "edit")
def release(holding_id):
    return _write(release_holding, holding_id)


@bp.post("/<int:holding_id>/cancel")
@login_required
@view_required
@permission_required("warehouse_holding_cancel", "edit")
def cancel(holding_id):
    return _write(cancel_holding, holding_id)


@bp.post("/<int:holding_id>/transfer")
@login_required
@view_required
@permission_required("warehouse_holding_transfer", "edit")
def transfer(holding_id):
    return _write(transfer_holding, holding_id)
