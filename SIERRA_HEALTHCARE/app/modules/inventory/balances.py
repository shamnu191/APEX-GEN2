from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import case, func, or_, select, union_all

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


def confirmed_transfer_qty_by_allocation_subquery(name: str = "confirmed_transfer_qty_by_allocation"):
    """Gross confirmed outgoing quantity for each exact Inventory allocation source."""
    return (
        select(
            TransferOutLine.inventory_receipt_location_id.label("allocation_id"),
            func.sum(TransferOutLine.quantity).label("transferred_out_qty"),
        )
        .select_from(TransferOutLine)
        .join(TransferOut, TransferOut.id == TransferOutLine.transfer_out_id)
        .where(TransferOut.status == "Confirmed")
        .group_by(TransferOutLine.inventory_receipt_location_id)
        .subquery(name)
    )


def confirmed_return_qty_by_allocation_subquery(name: str = "confirmed_return_qty_by_allocation"):
    """Confirmed stock returned INTO each exact Inventory allocation/location source."""
    return (
        select(
            TransferOutReturnLocation.inventory_receipt_location_id.label("allocation_id"),
            func.sum(TransferOutReturnLocation.quantity).label("returned_qty"),
        )
        .select_from(TransferOutReturnLocation)
        .join(TransferOutReturnLine, TransferOutReturnLine.id == TransferOutReturnLocation.return_line_id)
        .join(TransferOutReturn, TransferOutReturn.id == TransferOutReturnLine.return_id)
        .where(TransferOutReturn.status == "Confirmed")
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




def active_operations_allocated_qty_by_source_subquery(name: str = "active_operations_allocated_qty_by_source", *, exclude_offer_id=None, exclude_booking_ids=()):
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
    booking_holds = (
        select(
            OperationsBatchAllocationLine.inventory_allocation_id.label("allocation_id"),
            func.sum(OperationsBatchAllocationLine.allocated_qty).label("allocated_qty"),
        )
        .select_from(OperationsBatchAllocationLine)
        .join(OperationsBatchAllocation, OperationsBatchAllocation.id == OperationsBatchAllocationLine.allocation_id)
        .where(OperationsBatchAllocation.status == "ACTIVE")
        .where(OperationsBatchAllocation.operations_booking_id.notin_(tuple(exclude_booking_ids)) if exclude_booking_ids else True)
        .group_by(OperationsBatchAllocationLine.inventory_allocation_id)
    )
    from .reservations import sales_reservations_statement
    response_positions = sales_reservations_statement().subquery(name+'_response_owners')
    delivery_request_holds = (select(response_positions.c.allocation_id,
        func.sum(response_positions.c.quantity).label('allocated_qty'))
        .where(response_positions.c.owner_id != int(exclude_offer_id) if exclude_offer_id is not None else True)
        .group_by(response_positions.c.allocation_id))
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.direct_models import active_positions_statement, DirectAllocationPosition
    direct_holds = (active_positions_statement().with_only_columns(
        DirectAllocationPosition.inventory_allocation_id.label('allocation_id'),
        func.sum(DirectAllocationPosition.allocated_qty).label('allocated_qty'))
        .group_by(DirectAllocationPosition.inventory_allocation_id))
    from hashlib import sha256
    direct_detail = direct_holds.subquery('direct_' + sha256(name.encode()).hexdigest()[:16])
    direct_qty = func.coalesce(direct_detail.c.allocated_qty, 0)
    combined_holds = union_all(booking_holds, delivery_request_holds, direct_holds).subquery(f"{name}_combined")
    sources = select(combined_holds.c.allocation_id).distinct().subquery(f"{name}_sources")
    booking_holds_detail = booking_holds.subquery(f"{name}_booking")
    delivery_request_holds_detail = delivery_request_holds.subquery(f"{name}_delivery")
    booking_qty = func.coalesce(booking_holds_detail.c.allocated_qty, 0)
    on_hold_qty = func.coalesce(delivery_request_holds_detail.c.allocated_qty, 0)
    return (
        select(
            sources.c.allocation_id.label("allocation_id"),
            booking_qty.label("booking_allocated_qty"),
            on_hold_qty.label("on_hold_qty"),
            direct_qty.label("direct_allocated_qty"),
            (booking_qty + on_hold_qty + direct_qty).label("allocated_qty"),
        )
        .select_from(sources)
        .outerjoin(direct_detail, direct_detail.c.allocation_id == sources.c.allocation_id)
        .outerjoin(booking_holds_detail, booking_holds_detail.c.allocation_id == sources.c.allocation_id)
        .outerjoin(delivery_request_holds_detail, delivery_request_holds_detail.c.allocation_id == sources.c.allocation_id)
        .subquery(name)
    )


def active_warehouse_held_qty_by_source_subquery(name="active_warehouse_held_qty_by_source"):
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.queries import warehouse_held_by_allocation_subquery
    return warehouse_held_by_allocation_subquery(name)


def internal_movement_quantity_subquery(*, outgoing, name):
    column = StockActivity.from_inventory_allocation_id if outgoing else StockActivity.to_inventory_allocation_id
    return (select(column.label("allocation_id"), func.sum(StockActivity.internal_quantity).label("quantity"))
            .where(StockActivity.internal_quantity.is_not(None))
            .group_by(column).subquery(name))


def inventory_location_balance_subquery(name: str = "inventory_location_balance", *, exclude_offer_id=None, as_of=None, exclude_booking_ids=()):
    """Canonical CURRENT balance for every exact Inventory location allocation.

    Historical Warehouse Allocation is immutable. Current stock is derived in
    PostgreSQL as original allocation - gross confirmed Transfer Out + confirmed
    Transfer Return - internal movement Out + internal movement In at that exact
    location source. Holding stock remains On Hand but cannot be selected as free stock.
    """
    internal_out = internal_movement_quantity_subquery(outgoing=True, name=f"{name}_internal_out")
    internal_in = internal_movement_quantity_subquery(outgoing=False, name=f"{name}_internal_in")
    transferred = confirmed_transfer_qty_by_allocation_subquery(f"{name}_transferred")
    returned = confirmed_return_qty_by_allocation_subquery(f"{name}_returned")
    allocated = active_operations_allocated_qty_by_source_subquery(f"{name}_allocated", exclude_offer_id=exclude_offer_id, exclude_booking_ids=exclude_booking_ids)
    warehouse_held = active_warehouse_held_qty_by_source_subquery(f"{name}_warehouse_held")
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
                        StockActivity.reset_inventory_allocation_id.is_not(None))
                 .group_by(StockActivity.reset_inventory_allocation_id).subquery(f"{name}_reset_out"))
    clearance_out = (select(StockActivity.clearance_inventory_allocation_id.label('allocation_id'),
        func.sum(StockActivity.quantity_out).label('quantity')).where(StockActivity.activity_type == 'EXPIRED_CLEARANCE')
        .group_by(StockActivity.clearance_inventory_allocation_id).subquery(f'{name}_clearance_out'))
    raw_remaining_qty = (InventoryReceiptLocation.quantity - transferred_qty + returned_qty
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
            booking_allocated_qty.label("booking_allocated_qty"),
            on_hold_qty.label("on_hold_qty"),
            warehouse_held_qty.label("warehouse_held_qty"),
            (warehouse_held_qty + on_hold_qty).label('held_stock_qty'),
            direct_allocated_qty.label("direct_allocated_qty"),
            allocated_qty.label("allocated_qty"),
            available_qty.label("available_qty"),
        )
        .select_from(InventoryReceiptLocation)
        .join(InventoryReceipt, InventoryReceipt.id == InventoryReceiptLocation.receipt_id)
        .join(Location, Location.id == InventoryReceiptLocation.location_id)
        .outerjoin(InventoryStockRemoval, InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
        .outerjoin(internal_out, internal_out.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(internal_in, internal_in.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(reset_out, reset_out.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(clearance_out, clearance_out.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(transferred, transferred.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(returned, returned.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(allocated, allocated.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(warehouse_held, warehouse_held.c.allocation_id == InventoryReceiptLocation.id)
        .subquery(name)
    )


def nonexpired_stock_predicate(exp_date=None):
    """Operational date boundary. EXP today remains current; no ledger mutation."""
    exp_date = InventoryReceipt.exp_date if exp_date is None else exp_date
    return or_(exp_date.is_(None), exp_date >= business_today())


def operational_location_balance_subquery(name="operational_location_balance", *, exclude_offer_id=None):
    """Current-stock display projection, excluding expired sources BEFORE aggregation.

    The underlying physical ledger remains authoritative for clearance, movements,
    historical receipt evidence and unresolved reservations. Never use this display
    projection to decide whether physically occupied space can be deleted/reused.
    """
    physical = inventory_location_balance_subquery(name + "_physical", exclude_offer_id=exclude_offer_id)
    return (select(*physical.c).join(InventoryReceipt, InventoryReceipt.id == physical.c.receipt_id)
            .where(nonexpired_stock_predicate()).subquery(name))


def operational_receipt_balance_subquery(name="operational_receipt_balance"):
    """Per-lot operational totals; expired receipts retain history but have zero stock."""
    return inventory_receipt_balance_subquery(name, operational=True)


def inventory_receipt_balance_subquery(name: str = "inventory_receipt_balance", *, operational: bool = False):
    """Canonical CURRENT totals for each Inventory receipt/lot."""
    locations = (operational_location_balance_subquery if operational else inventory_location_balance_subquery)(f"{name}_locations")
    location_transferred = func.coalesce(func.sum(locations.c.transferred_out_qty), 0)
    location_returned = func.coalesce(func.sum(locations.c.returned_qty), 0)
    location_remaining = func.coalesce(func.sum(locations.c.remaining_qty), 0)
    location_booking_allocated = func.coalesce(func.sum(locations.c.booking_allocated_qty), 0)
    location_on_hold = func.coalesce(func.sum(locations.c.on_hold_qty), 0)
    location_warehouse_held = func.coalesce(func.sum(locations.c.warehouse_held_qty), 0)
    location_allocated = func.coalesce(func.sum(locations.c.allocated_qty), 0)
    location_available = func.coalesce(func.sum(locations.c.available_qty), 0)
    removed_id = func.max(InventoryStockRemoval.id)
    return (
        select(
            InventoryReceipt.id.label("receipt_id"),
            InventoryReceipt.received_qty.label("received_qty"),
            location_transferred.label("transferred_out_qty"),
            location_returned.label("returned_qty"),
            case((removed_id.is_not(None), 0), else_=location_remaining).label("remaining_qty"),
            case((removed_id.is_not(None), 0), else_=location_booking_allocated).label("booking_allocated_qty"),
            case((removed_id.is_not(None), 0), else_=location_on_hold).label("on_hold_qty"),
            case((removed_id.is_not(None), 0), else_=location_warehouse_held).label("warehouse_held_qty"),
            case((removed_id.is_not(None), 0), else_=location_warehouse_held + location_on_hold).label('held_stock_qty'),
            case((removed_id.is_not(None), 0), else_=func.coalesce(func.sum(locations.c.direct_allocated_qty), 0)).label("direct_allocated_qty"),
            case((removed_id.is_not(None), 0), else_=location_allocated).label("allocated_qty"),
            case((removed_id.is_not(None), 0), else_=location_available).label("available_qty"),
            (removed_id.is_not(None)).label("stock_removed"),
        )
        .select_from(InventoryReceipt)
        .outerjoin(locations, locations.c.receipt_id == InventoryReceipt.id)
        .outerjoin(InventoryStockRemoval, InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)
        .group_by(InventoryReceipt.id, InventoryReceipt.received_qty)
        .subquery(name)
    )


def current_receipt_balances_statement(receipt_ids: Iterable[int] | None = None, *, operational: bool = False):
    balances = inventory_receipt_balance_subquery("current_receipt_balances", operational=operational)
    stmt = select(*balances.c)
    ids = [int(value) for value in receipt_ids or []]
    if ids:
        stmt = stmt.where(balances.c.receipt_id.in_(ids))
    return stmt


def current_location_balances_statement(
    receipt_ids: Iterable[int] | None = None,
    *,
    include_zero: bool = False,
    operational: bool = False,
):
    balances = (operational_location_balance_subquery if operational else inventory_location_balance_subquery)("current_location_balances")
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
    ids = [int(value) for value in receipt_ids or []]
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


def load_current_inventory_snapshot(receipt_ids: Iterable[int], *, operational: bool = False) -> dict[int, dict]:
    """Load current receipt totals and positive location balances in two set queries."""
    ids = [int(value) for value in receipt_ids]
    if not ids:
        return {}
    snapshots = {
        receipt_id: {**balance, "locations": []}
        for receipt_id, balance in load_current_receipt_balances(ids, operational=operational).items()
    }
    for row in db.session.execute(current_location_balances_statement(ids, operational=operational)):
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
            "available_qty": int(row.available_qty or 0),
        })
    return snapshots
