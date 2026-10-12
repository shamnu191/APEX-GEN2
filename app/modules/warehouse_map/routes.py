from __future__ import annotations

import re
from collections import defaultdict
from io import BytesIO

from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import func, select

from app.core.pagination import PAGE_SIZE
from app.core.security import module_permissions, permission_required
from app.core.timezone import business_today, format_business_date
from app.extensions import db
from app.modules.locations.models import Location
from app.modules.locations.display import format_location_display
from app.modules.warehouses.models import Warehouse
from app.modules.items.product_images import image_key
from app.modules.inventory.services import InventoryValidationError, relocate_inventory_location
from app.modules.warehouse_map.models import LAYOUT_STATUS_DRAFT, LAYOUT_STATUS_PUBLISHED
from app.modules.warehouse_map.mw_layout import (
    MW_LAYOUT_PROFILE,
    build_mw_sketch_layout,
    layout_has_profile,
)
from app.modules.warehouse_map.report import warehouse_location_report_bytes
from app.modules.warehouse_map.services import (
    LayoutValidationError,
    discard_draft,
    get_layout,
    publish_draft,
    rollback_previous_published,
    save_draft,
    serialize_layout,
)
from app.modules.warehouse_map.queries import (
    direct_location_statement,
    direct_location_stock_statement,
    stock_details_statement,
    stock_search_statement,
    warehouse_location_report_stock_statement,
)

bp = Blueprint("warehouse_map", __name__, url_prefix="/warehouse-map", template_folder="templates")
warehouse_map_view_required = permission_required("warehouse_map", "view")
warehouse_map_edit_required = permission_required("warehouse_map", "edit")

MW_WAREHOUSE_CODE = "MW"
SEARCH_RESULT_LIMIT = 100
_RACK_RE = re.compile(r"^([A-Z]+?)(\d+)$")
_NATURAL_RE = re.compile(r"(\d+)")


def _norm(value) -> str:
    return str(value or "").strip().upper()


def _natural_key(value: str):
    return tuple(int(part) if part.isdigit() else part.casefold() for part in _NATURAL_RE.split(str(value or "")))


def _active_warehouses():
    return list(db.session.scalars(select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code.asc(), Warehouse.id.asc())))


def _selected_warehouse(*, require_3d: bool = False) -> Warehouse:
    warehouse_id = request.args.get("warehouse_id", type=int)
    warehouse = db.session.get(Warehouse, warehouse_id) if warehouse_id else None
    if warehouse is None or not warehouse.is_active:
        warehouse = db.session.execute(
            select(Warehouse).where(Warehouse.is_active.is_(True), Warehouse.warehouse_code == MW_WAREHOUSE_CODE).limit(1)
        ).scalar_one_or_none()
    if warehouse is None:
        warehouse = db.session.execute(select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.id.asc()).limit(1)).scalar_one_or_none()
    if warehouse is None:
        abort(404)
    if require_3d and (not warehouse.is_3d_enabled or not warehouse.is_rack_based):
        abort(404)
    return warehouse


def _combined_location_label(location: Location) -> str:
    code = location.warehouse.warehouse_code if location.warehouse else location.main_location
    return format_location_display(code, location.rack, location.level)


def _geometry_from_active_locations(location_rows, warehouse_code: str) -> dict:
    """Derive render geometry only from active, level-aware rows of one Warehouse.

    No inactive Location, numeric rack gap, or Rack/Level cross-product is generated.
    Each rendered selectable level therefore corresponds to one current active
    Location Master record.
    """
    rack_levels: dict[str, set[str]] = defaultdict(set)
    for row in location_rows:
        rack = _norm(row["rack"])
        level = _norm(row["level"])
        if rack and level:
            rack_levels[rack].add(level)

    rack_values = sorted(rack_levels, key=_natural_key)
    level_values = sorted({level for levels in rack_levels.values() for level in levels}, key=_natural_key)

    numeric_faces: dict[str, list[str]] = defaultdict(list)
    non_numeric_racks: list[str] = []
    for rack in rack_values:
        match = _RACK_RE.fullmatch(rack)
        if match:
            numeric_faces[match.group(1)].append(rack)
        else:
            non_numeric_racks.append(rack)

    racks_by_face: dict[str, list[str]] = {}
    faces = sorted(numeric_faces, key=_natural_key)
    for face in faces:
        racks_by_face[face] = sorted(numeric_faces[face], key=_natural_key)

    for rack in non_numeric_racks:
        faces.append(rack)
        racks_by_face[rack] = [rack]

    row_pairs = []
    for index in range(0, len(faces), 2):
        pair = faces[index:index + 2]
        if len(pair) == 1:
            pair.append(None)
        row_pairs.append(pair)

    return {
        "main_location": warehouse_code,
        "faces": faces,
        "row_pairs": row_pairs,
        "racks_by_face": racks_by_face,
        "levels_by_rack": {
            rack: sorted(levels, key=_natural_key)
            for rack, levels in rack_levels.items()
        },
        "level_codes": level_values,
        "rack_count": len(rack_values),
        "level_count": len(level_values),
        "position_count": sum(len(levels) for levels in rack_levels.values()),
    }




def _generic_visual_layout(geometry: dict) -> dict:
    racks = sorted({rack for rows in (geometry.get("racks_by_face") or {}).values() for rack in rows}, key=_natural_key)
    max_levels = max((len(v) for v in (geometry.get("levels_by_rack") or {}).values()), default=1)
    objects = []
    columns = max(1, min(10, len(racks)))
    for index, rack in enumerate(racks):
        col, row = index % columns, index // columns
        objects.append({
            "id": None, "type": "RACK", "key": f"RACK:{rack}", "rack_code": rack,
            "x": round((col - (columns - 1) / 2) * 3.4, 4), "y": 0.0, "z": round(row * 4.0, 4),
            "rotation_y": 0.0, "width": 2.8, "depth": 1.6, "height": max(5.0, max_levels * 1.25),
            "label": rack, "settings": {"generic_warehouse_layout": True}, "active": True, "display_order": index,
        })
    depth = max(30.0, ((len(racks) + columns - 1) // columns) * 4.0 + 12.0)
    return {"id": None, "status": "DEFAULT", "version_no": 1, "floor_width": max(40.0, columns * 4.0 + 8.0), "floor_depth": depth, "objects": objects, "layout_profile": "generic-warehouse-v1"}


def _default_visual_layout(geometry: dict, warehouse_code: str) -> dict:
    if _norm(warehouse_code) == MW_WAREHOUSE_CODE:
        return build_mw_sketch_layout(geometry)
    return _generic_visual_layout(geometry)


def _merge_visual_layout(saved: dict | None, geometry: dict, warehouse_code: str) -> dict:
    if _norm(warehouse_code) != MW_WAREHOUSE_CODE:
        return saved or _generic_visual_layout(geometry)
    default = _default_visual_layout(geometry, warehouse_code)
    if not saved or not layout_has_profile(saved):
        return default
    active_racks = {rack for racks in (geometry.get("racks_by_face") or {}).values() for rack in racks}
    saved_objects = list(saved.get("objects") or [])
    default_rack_by_code = {str(row.get("rack_code") or ""): row for row in default["objects"] if row.get("type") == "RACK" and row.get("rack_code")}
    authoritative_faces = {"K", "L", "M", "N", "O", "P", "Q", "R", "S", "T", "U"}
    filtered, retained_racks = [], set()
    for row in saved_objects:
        if row.get("type") != "RACK":
            filtered.append(row); continue
        rack_code = str(row.get("key") or "").removeprefix("RACK:")
        if rack_code not in active_racks or rack_code in retained_racks:
            continue
        match = _RACK_RE.fullmatch(rack_code)
        face = match.group(1) if match else rack_code
        # Keep the current authoritative MW geometry for legacy/untouched K-U
        # rack rows, but allow an explicit Layout Designer edit to persist.
        # The flag is visual metadata only; rack/location identity remains canonical.
        settings = row.get("settings") if isinstance(row.get("settings"), dict) else {}
        if face in authoritative_faces and not bool(settings.get("designer_geometry_override")):
            continue
        filtered.append(row); retained_racks.add(rack_code)
    default_racks = []
    for rack_code in sorted(active_racks, key=_natural_key):
        if rack_code in retained_racks:
            continue
        default_row = default_rack_by_code.get(rack_code)
        if default_row is not None:
            default_racks.append(default_row); retained_racks.add(rack_code)
    merged = dict(saved); merged["objects"] = filtered + default_racks; merged["layout_profile"] = MW_LAYOUT_PROFILE
    return merged


@bp.get("/")
@warehouse_map_view_required
def warehouse_map():
    warehouse = _selected_warehouse()
    warehouses = _active_warehouses()
    permissions = module_permissions(current_user, "warehouse_map")
    query = {"warehouse_id": warehouse.id}
    return render_template(
        "warehouse_map/map.html",
        warehouse_map_permissions=permissions,
        can_relocate=bool(module_permissions(current_user, "inventory").edit),
        warehouses=warehouses,
        selected_warehouse=warehouse,
        map_scope=warehouse.warehouse_code,
        layout_url=url_for("warehouse_map.layout_api", **query),
        search_url=url_for("warehouse_map.stock_search_api", **query),
        stock_url_template=url_for("warehouse_map.location_stock_api", location_id=0, **query).replace("/0/", "/__LOCATION_ID__/"),
        relocate_url=url_for("warehouse_map.relocate_stock_api", **query),
        relocation_destinations_url=url_for("warehouse_map.relocation_destinations_api", **query),
        relocation_location_lookup_url=url_for("inventory.lookup_locations", warehouse_id=warehouse.id, relocation=1, free_only=1),
        designer_url=url_for("warehouse_map.layout_designer", **query),
        map_setup_url=url_for("warehouse_map.map_setup", **query),
        location_report_url=url_for("warehouse_map.location_report", **query),
    )


@bp.get("/location-report.xlsx")
@warehouse_map_view_required
def location_report():
    warehouse = _selected_warehouse(require_3d=True)
    location_rows = list(db.session.execute(direct_location_statement(warehouse.id)).mappings())
    location_ids = [int(row["location_id"]) for row in location_rows]
    stock_by_location = {int(row.location_id): int(row.remaining_qty or 0) for row in db.session.execute(direct_location_stock_statement(location_ids))}
    stock_rows = list(db.session.execute(warehouse_location_report_stock_statement(warehouse.id)).mappings())
    rack_map: dict[str, list[dict]] = defaultdict(list)
    for row in location_rows:
        rack_map[str(row["rack"])].append(row)
    rack_rows = []
    free_racks = partial_racks = full_racks = 0
    for rack in sorted(rack_map, key=_natural_key):
        rows = rack_map[rack]
        occupied = sum(1 for row in rows if stock_by_location.get(int(row["location_id"]), 0) > 0)
        free = len(rows) - occupied
        if occupied == 0:
            status = "Free"; free_racks += 1
        elif free == 0:
            status = "Fully Occupied"; full_racks += 1
        else:
            status = "Partially Occupied"; partial_racks += 1
        rack_rows.append({"Main Location": warehouse.warehouse_code, "Rack": rack, "Total Active Levels / Locations": len(rows), "Occupied Locations": occupied, "Free Locations": free, "Rack Status": status})
    stock_detail_by_location: dict[int, list[dict]] = defaultdict(list)
    for row in stock_rows:
        stock_detail_by_location[int(row["location_id"])].append(row)
    detail_rows = []
    for loc in location_rows:
        loc_id = int(loc["location_id"]); combined = format_location_display(warehouse.warehouse_code, loc["rack"], loc["level"])
        rows = stock_detail_by_location.get(loc_id, [])
        if not rows:
            detail_rows.append({"Main Location": warehouse.warehouse_code, "Rack": loc["rack"], "Level": loc["level"], "Combined Location": combined, "Location Status": "Free", "Item Code": "", "Item Name": "", "Batch": "", "Current Qty": 0, "MFG": "", "EXP": ""})
            continue
        for row in rows:
            detail_rows.append({"Main Location": warehouse.warehouse_code, "Rack": loc["rack"], "Level": loc["level"], "Combined Location": combined, "Location Status": "Occupied", "Item Code": row["item_code"], "Item Name": row["item_name"], "Batch": row["batch"], "Current Qty": int(row["current_qty"] or 0), "MFG": row["mfg_date"], "EXP": row["exp_date"]})
    occupied_locations = sum(1 for row in location_rows if stock_by_location.get(int(row["location_id"]), 0) > 0)
    summary = {"total_active_locations": len(location_rows), "free_locations": len(location_rows) - occupied_locations, "occupied_locations": occupied_locations, "free_racks": free_racks, "partial_racks": partial_racks, "full_racks": full_racks, "total_current_qty": sum(stock_by_location.values())}
    today = business_today()
    content = warehouse_location_report_bytes(warehouse=warehouse.warehouse_code, generated_date=today, summary=summary, rack_rows=rack_rows, detail_rows=detail_rows)
    return send_file(BytesIO(content), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", as_attachment=True, download_name=f"{warehouse.warehouse_code}_Warehouse_Location_Report_{today.isoformat()}.xlsx", max_age=0)


@bp.get("/layout")
@warehouse_map_view_required
def layout_api():
    warehouse = _selected_warehouse(require_3d=True)
    location_rows = list(db.session.execute(direct_location_statement(warehouse.id)).mappings())
    geometry = _geometry_from_active_locations(location_rows, warehouse.warehouse_code)
    location_ids = [int(row["location_id"]) for row in location_rows]
    stock_by_location = {int(row.location_id): int(row.remaining_qty or 0) for row in db.session.execute(direct_location_stock_statement(location_ids))}
    positions, seen_codes, conflict_count = [], set(), 0
    for row in location_rows:
        rack, level = _norm(row["rack"]), _norm(row["level"])
        position_code = f"{rack}-{level}"
        if position_code in seen_codes:
            conflict_count += 1; continue
        seen_codes.add(position_code)
        location_id = int(row["location_id"])
        positions.append({"position_code": position_code, "location_id": location_id, "location_ref": row["location_ref"], "location_label": format_location_display(warehouse.warehouse_code, row["rack"], row["level"]), "has_stock": stock_by_location.get(location_id, 0) > 0})
    published_layout = serialize_layout(get_layout(warehouse.id, LAYOUT_STATUS_PUBLISHED))
    visual_layout = _merge_visual_layout(published_layout, geometry, warehouse.warehouse_code)
    is_mw = _norm(warehouse.warehouse_code) == MW_WAREHOUSE_CODE
    return jsonify({"ok": True, "phase": 5, "warehouse_id": warehouse.id, "map_scope": warehouse.warehouse_code, "resolution": "ACTIVE_LOCATION_MASTER_DIRECT", "geometry": geometry, "positions": positions, "active_location_count": len(positions), "stock_location_count": sum(1 for row in positions if row["has_stock"]), "conflict_count": conflict_count, "layout_profile": visual_layout.get("layout_profile") or (MW_LAYOUT_PROFILE if is_mw else "generic-warehouse-v1"), "layout_source": "MW_SKETCH_REFERENCE" if is_mw else ("PUBLISHED" if published_layout else "GENERIC_LOCATION_STRUCTURE"), "visual_layout": visual_layout})


@bp.get("/search")
@warehouse_map_view_required
def stock_search_api():
    warehouse = _selected_warehouse(require_3d=True)
    query = str(request.args.get("q") or "").strip()
    if not query:
        return jsonify({"ok": True, "query": "", "results": [], "count": 0, "truncated": False})
    query = query[:120]
    rows = list(db.session.execute(stock_search_statement(query, warehouse.id, limit=SEARCH_RESULT_LIMIT + 1)).mappings())
    truncated = len(rows) > SEARCH_RESULT_LIMIT; rows = rows[:SEARCH_RESULT_LIMIT]
    results = [{"location_id": int(row["location_id"]), "location_ref": row["location_ref"], "location_label": format_location_display(warehouse.warehouse_code, row["rack"], row["level"]), "rack": row["rack"], "level": row["level"], "position_code": f"{_norm(row['rack'])}-{_norm(row['level'])}", "matching_qty": int(row["matching_qty"] or 0)} for row in rows]
    return jsonify({"ok": True, "query": query, "results": results, "count": len(results), "truncated": truncated, "limit": SEARCH_RESULT_LIMIT})


@bp.get("/location/<int:location_id>/stock")
@warehouse_map_view_required
def location_stock_api(location_id: int):
    warehouse = _selected_warehouse(require_3d=True)
    location = db.session.get(Location, location_id)
    if location is None or not location.is_active or int(location.warehouse_id or 0) != int(warehouse.id) or not _norm(location.rack) or not _norm(location.level):
        abort(404)
    position_code = f"{_norm(location.rack)}-{_norm(location.level)}"
    page = max(1, request.args.get("page", 1, type=int) or 1)
    preview_query = str(request.args.get("preview_q") or "").strip()[:120]
    stmt = stock_details_statement(location.id, preview_query)
    detail_rows = stmt.order_by(None).subquery("warehouse_map_location_detail_rows")
    stats = db.session.execute(select(func.count().label("row_count"), func.coalesce(func.sum(detail_rows.c.remaining_qty), 0).label("total_qty")).select_from(detail_rows)).one()
    total, total_qty = int(stats.row_count or 0), int(stats.total_qty or 0)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE); page = min(page, pages)
    rows = list(db.session.execute(stmt.limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)).mappings())
    can_relocate = bool(module_permissions(current_user, "inventory").edit)
    return jsonify({"ok": True, "position": {"position_code": position_code}, "location": {"id": location.id, "location_ref": location.location_ref, "label": _combined_location_label(location), "active": True}, "status": "STOCK_EXISTS" if total_qty > 0 else "EMPTY", "total_qty": total_qty, "page": page, "pages": pages, "page_size": PAGE_SIZE, "total_rows": total, "can_relocate": can_relocate, "rows": [{"inventory_allocation_id": int(row["inventory_allocation_id"]), "inventory_receipt_id": int(row["inventory_receipt_id"]), "inventory_ref": row["inventory_ref"], "item_id": int(row["item_id"]), "item_code": row["item_code"], "nupco_code": row["nupco_code"], "item_name": row["item_name"], "product_image_url": (url_for("items.product_image_file", image_key=image_key(row["product_image_path"])) if image_key(row["product_image_path"]) else None), "batch": row["batch"], "remaining_qty": int(row["remaining_qty"] or 0), "booking_allocated_qty": int(row["booking_allocated_qty"] or 0), "on_hold_qty": int(row["on_hold_qty"] or 0), "mfg_date": format_business_date(row["mfg_date"]), "exp_date": format_business_date(row["exp_date"]), "po_ref": row["po_ref"]} for row in rows]})


@bp.get("/relocation-destinations")
@warehouse_map_view_required
@permission_required("inventory", "edit")
def relocation_destinations_api():
    """Fresh canonical free/occupied shelf state for relocation overview coloring."""
    warehouse = _selected_warehouse(require_3d=True)
    location_rows = list(db.session.execute(direct_location_statement(warehouse.id)).mappings())
    location_ids = [int(row["location_id"]) for row in location_rows]
    occupied = {int(row.location_id) for row in db.session.execute(direct_location_stock_statement(location_ids)) if int(row.remaining_qty or 0) > 0}
    active_ids = [int(row["location_id"]) for row in location_rows]
    return jsonify({
        "ok": True,
        "warehouse_id": int(warehouse.id),
        "free_location_ids": [value for value in active_ids if value not in occupied],
        "occupied_location_ids": sorted(occupied),
        "active_location_count": len(active_ids),
    })


@bp.post("/relocate")
@warehouse_map_view_required
@permission_required("inventory", "edit")
def relocate_stock_api():
    warehouse = _selected_warehouse(require_3d=True)
    payload = request.get_json(silent=True) or {}
    try:
        result = relocate_inventory_location(
            inventory_allocation_id=payload.get("inventory_allocation_id"),
            destination_location_id=payload.get("destination_location_id"),
            actor_id=current_user.id,
            reason=payload.get("reason"),
            expected_source_location_id=payload.get("source_location_id"),
            expected_warehouse_id=warehouse.id,
        )
        return jsonify({
            "ok": True,
            "message": f"{int(result['quantity']):,} pcs relocated from {result['source_location']} to {result['destination_location']}.",
            "relocation": result,
        })
    except InventoryValidationError as exc:
        message = str(exc)
        conflict_tokens = ("changed", "active commitments", "no longer", "already has stock history")
        status = 409 if any(token in message.lower() for token in conflict_tokens) else 400
        return jsonify({"ok": False, "message": message}), status
    except Exception:
        current_app.logger.exception("3D Inventory relocation failed in warehouse_id=%s", warehouse.id)
        return jsonify({"ok": False, "message": "Relocation could not be completed. No stock was moved."}), 500


@bp.get("/designer")
@warehouse_map_edit_required
def layout_designer():
    warehouse = _selected_warehouse(require_3d=True)
    query = {"warehouse_id": warehouse.id}
    return render_template("warehouse_map/designer.html", map_scope=warehouse.warehouse_code, state_url=url_for("warehouse_map.designer_state_api", **query), save_url=url_for("warehouse_map.designer_save_draft_api", **query), publish_url=url_for("warehouse_map.designer_publish_api", **query), discard_url=url_for("warehouse_map.designer_discard_api", **query), rollback_url=url_for("warehouse_map.designer_rollback_api", **query), viewer_url=url_for("warehouse_map.warehouse_map", **query))


@bp.get("/designer/state")
@warehouse_map_edit_required
def designer_state_api():
    warehouse = _selected_warehouse(require_3d=True)
    location_rows = list(db.session.execute(direct_location_statement(warehouse.id)).mappings())
    geometry = _geometry_from_active_locations(location_rows, warehouse.warehouse_code)
    draft = serialize_layout(get_layout(warehouse.id, LAYOUT_STATUS_DRAFT)); published = serialize_layout(get_layout(warehouse.id, LAYOUT_STATUS_PUBLISHED))
    requested = str(request.args.get("source") or "working").strip().lower()
    if requested == "published":
        source, source_name = published, ("PUBLISHED" if published else "DEFAULT")
    else:
        source, source_name = draft or published, ("DRAFT" if draft else ("PUBLISHED" if published else "DEFAULT"))
    working = _merge_visual_layout(source, geometry, warehouse.warehouse_code)
    return jsonify({"ok": True, "warehouse_id": warehouse.id, "map_scope": warehouse.warehouse_code, "source": source_name, "draft_exists": draft is not None, "published_exists": published is not None, "published_version": published.get("version_no") if published else None, "geometry": geometry, "layout": working})


@bp.post("/designer/draft")
@warehouse_map_edit_required
def designer_save_draft_api():
    warehouse = _selected_warehouse(require_3d=True)
    try:
        layout = save_draft(warehouse.id, request.get_json(silent=True) or {}, actor_id=current_user.id)
        return jsonify({"ok": True, "message": "Warehouse layout Draft saved.", "layout": serialize_layout(layout)})
    except LayoutValidationError as exc:
        db.session.rollback(); return jsonify({"ok": False, "message": str(exc)}), 400


@bp.post("/designer/publish")
@warehouse_map_edit_required
def designer_publish_api():
    warehouse = _selected_warehouse(require_3d=True)
    try:
        layout = publish_draft(warehouse.id, actor_id=current_user.id)
        return jsonify({"ok": True, "message": f"Warehouse layout Version {layout.version_no} published.", "layout": serialize_layout(layout)})
    except LayoutValidationError as exc:
        db.session.rollback(); return jsonify({"ok": False, "message": str(exc)}), 400


@bp.delete("/designer/draft")
@warehouse_map_edit_required
def designer_discard_api():
    warehouse = _selected_warehouse(require_3d=True)
    deleted = discard_draft(warehouse.id, actor_id=current_user.id)
    return jsonify({"ok": True, "message": "Warehouse layout Draft discarded." if deleted else "No saved Draft existed."})


@bp.post("/designer/rollback")
@warehouse_map_edit_required
def designer_rollback_api():
    warehouse = _selected_warehouse(require_3d=True)
    try:
        layout = rollback_previous_published(warehouse.id, actor_id=current_user.id)
        return jsonify({"ok": True, "message": f"Previous warehouse layout restored as Version {layout.version_no}."})
    except LayoutValidationError as exc:
        db.session.rollback(); return jsonify({"ok": False, "message": str(exc)}), 400


@bp.get("/setup")
@warehouse_map_edit_required
def map_setup():
    warehouse = _selected_warehouse(require_3d=True)
    location_rows = list(db.session.execute(direct_location_statement(warehouse.id)).mappings())
    geometry = _geometry_from_active_locations(location_rows, warehouse.warehouse_code)
    return render_template("warehouse_map/setup.html", map_scope=warehouse.warehouse_code, geometry=geometry)

