"""Pre-aggregated Holding balances. Never join raw reservation ledgers together."""
from ..transfer_out.stock_labels import FLAVOUR_ON, STOCK_NAME, STOCK_CODE, ItemFlavour
from sqlalchemy import case, func, select
from SIERRA_HEALTHCARE.app.extensions import db
from .models import (
    ACTIVE_STATUSES, WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line,
    WarehouseStockHoldingPosition as Position, WarehouseHoldingAction as Action,
    WarehouseHoldingActionLine as ActionLine,
)


def warehouse_held_by_allocation_subquery(name="warehouse_held_by_allocation", *,allocation_ids=None):
    # Reads only the recovered 0090 tables. This is the one canonical quantity
    # deducted by Inventory; release history is NOT subtracted again.
    from SIERRA_HEALTHCARE.app.modules.inventory.reservations import manual_reservations_statement
    rows = manual_reservations_statement(allocation_ids=allocation_ids).subquery(name+'_owners')
    # Keep the old internal alias for existing ledger consumers. It covers both
    # manual origins; user-facing Held Stock additionally includes Sales holds.
    return (select(rows.c.allocation_id,func.sum(rows.c.quantity).label('warehouse_held_qty'))
            .group_by(rows.c.allocation_id).subquery(name))


def line_balances_subquery(name="whh_line_balances", holding_id=None, *, holding_ids=None, include_celiac=False):
    scope = holding_ids if holding_ids is not None else ((int(holding_id),) if holding_id is not None else None)
    events = (select(ActionLine.holding_line_id.label("line_id"),
                     func.sum(case((Action.kind == "RELEASE", ActionLine.quantity), else_=0)).label("released"),
                     func.sum(case((Action.kind == "CANCEL", ActionLine.quantity), else_=0)).label("cancelled"))
              .join(Action, Action.id == ActionLine.action_id))
    if scope is not None:
        events = events.where(Action.holding_id.in_(scope))
    if include_celiac:
        from SIERRA_HEALTHCARE.app.modules.inventory.models import StockActivity
        events = events.outerjoin(StockActivity, StockActivity.id == ActionLine.movement_activity_id).add_columns(
            func.sum(case(((Action.kind == 'RELEASE') &
                (StockActivity.activity_metadata['movement_type'].astext == 'CELIAC_ACCEPTED_HOLDING'),
                ActionLine.quantity), else_=0)).label('used_qty'))
    events = events.group_by(ActionLine.holding_line_id).subquery(f"{name}_events")
    positions = select(Position.holding_line_id.label("line_id"), func.sum(Position.allocated_qty).label("qty"))
    if scope is not None:
        positions = positions.join(Line, Line.id == Position.holding_line_id).where(Line.holding_id.in_(scope))
    if include_celiac:
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac_preparation import active_celiac_claims_statement
        identities = None
        if scope is not None:
            identities = select(Position.id).join(Line, Line.id == Position.holding_line_id).where(Line.holding_id.in_(scope))
        claims = active_celiac_claims_statement(position_ids=identities).subquery(name + '_claims')
        positions = positions.outerjoin(claims, claims.c.holding_position_id == Position.id).add_columns(
            func.sum(func.coalesce(claims.c.quantity, 0)).label('pending_qty'))
    positions = positions.group_by(Position.holding_line_id).subquery(f"{name}_positions")
    released = func.coalesce(events.c.released, 0)
    recorded_cancelled = func.coalesce(events.c.cancelled, 0)
    # Original Version A cancellations predate normalized action history. Explain
    # that historic remainder without updating/backfilling any business row.
    cancelled = case(((Holding.status == "CANCELLED") & (recorded_cancelled == 0),
                      Line.held_qty - Line.transferred_qty - released), else_=recorded_cancelled)
    remaining = case((Holding.status.in_(ACTIVE_STATUSES), func.coalesce(positions.c.qty, 0)), else_=0)
    stmt = (select(Line.id.label("line_id"), Line.holding_id, Line.item_id,
                   Line.held_qty.label("original"), Line.transferred_qty.label("transferred"),
                   released.label("released"), cancelled.label("cancelled"), remaining.label("remaining"),
                   ((Holding.status == "CANCELLED") & (recorded_cancelled == 0)).label("legacy_cancellation"))
            .join(Holding, Holding.id == Line.holding_id)
            .outerjoin(events, events.c.line_id == Line.id)
            .outerjoin(positions, positions.c.line_id == Line.id))
    if scope is not None:
        stmt = stmt.where(Line.holding_id.in_(scope))
    if include_celiac:
        stmt = stmt.add_columns(func.coalesce(events.c.used_qty, 0).label('used_qty'),
            func.coalesce(positions.c.pending_qty, 0).label('pending_qty'))
    return stmt.subquery(name)


def holding_totals_subquery(name="whh_totals", *, holding_ids=None, include_celiac=False):
    lines = line_balances_subquery(f"{name}_lines", holding_ids=holding_ids, include_celiac=include_celiac)
    keys = ("original", "released", "transferred", "cancelled", "remaining") + (('used_qty', 'pending_qty') if include_celiac else ())
    totals = (select(lines.c.holding_id,
                     func.count(func.distinct(lines.c.item_id)).label("total_items"),
                     *[func.sum(lines.c[k]).label(k) for k in keys])
              .group_by(lines.c.holding_id).subquery(f"{name}_quantities"))
    c = totals.c
    status = case(
        ((c.remaining > 0) & (c.released > 0) & (c.transferred > 0), "PARTIALLY COMPLETED"),
        ((c.remaining > 0) & (c.released > 0), "PARTIALLY RELEASED"),
        ((c.remaining > 0) & (c.transferred > 0), "PARTIALLY TRANSFERRED"),
        (c.remaining > 0, "ACTIVE"), (c.cancelled > 0, "CANCELLED"),
        (c.transferred == c.original, "TRANSFERRED OUT"),
        (c.released == c.original, "RELEASED"), else_="COMPLETED",
    )
    return select(*c, status.label("effective_status")).subquery(name)


def current_line_balances(holding_id):
    sub = line_balances_subquery(holding_id=holding_id)
    return {int(r["line_id"]): dict(r) for r in db.session.execute(select(*sub.c)).mappings()}


def celiac_action_quantities_subquery(name="celiac_action_quantities", *, holding_ids=None, by_position=False):
    """Classify existing actions without changing the canonical Holding ledger.

    Accepted pool consumption is recorded as a RELEASE ownership conversion
    with an exact accepted Celiac movement. Ordinary logical releases have no
    such movement. A subsequent Transfer Out cannot add to this original use.
    """
    from SIERRA_HEALTHCARE.app.modules.inventory.models import StockActivity
    accepted = ((Action.kind == "RELEASE") &
                (StockActivity.activity_metadata['movement_type'].astext == 'CELIAC_ACCEPTED_HOLDING'))
    key = ActionLine.holding_position_id if by_position else ActionLine.holding_line_id
    stmt = (select(key.label("identity"),
        func.sum(case((accepted, ActionLine.quantity), else_=0)).label("used_qty"),
        func.sum(case((Action.kind == "RELEASE", ActionLine.quantity), else_=0)).label("all_released_qty"),
        func.sum(case((Action.kind == "CANCEL", ActionLine.quantity), else_=0)).label("cancelled_qty"))
        .join(Action, Action.id == ActionLine.action_id)
        .join(Holding, Holding.id == Action.holding_id)
        .outerjoin(StockActivity, StockActivity.id == ActionLine.movement_activity_id)
        .where(Holding.purpose == 'CELIAC'))
    if holding_ids is not None:
        stmt = stmt.where(Action.holding_id.in_(holding_ids))
    return stmt.group_by(key).subquery(name)


def celiac_quantity_columns(totals, activity):
    used, pending = func.coalesce(activity.c.used_qty, 0), func.coalesce(activity.c.pending_qty, 0)
    return {'held_qty': totals.c.original, 'used_qty': used, 'released_qty': totals.c.released - used,
        'cancelled_qty': totals.c.cancelled, 'remaining_qty': totals.c.remaining,
        'pending_qty': pending, 'available_qty': totals.c.remaining - pending}


def celiac_status_expression(quantities, fallback):
    """Presentation of the existing lifecycle; storage statuses remain unchanged."""
    from types import SimpleNamespace
    c = SimpleNamespace(**quantities) if isinstance(quantities, dict) else quantities.c
    return case((Holding.purpose != 'CELIAC', fallback),
        ((c.remaining_qty > 0) & (c.used_qty > 0), 'PARTIALLY USED'),
        ((c.remaining_qty > 0) & (c.released_qty > 0), 'PARTIALLY RELEASED'),
        (c.remaining_qty > 0, 'ACTIVE'), (c.cancelled_qty > 0, 'CANCELLED'),
        (c.used_qty == c.held_qty, 'FULLY USED'), (c.released_qty == c.held_qty, 'RELEASED'),
        else_='COMPLETED')


def celiac_status_label(quantities):
    """Validate the same read projection used by list, detail and export."""
    from .accounting import HoldingError
    values = {key: int(quantities.get(key) or 0) for key in
        ('held_qty', 'used_qty', 'released_qty', 'cancelled_qty', 'remaining_qty', 'pending_qty', 'available_qty')}
    if any(value < 0 for value in values.values()) or \
            values['held_qty'] != sum(values[key] for key in ('used_qty', 'released_qty', 'cancelled_qty', 'remaining_qty')) or \
            values['remaining_qty'] != values['pending_qty'] + values['available_qty']:
        raise HoldingError('Celiac Holding quantities do not reconcile. No changes were saved.')
    if values['remaining_qty']:
        return 'PARTIALLY USED' if values['used_qty'] else 'PARTIALLY RELEASED' if values['released_qty'] else 'ACTIVE'
    if values['cancelled_qty']:
        return 'CANCELLED'
    if values['used_qty'] == values['held_qty']:
        return 'FULLY USED'
    return 'RELEASED' if values['released_qty'] == values['held_qty'] else 'COMPLETED'


def reconciliation_history(holding_ids, *, item_id=None, session=None):
    """Real physical returns, kept separate from quantity-consuming actions."""
    from sqlalchemy.orm import aliased
    from SIERRA_HEALTHCARE.app.modules.inventory.models import StockActivity, InventoryReceipt
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.core.timezone import format_business_datetime
    if not holding_ids:
        return []
    session = session if session is not None else db.session
    origin = aliased(Location)
    destination = aliased(Location)
    stmt = (select(StockActivity, STOCK_CODE, InventoryReceipt.batch, origin, destination, User.username)
        .join(InventoryReceipt, InventoryReceipt.id == StockActivity.inventory_receipt_id)
        .outerjoin(ItemFlavour, FLAVOUR_ON)
        .join(Item, Item.id == StockActivity.item_id)
        .join(origin, origin.id == StockActivity.from_location_id)
        .join(destination, destination.id == StockActivity.to_location_id)
        .outerjoin(User, User.id == StockActivity.performed_by)
        .where(StockActivity.activity_metadata['movement_type'].astext == 'OPERATIONS_HOLDING_RECONCILE',
               StockActivity.activity_metadata['holding_id'].astext.in_([str(i) for i in holding_ids]))
        .order_by(StockActivity.created_at, StockActivity.id))
    if item_id is not None:
        stmt = stmt.where(StockActivity.item_id == item_id)
    return [{'holding_id': int(m.activity_metadata['holding_id']),
             'action_id': int(m.activity_metadata['holding_action_id']),
             'line_id': str(m.activity_metadata['holding_line_id']),
             'item': code, 'batch': batch, 'location': old.display_name+' → '+new.display_name,
             'quantity': int(m.internal_quantity), 'before': int(m.internal_quantity), 'after': int(m.internal_quantity),
             'action': 'RECONCILE', 'reason': m.reason+' · Movement '+m.activity_ref,
             'creator': actor or 'Actor not recorded', 'date': format_business_datetime(m.created_at)}
            for m,code,batch,old,new,actor in session.execute(stmt)]
