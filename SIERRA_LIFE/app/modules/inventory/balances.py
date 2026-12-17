from __future__ import annotations

from apex_runtime.sql_cte import materialized_cte

from collections.abc import Iterable

from sqlalchemy import BigInteger, case, cast, false, func, literal, select, union_all

from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, InventoryStockRemoval, StockActivity, STOCK_ISSUE_ACTIVE
from SIERRA_LIFE.app.modules.inventory.sfda import SFDA_CLEARED, SFDA_ELIGIBLE
from SIERRA_LIFE.app.modules.transfer_out.models import (
    TransferOut,
    TransferOutLine,
    TransferOutReturn,
    TransferOutReturnLine,
    TransferOutReturnLocation,
)
from SIERRA_LIFE.app.modules.locations.models import Location
from SIERRA_LIFE.app.modules.warehouses.models import Warehouse


def confirmed_transfer_qty_by_allocation_subquery(name: str = "confirmed_transfer_qty_by_allocation", *, allocation_ids=None):
    """Gross confirmed outgoing quantity for each exact Inventory allocation source."""
    return (
        select(
            TransferOutLine.inventory_receipt_location_id.label("allocation_id"),
            func.sum(TransferOutLine.quantity).label("transferred_out_qty"),
        )
        .select_from(TransferOutLine)
        .join(TransferOut, TransferOut.id == TransferOutLine.transfer_out_id)
        .where(TransferOut.status == "Confirmed", TransferOutLine.inventory_receipt_location_id.in_(allocation_ids) if allocation_ids is not None else True)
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
        .where(TransferOutReturn.status == "Confirmed", TransferOutReturnLocation.inventory_receipt_location_id.in_(allocation_ids) if allocation_ids is not None else True)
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




def active_operations_allocated_qty_by_source_subquery(name: str = "active_operations_allocated_qty_by_source", *, allocation_ids=None):
    """Canonical operational holds by exact Inventory location source.

    Booking Batch Allocation and Delivery Request Warehouse proposals remain
    normalized in their existing tables. This aggregate exposes each component
    for Inventory explanation while subtracting their combined total exactly once.
    """
    from SIERRA_LIFE.app.modules.operations.models import OperationsBatchAllocation, OperationsBatchAllocationLine
    from SIERRA_LIFE.app.modules.delivery_requests.models import (
        DeliveryRequestOffer, DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine,
        OFFER_ACTIVE_ALLOCATION_STATUSES, active_offer_header_predicate,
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
        .where(OperationsBatchAllocation.status == "ACTIVE", OperationsBatchAllocationLine.inventory_allocation_id.in_(allocation_ids) if allocation_ids is not None else True)
        .group_by(OperationsBatchAllocationLine.inventory_allocation_id)
    )
    delivery_request_holds = (
        select(
            DeliveryRequestOfferAllocationLine.inventory_allocation_id.label("allocation_id"),
            func.sum(DeliveryRequestOfferAllocationLine.allocated_qty).label("allocated_qty"),
        )
        .select_from(DeliveryRequestOfferAllocationLine)
        .join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.id == DeliveryRequestOfferAllocationLine.offer_line_id)
        .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .where(active_offer_header_predicate(), DeliveryRequestOfferAllocationLine.inventory_allocation_id.in_(allocation_ids) if allocation_ids is not None else True)
        .group_by(DeliveryRequestOfferAllocationLine.inventory_allocation_id)
    )
    combined_holds = union_all(booking_holds, delivery_request_holds).subquery(f"{name}_combined")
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
            (booking_qty + on_hold_qty).label("allocated_qty"),
        )
        .select_from(sources)
        .outerjoin(booking_holds_detail, booking_holds_detail.c.allocation_id == sources.c.allocation_id)
        .outerjoin(delivery_request_holds_detail, delivery_request_holds_detail.c.allocation_id == sources.c.allocation_id)
        .subquery(name)
    )


def active_warehouse_held_qty_by_source_subquery(name="active_warehouse_held_qty_by_source", *, allocation_ids=None):
    from SIERRA_LIFE.app.modules.warehouse_stock_holdings.queries import warehouse_held_by_allocation_subquery
    return warehouse_held_by_allocation_subquery(name, allocation_ids=allocation_ids)


def internal_movement_quantity_subquery(*, outgoing, name, allocation_ids=None):
    column = StockActivity.from_inventory_allocation_id if outgoing else StockActivity.to_inventory_allocation_id
    return (select(column.label("allocation_id"), func.sum(StockActivity.internal_quantity).label("quantity"))
            .where(StockActivity.internal_quantity.is_not(None), column.in_(allocation_ids) if allocation_ids is not None else True)
            .group_by(column).subquery(name))


def stock_activity_balance_subquery(name, *, allocation_ids=None):
    """Only explicitly marked new activities affect the canonical stock balance.

    Historical raw events are unmarked: their effect already exists in the base
    position. No initial receipt or internal relocation is counted twice.
    """
    return (select(StockActivity.balance_allocation_id.label('allocation_id'),
        func.sum(func.coalesce(StockActivity.quantity_in, 0) - func.coalesce(StockActivity.quantity_out, 0)).label('delta'),
        func.sum(case((StockActivity.activity_type == 'REMOVED', StockActivity.quantity_out), else_=0)).label('removed_qty'))
        .where(StockActivity.balance_allocation_id.is_not(None),
            StockActivity.balance_allocation_id.in_(allocation_ids) if allocation_ids is not None else True)
        .group_by(StockActivity.balance_allocation_id).subquery(name))


def removed_quantity_subquery(name, *, allocation_ids=None):
    ledger = stock_activity_balance_subquery(name + '_ledger', allocation_ids=allocation_ids)
    return select(ledger.c.allocation_id, ledger.c.removed_qty.label('quantity')).subquery(name)


def inventory_location_balance_subquery(name: str = "inventory_location_balance", *, receipt_ids=None, item_ids=None, allocation_ids=None, include_reservations=True):
    """Standard displays use verified positions. Mutation and exclusion paths use live ledgers."""
    from apex_runtime.stock_projection import projected_balance, read_enabled
    scope = dict(receipt_ids=receipt_ids, item_ids=item_ids, allocation_ids=allocation_ids,
                 include_reservations=include_reservations)
    if read_enabled():
        return projected_balance(name, life=True, **scope)
    return _ledger_location_balance_subquery(name, **scope)


def _ledger_location_balance_subquery(name: str = "inventory_location_balance", *, receipt_ids=None, item_ids=None, allocation_ids=None, include_reservations=True):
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
            sources = sources.join(InventoryReceipt, InventoryReceipt.id == InventoryReceiptLocation.receipt_id).where(InventoryReceipt.item_id.in_(item_ids))
        if allocation_ids is not None:
            sources = sources.where(InventoryReceiptLocation.id.in_(allocation_ids))
        # Independently composed stock projections must keep distinct source
        # scopes, while each projection reuses one materialized identity set.
        scoped = materialized_cte(sources.cte())
        allocation_ids = select(scoped.c.allocation_id)
    internal_out = internal_movement_quantity_subquery(outgoing=True, name=f"{name}_internal_out", allocation_ids=allocation_ids)
    internal_in = internal_movement_quantity_subquery(outgoing=False, name=f"{name}_internal_in", allocation_ids=allocation_ids)
    transferred = confirmed_transfer_qty_by_allocation_subquery(f"{name}_transferred", allocation_ids=allocation_ids)
    returned = confirmed_return_qty_by_allocation_subquery(f"{name}_returned", allocation_ids=allocation_ids)
    ledger = stock_activity_balance_subquery(f"{name}_ledger", allocation_ids=allocation_ids)
    if include_reservations:
        allocated = active_operations_allocated_qty_by_source_subquery(f"{name}_allocated", allocation_ids=allocation_ids)
        warehouse_held = active_warehouse_held_qty_by_source_subquery(f"{name}_warehouse_held", allocation_ids=allocation_ids)
    else:
        # Physical membership only. Uncomputed availability/hold fields below
        # remain NULL and must never authorize a stock-consuming operation.
        allocated = select(cast(literal(None), BigInteger).label('allocation_id'),
            *[literal(0).label(key) for key in ('booking_allocated_qty','on_hold_qty','allocated_qty')]).where(false()).subquery(f'{name}_allocated')
        warehouse_held = select(cast(literal(None), BigInteger).label('allocation_id'), literal(0).label('warehouse_held_qty')).where(false()).subquery(f'{name}_warehouse_held')
    warehouse_held_qty = func.coalesce(warehouse_held.c.warehouse_held_qty, 0)
    transferred_qty = func.coalesce(transferred.c.transferred_out_qty, 0)
    returned_qty = func.coalesce(returned.c.returned_qty, 0)
    booking_allocated_qty = func.coalesce(allocated.c.booking_allocated_qty, 0)
    on_hold_qty = func.coalesce(allocated.c.on_hold_qty, 0)
    allocated_qty = func.coalesce(allocated.c.allocated_qty, 0)
    # remaining_qty remains the physical On Hand balance for backwards compatibility.
    # Available is the stock that other consuming workflows may use.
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
    raw_remaining_qty = (InventoryReceiptLocation.quantity + func.coalesce(changes.c.delta, 0) - transferred_qty + returned_qty
                         - func.coalesce(internal_out.c.quantity, 0) + func.coalesce(internal_in.c.quantity, 0)
                         + func.coalesce(ledger.c.delta, 0))
    remaining_qty = func.greatest(0, raw_remaining_qty)
    normal_available_qty = func.greatest(0, remaining_qty - allocated_qty - warehouse_held_qty)
    # SFDA and Stock Issue are independent usability gates only. Physical On Hand
    # remains visible and unchanged. Keep the SFDA gate explicit, then layer the
    # exact-lot issue restriction on top of that canonical result.
    sfda_available_qty = case((InventoryReceipt.sfda_status.in_(SFDA_ELIGIBLE), normal_available_qty), else_=0)
    # Raw manufacturing eligibility includes exact trace ownership and quality.
    # Native commercial consumers must not bypass that policy after an ordinary
    # receipt flag is cleared. Inventory display/manufacturing explicitly use
    # the canonical raw projection; physical remaining_qty is unchanged here.
    from SIERRA_LIFE.app.modules.flow.master_models import FactoryItem
    raw_material = select(FactoryItem.item_id).where(
        FactoryItem.item_id == InventoryReceipt.item_id, FactoryItem.kind == 'RAW').exists()
    available_qty = case((raw_material, 0), (Location.location_kind == "WAREHOUSE_HOLDING", 0),
                         (InventoryReceipt.stock_issue_status != STOCK_ISSUE_ACTIVE, sfda_available_qty), else_=0)
    return (
        select(
            InventoryReceiptLocation.id.label("allocation_id"),
            InventoryReceiptLocation.receipt_id.label("receipt_id"),
            InventoryReceiptLocation.location_id.label("location_id"),
            InventoryReceiptLocation.quantity.label("received_location_qty"),
            transferred_qty.label("transferred_out_qty"),
            returned_qty.label("returned_qty"),
            func.coalesce(ledger.c.removed_qty, 0).label("removed_qty"),
            remaining_qty.label("remaining_qty"),
            raw_remaining_qty.label("raw_remaining_qty"),
            (booking_allocated_qty if include_reservations else cast(literal(None), BigInteger)).label("booking_allocated_qty"),
            (on_hold_qty if include_reservations else cast(literal(None), BigInteger)).label("on_hold_qty"),
            (warehouse_held_qty if include_reservations else cast(literal(None), BigInteger)).label("warehouse_held_qty"),
            ((warehouse_held_qty + on_hold_qty) if include_reservations else cast(literal(None), BigInteger)).label("held_stock_qty"),
            (allocated_qty if include_reservations else cast(literal(None), BigInteger)).label("allocated_qty"),
            (available_qty if include_reservations else cast(literal(None), BigInteger)).label("available_qty"),
        )
        .select_from(InventoryReceiptLocation)
        .join(InventoryReceipt, InventoryReceipt.id == InventoryReceiptLocation.receipt_id)
        .join(Location, Location.id == InventoryReceiptLocation.location_id)
        .outerjoin(changes, changes.c.position_id == InventoryReceiptLocation.id)
        .outerjoin(internal_out, internal_out.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(internal_in, internal_in.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(transferred, transferred.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(returned, returned.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(ledger, ledger.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(allocated, allocated.c.allocation_id == InventoryReceiptLocation.id)
        .outerjoin(warehouse_held, warehouse_held.c.allocation_id == InventoryReceiptLocation.id)
        .where(InventoryReceiptLocation.id.in_(allocation_ids) if allocation_ids is not None else True)
        .subquery(name)
    )


def inventory_receipt_balance_subquery(name: str = "inventory_receipt_balance", *, receipt_ids=None, item_ids=None, include_reservations=True):
    """Canonical CURRENT totals for each Inventory receipt/lot."""
    locations = inventory_location_balance_subquery(f"{name}_locations", receipt_ids=receipt_ids, item_ids=item_ids, include_reservations=include_reservations)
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
            (case((removed_id.is_not(None), 0), else_=location_booking_allocated) if include_reservations else cast(literal(None), BigInteger)).label("booking_allocated_qty"),
            (case((removed_id.is_not(None), 0), else_=location_on_hold) if include_reservations else cast(literal(None), BigInteger)).label("on_hold_qty"),
            (case((removed_id.is_not(None), 0), else_=location_warehouse_held) if include_reservations else cast(literal(None), BigInteger)).label("warehouse_held_qty"),
            (case((removed_id.is_not(None), 0), else_=location_warehouse_held + location_on_hold) if include_reservations else cast(literal(None), BigInteger)).label("held_stock_qty"),
            (case((removed_id.is_not(None), 0), else_=location_allocated) if include_reservations else cast(literal(None), BigInteger)).label("allocated_qty"),
            (case((removed_id.is_not(None), 0), else_=location_available) if include_reservations else cast(literal(None), BigInteger)).label("available_qty"),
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


def current_receipt_balances_statement(receipt_ids: Iterable[int] | None = None):
    receipt_ids = tuple(receipt_ids) if receipt_ids is not None else None
    balances = inventory_receipt_balance_subquery("current_receipt_balances", receipt_ids=receipt_ids or None)
    stmt = select(*balances.c)
    ids = [int(value) for value in receipt_ids or []]
    if ids:
        stmt = stmt.where(balances.c.receipt_id.in_(ids))
    return stmt


def current_location_balances_statement(
    receipt_ids: Iterable[int] | None = None,
    *,
    include_zero: bool = False,
    display: bool = False,
):
    receipt_ids = tuple(receipt_ids) if receipt_ids is not None else None
    from .stock_display import stock_display
    source = stock_display if display else inventory_location_balance_subquery
    balances = source("current_location_balances", receipt_ids=receipt_ids or None)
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


def load_current_receipt_balances(receipt_ids: Iterable[int]) -> dict[int, dict]:
    ids = [int(value) for value in receipt_ids]
    if not ids:
        return {}
    return {
        int(row.receipt_id): {
            "received_qty": (row.received_qty or 0),
            "transferred_out_qty": (row.transferred_out_qty or 0),
            "returned_qty": (row.returned_qty or 0),
            "remaining_qty": (row.remaining_qty or 0),
            "booking_allocated_qty": (row.booking_allocated_qty or 0),
            "on_hold_qty": (row.on_hold_qty or 0),
            "warehouse_held_qty": (row.warehouse_held_qty or 0),
            "held_stock_qty": (row.held_stock_qty or 0),
            "allocated_qty": (row.allocated_qty or 0),
            "available_qty": (row.available_qty or 0),
            "stock_removed": bool(row.stock_removed),
        }
        for row in db.session.execute(current_receipt_balances_statement(ids))
    }


def load_current_inventory_snapshot(receipt_ids: Iterable[int], *, display=False) -> dict[int, dict]:
    """Load current receipt totals and positive location balances in two set queries."""
    ids = [int(value) for value in receipt_ids]
    if not ids:
        return {}
    snapshots = {
        receipt_id: {**balance, "locations": []}
        for receipt_id, balance in load_current_receipt_balances(ids).items()
    }
    for row in db.session.execute(current_location_balances_statement(ids, display=display, include_zero=display)):
        receipt_id = int(row.receipt_id)
        snapshot = snapshots.setdefault(
            receipt_id,
            {"received_qty": 0, "transferred_out_qty": 0, "returned_qty": 0, "remaining_qty": 0, "booking_allocated_qty": 0, "on_hold_qty": 0, "warehouse_held_qty": 0, "allocated_qty": 0, "available_qty": 0, "stock_removed": False, "locations": []},
        )
        if display:
            if row.raw_lot_id:
                snapshot.update(raw_lot_id=str(row.raw_lot_id), raw_received=row.raw_received,
                                raw_status=row.raw_status)
            if not row.remaining_qty or snapshot['stock_removed']:
                continue
        snapshot["locations"].append({
            **({'raw_lot_id':str(row.raw_lot_id), 'raw_status':row.raw_status}
               if display and row.raw_lot_id else {}),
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
            "received_location_qty": (row.received_location_qty or 0),
            "transferred_out_qty": (row.transferred_out_qty or 0),
            "returned_qty": (row.returned_qty or 0),
            "remaining_qty": (row.remaining_qty or 0),
            "booking_allocated_qty": (row.booking_allocated_qty or 0),
            "on_hold_qty": (row.on_hold_qty or 0),
            "warehouse_held_qty": (row.warehouse_held_qty or 0),
            "held_stock_qty": (row.held_stock_qty or 0),
            "allocated_qty": (row.allocated_qty or 0),
            "available_qty": (row.available_qty or 0),
            **({"life_qty": (row.life_qty or 0), "raw_booked_qty": (row.raw_booked_qty or 0)}
               if display else {}),
        })
    if display:
        for snapshot in snapshots.values():
            if not snapshot.get('raw_lot_id'):
                continue
            positions = snapshot['locations']
            statuses = {r['raw_status'] for r in positions if r.get('raw_status')}
            if statuses:
                snapshot['raw_status'] = next(iter(statuses)) if len(statuses) == 1 else 'MIXED'
            for key in ('available_qty','allocated_qty','booking_allocated_qty','warehouse_held_qty','held_stock_qty'):
                snapshot[key] = sum(r[key] for r in positions)
    return snapshots
