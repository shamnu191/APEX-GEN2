"""Exact Life physical stock selection for canonical FactoryFlow loads."""
from collections import defaultdict
import json

from sqlalchemy import func, select
from sqlalchemy.orm import joinedload, selectinload

from ...extensions import db
from ..inventory.balances import inventory_location_balance_subquery
from ..inventory.models import InventoryReceiptLocation as Position
from ..locations.models import Location
from .production_models import Batch, BatchAllocation
from .shipping_models import (Load, LoadLine, LoadPick, LoadPickPosition,
                              PreparedPickTransfer, PreparedPositionRelease)


def pick_remaining_expression():
    transferred = select(func.coalesce(func.sum(PreparedPickTransfer.qty), 0)).where(
        PreparedPickTransfer.source_pick_id == LoadPick.id).correlate(LoadPick).scalar_subquery()
    return LoadPick.qty - transferred


def position_remaining_expression():
    released = select(func.coalesce(func.sum(PreparedPositionRelease.qty), 0)).where(
        PreparedPositionRelease.source_position_id == LoadPickPosition.id).correlate(LoadPickPosition).scalar_subquery()
    return LoadPickPosition.qty - released


def submitted(data, allocations):
    """Only explicit manual choices cross the browser boundary; FEFO is proposed live."""
    from .production import _whole
    raw = data.get('source_positions') or []
    if isinstance(raw, str):
        if len(raw) > 250000:
            raise ValueError('Too many selected source positions.')
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            raise ValueError('Check the selected source positions.') from None
    if not isinstance(raw, list) or len(raw) > 200:
        raise ValueError('Choose up to 200 manual batch allocations.')
    result = {}
    for entry in raw:
        if not isinstance(entry, dict):
            raise ValueError('Invalid manual source selection.')
        aid = _whole(entry.get('allocation_id'), minimum=1)
        picks = entry.get('positions')
        if aid not in allocations or aid in result or not isinstance(picks, list) or not 1 <= len(picks) <= 100:
            raise ValueError('Select exact source positions for each selected batch once.')
        values = {}
        for pick in picks:
            if not isinstance(pick, dict):
                raise ValueError('Invalid selected source position.')
            pid = _whole(pick.get('position_id'), minimum=1)
            qty = _whole(pick.get('qty'), minimum=1)
            if pid in values:
                raise ValueError('Select each source position once per batch.')
            values[pid] = qty
        if sum(values.values()) != allocations[aid]:
            raise ValueError('Manual source quantities must equal the selected dispatch quantity for each batch.')
        result[aid] = values
    return result


def reserved(position_ids, *, exclude_load=None):
    amount = position_remaining_expression()
    stmt = (select(LoadPickPosition.position_id, func.sum(amount))
        .join(LoadPick, LoadPick.id == LoadPickPosition.pick_id)
        .join(LoadLine, LoadLine.id == LoadPick.load_line_id).join(Load, Load.id == LoadLine.load_id)
        .where(LoadPickPosition.position_id.in_(position_ids), Load.dispatch_id.is_(None), Load.approval != 'CANCELLED', amount > 0))
    if exclude_load:
        stmt = stmt.where(Load.id != exclude_load)
    return {pid: int(qty) for pid, qty in db.session.execute(stmt.group_by(LoadPickPosition.position_id))}


def legacy_reserved(batch_ids, *, exclude_load=None):
    amount = pick_remaining_expression()
    stmt = (select(BatchAllocation.batch_id, func.sum(amount))
        .join(LoadPick, LoadPick.allocation_id == BatchAllocation.id)
        .join(LoadLine, LoadLine.id == LoadPick.load_line_id).join(Load, Load.id == LoadLine.load_id)
        .where(BatchAllocation.batch_id.in_(batch_ids), Load.dispatch_id.is_(None),
               Load.approval != 'CANCELLED', ~LoadPick.positions.any(), amount > 0))
    if exclude_load:
        stmt = stmt.where(Load.id != exclude_load)
    return {bid: int(qty) for bid, qty in db.session.execute(stmt.group_by(BatchAllocation.batch_id))}


def choose(selections, lots, manual=None, *, exclude_load=None,
           releasing_positions=None, releasing_legacy=None, prepared_positions=None):
    """Lock/revalidate whole batch lineage, then return exact source quantities."""
    from . import production as ops
    ids = sorted({lots[aid].batch_id for aid in selections})
    batches = list(db.session.scalars(select(Batch).where(Batch.id.in_(ids), ops.visible_batches('shipping'))
        .options(selectinload(Batch.allocations), selectinload(Batch.checks), joinedload(Batch.item),
                 joinedload(Batch.location).joinedload(Location.warehouse))
        .order_by(Batch.id).with_for_update(of=Batch).execution_options(populate_existing=True)))
    if len(batches) != len(ids):
        raise ValueError('Selected finished stock is no longer within your authorized scope.')
    positions = ops._positions(batches)
    commitments = reserved(list(positions), exclude_load=exclude_load)
    old = legacy_reserved(ids, exclude_load=exclude_load)
    # Only the confirmation service supplies these quantities, derived from
    # locked original picks. The permanent transfer links are inserted in this
    # same transaction after the replacement canonical Ready pick is created.
    for pid, qty in (releasing_positions or {}).items():
        if qty < 0 or qty > commitments.get(pid, 0):
            raise ValueError('The prepared source reservation changed. Review the current stock.')
        commitments[pid] -= qty
    for bid, qty in (releasing_legacy or {}).items():
        if qty < 0 or qty > old.get(bid, 0):
            raise ValueError('The historical prepared source reservation changed.')
        old[bid] -= qty
    pools = {}
    for batch in batches:
        ops._clear(batch)
        pending_legacy = old.get(batch.id, 0)
        pool = []
        for pos, rec in ops._physical_positions(batch, positions):
            free = max(0, int(getattr(pos, '_flow_pickable_quantity', 0)) - commitments.get(pos.id, 0))
            historical = min(pending_legacy, free)
            free -= historical
            pending_legacy -= historical
            if free:
                pool.append([pos.id, free])
        if pending_legacy:
            raise ValueError('Previously prepared stock exceeds the eligible physical balance. Review its preparation first.')
        pools[batch.id] = pool
    result = {}
    remaining = {}
    # Prepared picks retain their exact physical sources unless the user
    # explicitly supplies a complete manual replacement. Reserve every pinned
    # source before automatic selection so another allocation of the same
    # batch cannot consume a later allocation's prepared positions first.
    for aid, amount in sorted(selections.items()):
        pool = pools[lots[aid].batch_id]
        exact = (manual or {}).get(aid)
        if exact is not None:
            if sum(exact.values()) != amount:
                raise ValueError('Selected source locations must reconcile the exact batch dispatch quantity.')
        else:
            exact = (prepared_positions or {}).get(aid, {})
            if sum(exact.values()) > amount:
                raise ValueError('Prepared source quantities exceed the selected dispatch quantity.')
        available = {pid: free for pid, free in pool}
        if any(qty <= 0 or qty > available.get(pid, 0) for pid, qty in exact.items()):
            raise ValueError('A selected Life source position is held, removed, unallocated or already committed. Refresh the selection.')
        picks = []
        for entry in pool:
            qty = exact.get(entry[0], 0)
            if qty:
                picks.append((entry[0], qty))
                entry[1] -= qty
        result[aid] = picks
        remaining[aid] = amount - sum(exact.values())
    for aid in sorted(selections):
        pool = pools[lots[aid].batch_id]
        left = remaining[aid]
        picks = dict(result[aid])
        for entry in pool:
            pid, free = entry
            qty = min(free, left)
            if qty:
                picks[pid] = picks.get(pid, 0) + qty
                entry[1] -= qty
                left -= qty
        if left:
            raise ValueError(f'Batch {lots[aid].batch_number}: {left} units remain without eligible allocated source stock.')
        result[aid] = list(picks.items())
    return result


def preview(batch, *, page=1, size=10, term=''):
    """Bounded exact position display; no lock, write or stock issue on preview."""
    from .material_inventory import physical_clause
    from ..warehouses.models import Warehouse
    source = db.session.get(Position, batch.inventory_position_id)
    if not source:
        return [], 0
    eligible = select(Position.id).join(Location, Location.id == Position.location_id).join(Warehouse).where(
        Position.receipt_id == source.receipt_id, physical_clause(),
        Position.id != source.id if batch.managed_quarantine else True)
    balance = inventory_location_balance_subquery('dispatch_position_preview', allocation_ids=eligible)
    net = func.greatest(balance.c.remaining_qty - balance.c.allocated_qty - balance.c.warehouse_held_qty, 0)
    commitments = (select(LoadPickPosition.position_id.label('position_id'),func.sum(position_remaining_expression()).label('qty'))
        .join(LoadPick,LoadPick.id==LoadPickPosition.pick_id).join(LoadLine,LoadLine.id==LoadPick.load_line_id)
        .join(Load,Load.id==LoadLine.load_id).where(LoadPickPosition.position_id.in_(eligible),
            Load.dispatch_id.is_(None),Load.approval!='CANCELLED')
        .group_by(LoadPickPosition.position_id).subquery())
    pool = (select(Position.id.label('id'),func.greatest(net-func.coalesce(commitments.c.qty,0),0).label('qty'))
        .join(balance,balance.c.allocation_id==Position.id)
        .outerjoin(commitments,commitments.c.position_id==Position.id).subquery())
    old = legacy_reserved([batch.id]).get(batch.id, 0)
    previous = func.coalesce(func.sum(pool.c.qty).over(order_by=pool.c.id,rows=(None,-1)),0)
    available = select(pool.c.id,func.greatest(pool.c.qty-func.greatest(old-previous,0),0).label('qty')).subquery()
    q = (select(Position, available.c.qty).join(available,available.c.id==Position.id).where(available.c.qty > 0)
        .options(joinedload(Position.location).joinedload(Location.warehouse)).order_by(Position.id))
    if term:
        q=q.where(Position.location.has(Location.location_ref.icontains(term,autoescape=True)))
    total = int(db.session.scalar(select(func.count()).select_from(q.order_by(None).subquery())))
    rows = list(db.session.execute(q.offset((page-1)*size).limit(size)))
    result = []
    for pos, available in rows:
        free = max(0, int(available))
        # The same conservative pool as final choose(), including old prepared
        # loads with no position attribution. Search/page never changes its cap.
        if free:
            result.append(dict(id=str(pos.id), locationId=str(pos.location_id), receiptId=str(pos.receipt_id),
                label=pos.location.display_name, available=str(free), legacyReserved=str(old)))
    return result, total
