"""Canonical eligibility with the physical Holding source-location policy."""
from sqlalchemy import and_, func, or_, select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.locations.selection import approved_aisle_clause
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.transfer_out.queries import _active_source_statement


def eligible_sources(warehouse_id=None, item_ids=None, *, exclude_booking_ids=()):
    physical = and_(Location.location_kind == "PHYSICAL", Location.is_system.is_(False),
        or_(Warehouse.is_rack_based.is_(False), and_(Location.rack.is_not(None), Location.rack != "",
                                                     Location.level.is_not(None), Location.level != "")))
    stmt = _active_source_statement(today=business_today(), exclude_booking_ids=exclude_booking_ids, item_ids=item_ids).add_columns(Location.warehouse_id).where(
        Warehouse.id.is_not(None), Warehouse.is_active.is_(True), or_(physical, approved_aisle_clause()))
    if warehouse_id is not None:
        stmt = stmt.where(Location.warehouse_id == warehouse_id)
    if item_ids is not None:
        stmt = stmt.where(Item.id.in_(item_ids))
    return stmt


def source_order(c):
    # Same FEFO tie order as the existing Auto Allocation planner and Warehouse batch selector.
    return (c.exp_date.asc(), c.batch.asc(), c.inventory_id.asc(), c.allocation_id.asc())


def item_statement(q="", warehouse_id=None, item_id=None):
    sources = eligible_sources(warehouse_id, (item_id,) if item_id else None).subquery("osh_item_sources")
    available = select(sources.c.item_id, func.sum(sources.c.available_qty).label("available_qty")).group_by(sources.c.item_id).subquery()
    stmt = select(Item.id.label("item_id"), Item.item_name, Item.item_code, Item.nupco_code, Item.nupco_shared_code, Item.item_type, Item.stock_uom,
                  func.coalesce(available.c.available_qty, 0).label("available_qty")).outerjoin(
                  available, available.c.item_id == Item.id).where(Item.is_active.is_(True))
    if item_id:
        stmt = stmt.where(Item.id == item_id)
    if q:
        pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(or_(*(c.ilike(pattern, escape="\\") for c in (Item.item_name, Item.item_code, Item.nupco_code,Item.nupco_shared_code))))
    return stmt.order_by(Item.item_name, Item.item_code, Item.id)


def source_rows(warehouse_id, item_ids, *, exclude_booking_ids=()):
    active = eligible_sources(warehouse_id, item_ids, exclude_booking_ids=exclude_booking_ids).subquery("osh_fefo_sources")
    return list(db.session.execute(select(active).order_by(*source_order(active.c))).mappings())


def lock_fefo_sources(warehouse_id, item_ids, allocation_ids):
    # Take the SAME receipt-root locks, in the SAME ID order, as Warehouse,
    # Booking and Transfer Out. Earlier candidates are locked as well.
    from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import lock_inventory_receipts
    active = eligible_sources(warehouse_id, item_ids).subquery("osh_lock_candidates")
    ids = set(db.session.scalars(select(active.c.inventory_id).distinct()))
    ids.update(db.session.scalars(select(InventoryReceiptLocation.receipt_id).where(
        InventoryReceiptLocation.id.in_(allocation_ids))))
    lock_inventory_receipts(ids)


def serialize_source(row):
    result = {k: (str(v) if k.endswith("_id") or k.endswith("_qty") or k == "quantity"
                  else v.isoformat() if k in ("exp_date", "mfg_date") and v else v)
              for k, v in row.items() if k != "supplier_email"}
    result["location"] = format_location_display(row["warehouse_code"], row["rack"], row["level"],
        location_kind=row["location_kind"], aisle_name=row.get("aisle_name"))
    result["uom"] = {"H87":"PCS"}.get(row.get("source_unit"), row.get("source_unit") or "units")
    return result


def matching_source_rows(warehouse_id, item_ids, *, exclude_booking_ids=(), actor=None, allocation_ids=None):
    # One physical read. Project back to the requested commercial identity for
    # the existing FEFO draft protocol, never for stock posting or deduction.
    from ..items.stock_match import resolve
    from ..transfer_out.queries import product_source_scope
    from collections import defaultdict
    requested = defaultdict(list)
    for key, ids in resolve(item_ids).items():
        for physical in ids:
            requested[physical].append(key)
    if not requested:
        return []
    stmt = eligible_sources(warehouse_id, sorted(requested), exclude_booking_ids=exclude_booking_ids)
    stmt = product_source_scope(stmt, actor).add_columns(Item.stock_uom.label('source_unit'))
    if allocation_ids is not None:
        stmt = stmt.where(stmt.selected_columns.allocation_id.in_(allocation_ids))
    active = stmt.subquery('matched_fefo_sources')
    values = db.session.execute(select(active).order_by(*source_order(active.c))).mappings()
    return [dict(row, item_id=target, source_item_id=row['item_id'])
            for row in values for target in requested[row['item_id']]]


def lock_matching_sources(warehouse_id, item_ids, allocation_ids):
    from ..items.stock_match import expand
    lock_fefo_sources(warehouse_id, sorted(expand(item_ids, lock=True)), allocation_ids)
