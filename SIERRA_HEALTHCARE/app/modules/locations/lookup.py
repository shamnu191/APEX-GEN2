"""Paged, read-only destination discovery for existing canonical Locations.

Receipts do not need Inventory to exist to find a destination. Inventory and
Pending Placement add current occupancy from the unchanged balance projection.
All writes remain in the existing, lock-protected stock services.
"""
from __future__ import annotations
from sqlalchemy import select, func, case
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_AISLE
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.locations.selection import (destination_location_clause,
    location_search_clause, location_search_order, exact_location_clause,
    is_exact_location_match, aisle_ineligibility_reason)

PAGE_SIZE = 10


def _diagnostic(warehouse, query, *, source_location_id=None, free_only=False):
    """Bounded, same-warehouse explanation; never reveals other Warehouses."""
    if not query:
        return "No eligible Locations match the current Warehouse and filters."
    candidates = db.session.execute(select(Location).where(
        Location.warehouse_id == warehouse.id,
        exact_location_clause(query, warehouse.warehouse_code),
    ).order_by(Location.id).limit(PAGE_SIZE)).scalars().all()
    if len(candidates) != 1:
        return "No eligible Locations match. Try the saved Location name or LOC reference."
    location = candidates[0]
    if not location.is_active:
        return "This Location exists but is inactive."
    if source_location_id and int(location.id) == int(source_location_id):
        return "Select a different destination Location."
    if location.location_kind == LOCATION_KIND_AISLE:
        reason = aisle_ineligibility_reason(location)
        if reason:
            return reason
    if free_only:
        return "This Location is occupied. Clear Free Locations Only to include occupied eligible destinations."
    return "This Location does not satisfy this workflow's destination rules."


def location_lookup_page(warehouse, *, query="", page=1, receipt=False,
                         relocation=False, source_location_id=None, free_only=False):
    """No side effects, no Location creation, no stock/eligibility updates."""
    query = str(query or "").strip()[:512]
    try:
        page = max(1, int(page or 1))
    except (TypeError, ValueError):
        page = 1
    # A relocation destination may already contain other Items/Batches.
    free_only = bool(free_only and not relocation)
    filters = [destination_location_clause(warehouse, relocation=relocation, receipt=receipt)]
    search = location_search_clause(query, warehouse.warehouse_code)
    if search is not None:
        filters.append(search)
    if relocation and source_location_id:
        filters.append(Location.id != int(source_location_id))
    columns = [Location.id, Location.location_ref, Location.main_location,
               Location.rack, Location.level, Location.location_kind, Location.aisle_name,
               Location.aisle_purpose, Location.allocation_eligible]
    stmt = select(*columns)
    if not receipt:
        from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery, nonexpired_stock_predicate
        from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryStockRemoval, InventoryReceipt
        balance = inventory_location_balance_subquery("location_picker_balance")
        removed = select(InventoryStockRemoval.inventory_receipt_id).where(
            InventoryStockRemoval.inventory_receipt_id == balance.c.receipt_id).exists()
        eligible_ids = select(Location.id).where(*filters)
        quantities = (select(balance.c.location_id,
                            func.sum(case((nonexpired_stock_predicate(), balance.c.remaining_qty), else_=0)).label("current_qty"),
                            func.sum(balance.c.remaining_qty).label("physical_qty"))
                      .join(InventoryReceipt, InventoryReceipt.id == balance.c.receipt_id)
                      .where(~removed, balance.c.remaining_qty > 0,
                             balance.c.location_id.in_(eligible_ids))
                      .group_by(balance.c.location_id).subquery("location_picker_quantities"))
        current_qty = func.coalesce(quantities.c.current_qty, 0)
        stmt = stmt.add_columns(current_qty.label("current_qty")).outerjoin(
            quantities, quantities.c.location_id == Location.id)
        if free_only:
            filters.append(func.coalesce(quantities.c.physical_qty, 0) == 0)
    stmt = stmt.where(*filters)
    count_stmt = (select(func.count()).select_from(stmt.subquery()) if free_only
                  else select(func.count(Location.id)).where(*filters))
    total = int(db.session.execute(count_stmt).scalar_one())
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    rows = db.session.execute(stmt.order_by(*location_search_order(query, warehouse.warehouse_code))
                              .limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)).all()
    results = []
    exact_ids = []
    for row in rows:
        label = format_location_display(warehouse.warehouse_code, row.rack, row.level,
                                       location_kind=row.location_kind, aisle_name=row.aisle_name)
        entry = {"id": int(row.id), "warehouse_id": int(warehouse.id),
                 "warehouse_code": warehouse.warehouse_code, "location_ref": row.location_ref,
                 "main_location": row.main_location, "rack": row.rack, "level": row.level,
                 "location_kind": row.location_kind, "aisle_name": row.aisle_name,
                 "label": label, "storage_eligible": True,
                 "position_code": (str(row.aisle_name or "") if row.location_kind == LOCATION_KIND_AISLE
                                   else "-".join(str(p).strip() for p in (row.rack, row.level) if p)),
                 "current_qty": int(getattr(row, "current_qty", 0) or 0)}
        if row.location_kind == LOCATION_KIND_AISLE and not str(row.aisle_purpose or "").strip():
            entry["eligibility_note"] = "Existing explicit storage approval; purpose metadata is unset."
        results.append(entry)
        if is_exact_location_match(row, query, warehouse.warehouse_code):
            exact_ids.append(int(row.id))
    start = max(1, min(page - 4, pages - 9))
    return {"ok": True, "warehouse_id": int(warehouse.id), "relocation": bool(relocation),
            "free_only": free_only, "page": page, "pages": pages, "total": total,
            "limit": PAGE_SIZE, "has_prev": page > 1, "has_next": page < pages,
            "page_numbers": list(range(start, min(pages, start + 9) + 1)),
            # Exact matching never erases punctuation from a custom aisle name.
            "exact_match_id": exact_ids[0] if relocation and len(exact_ids) == 1 else None,
            "message": "" if results else _diagnostic(warehouse, query,
                source_location_id=source_location_id, free_only=free_only),
            "results": results}
