from __future__ import annotations

from apex_runtime.sql_cte import materialized_cte

from collections.abc import Iterable

from sqlalchemy import BigInteger, case, cast, false, func, literal, or_, select, union_all

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, InventoryStockRemoval, StockActivity, STOCK_ISSUE_ACTIVE
from SIERRA_HEALTHCARE.app.modules.inventory.sfda import SFDA_CLEARED
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import (
    TransferOut,
    TransferOutLine,
    TransferOutReturn,
    TransferOutReturnLine,
    TransferOutReturnLocation,
)
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse


def confirmed_transfer_qty_by_allocation_subquery(name: str = "confirmed_transfer_qty_by_allocation", *, allocation_ids=None):
    """Gross confirmed outgoing quantity for each exact Inventory allocation source."""
    return (
        select(
            TransferOutLine.inventory_receipt_location_id.label("allocation_id"),
            func.sum(TransferOutLine.quantity).label("transferred_out_qty"),
        )
        .select_from(TransferOutLine)
        .join(TransferOut, TransferOut.id == TransferOutLine.transfer_out_id)
        .where(TransferOut.status == "Confirmed",
               TransferOutLine.inventory_receipt_location_id.in_(allocation_ids) if allocation_ids is not None else True)
        .group_by(TransferOutLine.inventory_receipt_location_id)
        .subquery(name)
    )


def confirmed_return_qty_by_allocation_subquery(name: str = "confirmed_return_qty_by_allocation", *, allocation_ids=None):
    """Confirmed stock returned INTO each exact Inventory allocation/location source."""
    return (
        select(
            TransferOutReturnLocation.inventory_receipt_location_id.label("allocation_id"),
            func.sum(TransferOutReturnLocation.quantity).label("returned_qty"),
        )
        .select_from(TransferOutReturnLocation)
        .join(TransferOutReturnLine, TransferOutReturnLine.id == TransferOutReturnLocation.return_line_id)
        .join(TransferOutReturn, TransferOutReturn.id == TransferOutReturnLine.return_id)
        .where(TransferOutReturn.status == "Confirmed",
               TransferOutReturnLocation.inventory_receipt_location_id.in_(allocation_ids) if allocation_ids is not None else True)
        .group_by(TransferOutReturnLocation.inventory_receipt_location_id)
        .subquery(name)
    )


def confirmed_return_qty_by_transfer_line_subquery(name: str = "confirmed_return_qty_by_transfer_line"):
    """Cumulative confirmed return against each exact original Transfer Out line."""
    return (
        select(
            TransferOutReturnLine.transfer_out_line_id.label("transfer_out_line_id"),
            func.sum(TransferOutReturnLine.return_qty).label("returned_qty"),
        )
        .select_from(TransferOutReturnLine)
        .join(TransferOutReturn, TransferOutReturn.id == TransferOutReturnLine.return_id)
        .where(TransferOutReturn.status == "Confirmed")
        .group_by(TransferOutReturnLine.transfer_out_line_id)
        .subquery(name)
    )




def active_operations_allocated_qty_by_source_subquery(name: str = "active_operations_allocated_qty_by_source", *, exclude_offer_id=None, exclude_booking_ids=(), allocation_ids=None):
    """Canonical operational holds by exact Inventory location source.

    Booking Batch Allocation and Delivery Request Warehouse proposals remain
    normalized in their existing tables. This aggregate exposes each component
    for Inventory explanation while subtracting their combined total exactly once.
    """
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBatchAllocation, OperationsBatchAllocationLine
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
        DeliveryRequestOffer, DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine,
        OFFER_ACTIVE_ALLOCATION_STATUSES, active_offer_stock_predicate,
    )

    # Keep each source as a real SELECT so the canonical combined hold stream is
    # explicit: Booking allocations + Delivery Request proposal holds.  We also
    # materialize each SELECT separately below so Inventory can explain the two
    # components without inventing another allocation/hold store.
    from .booked_positions import booking_positions_statement, direct_positions_statement
    positions = booking_positions_statement(allocation_ids=allocation_ids).subquery(name+'_booked_positions')
    booking_holds = (select(positions.c.allocation_id,positions.c.quantity.label('booking_qty'),
                           literal(0).label('hold_qty'),literal(0).label('direct_qty'))
        .where(positions.c.booking_id.notin_(tuple(exclude_booking_ids)) if exclude_booking_ids else True)
    )
    from .reservations import sales_reservations_statement
    response_positions = sales_reservations_statement(allocation_ids=allocation_ids).subquery(name+'_response_owners')
    delivery_request_holds = (select(response_positions.c.allocation_id,
        literal(0).label('booking_qty'),response_positions.c.quantity.label('hold_qty'),literal(0).label('direct_qty'))
        .where(response_positions.c.owner_id != int(exclude_offer_id) if exclude_offer_id is not None else True)
    )
    direct_positions = direct_positions_statement(allocation_ids=allocation_ids).subquery(name+'_direct_positions')
    direct_holds = select(direct_positions.c.allocation_id,literal(0).label('booking_qty'),
                          literal(0).label('hold_qty'),direct_positions.c.quantity.label('direct_qty'))
    # Each canonical reservation stream is evaluated once. Conditional source
    # columns retain independent Booked / Sales Hold / Direct explanations.
    combined_holds = union_all(booking_holds, delivery_request_holds, direct_holds).subquery(f"{name}_combined")
    booking_qty = func.sum(combined_holds.c.booking_qty)
    on_hold_qty = func.sum(combined_holds.c.hold_qty)
    direct_qty = func.sum(combined_holds.c.direct_qty)
    return (
        select(
            combined_holds.c.allocation_id.label("allocation_id"),
            booking_qty.label("booking_allocated_qty"),
            on_hold_qty.label("on_hold_qty"),
            direct_qty.label("direct_allocated_qty"),
            (booking_qty + on_hold_qty + direct_qty).label("allocated_qty"),
        )
        .group_by(combined_holds.c.allocation_id)
        .subquery(name)
    )


def active_warehouse_held_qty_by_source_subquery(name="active_warehouse_held_qty_by_source", *, allocation_ids=None):
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.queries import warehouse_held_by_allocation_subquery
    return warehouse_held_by_allocation_subquery(name, allocation_ids=allocation_ids)


def internal_movement_quantity_subquery(*, outgoing, name, allocation_ids=None):
    column = StockActivity.from_inventory_allocation_id if outgoing else StockActivity.to_inventory_allocation_id
    return (select(column.label("allocation_id"), func.sum(StockActivity.internal_quantity).label("quantity"))
            .where(StockActivity.internal_quantity.is_not(None),
                   column.in_(allocation_ids) if allocation_ids is not None else True)
            .group_by(column).subquery(name))


def inventory_location_balance_subquery(name: str = "inventory_location_balance", *, exclude_offer_id=None, as_of=None, exclude_booking_ids=(), receipt_ids=None, item_ids=None, allocation_ids=None, include_reservations=True, current_only=False):
    """Standard displays use verified positions. Mutation and exclusion paths use live ledgers."""
    from apex_runtime.stock_projection import projected_balance, read_enabled
    scope = dict(receipt_ids=receipt_ids, item_ids=item_ids, allocation_ids=allocation_ids,
                 include_reservations=include_reservations, current_only=current_only)
    if read_enabled() and exclude_offer_id is None and as_of is None and not exclude_booking_ids:
        rows = projected_balance(name + '_physical', life=False, **scope)
    else:
        rows = _ledger_location_balance_subquery(name + '_physical', **scope, exclude_offer_id=exclude_offer_id,
                                                as_of=as_of, exclude_booking_ids=exclude_booking_ids)
    return classified_positions(name, rows, current_only=current_only, allocation_ids=allocation_ids,
                                receipt_ids=receipt_ids, item_ids=item_ids, include_reservations=include_reservations)


def classified_positions(name, rows, *, current_only=False, allocation_ids=None, receipt_ids=None,
                                include_reservations=True, item_ids=None):
    # A projection stores only the underlying ledger. Apply this live overlay once
    # to both warm and cold reads. It cannot be stale after a classification.
    from ..hospital_return.models import ExpiryPortion as Portion
    grouped = select(Portion.position_id, func.sum(Portion.pending_qty).label('pending')).where(
        Portion.pending_qty > 0)
    if isinstance(allocation_ids,(list,set,tuple)):
        grouped = grouped.where(Portion.position_id.in_(allocation_ids))
    elif isinstance(receipt_ids,(list,set,tuple)):
        grouped = grouped.where(Portion.receipt_id.in_(receipt_ids))
    blocked = grouped.group_by(Portion.position_id).subquery()
    pending = func.coalesce(blocked.c.pending,0)
    # Neither marking nor releasing goods modifies the physical ledger. Read
    # exact open shelf balances on top of both live and verified positions.
    from ..damage_samples.models import ShelfPosition as Shelf
    held = select(Shelf.position_id,
        func.sum(Shelf.remaining_qty).filter(Shelf.kind=='DAMAGE').label('damaged'),
        func.sum(Shelf.remaining_qty).filter(Shelf.kind=='SAMPLES').label('samples')
    ).where(Shelf.remaining_qty>0)
    if isinstance(allocation_ids,(list,set,tuple)):
        held = held.where(Shelf.position_id.in_(allocation_ids))
    elif isinstance(receipt_ids,(list,set,tuple)):
        held = held.where(Shelf.position_id.in_(select(InventoryReceiptLocation.id).where(
            InventoryReceiptLocation.receipt_id.in_(receipt_ids))))
    elif isinstance(item_ids,(list,set,tuple)):
        held = held.where(Shelf.position_id.in_(select(InventoryReceiptLocation.id)
            .join(InventoryReceipt,InventoryReceipt.id==InventoryReceiptLocation.receipt_id)
            .where(InventoryReceipt.item_id.in_(item_ids))))
    shelf = held.group_by(Shelf.position_id).subquery()
    damaged = func.coalesce(shelf.c.damaged,0)
    samples = func.coalesce(shelf.c.samples,0)
    aside = damaged + samples
    fields = dict(rows.c.items())
    fields.update(damage_qty=damaged.label('damage_qty'), sample_qty=samples.label('sample_qty'),
        set_aside_qty=aside.label('set_aside_qty'),
        unavailable_shelf_qty=(pending+aside).label('unavailable_shelf_qty'))
    if include_reservations:
        fields['held_stock_qty'] = (rows.c.held_stock_qty + aside).label('held_stock_qty')
        fields['available_qty'] = func.greatest(0,rows.c.available_qty-pending-aside).label('available_qty')
    if current_only:
        # Operational inventory excludes expired units, just as it excludes
        # dated-out receipts. Physical reports and ledger retain every unit.
        fields['remaining_qty'] = func.greatest(0,rows.c.remaining_qty-pending).label('remaining_qty')
    fields['classified_qty'] = pending.label('classified_qty')
    return select(*fields.values()).select_from(rows.outerjoin(
        blocked,blocked.c.position_id==rows.c.allocation_id).outerjoin(shelf,shelf.c.position_id==rows.c.allocation_id)).subquery(name)


def live_position_balances(name, **scope):
    return classified_positions(name, _ledger_location_balance_subquery(name+'_physical',**scope),
                                allocation_ids=scope.get('allocation_ids'),receipt_ids=scope.get('receipt_ids'),item_ids=scope.get('item_ids'),
                                include_reservations=scope.get('include_reservations',True),current_only=scope.get('current_only',False))


def _ledger_location_balance_subquery(name: str = "inventory_location_balance", *, exclude_offer_id=None, as_of=None, exclude_booking_ids=(), receipt_ids=None, item_ids=None, allocation_ids=None, include_reservations=True, current_only=False):
    """Canonical CURRENT balance for every exact Inventory location allocation.

    Historical Warehouse Allocation is immutable. Current stock is derived in
    PostgreSQL as original allocation - gross confirmed Transfer Out + confirmed
    Transfer Return - internal movement Out + internal movement In at that exact
    location source. Holding stock remains On Hand but cannot be selected as free stock.
    """
    if receipt_ids is not None or item_ids is not None or allocation_ids is not None:
        sources = select(InventoryReceiptLocation.id.label('allocation_id'))
        if receipt_ids is not None:
            sources = sources.where(InventoryReceiptLocation.receipt_id.in_(receipt_ids))
        if item_ids is not None:
            sources = sources.join(InventoryReceipt,InventoryReceipt.id==InventoryReceiptLocation.receipt_id).where(InventoryReceipt.item_id.in_(item_ids))
        if allocation_ids is not None:
            sources = sources.where(InventoryReceiptLocation.id.in_(allocation_ids))
        # One statement may compose two independently scoped stock projections
        # (for example a stock-filtered register and its global summary). An
        # anonymous CTE keeps those scopes distinct while every ledger in this
        # projection still reuses this single materialized source selection.
        scoped = materialized_cte(sources.cte())
        allocation_ids = select(scoped.c.allocation_id)
    internal_out = internal_movement_quantity_subquery(outgoing=True, name=f"{name}_internal_out",allocation_ids=allocation_ids)
    internal_in = internal_movement_quantity_subquery(outgoing=False, name=f"{name}_internal_in",allocation_ids=allocation_ids)
    transferred = confirmed_transfer_qty_by_allocation_subquery(f"{name}_transferred",allocation_ids=allocation_ids)
    returned = confirmed_return_qty_by_allocation_subquery(f"{name}_returned",allocation_ids=allocation_ids)
    if include_reservations:
        allocated = active_operations_allocated_qty_by_source_subquery(f"{name}_allocated", exclude_offer_id=exclude_offer_id, exclude_booking_ids=exclude_booking_ids,allocation_ids=allocation_ids)
        warehouse_held = active_warehouse_held_qty_by_source_subquery(f"{name}_warehouse_held",allocation_ids=allocation_ids)
    else:
        # Membership/count queries need only physical on-hand. Uncomputed
        # reservation-dependent fields below are NULL, never usable balances.
        allocated = select(cast(literal(None),BigInteger).label('allocation_id'),
            *[literal(0).label(key) for key in ('booking_allocated_qty','on_hold_qty','direct_allocated_qty','allocated_qty')]).where(false()).subquery(f'{name}_allocated')
        warehouse_held = select(cast(literal(None),BigInteger).label('allocation_id'),literal(0).label('warehouse_held_qty')).where(false()).subquery(f'{name}_warehouse_held')
    warehouse_held_qty = func.coalesce(warehouse_held.c.warehouse_held_qty, 0)
    transferred_qty = func.coalesce(transferred.c.transferred_out_qty, 0)
    returned_qty = func.coalesce(returned.c.returned_qty, 0)
    booking_allocated_qty = func.coalesce(allocated.c.booking_allocated_qty, 0)
    direct_allocated_qty = func.coalesce(allocated.c.direct_allocated_qty, 0)
    on_hold_qty = func.coalesce(allocated.c.on_hold_qty, 0)
    allocated_qty = func.coalesce(allocated.c.allocated_qty, 0)
    # remaining_qty remains the physical On Hand balance for backwards compatibility.
    # Available is the stock that other consuming workflows may use.
    # Administrative reset is an explicit canonical outgoing adjustment for
    # each exact physical allocation. Receipt history stays unchanged.
    reset_out = (select(StockActivity.reset_inventory_allocation_id.label("allocation_id"),
                        func.sum(StockActivity.quantity_out).label("quantity"))
                 .where(StockActivity.activity_type == "ADMIN_INVENTORY_RESET",
                        StockActivity.reset_inventory_allocation_id.is_not(None),
                        StockActivity.reset_inventory_allocation_id.in_(allocation_ids) if allocation_ids is not None else True)
                 .group_by(StockActivity.reset_inventory_allocation_id).subquery(f"{name}_reset_out"))
    clearance_out = (select(StockActivity.clearance_inventory_allocation_id.label('allocation_id'),
        func.sum(StockActivity.quantity_out).label('quantity')).where(StockActivity.activity_type == 'EXPIRED_CLEARANCE',
            StockActivity.clearance_inventory_allocation_id.in_(allocation_ids) if allocation_ids is not None else True)
        .group_by(StockActivity.clearance_inventory_allocation_id).subquery(f'{name}_clearance_out'))
    # Each immutable material dispatch lot is a physical issue at one exact position.
    from sqlalchemy import table, column
    raw = table('raw_lots', column('position_id', BigInteger), column('qty', BigInteger))
    raw_out = (select(raw.c.position_id, func.sum(raw.c.qty).label('quantity'))
        .where(raw.c.position_id.in_(allocation_ids) if allocation_ids is not None else True)
        .group_by(raw.c.position_id).subquery(f'{name}_material_out'))
    # Position-level adjustments are StockActivity movements. Keep original
    # receipt quantities immutable, including when a correction reaches zero.
    # Metadata is also readable by the bridge release before schema expansion.
    adjustment_key = cast(StockActivity.activity_metadata["adjustment_position_id"].astext, BigInteger)
    changes = (select(adjustment_key.label("position_id"),
                      func.sum(func.coalesce(StockActivity.quantity_in, 0) -
                               func.coalesce(StockActivity.quantity_out, 0)).label("delta"))
        .where(StockActivity.activity_type == "STOCK_ADJUSTMENT",
               adjustment_key.in_(allocation_ids) if allocation_ids is not None else True)
        .group_by(adjustment_key).subquery(f"{name}_adjustments"))
    raw_remaining_qty = (InventoryReceiptLocation.quantity + func.coalesce(changes.c.delta, 0) - func.coalesce(raw_out.c.quantity, 0) - transferred_qty + returned_qty
                         - func.coalesce(internal_out.c.quantity, 0) + func.coalesce(internal_in.c.quantity, 0)
                         - func.coalesce(reset_out.c.quantity, 0) - func.coalesce(clearance_out.c.quantity, 0))
    # Receipt retirement applies at the exact source as well as the receipt
    # aggregate. Otherwise a legacy removal can reappear in a direct location
    # query or be selected by a workflow that does not join the aggregate.
    retired = InventoryStockRemoval.id.is_not(None)
    raw_remaining_qty = case((retired, 0), else_=raw_remaining_qty)
    remaining_qty = func.greatest(0, raw_remaining_qty)
    booking_allocated_qty = case((retired, 0), else_=booking_allocated_qty)
    on_hold_qty = case((retired, 0), else_=on_hold_qty)
    direct_allocated_qty = case((retired, 0), else_=direct_allocated_qty)
    allocated_qty = case((retired, 0), else_=allocated_qty)
    warehouse_held_qty = case((retired, 0), else_=warehouse_held_qty)
    normal_available_qty = func.greatest(0, remaining_qty - allocated_qty - warehouse_held_qty)
    # SFDA and Stock Issue are independent usability gates only. Physical On Hand
    # remains visible and unchanged. Keep the SFDA gate explicit, then layer the
    # exact-lot issue restriction on top of that canonical result.
    sfda_available_qty = case((InventoryReceipt.sfda_status == SFDA_CLEARED, normal_available_qty), else_=0)
    available_qty = case((InventoryReceipt.exp_date < (as_of or business_today()), 0),
                         (Location.location_kind == "WAREHOUSE_HOLDING", 0),
                         (InventoryReceipt.stock_issue_status != STOCK_ISSUE_ACTIVE, sfda_available_qty), else_=0)
    return (
        select(
            InventoryReceiptLocation.id.label("allocation_id"),
            InventoryReceiptLocation.receipt_id.label("receipt_id"),
            InventoryReceiptLocation.location_id.label("location_id"),
            InventoryReceiptLocation.quantity.label("received_location_qty"),
            transferred_qty.label("transferred_out_qty"),
            returned_qty.label("returned_qty"),
            remaining_qty.label("remaining_qty"),
            raw_remaining_qty.label("raw_remaining_qty"),
            (booking_allocated_qty if include_reservations else cast(literal(None),BigInteger)).label("booking_allocated_qty"),
            (on_hold_qty if include_reservations else cast(literal(None),BigInteger)).label("on_hold_qty"),
            (warehouse_held_qty if include_reservations else cast(literal(None),BigInteger)).label("warehouse_held_qty"),
            ((warehouse_held_qty + on_hold_qty) if include_reservations else cast(literal(None),BigInteger)).label('held_stock_qty'),
            (direct_allocated_qty if include_reservations else cast(literal(None),BigInteger)).label("direct_allocated_qty"),
            (allocated_qty if include_reservations else cast(literal(None),BigInteger)).label("allocated_qty"),
            (available_qty if include_reservations else cast(literal(None),BigInteger)).label("available_qty"),
        )
        .select_from(InventoryReceiptLocation)
        .join(InventoryReceipt, InventoryReceipt.id == InventoryReceiptLocation.receipt_id)
        .join(Location, Location.id == InventoryReceiptLocation.location_id)
        .outerjoin(InventoryStockRemoval, InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
        .outerjoin(changes, changes.c.position_id == InventoryReceiptLocation.id)
        .outerjoin(internal_out, internal_out.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(internal_in, internal_in.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(reset_out, reset_out.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(raw_out, raw_out.c.position_id == InventoryReceiptLocation.id)
        .outerjoin(clearance_out, clearance_out.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(transferred, transferred.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(returned, returned.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(allocated, allocated.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(warehouse_held, warehouse_held.c.allocation_id == InventoryReceiptLocation.id)
        .where(InventoryReceiptLocation.id.in_(allocation_ids) if allocation_ids is not None else True,
               nonexpired_stock_predicate() if current_only else True)
        .subquery(name)
    )


def nonexpired_stock_predicate(exp_date=None):
    """Operational date boundary. EXP today remains current; no ledger mutation."""
    exp_date = InventoryReceipt.exp_date if exp_date is None else exp_date
    return or_(exp_date.is_(None), exp_date >= business_today())


def operational_location_balance_subquery(name="operational_location_balance", *, exclude_offer_id=None, receipt_ids=None, item_ids=None, allocation_ids=None,include_reservations=True):
    """Current-stock display projection, excluding expired sources BEFORE aggregation.

    The underlying physical ledger remains authoritative for clearance, movements,
    historical receipt evidence and unresolved reservations. Never use this display
    projection to decide whether physically occupied space can be deleted/reused.
    """
    return inventory_location_balance_subquery(name,exclude_offer_id=exclude_offer_id,
        receipt_ids=receipt_ids,item_ids=item_ids,allocation_ids=allocation_ids,
        include_reservations=include_reservations,current_only=True)


def operational_receipt_balance_subquery(name="operational_receipt_balance", *, receipt_ids=None, item_ids=None,include_reservations=True):
    """Per-lot operational totals; expired receipts retain history but have zero stock."""
    return inventory_receipt_balance_subquery(name, operational=True,receipt_ids=receipt_ids,item_ids=item_ids,include_reservations=include_reservations)


def inventory_receipt_balance_subquery(name: str = "inventory_receipt_balance", *, operational: bool = False,receipt_ids=None,item_ids=None,include_reservations=True):
    """Canonical CURRENT totals for each Inventory receipt/lot."""
    locations = (operational_location_balance_subquery if operational else inventory_location_balance_subquery)(f"{name}_locations",receipt_ids=receipt_ids,item_ids=item_ids,include_reservations=include_reservations)
    location_transferred = func.coalesce(func.sum(locations.c.transferred_out_qty), 0)
    location_returned = func.coalesce(func.sum(locations.c.returned_qty), 0)
    location_remaining = func.coalesce(func.sum(locations.c.remaining_qty), 0)
    location_booking_allocated = func.coalesce(func.sum(locations.c.booking_allocated_qty), 0)
    location_on_hold = func.coalesce(func.sum(locations.c.on_hold_qty), 0)
    location_warehouse_held = func.coalesce(func.sum(locations.c.warehouse_held_qty), 0)
    damage = func.coalesce(func.sum(locations.c.damage_qty), 0)
    samples = func.coalesce(func.sum(locations.c.sample_qty), 0)
    location_allocated = func.coalesce(func.sum(locations.c.allocated_qty), 0)
    location_available = func.coalesce(func.sum(locations.c.available_qty), 0)
    removed_id = func.max(InventoryStockRemoval.id)
    reservation_value=lambda expression:expression if include_reservations else cast(literal(None),BigInteger)
    return (
        select(
            InventoryReceipt.id.label("receipt_id"),
            InventoryReceipt.received_qty.label("received_qty"),
            location_transferred.label("transferred_out_qty"),
            location_returned.label("returned_qty"),
            case((removed_id.is_not(None), 0), else_=location_remaining).label("remaining_qty"),
            reservation_value(case((removed_id.is_not(None), 0), else_=location_booking_allocated)).label("booking_allocated_qty"),
            reservation_value(case((removed_id.is_not(None), 0), else_=location_on_hold)).label("on_hold_qty"),
            reservation_value(case((removed_id.is_not(None), 0), else_=location_warehouse_held)).label("warehouse_held_qty"),
            reservation_value(case((removed_id.is_not(None), 0), else_=location_warehouse_held + location_on_hold + damage + samples)).label('held_stock_qty'),
            damage.label('damage_qty'),samples.label('sample_qty'),
            reservation_value(case((removed_id.is_not(None), 0), else_=func.coalesce(func.sum(locations.c.direct_allocated_qty), 0))).label("direct_allocated_qty"),
            reservation_value(case((removed_id.is_not(None), 0), else_=location_allocated)).label("allocated_qty"),
            reservation_value(case((removed_id.is_not(None), 0), else_=location_available)).label("available_qty"),
            (removed_id.is_not(None)).label("stock_removed"),
        )
        .select_from(InventoryReceipt)
        .outerjoin(locations, locations.c.receipt_id == InventoryReceipt.id)
        .outerjoin(InventoryStockRemoval, InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
        .where(InventoryReceipt.id.in_(receipt_ids) if receipt_ids is not None else True,
               InventoryReceipt.item_id.in_(item_ids) if item_ids is not None else True)
        .group_by(InventoryReceipt.id, InventoryReceipt.received_qty)
        .subquery(name)
    )

def current_receipt_balances_statement(receipt_ids: Iterable[int] | None = None, *, operational: bool = False):
    ids = [int(value) for value in receipt_ids or []]
    balances = inventory_receipt_balance_subquery("current_receipt_balances", operational=operational,receipt_ids=ids or None)
    stmt = select(*balances.c)
    if ids:
        stmt = stmt.where(balances.c.receipt_id.in_(ids))
    return stmt


def current_location_balances_statement(
    receipt_ids: Iterable[int] | None = None,
    *,
    include_zero: bool = False,
    operational: bool = False,
    display: bool = False,
):
    ids = [int(value) for value in receipt_ids or []]
    balances = (operational_location_balance_subquery if operational else inventory_location_balance_subquery)("current_location_balances",receipt_ids=ids or None)
    stmt = (
        select(
            *balances.c,
            Location.warehouse_id,
            func.coalesce(Warehouse.warehouse_code, Location.main_location).label("warehouse_code"),
            Location.main_location,
            Location.rack,
            Location.level,
            Location.aisle_name,
            Location.location_kind,
            Location.is_system,
            Location.is_active.label("location_is_active"),
        )
        .join(Location, Location.id == balances.c.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
    )
    if display:
        from . import product_scope as products
        from ..items.models import Item
        stmt = (stmt.join(InventoryReceipt, InventoryReceipt.id == balances.c.receipt_id)
                .join(Item, Item.id == InventoryReceipt.item_id)
                .where(products.warehouse_scope(), products.item_scope())
                .add_columns(products.eligible_quantity(balances).label('eligible_qty')))
    if ids:
        stmt = stmt.where(balances.c.receipt_id.in_(ids))
    if not include_zero:
        stmt = stmt.where(balances.c.remaining_qty > 0)
    return stmt.order_by(balances.c.receipt_id.asc(), balances.c.allocation_id.asc())


def load_current_receipt_balances(receipt_ids: Iterable[int], *, operational: bool = False) -> dict[int, dict]:
    ids = [int(value) for value in receipt_ids]
    if not ids:
        return {}
    return {
        int(row.receipt_id): {
            "received_qty": int(row.received_qty or 0),
            "transferred_out_qty": int(row.transferred_out_qty or 0),
            "returned_qty": int(row.returned_qty or 0),
            "remaining_qty": int(row.remaining_qty or 0),
            "booking_allocated_qty": int(row.booking_allocated_qty or 0),
            "on_hold_qty": int(row.on_hold_qty or 0),
            "warehouse_held_qty": int(row.warehouse_held_qty or 0),
            "held_stock_qty": int(row.held_stock_qty or 0),
            "direct_allocated_qty": int(row.direct_allocated_qty or 0),
            "allocated_qty": int(row.allocated_qty or 0),
            "available_qty": int(row.available_qty or 0),
            "stock_removed": bool(row.stock_removed),
        }
        for row in db.session.execute(current_receipt_balances_statement(ids, operational=operational))
    }


def load_current_inventory_snapshot(receipt_ids: Iterable[int], *, operational: bool = False, display: bool = False) -> dict[int, dict]:
    """Load current receipt totals and positive location balances in two set queries."""
    ids = [int(value) for value in receipt_ids]
    if not ids:
        return {}
    snapshots = {
        receipt_id: {**balance, "locations": []}
        for receipt_id, balance in load_current_receipt_balances(ids, operational=operational).items()
    }
    for row in db.session.execute(current_location_balances_statement(ids, operational=operational, display=display)):
        receipt_id = int(row.receipt_id)
        snapshot = snapshots.setdefault(
            receipt_id,
            {"received_qty": 0, "transferred_out_qty": 0, "returned_qty": 0, "remaining_qty": 0, "booking_allocated_qty": 0, "on_hold_qty": 0, "warehouse_held_qty": 0, "allocated_qty": 0, "available_qty": 0, "stock_removed": False, "locations": []},
        )
        snapshot["locations"].append({
            "allocation_id": int(row.allocation_id),
            "location_id": int(row.location_id),
            "warehouse_id": int(row.warehouse_id) if row.warehouse_id is not None else None,
            "warehouse_code": row.warehouse_code,
            "main_location": row.main_location,
            "rack": row.rack,
            "level": row.level,
            "aisle_name": row.aisle_name,
            "location_kind": row.location_kind,
            "is_system": bool(row.is_system),
            "location_is_active": bool(row.location_is_active),
            "received_location_qty": int(row.received_location_qty or 0),
            "transferred_out_qty": int(row.transferred_out_qty or 0),
            "returned_qty": int(row.returned_qty or 0),
            "remaining_qty": int(row.remaining_qty or 0),
            "booking_allocated_qty": int(row.booking_allocated_qty or 0),
            "on_hold_qty": int(row.on_hold_qty or 0),
            "warehouse_held_qty": int(row.warehouse_held_qty or 0),
            "held_stock_qty": int(row.held_stock_qty or 0),
            "direct_allocated_qty": int(row.direct_allocated_qty or 0),
            "allocated_qty": int(row.allocated_qty or 0),
            "available_qty": int((row.eligible_qty if display else row.available_qty) or 0),
        })
    if display:
        from .product_scope import viewer
        restricted = getattr(viewer(), 'warehouse_ids', None) is not None
        for snapshot in snapshots.values():
            fields = ['available_qty']
            if restricted:
                fields.extend(('received_qty','transferred_out_qty','returned_qty','remaining_qty',
                    'booking_allocated_qty','direct_allocated_qty','on_hold_qty','warehouse_held_qty',
                    'held_stock_qty','allocated_qty'))
            for field in fields:
                key = 'received_location_qty' if field == 'received_qty' else field
                snapshot[field] = sum(row[key] for row in snapshot['locations'])
    return snapshots
