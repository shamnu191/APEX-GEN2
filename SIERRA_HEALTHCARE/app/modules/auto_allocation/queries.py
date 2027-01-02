"""Authorized, SQL-filtered selection using the existing quantity/stock sources."""
from __future__ import annotations
from datetime import date
from sqlalchemy import Numeric, cast, func, or_, select, exists
from sqlalchemy.orm import joinedload, with_expression
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate, delivery_cost_operations_line_predicate
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.booking_queries import _bookable_line_base, _bookable_remaining_expression
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope
from SIERRA_HEALTHCARE.app.modules.operations.line_ordering import po_line_ordering
from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
from SIERRA_HEALTHCARE.app.modules.transfer_out.queries import _active_source_statement
from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac import ordinary_po_predicate
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from .rules import PAGE_SIZE, filters, minimum_coverage
from .exclusions import active_predicate


def due_order():
    return (OperationsOrderLine.schedule_date.asc().nullslast(), OperationsOrder.po_date.asc().nullslast(),
            OperationsOrder.external_po_number.asc(), *po_line_ordering())


def apply_filters(stmt, state):
    if state["q"]:
        pattern = "%" + state["q"].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        stmt = stmt.where(or_(*(column.ilike(pattern, escape="\\") for column in (
            OperationsOrder.external_po_number, OperationsOrderLine.line_number, Item.item_name,
            Item.item_code, Item.nupco_code, OperationsOrderLine.hospital, OperationsOrderLine.area))))
    if state["po_type_id"]:
        stmt = stmt.where(OperationsOrderLine.po_type_id == int(state["po_type_id"]))
    if state["item_type_id"]:
        stmt = stmt.where(Item.item_type_id == int(state["item_type_id"]))
    if state["area"]:
        stmt = stmt.where(OperationsOrderLine.area == state["area"])
    mode = state["date_mode"]
    if mode != "all":
        value = date.fromisoformat(state["date_from"])
        if mode == "before":
            stmt = stmt.where(OperationsOrderLine.schedule_date < value)
        elif mode == "after":
            stmt = stmt.where(OperationsOrderLine.schedule_date > value)
        else:
            stmt = stmt.where(OperationsOrderLine.schedule_date.between(value, date.fromisoformat(state["date_to"])))
    return stmt


def selection_statement(user, context):
    state = filters(context)
    order, line, item = (model.__table__ for model in (OperationsOrder, OperationsOrderLine, Item))
    candidates = apply_operations_scope(
        select(line.c.id.label('line_id'), line.c.item_id).select_from(line)
        .join(order, order.c.id == line.c.operations_order_id)
        .join(item, item.c.id == line.c.item_id)
        .where(line.c.is_active.is_(True), line.c.is_cancelled.is_(False),
               order.c.is_closed.is_(False), order.c.po_status == 'Active',
               ~active_predicate(order.c.id, line.c.id), item.c.is_active.is_(True),
               item_cost_visibility_predicate(user, item.c)), user)
    # Qualify authorized line IDs before canonical quantity joins. Otherwise
    # PostgreSQL can compare the full Sales register against DOE totals before
    # applying a selective PO/item search. This changes only query execution;
    # the existing bookable formulas and all final eligibility checks stay below.
    # Explicit distinct names also keep these two generative materialized
    # CTEs separate when a combined application reuses anonymous object IDs.
    candidate_lines = apply_filters(candidates, state).cte('auto_candidate_lines').prefix_with('MATERIALIZED')
    candidate_items = (select(candidate_lines.c.item_id).distinct()
        .cte('auto_candidate_items').prefix_with('MATERIALIZED'))
    available = available_by_item_statement(item_id_query=select(candidate_items.c.item_id), user=user).subquery("auto_eligible_available")
    stmt = (_bookable_line_base().join(candidate_lines, candidate_lines.c.line_id == OperationsOrderLine.id)
        .join(available, available.c.item_id == OperationsOrderLine.item_id))
    stmt = apply_operations_scope(stmt, user).where(
        Item.is_active.is_(True), item_cost_visibility_predicate(user),
        ~active_predicate(OperationsOrder.id, OperationsOrderLine.id), ~delivery_cost_operations_line_predicate(), ordinary_po_predicate(),
        OperationsOrderLine.line_type == "NORMAL",
        func.length(func.btrim(func.coalesce(OperationsOrderLine.area, ""))) > 0,
        func.length(func.btrim(func.coalesce(OperationsOrderLine.type, ""))) > 0,
        # Numeric multiplication avoids signed BIGINT overflow at high quantities.
        (cast(available.c.available_qty, Numeric) * 100 >= cast(_bookable_remaining_expression(), Numeric) * minimum_coverage(state["minimum_coverage"]))
        if state["minimum_coverage"] is not None else available.c.available_qty > 0,
    ).add_columns(
        _bookable_remaining_expression().label("aa_remaining_qty"),
        available.c.available_qty.label("aa_available_qty"),
    ).options(
        with_expression(OperationsOrderLine.stock_availability_qty, available.c.available_qty),
        joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item),
    )
    return stmt.order_by(*due_order())


def selection_page(user, context, page=1):
    stmt = selection_statement(user, context)
    total = int(db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(int(page), 1), pages)
    # Scalar result columns are immutable query results. Do not serialize
    # query_expression attributes, which expire on flush/refresh/commit.
    records = db.session.execute(stmt.limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)).unique().all()
    rows = [{"line": record[0], "remaining": record.aa_remaining_qty,
             "available": record.aa_available_qty} for record in records]
    return rows, {"page": page, "pages": pages, "total": total, "per_page": PAGE_SIZE}


def authorized_lines(user, ids):
    if not ids:
        return []
    stmt = (select(OperationsOrderLine)
            .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
            .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
            .where(OperationsOrderLine.id.in_(ids), item_cost_visibility_predicate(user))
            .options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item),
                     joinedload(OperationsOrderLine.po_type))
            .execution_options(populate_existing=True))
    return list(db.session.execute(apply_operations_scope(stmt, user)).unique().scalars())


def source_rows(item_ids, *, maximum=None, lock=False, user=None):
    if not item_ids:
        return []
    from ..inventory.product_scope import viewer
    from ..transfer_out.queries import product_source_scope
    from ..items.stock_match import pairs, resolve
    from apex_runtime.sql_cte import materialized_cte
    keys = sorted({int(i) for i in item_ids})
    # Aggregate authorized candidate IDs once before joining positions. The
    # balance query receives those same IDs and never multiplies quantities.
    candidates = pairs(keys)
    if lock:
        members = resolve(keys, lock=True)
        candidates = candidates.where(candidates.selected_columns.source_id.in_(set().union(*members.values())))
    links = candidates.subquery()
    eligible = materialized_cte(select(links.c.source_id, func.array_agg(links.c.item_id).label("owners"))
        .group_by(links.c.source_id).cte())
    stmt = product_source_scope(_active_source_statement(today=business_today(),
        item_ids=select(eligible.c.source_id)), viewer(user)).join(
        eligible, eligible.c.source_id == InventoryReceipt.item_id).add_columns(
        Location.warehouse_id.label("warehouse_id"), Item.stock_uom.label("source_unit"), eligible.c.owners)
    if maximum is not None:
        stmt = stmt.limit(maximum + 1)
    rows = []
    for row in db.session.execute(stmt).mappings():
        values = dict(row)
        owners = [str(i) for i in sorted(values.pop('owners'))]
        rows.append(dict(values, eligible_item_ids=owners, stock_pool_id=owners[0]))
    if maximum is not None and len(rows) > maximum:
        from .rules import AllocationError
        raise AllocationError("Too many eligible stock positions. Narrow the planning scope; no truncated plan was used.")
    return rows


def diagnostic_lines(user, context, page=1):
    """Bounded authorized search, including rejected lines; never bookable output."""
    state = filters(context)
    if not state["q"]:
        return [], {"page": 1, "pages": 1, "total": 0, "per_page": PAGE_SIZE}
    stmt = (select(OperationsOrderLine)
            .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
            .outerjoin(Item, Item.id == OperationsOrderLine.item_id)
            .where(item_cost_visibility_predicate(user), ~delivery_cost_operations_line_predicate())
            .options(joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item),
                     joinedload(OperationsOrderLine.po_type)))
    stmt = apply_filters(apply_operations_scope(stmt, user), state)
    total = int(db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(1, int(page)), pages)
    rows = list(db.session.execute(stmt.order_by(*due_order()).limit(PAGE_SIZE)
                .offset((page - 1) * PAGE_SIZE)).unique().scalars())
    return rows, {"page": page, "pages": pages, "total": total, "per_page": PAGE_SIZE}


def stock_explanations(item_ids):
    """Canonical position balances, not another stock/booking calculation.

    Current physical and available balances are from Inventory's shared source.
    Auto-eligible stock adds the unchanged picker expiry/location restrictions.
    One grouped query for the bounded set of authorized Items, never N+1.
    """
    if not item_ids:
        return {}
    from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryStockRemoval, STOCK_ISSUE_ACTIVE
    from SIERRA_HEALTHCARE.app.modules.inventory.sfda import SFDA_CLEARED
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
    from ..items.stock_match import pairs, receipt_compatible
    from ..inventory.product_scope import warehouse_scope, item_scope
    from apex_runtime.sql_cte import materialized_cte
    link = materialized_cte(pairs(sorted(set(item_ids))).cte())
    balance = inventory_location_balance_subquery("aa_diagnostic_positions", item_ids=select(link.c.source_id))
    removed = exists(select(InventoryStockRemoval.id).where(
        InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id))
    stmt = (select(link.c.item_id,
            func.coalesce(func.sum(balance.c.remaining_qty), 0).label("physical_qty"),
            func.coalesce(func.sum(balance.c.available_qty), 0).label("canonical_available_qty"),
            func.coalesce(func.sum(balance.c.booking_allocated_qty), 0).label("booked_qty"),
            func.coalesce(func.sum(balance.c.on_hold_qty), 0).label("on_hold_qty"),
            func.coalesce(func.sum(balance.c.warehouse_held_qty), 0).label("warehouse_held_qty"),
            func.bool_or(InventoryReceipt.exp_date < business_today()).label("expired"),
            func.bool_or(InventoryReceipt.exp_date.is_(None)).label("missing_expiry"),
            func.bool_or(InventoryReceipt.sfda_status != SFDA_CLEARED).label("sfda_pending"),
            func.bool_or(InventoryReceipt.stock_issue_status == STOCK_ISSUE_ACTIVE).label("stock_issue"),
            func.bool_or(or_(Location.is_active.is_(False), Warehouse.is_active.is_(False))).label("inactive_location"),
            func.bool_or(balance.c.allocation_id.is_(None)).label("unplaced_receipt"))
        .select_from(InventoryReceipt)
        .outerjoin(balance, balance.c.receipt_id == InventoryReceipt.id)
        .outerjoin(Location, Location.id == balance.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .join(link,link.c.source_id==InventoryReceipt.item_id)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .where(~removed,warehouse_scope(), item_scope(), receipt_compatible(InventoryReceipt,Item))
        .group_by(link.c.item_id))
    return {int(row["item_id"]): dict(row) for row in db.session.execute(stmt).mappings()}


def selection_candidates(user, context, *, limit=20000):
    """Bounded complete candidate scope, NOT a results page.

    The existing SQL eligibility is only an upstream impossibility filter. The
    global planner reconciles the shared picker stock before result pagination.
    A scope larger than the bound fails explicitly; it is never truncated into
    an apparently complete plan.
    """
    from .rules import AllocationError
    records = db.session.execute(selection_statement(user, context)
        .execution_options(populate_existing=True).limit(limit + 1)).unique().all()
    if len(records) > limit:
        raise AllocationError(f"More than {limit:,} candidate PO lines match. Narrow Search, Area, Type or Schedule Date; no partial allocation plan was displayed.")
    return [{"line": record[0], "remaining": record.aa_remaining_qty,
             "available": record.aa_available_qty} for record in records]
