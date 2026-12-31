from __future__ import annotations

import copy
import hashlib
import json
import re
from collections import defaultdict
from io import BytesIO

from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import func, select

from SIERRA_HEALTHCARE.app.core.pagination import PAGE_SIZE
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.core.timezone import business_today, format_business_date
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_AISLE, LOCATION_KIND_PHYSICAL, LOCATION_KIND_HOLDING
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.locations.selection import approved_aisle_clause
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.items.product_images import image_key
from SIERRA_HEALTHCARE.app.modules.inventory.services import InventoryValidationError, relocate_inventory_location
from SIERRA_HEALTHCARE.app.modules.warehouse_map.models import LAYOUT_STATUS_DRAFT, LAYOUT_STATUS_PUBLISHED
from SIERRA_HEALTHCARE.app.modules.warehouse_map.aisles import management_layout, derive_aisle_gaps
from SIERRA_HEALTHCARE.app.modules.warehouse_map.mw_layout import (
    MW_LAYOUT_PROFILE,
    build_mw_sketch_layout,
    layout_has_profile,
)
from SIERRA_HEALTHCARE.app.modules.warehouse_map.report import warehouse_location_report_bytes
from SIERRA_HEALTHCARE.app.modules.warehouse_map.services import (
    LayoutValidationError,
    discard_draft,
    get_layout,
    publish_draft,
    rollback_previous_published,
    reconcile_saved_published_aisles,
    save_draft,
    serialize_layout,
    validate_layout_payload,
)
from SIERRA_HEALTHCARE.app.modules.warehouse_map.queries import (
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
_RACK_RE = re.compile(r"^([A-Z]+?)(\d+)$")
_NATURAL_RE = re.compile(r"(\d+)")
_STOCK_QUANTITIES = ("remaining_qty", "current_stock_qty", "available_qty", "booking_allocated_qty",
                     "on_hold_qty", "warehouse_held_qty", "direct_allocated_qty", "expired_qty", "damage_qty", "sample_qty")


def _carton_state(physical_qty, expired_qty) -> str:
    """Visual state for the entire physical location, across all items and lots."""
    total = int(physical_qty or 0)
    expired = int(expired_qty or 0)
    if total <= 0:
        return "empty"
    if expired <= 0:
        return "non_expired"
    return "expired" if expired >= total else "mixed"


def _location_carton_states(location_ids):
    return {
        int(row.location_id): _carton_state(row.remaining_qty, row.expired_qty)
        for row in db.session.execute(direct_location_stock_statement(location_ids))
        if row.remaining_qty > 0
    }


def _stock_quantity_values(row):
    return {key: str(row[key] or 0) for key in _STOCK_QUANTITIES}


def _norm(value) -> str:
    return str(value or "").strip().upper()


def _natural_key(value: str):
    return tuple(int(part) if part.isdigit() else part.casefold() for part in _NATURAL_RE.split(str(value or "")))


def _active_warehouses():
    return list(db.session.scalars(select(Warehouse).where(Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code.asc(), Warehouse.id.asc())))


def _selected_warehouse(*, require_3d: bool = False) -> Warehouse:
    raw_id = request.args.get("warehouse_id")
    warehouse = None
    if raw_id is not None:
        if not raw_id.isascii() or not raw_id.isdecimal() or not 0 < int(raw_id) <= 9223372036854775807:
            abort(400)
        warehouse = db.session.get(Warehouse, int(raw_id))
        # Explicit warehouse selection is an isolation boundary. An invalid ID
        # must never silently show, search or mutate the default warehouse.
        if warehouse is None or not warehouse.is_active:
            abort(404)
    else:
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
    return format_location_display(code, location.rack, location.level, location_kind=location.location_kind, aisle_name=location.aisle_name, holding_name=location.holding_name)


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
    """Designer-only starting layout; saved geometry is never replaced by a preset.

    A new configuration may start from the existing authorized designer template.
    The operational map separately requires a published saved layout.
    """
    return copy.deepcopy(saved) if saved is not None else _default_visual_layout(geometry, warehouse_code)


@bp.get("/")
@warehouse_map_view_required
def warehouse_map():
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() == 'life' and db.session.scalar(select(Warehouse.id).where(Warehouse.is_active.is_(True)).limit(1)) is None:
        return render_template('independent/empty_warehouse.html')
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
        areas_url=url_for("warehouse_map.area_details_api", **query),
        areas_summary_url=url_for("warehouse_map.area_summary_api", **query),
        areas_report_url=url_for("warehouse_map.area_report", **query),
        can_view_holding_area=bool(module_permissions(current_user, "warehouse_stock_holdings").view),
        can_view_damage_area=bool(module_permissions(current_user, "damage_reports").view),
        search_url=url_for("warehouse_map.stock_search_api", **query),
        stock_url_template=url_for("warehouse_map.location_stock_api", location_id=0, **query).replace("/0/", "/__LOCATION_ID__/"),
        relocate_url=url_for("warehouse_map.relocate_stock_api", **query),
        relocation_destinations_url=url_for("warehouse_map.relocation_destinations_api", **query),
        relocation_location_lookup_url=url_for("inventory.lookup_locations", warehouse_id=warehouse.id, relocation=1),
        designer_url=url_for("warehouse_map.layout_designer", **query),
        map_setup_url=url_for("warehouse_map.map_setup", **query),
        location_report_url=url_for("warehouse_map.location_report", **query),
    )


@bp.get("/location-report.xlsx")
@warehouse_map_view_required
def location_report():
    warehouse = _selected_warehouse(require_3d=True)
    include_holding = bool(module_permissions(current_user, "warehouse_stock_holdings").view)
    all_location_rows = list(db.session.execute(select(
        Location.id.label("location_id"), Location.location_ref, Location.main_location,
        Location.rack, Location.level, Location.location_kind, Location.aisle_name, Location.holding_name,
    ).where(
        Location.warehouse_id == warehouse.id, Location.is_active.is_(True),
        Location.location_kind.in_((LOCATION_KIND_PHYSICAL, LOCATION_KIND_AISLE, LOCATION_KIND_HOLDING) if include_holding else (LOCATION_KIND_PHYSICAL, LOCATION_KIND_AISLE)),
    ).order_by(Location.rack, Location.level, Location.id)).mappings())
    location_rows = [row for row in all_location_rows if row["location_kind"] == LOCATION_KIND_PHYSICAL and row["rack"] and row["level"]]
    stock_rows = list(db.session.execute(warehouse_location_report_stock_statement(warehouse.id, include_holding=include_holding)).mappings())
    stock_by_location = defaultdict(int)
    for row in stock_rows:
        stock_by_location[int(row["location_id"])] += int(row["current_qty"] or 0)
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
    for loc in all_location_rows:
        loc_id = int(loc["location_id"])
        combined = format_location_display(
            warehouse.warehouse_code, loc["rack"], loc["level"],
            location_kind=loc.get("location_kind"), aisle_name=loc.get("aisle_name"), holding_name=loc.get("holding_name"),
        )
        rows = stock_detail_by_location.get(loc_id, [])
        base = {"Main Location": warehouse.warehouse_code, "Rack": loc["rack"], "Level": loc["level"],
                "Combined Location": combined, "Location Reference": loc["location_ref"],
                "Location ID": str(loc_id), "Location Type": loc["location_kind"]}
        if not rows:
            detail_rows.append({**base, "Location Status": "Free", "Item Code": "", "NUPCO Code": "", "Item Name": "", "Batch": "", "Current Quantity": 0, "MFG": "", "EXP": ""})
            continue
        for row in rows:
            detail_rows.append({**base, "Location Status": "Occupied", "Item Code": row["item_code"],
                "NUPCO Code": row["nupco_code"], "Item Name": row["item_name"], "Batch": row["batch"],
                "Current Quantity": int(row["current_qty"] or 0), "MFG": row["mfg_date"], "EXP": row["exp_date"],
                "Available Quantity": int(row["available_qty"] or 0),
                "Booked Quantity": int(row["booking_allocated_qty"] or 0),
                "Sales On Hold Quantity": int(row["on_hold_qty"] or 0),
                "Warehouse Held Quantity": int(row["warehouse_held_qty"] or 0),
                "Pending Damage": int(row["damage_qty"] or 0), "Samples Set Aside": int(row["sample_qty"] or 0),
                "Direct Allocation Quantity": int(row["direct_allocated_qty"] or 0),
                "Expired Quantity": int(row["expired_qty"] or 0)})
    occupied_locations = sum(1 for row in all_location_rows if stock_by_location.get(int(row["location_id"]), 0) > 0)
    summary = {"total_active_locations": len(all_location_rows), "free_locations": len(all_location_rows) - occupied_locations, "occupied_locations": occupied_locations, "free_racks": free_racks, "partial_racks": partial_racks, "full_racks": full_racks, "total_current_qty": sum(stock_by_location.values())}
    today = business_today()
    content = warehouse_location_report_bytes(warehouse=warehouse.warehouse_code, generated_date=today, summary=summary, rack_rows=rack_rows, detail_rows=detail_rows)
    return send_file(BytesIO(content), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", as_attachment=True, download_name=f"{warehouse.warehouse_code}_Warehouse_Location_Report_{today.isoformat()}.xlsx", max_age=0)


@bp.get("/layout")
@warehouse_map_view_required
def layout_api():
    warehouse = _selected_warehouse()
    if not warehouse.is_3d_enabled or not warehouse.is_rack_based:
        response = jsonify({"ok": True, "warehouse_id": str(warehouse.id),
            "map_scope": warehouse.warehouse_code, "warehouse_name": warehouse.warehouse_name,
            "is_3d_enabled": bool(warehouse.is_3d_enabled), "is_rack_based": bool(warehouse.is_rack_based),
            "layout_configured": False, "layout_source": "DISABLED", "geometry": {}, "positions": [],
            "unmapped_positions": [], "unmapped_count": 0, "visual_layout": {"objects": []},
            "message": "3D layout is not enabled for this warehouse. Select a configured warehouse or use the existing Warehouse settings."})
        response.headers["Cache-Control"] = "no-store"
        return response
    location_rows = list(db.session.execute(direct_location_statement(warehouse.id)).mappings())
    geometry = _geometry_from_active_locations(location_rows, warehouse.warehouse_code)
    location_ids = [int(row["location_id"]) for row in location_rows]
    carton_states = _location_carton_states(location_ids)
    published_layout = serialize_layout(get_layout(warehouse.id, LAYOUT_STATUS_PUBLISHED))
    # Only a user's saved published geometry may place operational shelves. The
    # designer still offers the existing setup workflow; a read never inserts
    # estimated racks, relocates saved structures or creates Location records.
    visual_layout = copy.deepcopy(published_layout) if published_layout else {
        "id": None, "status": "UNCONFIGURED", "version_no": 0,
        "floor_width": None, "floor_depth": None, "objects": [],
    }
    rack_objects = {str(obj.get("key") or "").removeprefix("RACK:"): obj
                    for obj in visual_layout["objects"] if obj.get("type") == "RACK" and obj.get("active", True)}
    codes = defaultdict(list)
    for row in location_rows:
        codes[f"{_norm(row['rack'])}-{_norm(row['level'])}"].append(row)
    positions, unmapped = [], []
    conflict_count = sum(len(rows) for rows in codes.values() if len(rows) > 1)
    for row in location_rows:
        rack, level = _norm(row["rack"]), _norm(row["level"])
        position_code = f"{rack}-{level}"
        location_id = int(row["location_id"])
        mapped = rack in rack_objects and len(codes[position_code]) == 1
        position = {"position_code": position_code, "warehouse_id": str(warehouse.id),
                    "location_id": str(location_id), "location_ref": row["location_ref"],
                    "location_label": format_location_display(warehouse.warehouse_code, row["rack"], row["level"]),
                    "rack_code": rack, "level_code": level, "mapped": mapped,
                    "has_stock": location_id in carton_states,
                    "carton_state": carton_states.get(location_id, "empty")}
        if len(codes[position_code]) == 1:
            positions.append(position)
        if not mapped:
            unmapped.append({**position, "reason": "Ambiguous Location Master mapping" if len(codes[position_code]) > 1 else "No active saved rack geometry"})
    from SIERRA_HEALTHCARE.app.modules.warehouse_map.aisle_projection import attach_aisle_location_state
    visual_layout = attach_aisle_location_state(visual_layout, warehouse)
    # Wire IDs stay decimal strings so the browser cannot round BIGINT values.
    for key in ("id", "warehouse_id", "source_layout_id"):
        if visual_layout.get(key) is not None:
            visual_layout[key] = str(visual_layout[key])
    for obj in visual_layout["objects"]:
        for key in ("id", "location_id"):
            if obj.get(key) is not None:
                obj[key] = str(obj[key])
    stable_layout = {**visual_layout, "objects": [
        {key: value for key, value in obj.items() if key not in {"has_stock", "stock_qty"}}
        for obj in visual_layout["objects"]]}
    version_data = {"warehouse_id": str(warehouse.id), "layout": stable_layout,
                    "geometry": geometry, "positions": [
                        {key: value for key, value in row.items() if key not in {"has_stock", "carton_state"}} for row in positions]}
    geometry_version = hashlib.sha256(json.dumps(version_data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:32]
    response = jsonify({"ok": True, "phase": 6, "warehouse_id": str(warehouse.id),
        "map_scope": warehouse.warehouse_code, "warehouse_name": warehouse.warehouse_name,
        "is_3d_enabled": bool(warehouse.is_3d_enabled), "is_rack_based": bool(warehouse.is_rack_based),
        "resolution": "ACTIVE_LOCATION_MASTER_DIRECT", "geometry": geometry, "positions": positions,
        "active_location_count": len(location_rows), "stock_location_count": sum(1 for row in positions if row["has_stock"]),
        "conflict_count": conflict_count, "unmapped_positions": unmapped, "unmapped_count": len(unmapped),
        "layout_configured": published_layout is not None, "geometry_version": geometry_version,
        "layout_source": "PUBLISHED" if published_layout else "UNCONFIGURED",
        "layout_id": str(published_layout["id"]) if published_layout else None,
        "layout_profile": visual_layout.get("layout_profile") or "saved-warehouse-layout",
        "visual_layout": visual_layout,
        "configure_url": url_for("warehouse_map.layout_designer", warehouse_id=warehouse.id) if module_permissions(current_user, "warehouse_map").edit else None})
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/search")
@warehouse_map_view_required
def stock_search_api():
    warehouse = _selected_warehouse(require_3d=True)
    query = str(request.args.get("q") or "").strip()
    if not query:
        return jsonify({"ok": True, "query": "", "results": [], "count": 0, "truncated": False})
    query = query[:120]
    rows = db.session.execute(stock_search_statement(query, warehouse.id,
        include_holding=bool(module_permissions(current_user, "warehouse_stock_holdings").view))).mappings()
    results = [{"location_id": str(row["location_id"]), "location_ref": row["location_ref"],
        "location_label": format_location_display(warehouse.warehouse_code, row["rack"], row["level"], location_kind=row["location_kind"], aisle_name=row["aisle_name"], holding_name=row["holding_name"]),
        "location_kind": row["location_kind"], "rack": row["rack"], "level": row["level"],
        "position_code": (str(row["aisle_name"] or "") if row["location_kind"] == LOCATION_KIND_AISLE else str(row["holding_name"] or "Holding Area") if row["location_kind"] == LOCATION_KIND_HOLDING else f"{_norm(row['rack'])}-{_norm(row['level'])}"),
        "matching_qty": str(row["matching_qty"] or 0)} for row in rows]
    response = jsonify({"ok": True, "query": query, "warehouse_id": str(warehouse.id), "results": results, "count": len(results), "truncated": False})
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/location/<int:location_id>/stock")
@warehouse_map_view_required
def location_stock_api(location_id: int):
    warehouse = _selected_warehouse(require_3d=True)
    location = db.session.get(Location, location_id)
    if location is None or not location.is_active or int(location.warehouse_id or 0) != int(warehouse.id):
        abort(404)
    if location.location_kind == LOCATION_KIND_AISLE:
        position_code = str(location.aisle_name or "Aisle")
    elif location.location_kind == LOCATION_KIND_HOLDING:
        if not module_permissions(current_user, "warehouse_stock_holdings").view:
            abort(403)
        position_code = str(location.holding_name or "Holding Area")
    elif location.location_kind == LOCATION_KIND_PHYSICAL and _norm(location.rack) and _norm(location.level):
        position_code = f"{_norm(location.rack)}-{_norm(location.level)}"
    else:
        abort(404)
    page = max(1, request.args.get("page", 1, type=int) or 1)
    preview_query = str(request.args.get("preview_q") or "").strip()[:120]
    view = request.args.get("view", "")
    stmt = stock_details_statement(location.id, preview_query, physical=True)
    if view == "batches":
        raw_id = request.args.get("item_id", "")
        if not raw_id.isascii() or not raw_id.isdecimal() or not 0 < int(raw_id) <= 9223372036854775807:
            abort(400, description="Choose a valid item at this location.")
        from SIERRA_HEALTHCARE.app.modules.items.models import Item
        stmt = stmt.where(Item.id == int(raw_id))
    detail_rows = stmt.order_by(None).subquery("warehouse_map_location_detail_rows")
    from SIERRA_HEALTHCARE.app.modules.items.excel_units import display as unit_display
    stats = db.session.execute(select(func.count().label("row_count"),
        func.min(detail_rows.c.stock_unit).label("unit_first"),
        func.max(detail_rows.c.stock_unit).label("unit_last"),
        func.count(func.distinct(detail_rows.c.item_id)).label("item_count"),
        func.coalesce(func.sum(detail_rows.c.remaining_qty), 0).label("total_qty"),
        *[func.coalesce(func.sum(detail_rows.c[key]), 0).label(key) for key in _STOCK_QUANTITIES]
        ).select_from(detail_rows)).mappings().one()
    # Only load custom names when a custom unit occurs. One lookup for the whole page.
    custom = {}
    def unit(code):
        if code and code.startswith("CUS-") and code not in custom:
            from sqlalchemy import text
            if not custom:
                custom.update(dict(db.session.execute(text("SELECT code, name FROM stock_custom_units")).all()))
                custom[None] = None
        return unit_display(code, custom)
    common = {"ok": True, "view": view,
              "stock_uom": unit(stats["unit_last"]), "mixed_units": stats["unit_first"] != stats["unit_last"], "warehouse_id": str(warehouse.id),
              "position": {"position_code": position_code},
              "location": {"id": str(location.id), "location_ref": location.location_ref,
                           "label": _combined_location_label(location), "active": True},
              "status": "STOCK_EXISTS" if stats["total_qty"] > 0 else "EMPTY",
              "total_qty": str(stats["total_qty"]), "quantities": _stock_quantity_values(stats)}
    # A batch page or filtered preview is only a subset of the location.
    # Only a whole-location response may update its 3D appearance.
    if not preview_query and view != "batches":
        common["carton_state"] = _carton_state(stats["total_qty"], stats["expired_qty"])
    if view == "items":
        # One row per actual Item PK. Names and batch strings are not identities.
        total = int(stats["item_count"] or 0)
        pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(page, pages)
        grouped = (select(detail_rows.c.item_id, detail_rows.c.parent_name.label("item_name"),
                          detail_rows.c.parent_code.label("item_code"), detail_rows.c.nupco_code,
                          func.min(detail_rows.c.stock_unit).label("unit_first"),
                          func.max(detail_rows.c.stock_unit).label("unit_last"),
                          *[func.coalesce(func.sum(detail_rows.c[key]), 0).label(key) for key in _STOCK_QUANTITIES])
            .group_by(detail_rows.c.item_id, detail_rows.c.parent_name, detail_rows.c.parent_code, detail_rows.c.nupco_code)
            .order_by(detail_rows.c.parent_name, detail_rows.c.item_id))
        rows = db.session.execute(grouped.limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)).mappings()
        response = jsonify(**common, item_count=total, total_rows=total,
            page=page, pages=pages, page_size=PAGE_SIZE,
            rows=[{"item_id": str(row["item_id"]), "item_name": row["item_name"],
                   "item_code": row["item_code"], "nupco_code": row["nupco_code"],
                   "stock_uom": unit(row["unit_last"]), "mixed_units": row["unit_first"] != row["unit_last"],
                   **_stock_quantity_values(row)} for row in rows])
        response.headers["Cache-Control"] = "no-store"
        return response
    total = int(stats["row_count"] or 0)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE); page = min(page, pages)
    rows = list(db.session.execute(stmt.limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)).mappings())
    can_relocate = bool(module_permissions(current_user, "inventory").edit)
    response = jsonify({**common, "page": page, "pages": pages, "page_size": PAGE_SIZE,
        "total_rows": total, "can_relocate": can_relocate, "rows": [{
            "inventory_allocation_id": str(row["inventory_allocation_id"]),
            "inventory_receipt_id": str(row["inventory_receipt_id"]), "inventory_ref": row["inventory_ref"],
            "flavour": row["flavour"],
            "item_id": str(row["item_id"]), "item_code": row["item_code"], "nupco_code": row["nupco_code"],
            "item_name": row["item_name"],
            "product_image_url": (url_for("items.product_image_file", image_key=image_key(row["product_image_path"])) if image_key(row["product_image_path"]) else None),
            "batch": row["batch"], "stock_uom": unit(row["stock_unit"]), **_stock_quantity_values(row),
            "sfda_status": row["sfda_status"], "stock_issue_status": row["stock_issue_status"],
            "mfg_date": format_business_date(row["mfg_date"]), "exp_date": format_business_date(row["exp_date"]),
            "mfg_iso": row["mfg_date"].isoformat() if row["mfg_date"] else None,
            "exp_iso": row["exp_date"].isoformat() if row["exp_date"] else None,
            "allocation_id_exact": str(row["inventory_allocation_id"]),
            "receipt_id_exact": str(row["inventory_receipt_id"]), "po_ref": row["po_ref"]} for row in rows]})
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/relocation-destinations")
@warehouse_map_view_required
@permission_required("inventory", "edit")
def relocation_destinations_api():
    """Fresh canonical free/occupied shelf state for relocation overview coloring."""
    warehouse = _selected_warehouse(require_3d=True)
    location_rows = list(db.session.execute(direct_location_statement(warehouse.id)).mappings())
    location_ids = [int(row["location_id"]) for row in location_rows]
    aisle_ids = list(db.session.execute(select(Location.id).where(
        Location.warehouse_id == warehouse.id,
        approved_aisle_clause(),
    )).scalars())
    location_ids.extend(int(value) for value in aisle_ids)
    carton_states = _location_carton_states(location_ids)
    occupied = set(carton_states)
    active_ids = location_ids
    return jsonify({
        "ok": True,
        "warehouse_id": str(warehouse.id),
        "free_location_ids": [str(value) for value in active_ids if value not in occupied],
        "occupied_location_ids": [str(value) for value in sorted(occupied)],
        "carton_states": {str(key): value for key, value in carton_states.items()},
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
            quantity=payload.get("quantity"),
            request_id=payload.get("request_id"),
            actor_id=current_user.id,
            reason=payload.get("reason"),
            expected_source_location_id=payload.get("source_location_id"),
            expected_warehouse_id=warehouse.id,
        )
        return jsonify({
            "ok": True,
            "message": f"{int(result['quantity']):,} pcs relocated from {result['source_location']} to {result['destination_location']}.",
            "relocation": {key: str(value) if value is not None and
                           (key.endswith("_id") or key.endswith("_qty") or key == "quantity") else value
                           for key, value in result.items()},
        })
    except InventoryValidationError as exc:
        message = str(exc)
        conflict_tokens = ("changed", "active commitments", "no longer", "already has stock history", "already used")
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
    return render_template("warehouse_map/designer.html", map_scope=warehouse.warehouse_code, state_url=url_for("warehouse_map.designer_state_api", **query), gaps_url=url_for("warehouse_map.designer_aisle_gaps_api", **query), save_url=url_for("warehouse_map.designer_save_layout_api", **query), reconcile_url=url_for("warehouse_map.designer_reconcile_aisles_api", **query), layout_url=url_for("warehouse_map.layout_api", **query), publish_url=url_for("warehouse_map.designer_publish_api", **query), discard_url=url_for("warehouse_map.designer_discard_api", **query), rollback_url=url_for("warehouse_map.designer_rollback_api", **query), viewer_url=url_for("warehouse_map.warehouse_map", **query))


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
    working = management_layout(_merge_visual_layout(source, geometry, warehouse.warehouse_code))
    unlinked_count = sum(1 for obj in (published or {}).get("objects", [])
                         if obj.get("type") == "ZONE" and obj.get("active", True)
                         and (obj.get("settings") or {}).get("zone_kind") == "AISLE"
                         and not obj.get("location_id"))
    response = jsonify({"ok": True, "warehouse_id": warehouse.id, "map_scope": warehouse.warehouse_code, "source": source_name, "draft_exists": draft is not None, "published_exists": published is not None, "published_version": published.get("version_no") if published else None, "unlinked_published_aisle_count": unlinked_count, "geometry": geometry, "layout": working})
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/designer/reconcile-aisles")
@warehouse_map_edit_required
def designer_reconcile_aisles_api():
    """One-click idempotent repair for previously saved, unlinked aisle objects."""
    warehouse = _area_warehouse()  # strict warehouse ID, never fall back to MW
    try:
        result = reconcile_saved_published_aisles(warehouse.id, actor_id=current_user.id)
        response = jsonify({"ok": True, "message": f"{result['active_aisles']} saved aisles checked against Location Master.", **result})
        response.headers["Cache-Control"] = "no-store"
        return response
    except LayoutValidationError as exc:
        db.session.rollback()
        return jsonify({"ok": False, "message": str(exc)}), 400
    except Exception:
        db.session.rollback()
        current_app.logger.error("Saved aisle reconciliation failed for warehouse_id=%s", warehouse.id)
        return jsonify({"ok": False, "message": "Saved aisles could not be reconciled. No changes were committed."}), 500


@bp.post("/designer/save")
@warehouse_map_edit_required
def designer_save_layout_api():
    """Normal Save Layout atomically saves AND applies to operational 3D."""
    warehouse = _selected_warehouse(require_3d=True)
    try:
        layout = save_draft(warehouse.id, request.get_json(silent=True) or {},
                            actor_id=current_user.id, activate=True)
        response = jsonify({"ok": True, "message": "Layout saved and applied to operational 3D.",
                            "operational_applied": True, "warehouse_id": warehouse.id,
                            "layout": serialize_layout(layout)})
        response.headers["Cache-Control"] = "no-store"
        return response
    except LayoutValidationError as exc:
        db.session.rollback()
        return jsonify({"ok": False, "message": str(exc)}), 400
    except Exception:
        db.session.rollback()
        # No SQL, connection URL, credentials, or payload in the error response.
        current_app.logger.error("Warehouse layout save failed for warehouse_id=%s", warehouse.id)
        return jsonify({"ok": False, "message": "The server could not confirm the saved layout. Reload the selected warehouse to verify before retrying."}), 500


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



# New read-only management-area projections require BOTH 3D permission and the
# underlying module permission. Never silently fall back to another Warehouse.
def _area_warehouse():
    raw = str(request.args.get("warehouse_id") or "")
    if not raw.isdigit() or int(raw) <= 0 or int(raw) > 9223372036854775807:
        abort(400)
    warehouse = db.session.get(Warehouse, int(raw))
    if warehouse is None or not warehouse.is_active or not warehouse.is_3d_enabled or not warehouse.is_rack_based:
        abort(404)
    return warehouse


@bp.get("/areas")
@warehouse_map_view_required
def area_details_api():
    warehouse = _area_warehouse()
    kind = str(request.args.get("kind") or "").strip().lower()
    module = {"holding": "warehouse_stock_holdings", "damage": "damage_reports"}.get(kind)
    if module is None:
        abort(400)
    if not module_permissions(current_user, module).view:
        abort(403)
    from SIERRA_HEALTHCARE.app.modules.warehouse_map.areas import area_page
    response = jsonify(area_page(kind, warehouse.id, str(request.args.get("q") or "").strip()[:120], request.args.get("page", 1, type=int)))
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/areas/report.xlsx")
@warehouse_map_view_required
def area_report():
    warehouse = _area_warehouse()
    kind = str(request.args.get("kind") or "").strip().lower()
    module = {"holding": "warehouse_stock_holdings", "damage": "damage_reports"}.get(kind)
    if module is None:
        abort(400)
    if not module_permissions(current_user, module).view:
        abort(403)
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from SIERRA_HEALTHCARE.app.modules.warehouse_map.areas import area_statement, serialize_area_row, HOLDING_SCOPE, DAMAGE_SCOPE
    from SIERRA_HEALTHCARE.app.modules.warehouse_map.report import _safe
    from SIERRA_HEALTHCARE.app.core.excel import configure_report_calculation
    columns = ([('reference', 'Holding / Inventory Reference'), ('item_code', 'Item Code'), ('nupco', 'NUPCO Code'),
                ('item_name', 'Item Name'), ('batch', 'Batch'), ('mfg', 'MFG'), ('exp', 'EXP'),
                ('location', 'ERP Location'), ('location_ref', 'Location Reference'), ('location_id', 'Location ID'),
                ('quantity', 'Physical Quantity'), ('classification', 'Classification'), ('booked_qty', 'Booked Quantity'),
                ('manual_held_qty', 'Warehouse Held Quantity'), ('on_hold_qty', 'Sales On Hold Quantity'), ('available_qty', 'Available Quantity')]
               if kind == 'holding' else
               [('reference', 'Damage Reference'), ('item_code', 'Item Code'), ('nupco', 'NUPCO Code'), ('item_name', 'Item Name'),
                ('batch', 'Receipt Batches'), ('quantity', 'Recorded Incident Quantity'), ('reason', 'Reason'),
                ('receipt', 'Receipt Reference'), ('date', 'Recorded Date'), ('recorded_by', 'Recorded By'), ('location', 'Damage Location')])
    workbook = Workbook(write_only=True)
    configure_report_calculation(workbook)
    sheet = workbook.create_sheet('Holding Physical Stock' if kind == 'holding' else 'Damage History')
    from openpyxl.cell import WriteOnlyCell
    title = WriteOnlyCell(sheet, value=f"{warehouse.warehouse_code} · {'HOLDING PHYSICAL STOCK' if kind == 'holding' else 'RECORDED DAMAGE HISTORY'}")
    title.font = Font(name='Aptos', size=14, bold=True, color='17365D')
    sheet.append([title])
    sheet.append([HOLDING_SCOPE if kind == 'holding' else DAMAGE_SCOPE])
    headers = []
    for _, label in columns:
        cell = WriteOnlyCell(sheet, value=label)
        cell.fill = PatternFill('solid', fgColor='2F6B9A')
        cell.font = Font(name='Aptos', bold=True, color='FFFFFF')
        cell.alignment = Alignment(wrap_text=True)
        headers.append(cell)
    sheet.append(headers)
    statement = area_statement(kind, warehouse.id, str(request.args.get('q') or '').strip()[:120])
    for row in db.session.execute(statement.execution_options(yield_per=250)).mappings():
        data = serialize_area_row(row, kind)
        values = []
        for key, _ in columns:
            value = data.get(key, '')
            # Excel only preserves 15 significant digits. Keep large quantities
            # and every persistent ID as exact text, never a rounded number.
            if key in {'quantity', 'booked_qty', 'manual_held_qty', 'on_hold_qty', 'available_qty'} and len(str(value).lstrip('-')) <= 15:
                value = int(value or 0)
            values.append(_safe(value))
        sheet.append(values)
    content = BytesIO()
    workbook.save(content)
    content.seek(0)
    return send_file(content, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True, download_name=f"{warehouse.warehouse_code}_{kind.title()}_Area_{business_today().isoformat()}.xlsx", max_age=0)


@bp.get("/areas/summary")
@warehouse_map_view_required
def area_summary_api():
    warehouse = _area_warehouse()
    from SIERRA_HEALTHCARE.app.modules.warehouse_map.areas import area_statement, summary_statement
    summaries = {}
    for kind, module in (("holding", "warehouse_stock_holdings"), ("damage", "damage_reports")):
        if not module_permissions(current_user, module).view:
            continue
        row = db.session.execute(summary_statement(area_statement(kind, warehouse.id), kind)).mappings().one()
        summaries[kind] = {"quantity": str(row["quantity"] or 0), "items": int(row["items"] or 0), "records": int(row["total"] or 0)}
    response = jsonify({"ok": True, "warehouse_id": str(warehouse.id), "areas": summaries})
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.post("/designer/aisle-gaps")
@warehouse_map_edit_required
def designer_aisle_gaps_api():
    warehouse = _area_warehouse()
    try:
        width, depth, rows = validate_layout_payload(warehouse.id, request.get_json(silent=True) or {})
        visual = [{"type": r["object_type"], "key": r["object_key"], "x": r["x_position"], "z": r["z_position"],
                   "rotation_y": r["rotation_y"], "width": r["width"], "depth": r["depth"], "height": r["height"],
                   "label": r["label"], "settings": r["settings"], "active": r["is_active"]} for r in rows]
        gaps = derive_aisle_gaps({"floor_width": width, "floor_depth": depth, "objects": visual})
        return jsonify({"ok": True, "warehouse_id": str(warehouse.id), "gaps": gaps,
                        "note": "Visual designations only. Emergency access must stay clear; no physical stock storage is enabled."})
    except (LayoutValidationError, ValueError) as exc:
        return jsonify({"ok": False, "message": str(exc)}), 400
