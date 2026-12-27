from __future__ import annotations

import re
from collections import defaultdict
from io import BytesIO

from flask import Blueprint, abort, current_app, jsonify, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import func, select

from SIERRA_LIFE.app.core.pagination import PAGE_SIZE
from SIERRA_LIFE.app.core.security import module_permissions, permission_required
from SIERRA_LIFE.app.core.timezone import business_today, format_business_date
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.locations.models import Location, LOCATION_KIND_AISLE, LOCATION_KIND_PHYSICAL
from SIERRA_LIFE.app.modules.locations.display import format_location_display
from SIERRA_LIFE.app.modules.locations.selection import approved_aisle_clause
from SIERRA_LIFE.app.modules.warehouses.models import Warehouse
from SIERRA_LIFE.app.modules.items.product_images import image_key
from SIERRA_LIFE.app.modules.inventory.services import InventoryValidationError, relocate_inventory_location
from SIERRA_LIFE.app.modules.warehouse_map.models import LAYOUT_STATUS_DRAFT, LAYOUT_STATUS_PUBLISHED
from SIERRA_LIFE.app.modules.warehouse_map.aisles import management_layout, derive_aisle_gaps
from SIERRA_LIFE.app.modules.warehouse_map.mw_layout import (
    MW_LAYOUT_PROFILE,
    build_mw_sketch_layout,
    layout_has_profile,
)
from SIERRA_LIFE.app.modules.warehouse_map.report import warehouse_location_report_bytes
from SIERRA_LIFE.app.modules.warehouse_map.services import (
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
from SIERRA_LIFE.app.modules.warehouse_map.queries import (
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
    return format_location_display(code, location.rack, location.level, location_kind=location.location_kind, aisle_name=location.aisle_name)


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
    """Load persisted objects even when an old template profile marker is absent.

    Only the all-or-nothing profile gate is removed. Existing authoritative
    MW rack fallback and explicit Designer override rules remain unchanged.
    This projection never writes Warehouse Locations or Inventory.
    """
    if _norm(warehouse_code) != MW_WAREHOUSE_CODE:
        return saved if saved is not None else _generic_visual_layout(geometry)
    default = _default_visual_layout(geometry, warehouse_code)
    if saved is None:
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
    from SIERRA_LIFE.app.independent.database import target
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
    location_rows = list(db.session.execute(direct_location_statement(warehouse.id)).mappings())
    # Aisle locations are canonical physical locations, not rack geometry.
    # Include storage-approved aisles without inventing rack/level labels.
    aisle_rows = list(db.session.execute(select(
        Location.id.label("location_id"), Location.location_ref, Location.main_location,
        Location.rack, Location.level, Location.location_kind, Location.aisle_name,
    ).where(
        Location.warehouse_id == warehouse.id, Location.location_kind == LOCATION_KIND_AISLE,
        approved_aisle_clause(),
    ).order_by(Location.aisle_name.asc(), Location.id.asc())).mappings())
    all_location_rows = location_rows + aisle_rows
    location_ids = [int(row["location_id"]) for row in all_location_rows]
    stock_by_location = {int(row.location_id): (row.remaining_qty or 0) for row in db.session.execute(direct_location_stock_statement(location_ids))}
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
    for loc in all_location_rows:
        loc_id = int(loc["location_id"])
        combined = format_location_display(
            warehouse.warehouse_code, loc["rack"], loc["level"],
            location_kind=loc.get("location_kind"), aisle_name=loc.get("aisle_name"),
        )
        rows = stock_detail_by_location.get(loc_id, [])
        if not rows:
            detail_rows.append({"Main Location": warehouse.warehouse_code, "Rack": loc["rack"], "Level": loc["level"], "Combined Location": combined, "Location Status": "Free", "Item Code": "", "Item Name": "", "Batch": "", "Current Quantity": 0, "MFG": "", "EXP": ""})
            continue
        for row in rows:
            detail_rows.append({"Main Location": warehouse.warehouse_code, "Rack": loc["rack"], "Level": loc["level"], "Combined Location": combined, "Location Status": "Occupied", "Item Code": row["item_code"], "Item Name": row["item_name"], "Batch": row["batch"], "Current Quantity": (row["current_qty"] or 0), "MFG": row["mfg_date"], "EXP": row["exp_date"]})
    occupied_locations = sum(1 for row in all_location_rows if stock_by_location.get(int(row["location_id"]), 0) > 0)
    summary = {"total_active_locations": len(all_location_rows), "free_locations": len(all_location_rows) - occupied_locations, "occupied_locations": occupied_locations, "free_racks": free_racks, "partial_racks": partial_racks, "full_racks": full_racks, "total_current_qty": sum(stock_by_location.values())}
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
    stock_by_location = {int(row.location_id): (row.remaining_qty or 0) for row in db.session.execute(direct_location_stock_statement(location_ids))}
    positions, seen_codes, conflict_count = [], set(), 0
    for row in location_rows:
        rack, level = _norm(row["rack"]), _norm(row["level"])
        position_code = f"{rack}-{level}"
        if position_code in seen_codes:
            conflict_count += 1; continue
        seen_codes.add(position_code)
        location_id = int(row["location_id"])
        positions.append({"position_code": position_code, "location_id": str(location_id), "location_ref": row["location_ref"], "location_label": format_location_display(warehouse.warehouse_code, row["rack"], row["level"]), "has_stock": stock_by_location.get(location_id, 0) > 0})
    published_layout = serialize_layout(get_layout(warehouse.id, LAYOUT_STATUS_PUBLISHED))
    visual_layout = management_layout(_merge_visual_layout(published_layout, geometry, warehouse.warehouse_code))
    from SIERRA_LIFE.app.modules.warehouse_map.aisle_projection import attach_aisle_location_state
    visual_layout = attach_aisle_location_state(visual_layout, warehouse)
    is_mw = _norm(warehouse.warehouse_code) == MW_WAREHOUSE_CODE
    response = jsonify({"ok": True, "phase": 5, "warehouse_id": warehouse.id, "map_scope": warehouse.warehouse_code, "resolution": "ACTIVE_LOCATION_MASTER_DIRECT", "geometry": geometry, "positions": positions, "active_location_count": len(positions), "stock_location_count": sum(1 for row in positions if row["has_stock"]), "conflict_count": conflict_count, "layout_profile": visual_layout.get("layout_profile") or (MW_LAYOUT_PROFILE if is_mw else "generic-warehouse-v1"), "layout_source": "PUBLISHED" if published_layout else ("MW_SKETCH_REFERENCE" if is_mw else "GENERIC_LOCATION_STRUCTURE"), "layout_id": published_layout.get("id") if published_layout else None, "visual_layout": visual_layout})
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
    rows = list(db.session.execute(stock_search_statement(query, warehouse.id, limit=SEARCH_RESULT_LIMIT + 1)).mappings())
    truncated = len(rows) > SEARCH_RESULT_LIMIT; rows = rows[:SEARCH_RESULT_LIMIT]
    results = [{"location_id": str(row["location_id"]), "location_ref": row["location_ref"], "location_label": format_location_display(warehouse.warehouse_code, row["rack"], row["level"], location_kind=row["location_kind"], aisle_name=row["aisle_name"]), "rack": row["rack"], "level": row["level"], "position_code": (str(row["aisle_name"] or "") if row["location_kind"] == LOCATION_KIND_AISLE else f"{_norm(row['rack'])}-{_norm(row['level'])}"), "matching_qty": str(row["matching_qty"] or 0)} for row in rows]
    response = jsonify({"ok": True, "query": query, "results": results, "count": len(results), "truncated": truncated, "limit": SEARCH_RESULT_LIMIT})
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
    elif location.location_kind == LOCATION_KIND_PHYSICAL and _norm(location.rack) and _norm(location.level):
        position_code = f"{_norm(location.rack)}-{_norm(location.level)}"
    else:
        abort(404)
    page = max(1, request.args.get("page", 1, type=int) or 1)
    preview_query = str(request.args.get("preview_q") or "").strip()[:120]
    view = request.args.get("view", "")
    stmt = stock_details_statement(location.id, preview_query, physical=view in {"items", "batches"})
    if view == "batches":
        raw_id = request.args.get("item_id", "")
        if not raw_id.isascii() or not raw_id.isdecimal() or not 0 < int(raw_id) <= 9223372036854775807:
            abort(400, description="Choose a valid item at this location.")
        from SIERRA_LIFE.app.modules.items.models import Item
        stmt = stmt.where(Item.id == int(raw_id))
    detail_rows = stmt.order_by(None).subquery("warehouse_map_location_detail_rows")
    stats = db.session.execute(select(func.count().label("row_count"),
        func.count(func.distinct(detail_rows.c.item_id)).label("item_count"),
        func.count(func.distinct(detail_rows.c.unit_key)).label("unit_count"),
        func.max(detail_rows.c.stock_uom).label("stock_uom"),
        func.coalesce(func.sum(detail_rows.c.remaining_qty), 0).label("total_qty")).select_from(detail_rows)).one()
    mixed = stats.unit_count > 1
    stock_unit = None if mixed else stats.stock_uom or "pcs"
    # A location may hold different stock units. Show no mixed quantity sum.
    total_qty = None if mixed else str(stats.total_qty or 0)
    if view == "items":
        # One row per actual Item PK. Names and batch strings are not identities.
        total = int(stats.item_count or 0)
        pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(page, pages)
        grouped = (select(detail_rows.c.item_id, detail_rows.c.item_name,
                              func.max(detail_rows.c.item_code).label("item_code"),
                              func.max(detail_rows.c.stock_uom).label("stock_uom"),
                              func.count(func.distinct(detail_rows.c.unit_key)).label("unit_count"),
                              func.sum(detail_rows.c.remaining_qty).label("total_qty"))
            .group_by(detail_rows.c.item_id, detail_rows.c.item_name)
            .order_by(detail_rows.c.item_name, detail_rows.c.item_id))
        rows = db.session.execute(grouped.limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE))
        return jsonify(ok=True, view="items", location={"id": str(location.id)},
            status="STOCK_EXISTS" if stats.total_qty > 0 else "EMPTY",
            total_qty=total_qty, stock_uom=stock_unit, mixed_units=mixed, item_count=total, total_rows=total,
            page=page, pages=pages, page_size=PAGE_SIZE,
            rows=[{"item_id": str(row.item_id), "item_name": row.item_name, "item_code": row.item_code,
                   "stock_uom": row.stock_uom, "mixed_units": row.unit_count > 1,
                   "remaining_qty": str(row.total_qty)} for row in rows])
    total = int(stats.row_count or 0)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE); page = min(page, pages)
    rows = list(db.session.execute(stmt.limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)).mappings())
    can_relocate = bool(module_permissions(current_user, "inventory").edit)
    from ..flow.common import can
    material_edit = can_relocate and can("materials", True)
    def project(row):
        raw = row["raw_lot_id"] is not None
        return {
            "inventory_allocation_id": str(row["inventory_allocation_id"]),
            "inventory_receipt_id": str(row["inventory_receipt_id"]),
            "inventory_ref": row["inventory_ref"], "item_id": str(row["item_id"]),
            "item_code": row["item_code"], "nupco_code": row["nupco_code"], "item_name": row["item_name"],
            "product_image_url": (url_for("items.product_image_file", image_key=image_key(row["product_image_path"]))
                                  if image_key(row["product_image_path"]) else None),
            "batch": row["batch"], "stock_uom": row["stock_uom"], "raw_lot": raw,
            "can_relocate": material_edit if raw else can_relocate,
            **{k: str(row[k] or 0) if raw else int(row[k] or 0) for k in
               ("remaining_qty", "booking_allocated_qty", "on_hold_qty", "warehouse_held_qty", "available_qty")},
            "mfg_date": format_business_date(row["mfg_date"]), "exp_date": format_business_date(row["exp_date"]),
            "mfg_iso": row["mfg_date"].isoformat() if row["mfg_date"] else None,
            "exp_iso": row["exp_date"].isoformat() if row["exp_date"] else None,
            "allocation_id_exact": str(row["inventory_allocation_id"]),
            "receipt_id_exact": str(row["inventory_receipt_id"]), "po_ref": row["po_ref"],
        }
    return jsonify(ok=True, position={"position_code": position_code},
        location={"id": str(location.id), "location_ref": location.location_ref,
                  "label": _combined_location_label(location), "active": True},
        status="STOCK_EXISTS" if stats.total_qty > 0 else "EMPTY",
        total_qty=total_qty, stock_uom=stock_unit, mixed_units=mixed,
        page=page, pages=pages, page_size=PAGE_SIZE, total_rows=total, can_relocate=can_relocate,
        rows=[project(row) for row in rows])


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
    occupied = {int(row.location_id) for row in db.session.execute(direct_location_stock_statement(location_ids)) if (row.remaining_qty or 0) > 0}
    active_ids = location_ids
    return jsonify({
        "ok": True,
        "warehouse_id": int(warehouse.id),
        "free_location_ids": [str(value) for value in active_ids if value not in occupied],
        "occupied_location_ids": [str(value) for value in sorted(occupied)],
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
            "message": f"{result['quantity']} {result.get('stock_uom','pcs')} relocated from {result['source_location']} to {result['destination_location']}.",
            "relocation": result,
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
    from SIERRA_LIFE.app.modules.warehouse_map.areas import area_page
    response = jsonify(area_page(kind, warehouse.id, str(request.args.get("q") or "").strip()[:120], request.args.get("page", 1, type=int)))
    response.headers["Cache-Control"] = "no-store"
    return response


@bp.get("/areas/summary")
@warehouse_map_view_required
def area_summary_api():
    warehouse = _area_warehouse()
    from SIERRA_LIFE.app.modules.warehouse_map.areas import area_statement, summary_statement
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
