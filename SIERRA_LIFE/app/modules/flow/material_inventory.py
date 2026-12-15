"""Manufacturing reads the one authoritative Sierra Life Inventory balance.

RawLot is a stable compatibility identity for historical bookings and usage;
it has no quantity. All new availability, final booking and issue validation
uses the same position balance, exact location policy and ownership checks.
"""
from decimal import Decimal

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.orm import with_expression
from apex_runtime.sql_cte import materialized_cte

from ...core.timezone import business_today
from ..inventory.balances import inventory_location_balance_subquery
from ..inventory.models import InventoryReceipt as Receipt, InventoryReceiptLocation as Position, InventoryStockRemoval
from ..items.models import Item, MeasurementUnit
from ..locations.models import Location
from ..locations.selection import approved_aisle_clause, storage_eligible
from ..warehouses.models import Warehouse
from ..warehouses.destinations import protected_quarantine, destination_warehouse_clause
from .material_models import RawLot
from .master_models import FactoryItem

INVENTORY_STATUS = 'INVENTORY'
USABLE_TRACE_STATUSES = ('INVENTORY', 'RELEASED')
LEGACY_CONTROL_REASON = 'Controlled raw material lot'
# Canonical nonmanufacturing commitments also affect raw display snapshots.
# Shared by the existing registered cache windows and lightweight view clocks.
CACHE_COMMITMENT_SOURCES = frozenset({
    'operations_batch_allocations', 'operations_batch_allocation_lines',
    'delivery_request_offers', 'delivery_request_offer_lines',
    'delivery_request_offer_allocation_lines', 'warehouse_stock_holdings',
    'warehouse_stock_holding_lines', 'warehouse_stock_holding_positions',
})
CACHE_SUPPLY_SOURCES = frozenset({
    'suppliers', 'purchase_orders', 'purchase_order_lines', 'life_customer_orders',
    'supplier_response_lines', 'purchase_order_cancellation_actions',
})


def _balance_projection(name, *, item_ids=None, allocation_ids=None):
    balances=inventory_location_balance_subquery(name+'_source',
        item_ids=item_ids,allocation_ids=allocation_ids)
    # Keep the bounded canonical calculation once. Without this boundary,
    # PostgreSQL can inline its many left joins and rescan the full position
    # relation once per candidate when statistics lag a large receipt update.
    return materialized_cte(select(balances.c.allocation_id,balances.c.remaining_qty,
        balances.c.allocated_qty,balances.c.warehouse_held_qty).cte(name))


def raw_profile_clause(receipt=Receipt):
    return exists(select(1).select_from(Item)
        .join(FactoryItem, FactoryItem.item_id == Item.id)
        .join(MeasurementUnit, MeasurementUnit.id == Item.uom_id)
        .where(Item.id == receipt.item_id, FactoryItem.kind == 'RAW', Item.is_active,
               ~Item.uom_correction_required, MeasurementUnit.is_active).correlate(receipt))


def physical_clause(location=Location, warehouse=Warehouse):
    # The canonical aisle helper refers to Location; callers use that mapper.
    if location is not Location:
        purpose = func.upper(func.btrim(func.coalesce(location.aisle_purpose, '')))
        aisle = and_(location.location_kind == 'AISLE', location.is_active,
            location.allocation_eligible, purpose.in_(('', 'TEMPORARY_STORAGE_DESIGNATION')))
    else:
        aisle = approved_aisle_clause()
    return and_(location.is_active, destination_warehouse_clause(warehouse),
        or_(location.location_kind == 'PHYSICAL', aisle))


def eligible_clause(lot=RawLot, receipt=Receipt, location=Location, warehouse=Warehouse):
    """One SQL policy. No customer label or displayed batch grants ownership."""
    return and_(lot.owner == 'FACTORY', lot.customer_id.is_(None),
        lot.inventory_verified_at.is_not(None), lot.inventory_review_reason.is_(None),
        lot.status.in_(USABLE_TRACE_STATUSES), receipt.stock_issue_status.in_(('CLEAR', 'RESOLVED')),
        receipt.sfda_status.in_(('CLEARED', 'NOT_RECORDED', 'NOT_APPLICABLE')),
        or_(receipt.exp_date.is_(None), receipt.exp_date >= business_today()),
        physical_clause(location, warehouse), raw_profile_clause(receipt),
        ~exists(select(1).where(InventoryStockRemoval.inventory_receipt_id == receipt.id).correlate(receipt)))


def with_balances(statement, *, item_ids=None, allocation_ids=None, only_free=False):
    """Attach read-only net quantities to an existing ORM Position selection.

    The same helper works on zero positions for historical returns. The caller
    owns authorization, row locks and the transaction. Projection annotations
    include ordinary holds; manufacturing hard bookings are subtracted once by
    the booking/requirements service.
    """
    balances = _balance_projection('material_live_balance',
        item_ids=item_ids, allocation_ids=allocation_ids)
    removed = exists(select(1).where(
        InventoryStockRemoval.inventory_receipt_id == Receipt.id).correlate(Receipt))
    on_hand = case((removed, 0), else_=balances.c.remaining_qty)
    other = func.coalesce(balances.c.allocated_qty, 0) + func.coalesce(balances.c.warehouse_held_qty, 0)
    statement=statement.join(balances, balances.c.allocation_id == Position.id)
    if only_free:
        statement=statement.where(on_hand > other)
    options=[with_expression(Position.material_on_hand_qty, on_hand),
             with_expression(Position.material_other_committed_qty, other),
             with_expression(Position.material_profile_valid, raw_profile_clause())]
    # Refreshing an expired ORM identity must never carry a joined projection
    # into a plain PK lookup (which would create a Cartesian balance query).
    for option in options:
        option.propagate_to_loaders=False
    return (statement
        .options(*options)
        .execution_options(apex_factory_stock_projection=True, populate_existing=True))


def stock_rows(item_ids):
    """Only eligible nonempty candidates in FEFO order; no N+1 reads.

    History/return callers use with_balances directly so their zero original
    positions remain available for explicit return validation.
    """
    query = (select(RawLot, Position, Receipt, Location, Warehouse)
        .join(Position, Position.id == RawLot.allocation_id)
        .join(Receipt, Receipt.id == Position.receipt_id)
        .join(Location, Location.id == Position.location_id)
        .join(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(Receipt.item_id.in_(item_ids), eligible_clause())
        .order_by(Receipt.exp_date.asc().nullslast(), RawLot.received_on, RawLot.id))
    candidates=query.with_only_columns(Position.id,maintain_column_froms=True).order_by(None)
    return with_balances(query, allocation_ids=candidates, only_free=True)


def eligible_quantities(item_ids):
    """Compact aggregate source with the same net balance and eligibility."""
    candidates=(select(Position.id).select_from(RawLot)
        .join(Position, Position.id==RawLot.allocation_id)
        .join(Receipt, Receipt.id==Position.receipt_id)
        .join(Location, Location.id==Position.location_id)
        .join(Warehouse, Warehouse.id==Location.warehouse_id)
        .where(Receipt.item_id.in_(item_ids),eligible_clause()))
    balances = _balance_projection('material_quantity_balance', allocation_ids=candidates)
    free = func.greatest(0, balances.c.remaining_qty -
        func.coalesce(balances.c.allocated_qty, 0) - func.coalesce(balances.c.warehouse_held_qty, 0))
    return (select(RawLot.id.label('lot_id'), Receipt.item_id, RawLot.customer_id,
                   free.label('quantity'))
        .select_from(RawLot).join(Position, Position.id == RawLot.allocation_id)
        .join(Receipt, Receipt.id == Position.receipt_id)
        .join(Location, Location.id == Position.location_id)
        .join(Warehouse, Warehouse.id == Location.warehouse_id)
        .join(balances, balances.c.allocation_id == Position.id)
        .where(Receipt.item_id.in_(item_ids), eligible_clause(), free > 0)
        .execution_options(apex_factory_stock_projection=True))


def current_quantity(position):
    value = position.material_on_hand_qty
    if value is None:
        raise ValueError('The live material balance was not loaded. Recalculate the production selection.')
    return max(Decimal(0), Decimal(value))


def free_quantity(position):
    held = position.material_other_committed_qty
    if held is None:
        raise ValueError('The live material commitments were not loaded. Recalculate the production selection.')
    return max(Decimal(0), current_quantity(position) - Decimal(held))


def eligible(lot, position, receipt, location, warehouse):
    """Live-object equivalent of eligible_clause, with canonical net stock."""
    if not (lot.owner == 'FACTORY' and lot.customer_id is None
            and lot.allocation_id == position.id and position.receipt_id == receipt.id
            and position.location_id == location.id and location.warehouse_id == warehouse.id
            and lot.inventory_verified_at is not None and lot.inventory_review_reason is None
            and lot.status in USABLE_TRACE_STATUSES
            and receipt.stock_issue_status in ('CLEAR', 'RESOLVED')
            and receipt.sfda_status in ('CLEARED', 'NOT_RECORDED', 'NOT_APPLICABLE')
            and (not receipt.exp_date or receipt.exp_date >= business_today())
            and location.is_active and warehouse.is_active
            and not protected_quarantine(warehouse)
            and (location.location_kind == 'PHYSICAL' or storage_eligible(location))
            and position.material_profile_valid is True):
        return False
    # A legitimate zero source can receive unused material back. Consumers
    # compare the exact requested issue against free_quantity separately.
    current_quantity(position)
    return True


def attach_inventory_positions(receipt, positions, *, actor_id, new_receipt=False):
    """Attach trace IDs only; never create a second quantity or receipt.

    New ordinary receipts are factory stock only when their native source is
    verified. A placement split of an existing receipt inherits its established
    ownership and restrictions. Unknown historical receipts go through reviewed
    reconciliation instead of receiving an implicit ownership decision.
    """
    from ...extensions import db
    from ...core.timezone import utcnow
    from ...core.audit import add_audit_event
    from ...independent.models import LifeCustomerOrder
    from ..procurement.models import PurchaseOrder, PurchaseOrderLine
    profile = db.session.get(FactoryItem, receipt.item_id)
    if not profile or profile.kind != 'RAW':
        return []
    if not db.session.scalar(select(raw_profile_clause()).select_from(Receipt).where(Receipt.id==receipt.id)):
        raise ValueError('Raw inventory requires an active material with a valid stock unit.')
    traces = list(db.session.scalars(select(RawLot).join(Position, Position.id==RawLot.allocation_id)
        .where(Position.receipt_id==receipt.id).order_by(RawLot.id).with_for_update(of=RawLot)))
    known = {row.allocation_id: row for row in traces}
    missing = [position for position in positions if position.id not in known]
    if not missing:
        return []
    source = traces[0] if traces else None
    if source and any(not _same_trace_restrictions(source, other) for other in traces[1:]):
        raise ValueError('This receipt contains different historical raw ownership or restrictions. Use its exact source position when moving stock.')
    if not source and not new_receipt:
        raise ValueError('This legacy raw receipt needs canonical Inventory trace review before placement. No stock was recreated.')
    supplier_id = None
    if not source:
        if receipt.purchase_order_id or receipt.purchase_order_line_id:
            line = db.session.execute(select(PurchaseOrderLine, PurchaseOrder)
                .join(PurchaseOrder, PurchaseOrder.id==PurchaseOrderLine.purchase_order_id)
                .where(PurchaseOrderLine.id==receipt.purchase_order_line_id,
                    PurchaseOrder.id==receipt.purchase_order_id,
                    PurchaseOrderLine.item_id==receipt.item_id,
                    ~exists(select(1).where(LifeCustomerOrder.purchase_order_id==PurchaseOrder.id).correlate(PurchaseOrder)))
                .with_for_update(of=(PurchaseOrderLine, PurchaseOrder))).one_or_none()
            if not line:
                raise ValueError('Raw procurement receipt source does not match its native supplier PO and item.')
            supplier_id=line[1].supplier_id
        else:
            supplier_id=db.session.scalar(select(Item.supplier_id).where(Item.id==receipt.item_id))
    created=[]
    for position in missing:
        if position.receipt_id != receipt.id:
            raise ValueError('The material position does not belong to the selected Inventory receipt.')
        lot=RawLot(allocation=position, owner=source.owner if source else 'FACTORY',
            customer_id=source.customer_id if source else None,
            supplier_id=source.supplier_id if source else supplier_id,
            received_on=source.received_on if source else business_today(),
            status=source.status if source else INVENTORY_STATUS,
            inventory_verified_at=source.inventory_verified_at if source else utcnow(),
            inventory_review_reason=source.inventory_review_reason if source else None,
            notes=source.notes if source else 'Canonical Inventory receipt')
        db.session.add(lot); created.append(lot)
    db.session.flush()
    add_audit_event(module='inventory',action='raw_inventory_trace_attached',
        summary='Attached immutable raw trace identities to canonical Inventory positions; quantity unchanged.',
        entity_type='inventory_receipt',entity_id=receipt.id,reference=receipt.inventory_ref,actor_id=actor_id,
        metadata={'allocation_ids':[str(row.allocation_id) for row in created],
                  'lot_ids':[str(row.id) for row in created], 'new_receipt':bool(new_receipt)})
    return created


def _same_trace_restrictions(left, right):
    # Verification timestamps describe separate trace creation events. Their
    # presence matters for eligibility; identical timestamps are not required
    # when two otherwise compatible positions of the same receipt are merged.
    fields=('owner','customer_id','supplier_id','status','received_on','inventory_review_reason')
    return (all(getattr(left,key)==getattr(right,key) for key in fields)
            and bool(left.inventory_verified_at)==bool(right.inventory_verified_at))


def inherit_raw_traces(pairs, *, actor_id):
    """Carry exact source trace restrictions to returned/moved raw positions.

    Pairs contain (original_position_id, target_position). The owning service
    must hold the canonical source/receipt locks. One batch query handles all
    source/destination identities; no material lookup runs per displayed line.
    This does not reconcile demand, acquire a later global lock, or change stock.
    """
    from ...extensions import db
    from ...core.audit import add_audit_event
    pairs=list(pairs)
    if not pairs:
        return []
    ids={int(source_id) for source_id,_ in pairs}
    ids.update(int(target.id) for _,target in pairs)
    if len(ids)>4000:
        raise ValueError('Return or move at most 2000 exact stock positions at a time.')
    rows={pid:(rid,kind,lot) for pid,rid,kind,lot in db.session.execute(
        select(Position.id,Position.receipt_id,FactoryItem.kind,RawLot)
        .select_from(Position).join(Receipt,Receipt.id==Position.receipt_id)
        .outerjoin(FactoryItem,FactoryItem.item_id==Receipt.item_id)
        .outerjoin(RawLot,RawLot.allocation_id==Position.id)
        .where(Position.id.in_(ids)))}
    fields=('owner','customer_id','supplier_id','status','received_on',
            'inventory_verified_at','inventory_review_reason')
    created=[]; changed={}; assigned={}
    for source_id,target in pairs:
        source=rows.get(int(source_id)); destination=rows.get(int(target.id))
        if not source or not destination or source[0]!=destination[0] or target.receipt_id!=source[0]:
            raise ValueError('Return source and destination must belong to the same canonical Inventory receipt.')
        receipt_id,kind,lot=source
        if kind!='RAW':
            if lot is not None:
                raise ValueError('The source material identity conflicts with its historical raw trace. Review the source before moving stock.')
            continue
        if lot is None:
            raise ValueError('The exact returned raw position has no verified historical trace. Review its Inventory identity before returning this stock.')
        existing=assigned.get(target.id) or destination[2]
        if existing:
            if not _same_trace_restrictions(existing, lot):
                raise ValueError('Returned stock has different source ownership or restrictions at the selected destination. Select a separate compatible position or review the historical identity.')
            continue
        new=RawLot(allocation=target,notes=lot.notes,**{key:getattr(lot,key) for key in fields})
        db.session.add(new);created.append(new);assigned[target.id]=new
        changed.setdefault(receipt_id,[]).append((int(source_id),target.id,new))
    if created:
        db.session.flush()
        for receipt_id,trace_rows in changed.items():
            add_audit_event(module='inventory',action='raw_inventory_return_trace',
                summary='Returned or moved raw stock retained exact original trace ownership and restrictions; quantity unchanged by trace attachment.',
                entity_type='inventory_receipt',entity_id=receipt_id,actor_id=actor_id,
                metadata={'positions':[{'source_allocation_id':str(source),
                    'destination_allocation_id':str(target),'trace_id':str(lot.id)}
                    for source,target,lot in trace_rows]})
    return created
