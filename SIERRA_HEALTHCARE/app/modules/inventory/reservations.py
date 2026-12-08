"""Read-only canonical Held Stock ownership stream; no new reservation ledger.

Each row is one actual active manual position or Sales-response allocation.
Accepted offers cease contributing when the existing service converts them to
Booking allocations. Reference strings never decide ownership or deduplication.
"""
from sqlalchemy import BigInteger, String, cast, literal, select, union_all
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryStockRemoval


def manual_reservations_statement(*,allocation_ids=None,item_ids=None):
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import (
        ACTIVE_STATUSES, WarehouseStockHolding as H, WarehouseStockHoldingLine as L,
        WarehouseStockHoldingPosition as P)
    return (select(literal('manual').label('kind'), P.id.label('position_id'), H.id.label('owner_id'),
        L.id.label('line_id'), cast(literal(None), BigInteger).label('request_id'),
        P.inventory_allocation_id.label('allocation_id'), P.inventory_receipt_id.label('receipt_id'),
        P.location_id, InventoryReceipt.item_id, P.allocated_qty.label('quantity'),
        H.display_reference.label('reference'), H.status, H.created_by.label('creator_id'), H.created_at,
        L.original_location_id, L.held_qty.label('original_quantity'), H.reservation_mode)
        .select_from(P).join(L,L.id==P.holding_line_id).join(H,H.id==L.holding_id)
        .join(InventoryReceipt,InventoryReceipt.id==P.inventory_receipt_id)
        .outerjoin(InventoryStockRemoval,InventoryStockRemoval.inventory_receipt_id==InventoryReceipt.id)
        .where(P.inventory_allocation_id.in_(allocation_ids) if allocation_ids is not None else True,
               InventoryReceipt.item_id.in_(item_ids) if item_ids is not None else True,
               H.status.in_(ACTIVE_STATUSES),H.reservation_mode != 'BOOKED',P.allocated_qty>0,InventoryStockRemoval.id.is_(None),
               InventoryReceipt.inventory_reset_run_id.is_(None)))


def sales_reservations_statement(*,allocation_ids=None,item_ids=None):
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
        DeliveryRequestOffer as O, DeliveryRequestOfferLine as L,
        DeliveryRequestOfferAllocationLine as P, active_offer_stock_predicate)
    return (select(literal('response').label('kind'),P.id.label('position_id'),O.id.label('owner_id'),
        L.id.label('line_id'),O.delivery_request_id.label('request_id'),
        P.inventory_allocation_id.label('allocation_id'),P.inventory_receipt_id.label('receipt_id'),
        P.location_id,InventoryReceipt.item_id,(P.allocated_qty-P.issued_qty).label('quantity'),
        O.offer_ref.label('reference'),O.status,O.created_by_user_id.label('creator_id'),
        O.response_at.label('created_at'),P.location_id.label('original_location_id'),
        P.allocated_qty.label('original_quantity'),cast(literal('RESPONSE'),String(16)).label('reservation_mode'))
        .select_from(P).join(L,L.id==P.offer_line_id).join(O,O.id==L.offer_id)
        .join(InventoryReceipt,InventoryReceipt.id==P.inventory_receipt_id)
        .outerjoin(InventoryStockRemoval,InventoryStockRemoval.inventory_receipt_id==InventoryReceipt.id)
        .where(P.inventory_allocation_id.in_(allocation_ids) if allocation_ids is not None else True,
               InventoryReceipt.item_id.in_(item_ids) if item_ids is not None else True,
               active_offer_stock_predicate(), O.celiac_holding_response.is_(False),
               P.allocated_qty>P.issued_qty,InventoryStockRemoval.id.is_(None),
               InventoryReceipt.inventory_reset_run_id.is_(None)))


def held_positions_subquery(name='canonical_held_positions',*,item_ids=None,allocation_ids=None):
    return union_all(manual_reservations_statement(item_ids=item_ids,allocation_ids=allocation_ids),
                     sales_reservations_statement(item_ids=item_ids,allocation_ids=allocation_ids)).subquery(name)
