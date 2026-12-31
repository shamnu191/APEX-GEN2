"""Celiac purpose on the canonical in-place Holding reservation.

This module has no stock ledger. Existing Holding positions own the physical
reservation; response preparations only claim part of those exact positions.
All mutating callers share the existing Healthcare transaction and receipt locks.
"""
from collections import defaultdict
from math import ceil

from ..transfer_out.stock_labels import FLAVOUR_ON, STOCK_NAME, STOCK_CODE, ItemFlavour
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import joinedload, lazyload
from apex_runtime.sql_cte import materialized_cte

from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import lock_inventory_receipts
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, InventoryStockRemoval
from SIERRA_HEALTHCARE.app.modules.inventory.sfda import SFDA_CLEARED
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.locations.selection import approved_aisle_clause
from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.queries import eligible_sources, source_order
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .accounting import HoldingError, whole
from .models import ACTIVE_STATUSES, WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line, WarehouseStockHoldingPosition as Position


def _claims(name, *, position_ids=None, exclude_preparation_id=None, exclude_claim_ids=None):
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac_preparation import active_celiac_claims_statement
    return active_celiac_claims_statement(position_ids=position_ids,
        exclude_preparation_id=exclude_preparation_id, exclude_claim_ids=exclude_claim_ids).subquery(name)


def pool_positions_statement(*, item_id=None, warehouse_id=None, position_ids=None,
                             exclude_preparation_id=None, exclude_claim_ids=None, user=None):
    """One eligible exact pool position, with its currently unclaimed quantity."""
    claims = _claims('celiac_pending_position_claims', position_ids=position_ids,
                     exclude_preparation_id=exclude_preparation_id, exclude_claim_ids=exclude_claim_ids)
    pool_sources = (select(Position.inventory_allocation_id).join(Line, Line.id == Position.holding_line_id)
        .join(Holding, Holding.id == Line.holding_id).where(Holding.purpose == 'CELIAC',
            Holding.reservation_mode == 'IN_PLACE', Holding.status.in_(ACTIVE_STATUSES), Position.allocated_qty > 0))
    if item_id is not None:
        pool_sources = pool_sources.where(Line.item_id == whole(item_id, 'Item'))
    if warehouse_id is not None:
        pool_sources = pool_sources.where(Holding.warehouse_id == whole(warehouse_id, 'Warehouse'))
    if position_ids is not None:
        pool_sources = pool_sources.where(Position.id.in_(position_ids))
    canonical_balances = inventory_location_balance_subquery('celiac_pool_physical_balance',
        allocation_ids=pool_sources.distinct())
    # Keep the authoritative balance projection as one scoped computation.
    # Flattening its ledger joins into the pool identity checks can underestimate
    # rows and rescan the complete balance aggregate for every held position,
    # especially when PostgreSQL plans the grouped item-count query.
    balances = materialized_cte(select(canonical_balances.c.allocation_id,
        canonical_balances.c.raw_remaining_qty, canonical_balances.c.allocated_qty,
        canonical_balances.c.warehouse_held_qty).cte('celiac_pool_validated_balances'))
    available = func.greatest(0, Position.allocated_qty - func.coalesce(claims.c.quantity, 0))
    physical = and_(Location.location_kind == 'PHYSICAL', Location.is_system.is_(False),
        or_(Warehouse.is_rack_based.is_(False), and_(Location.rack.is_not(None), Location.rack != '',
            Location.level.is_not(None), Location.level != '')))
    stmt = (select(Position.id.label('holding_position_id'), Line.id.label('holding_line_id'),
        Holding.id.label('holding_id'), Holding.display_reference.label('holding_reference'),
        Position.inventory_receipt_id.label('inventory_id'), Position.inventory_allocation_id.label('allocation_id'),
        Position.location_id, Holding.warehouse_id, Item.id.label('item_id'), STOCK_CODE, STOCK_NAME,
        Item.nupco_code, Item.item_type, InventoryReceipt.batch, InventoryReceipt.mfg_date, InventoryReceipt.exp_date,
        Warehouse.warehouse_code, Location.rack, Location.level, Location.location_kind, Location.aisle_name,
        Position.allocated_qty.label('held_qty'), func.coalesce(claims.c.quantity, 0).label('pending_qty'),
        available.label('available_qty'))
        .select_from(Position).join(Line, Line.id == Position.holding_line_id)
        .join(Holding, Holding.id == Line.holding_id)
        .join(InventoryReceiptLocation, InventoryReceiptLocation.id == Position.inventory_allocation_id)
        .join(InventoryReceipt, InventoryReceipt.id == Position.inventory_receipt_id)
        .outerjoin(ItemFlavour, FLAVOUR_ON)
        .join(Item, Item.id == Line.item_id).join(Location, Location.id == Position.location_id)
        .join(Warehouse, Warehouse.id == Holding.warehouse_id)
        .join(balances, balances.c.allocation_id == Position.inventory_allocation_id)
        .outerjoin(claims, claims.c.holding_position_id == Position.id)
        .where(Holding.purpose == 'CELIAC', Holding.reservation_mode == 'IN_PLACE',
            Holding.status.in_(ACTIVE_STATUSES), Position.allocated_qty > 0,
            Position.physical_moved_at.is_(None), Position.movement_activity_id.is_(None),
            InventoryReceiptLocation.receipt_id == Position.inventory_receipt_id,
            InventoryReceiptLocation.location_id == Position.location_id,
            InventoryReceipt.item_id == Line.item_id, Location.warehouse_id == Holding.warehouse_id,
            InventoryReceipt.inventory_reset_run_id.is_(None),
            ~select(InventoryStockRemoval.id).where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id).exists(),
            InventoryReceipt.sfda_status == SFDA_CLEARED, InventoryReceipt.stock_issue_status != 'ACTIVE',
            InventoryReceipt.exp_date >= business_today(), Item.is_active.is_(True),
            Warehouse.is_active.is_(True), Location.is_active.is_(True), or_(physical, approved_aisle_clause()),
            balances.c.raw_remaining_qty >= balances.c.allocated_qty + balances.c.warehouse_held_qty,
            available > 0))
    if item_id is not None:
        stmt = stmt.where(Item.id == whole(item_id, 'Item'))
    if warehouse_id is not None:
        stmt = stmt.where(Holding.warehouse_id == whole(warehouse_id, 'Warehouse'))
    if position_ids is not None:
        stmt = stmt.where(Position.id.in_(position_ids))
    if user is not None:
        stmt = stmt.where(item_cost_visibility_predicate(user))
    return stmt


def pool_items_statement(*, item_id=None, warehouse_id=None, query='', exclude_preparation_id=None,
                         exclude_claim_ids=None, user=None):
    positions = pool_positions_statement(item_id=item_id, warehouse_id=warehouse_id,
        exclude_preparation_id=exclude_preparation_id, exclude_claim_ids=exclude_claim_ids,
        user=user).subquery('celiac_eligible_pool_positions')
    stmt = (select(positions.c.item_id, positions.c.item_code, positions.c.item_name,
        positions.c.nupco_code, positions.c.item_type,
        func.sum(positions.c.available_qty).label('available_qty'))
        .group_by(positions.c.item_id, positions.c.item_code, positions.c.item_name,
            positions.c.nupco_code, positions.c.item_type))
    term = str(query or '').strip()[:200]
    if term:
        pattern = '%' + term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        stmt = stmt.where(or_(*(positions.c[key].ilike(pattern, escape='\\')
            for key in ('item_name', 'item_code', 'nupco_code'))))
    return stmt.order_by(positions.c.item_name, positions.c.item_code, positions.c.item_id)


def lock_pool_positions(position_ids):
    """Serialize claims/release/acceptance at the same Holding and receipt roots."""
    ids = tuple(sorted({whole(value, 'Celiac Holding position') for value in position_ids}))
    if not ids or len(ids) > 5000:
        raise HoldingError('Select between 1 and 5,000 Celiac Holding positions.')
    holding_ids = tuple(sorted(set(db.session.scalars(select(Line.holding_id)
        .join(Position, Position.holding_line_id == Line.id).where(Position.id.in_(ids))))))
    holdings = list(db.session.scalars(select(Holding).where(Holding.id.in_(holding_ids))
        .order_by(Holding.id).options(lazyload('*')).with_for_update(of=Holding)
        .execution_options(populate_existing=True)))
    if any(h.purpose != 'CELIAC' or h.reservation_mode != 'IN_PLACE' or h.status not in ACTIVE_STATUSES for h in holdings):
        raise HoldingError('A selected position no longer belongs to an active Celiac Holding pool.')
    receipt_ids = tuple(db.session.scalars(select(Position.inventory_receipt_id)
        .where(Position.id.in_(ids)).distinct()))
    receipts, sources = lock_inventory_receipts(receipt_ids)
    positions = list(db.session.scalars(select(Position).where(Position.id.in_(ids)).order_by(Position.id)
        .options(joinedload(Position.line)).with_for_update(of=Position).execution_options(populate_existing=True)))
    if {int(p.id) for p in positions} != set(ids):
        raise HoldingError('A selected Celiac Holding stock position no longer exists.')
    for position in positions:
        if position.allocated_qty <= 0 or position.physical_moved_at is not None:
            raise HoldingError('A selected Celiac Holding position has already been consumed or moved.')
    return {int(p.id): p for p in positions}, sources


def select_fefo(item_id, quantity, *, warehouse_id=None, exclude_preparation_id=None,
                exclude_claim_ids=None, user=None):
    """Reuse the authoritative FEFO share planner with exact Holding position IDs."""
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.planning import fefo_shares
    amount = whole(quantity, 'Qty to Allocate')
    statement = pool_positions_statement(item_id=item_id, warehouse_id=warehouse_id,
        exclude_preparation_id=exclude_preparation_id, exclude_claim_ids=exclude_claim_ids,
        user=user).subquery('celiac_fefo_candidates')
    order = (*source_order(statement.c), statement.c.holding_position_id)
    ranked = select(*statement.c, func.coalesce(func.sum(statement.c.available_qty).over(
        order_by=order, rows=(None, -1)), 0).label('preceding_qty')).subquery('celiac_fefo_prefix')
    # Fetch only the earliest positions needed for this quantity, even when a
    # warehouse has years of later-expiry pool stock for the same Item.
    rows = list(db.session.execute(select(*(ranked.c[name] for name in statement.c.keys()))
        .where(ranked.c.preceding_qty < amount).order_by(*source_order(ranked.c),
            ranked.c.holding_position_id).limit(5001)).mappings())
    if not rows:
        raise HoldingError('No eligible Celiac Held Qty is available for this item.')
    if len(rows) > 5000:
        raise HoldingError('More than 5,000 stock positions match. Select a Warehouse to narrow this allocation.')
    lock_pool_positions([r['holding_position_id'] for r in rows])
    # Another requester can have claimed/released stock before our locks arrived.
    # Never include a newly created position that was absent from our lock set.
    locked_ids = [int(r['holding_position_id']) for r in rows]
    initial_quantity = sum(int(r['available_qty']) for r in rows)
    rows = list(db.session.execute(select(statement).where(statement.c.holding_position_id.in_(locked_ids))
        .order_by(*source_order(statement.c), statement.c.holding_position_id)).mappings())
    by_id = {int(r['holding_position_id']): r for r in rows}
    free = {identity: int(row['available_qty']) for identity, row in by_id.items()}
    shares = list(fefo_shares(list(by_id), free, amount))
    if sum(qty for _, _, qty in shares) != amount:
        if initial_quantity >= amount:
            raise HoldingError('Eligible Celiac Held Qty changed while the allocation was being prepared. Retry Add to Response to refresh the FEFO selection.')
        raise HoldingError(f'Only {sum(free.values()):,} eligible Celiac held units remain for this item.')
    return [dict(by_id[identity], quantity=qty) for _, identity, qty in shares]


class HoldingReviewChanged(HoldingError):
    """Reject a stale review even when a smaller requested release would still fit."""


def booked_quantities(ids):
    """Current bookings for accepted pool claims, grouped by exact source position.

    An accepted claim has already left the pool in the same transaction as its
    booking. Never deduct it again or infer it from unrelated stock on the rack.
    """
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
        CeliacResponseAllocation as Claim, CeliacResponsePreparation as Prep,
        DeliveryRequestOfferAllocationLine as Allocation, DeliveryRequestOfferLine as OfferLine)
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking as Booking
    if not ids:
        return {}
    return {int(pid): int(quantity) for pid, quantity in db.session.execute(
        select(Claim.holding_position_id, func.sum(Claim.quantity))
        .join(Prep, Prep.id == Claim.preparation_id)
        .join(Allocation, Allocation.id == Claim.offer_allocation_id)
        .join(OfferLine, and_(OfferLine.id == Allocation.offer_line_id, OfferLine.offer_id == Prep.offer_id))
        .join(Booking, and_(Booking.source_delivery_request_line_id == OfferLine.delivery_request_line_id,
                            Booking.source_workflow_cycle == Prep.workflow_cycle))
        .where(Claim.holding_position_id.in_(ids), Claim.released_at.is_(None), Prep.status == 'ACCEPTED',
               Booking.status == 'AWAITING_DELIVERY')
        .group_by(Claim.holding_position_id))}


def review_version(positions, claimed, booked):
    from hashlib import sha256
    values = sorted((int(p.id), int(p.holding_line_id), int(p.location_id), int(p.inventory_receipt_id),
                     int(p.inventory_allocation_id), int(p.allocated_qty),
                     int(claimed.get(p.id, 0)), int(booked.get(p.id, 0))) for p in positions)
    return sha256(repr(values).encode('ascii')).hexdigest()


def assert_release_available(plan, positions, reviewed):
    ids = [int(p.id) for p in positions]
    claims = _claims('celiac_release_pending', position_ids=ids)
    claimed = dict(db.session.execute(select(claims.c.holding_position_id, claims.c.quantity)).all())
    if reviewed != review_version(positions, claimed, booked_quantities(ids)):
        raise HoldingReviewChanged('Holding quantities changed. Review the current balances before confirming again.')
    by_id = {int(p.id): p for p in positions}
    for step in plan:
        committed = int(claimed.get(step.position_id, 0))
        free = int(by_id[step.position_id].allocated_qty) - committed
        if int(step.quantity) > free:
            raise HoldingError(f'Holding position {step.position_id} has {committed:,} units committed to active Celiac responses. '
                f'Only {max(0, free):,} units can be released.')


def pool_detail_quantities(holding_id, positions):
    """Two bounded aggregates retain exact used/released/cancelled position history."""
    from .queries import celiac_action_quantities_subquery
    ids = [int(p.id) for p in positions]
    claims = _claims('celiac_detail_pending', position_ids=ids)
    claimed = dict(db.session.execute(select(claims.c.holding_position_id, claims.c.quantity)).all()) if ids else {}
    actions = celiac_action_quantities_subquery('celiac_detail_actions', holding_ids=(holding_id,), by_position=True)
    events = {int(row['identity']): {key: int(row[key] or 0) for key in
        ('used_qty', 'all_released_qty', 'cancelled_qty')}
        for row in db.session.execute(select(actions)).mappings()}
    staged = defaultdict(int)
    for position in positions:
        staged[int(position.holding_line_id)] += events.get(int(position.id), {}).get('used_qty', 0)
    return {int(pid): int(qty) for pid, qty in claimed.items()}, dict(staged), events


def authorized_request_links(user, request_ids):
    """Expose references only through the same Warehouse/requester read scopes."""
    from flask import url_for
    from sqlalchemy import case, false
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.approval_services import full_request_scope_predicate, warehouse_approved_predicate
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import _request_access_predicate
    ids = tuple({int(value) for value in request_ids})
    if not ids:
        return {}
    wh = (and_(full_request_scope_predicate(user), warehouse_approved_predicate())
          if module_permissions(user, 'warehouse_delivery_requests').view else false())
    requester = (_request_access_predicate(user)
          if module_permissions(user, 'operations_delivery_request').view else false())
    rows = db.session.execute(select(DeliveryRequest.id, DeliveryRequest.request_ref,
        case((wh, 'warehouse'), else_='requester').label('view_scope'))
        .where(DeliveryRequest.id.in_(ids), or_(wh, requester))).mappings()
    return {int(row['id']): {'request_id': str(row['id']), 'request_ref': row['request_ref'],
        'url': url_for('delivery_requests.request_details' if row['view_scope'] == 'warehouse'
            else 'delivery_requests.operations_request_details', request_id=row['id'])} for row in rows}


def pending_commitments(user, positions):
    """Request labels reuse the canonical live-claim predicate, never a second reservation rule."""
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac_preparation import active_celiac_claims_statement
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import CeliacResponseAllocation as Claim, DeliveryRequest
    ids = tuple(int(position.id) for position in positions)
    if not ids:
        return []
    stmt = active_celiac_claims_statement(position_ids=ids).with_only_columns(
        Claim.holding_position_id, DeliveryRequest.id.label('request_id'), func.sum(Claim.quantity).label('quantity'))
    rows = list(db.session.execute(stmt.group_by(None).group_by(Claim.holding_position_id, DeliveryRequest.id)).mappings())
    links = authorized_request_links(user, (row['request_id'] for row in rows))
    # Unavailable request identities stay private; its protected quantity is visible.
    return [{'holding_position_id': str(row['holding_position_id']), 'quantity': str(int(row['quantity'])),
        **links.get(int(row['request_id']), {'request_ref': 'Restricted Delivery Request'})} for row in rows]


def create_celiac_holding(**kwargs):
    from .services import create_holding
    return create_holding(**kwargs, holding_purpose='CELIAC')


def holding_workflow(detail):
    """Project the authorized detail response without rereading its ledgers."""
    from apex_runtime.workflow import line, stage, workflow
    def quantities(key):
        return [line(row['id'], str(row.get('item_code') or '') + ' · ' + row['item_name'],
            int(row['held_qty']), int(row[key]), unit=row.get('uom') or 'PCS',
            reason='Batch ' + str(row.get('batch') or '—') + ' · ' + row['original_location'])
            for row in detail['lines']]
    stages = [stage('created', 'Created', (), state='completed', quantities=False,
        at=detail['created_at'], actor=detail['created_by'], reference=detail['holding_ref']),
        stage('held', 'Qty Remaining', quantities('remaining_qty'),
            state='current' if int(detail['remaining_qty']) else 'pending',
            note=f"Pending responses: {int(detail['pending_qty']):,}; available for allocation: {int(detail['available_qty']):,}."),
        stage('used', 'Qty Used', quantities('used_qty'), note='Accepted Celiac response quantities only; later Transfer Out is not counted again.'),
        stage('released', 'Released', quantities('released_qty'), note='Unused quantities explicitly released to ordinary inventory.')]
    if int(detail['cancelled_qty']):
        stages.append(stage('cancelled', 'Cancelled', quantities('cancelled_qty'), state='cancelled', reason=detail['cancel_reason']))
    stages.append(stage('closed', 'Closed', (), state='completed' if int(detail['remaining_qty']) == 0 else 'pending', quantities=False))
    return workflow('holding', detail['id'], detail['holding_ref'], stages,
        note='Celiac stock remains logically reserved until accepted usage or an authorized release or cancellation.')


def consume_for_acceptance(claims, *, request_row, offer, actor_id, booking_allocation_map):
    """Convert only accepted pool ownership into canonical BOOKED staging.

    The authorized Delivery Request acceptance service owns this transaction,
    locks the request/preparation and creates its ordinary booking allocations
    before calling here. No commit, Transfer Out, booking or coverage is created
    here. Historical response stock identities remain at their original source.
    """
    from uuid import NAMESPACE_URL, uuid5
    from SIERRA_HEALTHCARE.app.core.models import User
    from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
    from SIERRA_HEALTHCARE.app.core.timezone import utcnow
    from SIERRA_HEALTHCARE.app.modules.inventory.eligibility import ensure_receipt_eligible
    from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import ensure_holding_location, post_internal_movement, validate_return_location
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBatchAllocation, OperationsBatchAllocationLine, OperationsBooking
    from .booked import _move_owner
    from .models import WarehouseBookingStagingOrigin as Origin, WarehouseHoldingActionLine as ActionLine
    from .services import _audit, _new_action, _request, _validate_reconciliation

    actor = whole(actor_id, 'Accepting user')
    user = db.session.get(User, actor)
    if not user or not user.is_active:
        raise PermissionError('An active authorized accepting user is required.')
    if not offer.celiac_holding_response or offer.status != 'ACCEPTED' or request_row.status != 'ACCEPTED' \
            or offer.delivery_request_id != request_row.id or offer.workflow_cycle != request_row.workflow_cycle:
        raise HoldingError('Only an accepted current Celiac Holding response can move its reserved stock.')
    claims = list(claims)
    if not claims or len(claims) > 5000:
        raise HoldingError('The accepted response must retain its exact Celiac Holding allocations.')
    positions, inventory = lock_pool_positions(c.holding_position_id for c in claims)
    preparation_ids = {int(c.preparation_id) for c in claims}
    if len(preparation_ids) != 1 or any(c.released_at is not None for c in claims):
        raise HoldingError('The accepted response contains released or mixed preparation allocations.')
    by_position, by_source, by_owner = defaultdict(int), defaultdict(int), defaultdict(int)
    claims_by_source, claims_by_position = defaultdict(list), defaultdict(list)
    owners = {int(key): value for key, value in booking_allocation_map.items()}
    for claim in claims:
        position = positions[int(claim.holding_position_id)]
        owner = owners.get(int(claim.offer_allocation_id or 0))
        quantity = whole(claim.quantity, 'Accepted allocation quantity')
        if not isinstance(owner, OperationsBatchAllocationLine) or not owner.id:
            raise HoldingError('An accepted stock allocation has no permanent booking allocation identity.')
        identity = (int(position.inventory_receipt_id), int(position.inventory_allocation_id), int(position.location_id))
        if identity != (int(claim.inventory_receipt_id), int(claim.inventory_allocation_id), int(claim.location_id)) \
                or identity != (int(owner.inventory_receipt_id), int(owner.inventory_allocation_id), int(owner.location_id)) \
                or int(position.line.item_id) != int(claim.item_id):
            raise HoldingError('An accepted allocation no longer matches its original item, batch and location identities.')
        by_position[int(position.id)] += quantity
        by_source[int(position.inventory_allocation_id)] += quantity
        by_owner[int(claim.offer_allocation_id)] += quantity
        claims_by_source[int(position.inventory_allocation_id)].append(claim)
        claims_by_position[int(position.id)].append(claim)

    competing = _claims('celiac_accept_competing_claims', position_ids=tuple(positions),
        exclude_preparation_id=next(iter(preparation_ids)))
    pending = dict(db.session.execute(select(competing.c.holding_position_id, competing.c.quantity)).all())
    for pid, quantity in by_position.items():
        if quantity + int(pending.get(pid, 0)) > int(positions[pid].allocated_qty):
            raise HoldingError('The accepted Celiac quantity is no longer available after other pending responses.')
    owner_ids = [owners[key].allocation_id for key in by_owner]
    booking_rows = list(db.session.execute(select(OperationsBatchAllocation.id.label('allocation_id'),
        OperationsBatchAllocation.status, OperationsBooking.id.label('booking_id'),
        OperationsBooking.booking_header_id, OperationsBooking.source_workflow_cycle)
        .join(OperationsBooking, OperationsBooking.id == OperationsBatchAllocation.operations_booking_id)
        .where(OperationsBatchAllocation.id.in_(owner_ids))).mappings())
    booking_by_allocation = {int(r['allocation_id']): r for r in booking_rows}
    for key, quantity in by_owner.items():
        owner = owners[key]
        booking = booking_by_allocation.get(int(owner.allocation_id))
        if not booking or booking['status'] != 'ACTIVE' or booking['source_workflow_cycle'] != request_row.workflow_cycle \
                or quantity != int(owner.allocated_qty) - int(owner.issued_qty):
            raise HoldingError('The accepted booking reservation does not match the exact Celiac allocation quantity.')

    balance_query = inventory_location_balance_subquery('celiac_accept_before', allocation_ids=tuple(by_source))
    balances = {int(r.allocation_id): r for r in db.session.execute(select(balance_query))}
    destinations = {}
    for aid, quantity in by_source.items():
        source, balance = inventory[aid], balances.get(aid)
        ensure_receipt_eligible(source.receipt, source.location, error_type=HoldingError)
        validate_return_location(source.location, source.location.warehouse_id)
        # The just-created booking replaces this pool reservation atomically.
        # Credit exactly its accepted quantity during this transient overlap.
        if balance is None or int(balance.raw_remaining_qty) < quantity or \
                int(balance.raw_remaining_qty) < int(balance.allocated_qty) + int(balance.warehouse_held_qty) - quantity:
            raise HoldingError('Physical stock no longer covers the accepted quantity and its other reservations.')
        wid = int(source.location.warehouse_id)
        if wid not in destinations:
            destinations[wid] = ensure_holding_location(wid, actor)

    reason = f'{request_row.request_ref}: accepted Celiac response {offer.offer_ref}'
    source_holdings = {int(p.line.holding_id): p.line.holding for p in positions.values()}
    actions, action_changes = {}, defaultdict(list)
    for hid, holding in sorted(source_holdings.items()):
        token = str(uuid5(NAMESPACE_URL, f'apex:celiac:accept:{offer.id}:pool:{hid}'))
        _, digest, previous = _request(actor, token, 'RELEASE', {'offer_id': offer.id,
            'preparation_id': next(iter(preparation_ids)), 'holding_id': hid,
            'positions': sorted((pid, qty) for pid, qty in by_position.items() if positions[pid].line.holding_id == hid)})
        if previous:
            raise HoldingError('This response has already converted its Celiac Holding allocation.')
        actions[hid] = _new_action(holding, actor, 'RELEASE', token, digest, reason)
    before_position = {pid: int(positions[pid].allocated_qty) for pid in by_position}
    for pid, quantity in by_position.items():
        positions[pid].allocated_qty -= quantity
    db.session.flush()

    movements = {}
    for aid, quantity in sorted(by_source.items()):
        source = inventory[aid]
        target, activity = post_internal_movement(source=source,
            destination=destinations[int(source.location.warehouse_id)], quantity=quantity,
            actor_id=actor, reason=reason, metadata={'movement_type': 'CELIAC_ACCEPTED_HOLDING',
                'delivery_request_id': request_row.id, 'offer_id': offer.id,
                'preparation_id': next(iter(preparation_ids)),
                'response_allocation_ids': [int(c.id) for c in claims_by_source[aid]],
                'holding_position_ids': sorted({int(c.holding_position_id) for c in claims_by_source[aid]}),
                'original_location_id': source.location_id, 'original_allocation_id': aid})
        movements[aid] = (target, activity)

    staged_holdings, staged_lines, staged_changes = {}, {}, defaultdict(list)
    for key, quantity in sorted(by_owner.items()):
        owner = owners[key]
        aid = int(owner.inventory_allocation_id)
        source, (target, activity) = inventory[aid], movements[aid]
        booking = booking_by_allocation[int(owner.allocation_id)]
        stage_key = (int(source.location.warehouse_id), int(booking['booking_header_id']))
        holding = staged_holdings.get(stage_key)
        if holding is None:
            holding = Holding(holding_ref=next_serial_reference('WHH'), warehouse_id=stage_key[0],
                held_for=(request_row.hospital_name or request_row.request_ref)[:255], remarks=reason,
                reservation_mode='BOOKED', purpose='GENERAL', status='ACTIVE', created_by=actor)
            db.session.add(holding); db.session.flush()
            db.session.add(Origin(holding_id=holding.id, source_kind='BOOKING', booking_header_id=stage_key[1]))
            staged_holdings[stage_key] = holding
        line_key = (int(holding.id), int(booking['booking_id']), aid)
        line = staged_lines.get(line_key)
        if line is None:
            line = Line(holding_id=holding.id, item_id=source.receipt.item_id,
                inventory_receipt_id=source.receipt_id, original_allocation_id=aid,
                original_location_id=source.location_id, operations_booking_id=booking['booking_id'],
                held_qty=quantity, transferred_qty=0)
            db.session.add(line); db.session.flush()
            staged_lines[line_key] = line
            position = Position(holding_line_id=line.id, inventory_receipt_id=source.receipt_id,
                inventory_allocation_id=target.id, location_id=target.location_id,
                allocated_qty=quantity, physical_moved_at=utcnow(), movement_activity_id=activity.id,
                return_location_id=source.location_id)
            db.session.add(position); db.session.flush()
            line._celiac_staging_position = position
        else:
            line.held_qty += quantity
            line._celiac_staging_position.allocated_qty += quantity
        moved_owner, owner_change = _move_owner(owner, target, quantity)
        staged_changes[int(holding.id)].append({'offer_allocation_id': key,
            'booking_allocation_id': moved_owner.id, 'booking_line_id': booking['booking_id'],
            'holding_line_id': line.id, 'holding_position_id': line._celiac_staging_position.id,
            'movement_activity_id': activity.id, 'quantity': quantity, **owner_change})

    for pid, quantity in sorted(by_position.items()):
        position = positions[pid]
        aid, hid = int(position.inventory_allocation_id), int(position.line.holding_id)
        target, activity = movements[aid]
        db.session.add(ActionLine(action_id=actions[hid].id, holding_line_id=position.holding_line_id,
            holding_position_id=pid, inventory_receipt_id=position.inventory_receipt_id,
            inventory_allocation_id=aid, location_id=position.location_id, quantity=quantity,
            held_before_qty=before_position[pid], held_after_qty=position.allocated_qty,
            movement_activity_id=activity.id, destination_allocation_id=target.id,
            destination_location_id=target.location_id))
        action_changes[hid].append({'holding_line_id': position.holding_line_id,
            'holding_position_id': pid, 'response_allocation_ids': [int(c.id) for c in claims_by_position[pid]],
            'inventory_allocation_id': aid, 'location_id': position.location_id, 'quantity': quantity,
            'movement_activity_id': activity.id, 'destination_allocation_id': target.id,
            'destination_location_id': target.location_id, 'offer_id': offer.id, 'request_id': request_row.id})
    db.session.flush()
    for hid, holding in source_holdings.items():
        _validate_reconciliation(hid)
        _audit(holding, actions[hid], action_changes[hid])
    for holding in staged_holdings.values():
        token = str(uuid5(NAMESPACE_URL, f'apex:celiac:accept:{offer.id}:stage:{holding.id}'))
        _, digest, previous = _request(actor, token, 'CREATE', {'offer_id': offer.id, 'holding_id': holding.id})
        action = _new_action(holding, actor, 'CREATE', token, digest, reason)
        _validate_reconciliation(holding.id)
        _audit(holding, action, staged_changes[int(holding.id)])
    final = inventory_location_balance_subquery('celiac_accept_final',
        allocation_ids=tuple(set(by_source) | {int(target.id) for target, _ in movements.values()}))
    if any(int(r.raw_remaining_qty) < int(r.allocated_qty) + int(r.warehouse_held_qty)
           for r in db.session.execute(select(final))):
        raise HoldingError('Accepted Celiac stock no longer reconciles with its exact reservations.')
    return {'holding_ids': [str(h.id) for h in staged_holdings.values()],
        'movement_ids': [str(activity.id) for _, activity in movements.values()]}


def _require_create(user):
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != 'healthcare' or not getattr(user, 'is_active', False) or not module_permissions(user, 'warehouse_stock_holdings').view \
            or not module_permissions(user, 'warehouse_holding_create').edit:
        raise PermissionError('Warehouse Holding creation permission is required.')


def available_items(user, *, query='', page=1):
    """Use Item Master search without evaluating stock before quantity entry."""
    from SIERRA_HEALTHCARE.app.modules.items.queries import item_list_statement
    _require_create(user)
    master = item_list_statement(str(query or '').strip()[:200], include_inactive=False,
        user=user).order_by(None).subquery('celiac_holding_item_master')
    total = int(db.session.scalar(select(func.count()).select_from(master)) or 0)
    page = min(max(1, int(page or 1)), max(1, ceil(total / 20)))
    rows = db.session.execute(select(master.c.id, master.c.item_name, master.c.item_code,
        master.c.nupco_code, master.c.item_ref, master.c.stock_uom).order_by(master.c.item_name, master.c.item_code, master.c.id)
        .limit(20).offset((page - 1) * 20)).mappings()
    return {'rows': [{'item_id': str(row['id']), 'item_name': row['item_name'],
        'item_code': row['item_code'], 'nupco_code': row['nupco_code'], 'item_ref': row['item_ref'],
        'uom': 'PCS' if row['stock_uom'] == 'H87' else (row['stock_uom'] or 'units')} for row in rows],
        'page': page, 'pages': max(1, ceil(total / 20)), 'total': total}


def available_sources(user, *, warehouse_id, item_id=None, required_qty=None, query='', page=1, preview=False):
    """Preview only the chosen item. Before a warehouse is chosen return a total only."""
    _require_create(user)
    wid = None if preview and not warehouse_id else whole(warehouse_id, 'Warehouse')
    iid = whole(item_id, 'Item')
    required = None if preview else whole(required_qty, 'Quantity to Hold')
    sources = eligible_sources(wid, (iid,)).where(item_cost_visibility_predicate(user)).subquery('celiac_new_pool_sources')
    if wid is None:
        available = db.session.scalar(select(func.coalesce(func.sum(sources.c.available_qty), 0)))
        return {'item_id': str(iid), 'total_available_qty': str(available)}
    stmt = select(sources)
    term = str(query or '').strip()[:200]
    if term:
        pattern = '%' + term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        stmt = stmt.where(or_(*(sources.c[key].ilike(pattern, escape='\\')
            for key in ('item_name', 'item_code', 'nupco_code', 'batch', 'rack', 'level'))))
    stats = db.session.execute(select(func.count(), func.coalesce(func.sum(sources.c.available_qty), 0))
        .select_from(sources)).one()
    # Search is optional within this Item; the available total always describes
    # all eligible stock for its Warehouse, not merely a visible search page.
    total = int(db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0) if term else int(stats[0])
    page = min(max(1, int(page or 1)), max(1, ceil(total / 20)))
    rows = list(db.session.execute(stmt.order_by(*source_order(sources.c))
        .limit(20).offset((page - 1) * 20)).mappings())
    return {'rows': [serialize_pool_position(row) for row in rows], 'page': page,
        'pages': max(1, ceil(total / 20)), 'total': total, 'item_id': str(iid),
        'required_qty': str(required) if required else None, 'total_available_qty': str(int(stats[1]))}


def serialize_pool_position(row):
    data = {key: (str(value) if key.endswith('_id') or key.endswith('_qty') or key == 'quantity'
        else value.isoformat() if key in {'mfg_date', 'exp_date'} and value else value)
        for key, value in row.items() if key != 'supplier_email'}
    data['location'] = format_location_display(row['warehouse_code'], row['rack'], row['level'],
        location_kind=row['location_kind'], aisle_name=row.get('aisle_name'))
    return data
