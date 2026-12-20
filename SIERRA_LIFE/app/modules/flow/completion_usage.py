"""Actual material totals and exact additional issues in one completion transaction.

MaterialUsage records already-issued stock. Extra selection uses the same live
Inventory position projection and RAW_ISSUE movement service as normal start.
No recipe is edited, and no output batch is committed before this succeeds.
"""
from collections import defaultdict
from decimal import Decimal as D, localcontext

from sqlalchemy import func, select

from ...extensions import db
from . import materials
from .common import audit
from .material_inventory import free_quantity
from .material_models import MaterialUsage as SalesUsage, RawLot
from . import production_order_models as sales, direct_models as direct
from .usage_units import options

SCALE = D('.000000001')


def _normalized(amounts, factor):
    with localcontext() as ctx:
        ctx.prec = 64
        values = tuple(value * D(factor) for value in amounts)
        if any(value >= 10**19 or value != value.quantize(SCALE) for value in values):
            raise ValueError('Material quantity exceeds the supported nine-place stock precision.')
        return values


def record(order, completion, entries, *, final, reason):
    with localcontext() as ctx:
        ctx.prec = 64
        return _record(order, completion, entries, final=final, reason=reason)


def _record(order, completion, entries, *, final, reason):
    """Record increments for this completion, retaining cumulative source totals."""
    from .production import _whole
    materials._lock()
    standalone = isinstance(order, direct.DirectOrder)
    MaterialUsage = direct.DirectUsage if standalone else SalesUsage
    ProductionBooking = direct.DirectBooking if standalone else sales.ProductionBooking
    ProductionConsumption = direct.DirectConsumption if standalone else sales.ProductionConsumption
    CompletionMaterial = direct.DirectCompletionMaterial if standalone else sales.CompletionMaterial
    used = materials._used(order.run_batch_id, usage_model=MaterialUsage)
    grouped = defaultdict(list)
    for row in used:
        grouped[row[0].material_id].append(row)
    if not grouped or not isinstance(entries, list) or len(entries) != len(grouped) or not all(isinstance(r, dict) for r in entries):
        raise ValueError('Record actual usage for every issued material exactly once.')
    entered = {_whole(row.get('material_id'), minimum=1): row for row in entries}
    if len(entered) != len(entries) or set(entered) != set(grouped):
        raise ValueError('Record each material exactly once using its permanent identity.')
    units, _ = options([r[0] for r in used], save=True)
    booked = dict(db.session.execute(select(ProductionBooking.material_id, func.sum(ProductionBooking.qty))
        .where(ProductionBooking.order_id == order.id).group_by(ProductionBooking.material_id)).all())
    prepared, all_picks = {}, {}
    for mid in sorted(grouped):
        row, sources = entered[mid], grouped[mid]
        material = sources[0][0].material
        option = next((u for u in units[mid] if u['id'] == str(row.get('unit') or material.uom_id)), None)
        if not option:
            raise ValueError('Review the material unit and its approved conversion.')
        amounts = tuple(materials.measure(row.get(k, '0'), True) for k in ('consumed', 'returned', 'loss'))
        consumed, returned, loss = _normalized(amounts, option['factor'])
        left = sum((u.issued - u.consumed - u.returned - u.loss for u, *_ in sources), D(0))
        if left < 0:
            raise ValueError('Issued material totals require reconciliation before completion.')
        extra = max(D(0), consumed + loss - left)
        # New stock may cover actual consumption/waste, never a fabricated return.
        if consumed + returned + loss > left + extra or (final and consumed + returned + loss != left + extra):
            raise ValueError(f'{material.item_name}: account for {materials._snapshot(sources[0][0], "issued")["issued"]} '
                f'issued stock using actual usage, return and waste. Remaining issued material is {left:f} {material.uom_display}.')
        previous_used = sum((u.consumed + u.loss for u, *_ in sources), D(0))
        variance = extra > 0 or loss > 0 or previous_used + consumed + loss > booked.get(mid, D(0))
        if variance and not reason:
            raise ValueError(f'{material.item_name}: enter a variance reason for additional use or waste.')
        method = str(row.get('method') or 'FEFO').upper()
        if method not in ('FEFO', 'MANUAL'):
            raise ValueError('Choose FEFO or Manual for additional material selection.')
        raw_picks = row.get('extra_picks') or []
        if not isinstance(raw_picks, list) or len(raw_picks) > 500 or not all(isinstance(p, dict) for p in raw_picks):
            raise ValueError('Choose up to 500 exact additional material positions.')
        picks = {}
        for pick in raw_picks:
            lid = _whole(pick.get('lot_id'), minimum=1)
            qty = materials.measure(pick.get('qty'), True)
            if lid in picks or lid in all_picks:
                raise ValueError('Select each additional source lot once.')
            if qty:
                picks[lid] = qty
                all_picks[lid] = (mid, qty)
        if sum(picks.values(), D(0)) != extra:
            raise ValueError(f'{material.item_name}: select exactly {extra:f} {material.uom_display} of additional eligible stock.')
        prepared[mid] = dict(material=material, option=option, amounts=amounts, consumed=consumed,
            returned=returned, loss=loss, extra=extra, method=method, picks=picks, booked=booked.get(mid, D(0)))
    extra_rows = {}
    if all_picks:
        statement = materials._lot_rows(prepared).where(RawLot.id.in_(sorted(all_picks)))
        statement = statement.with_for_update(of=(RawLot, materials.Position, materials.Receipt))
        extra_rows = {row[0].id: row for row in db.session.execute(statement)}
        held = materials._balances(list(all_picks))
        for lid, (mid, qty) in sorted(all_picks.items()):
            source = extra_rows.get(lid)
            if not source:
                raise ValueError(f'Additional material lot {lid} is no longer eligible. Refresh the batch selection.')
            lot, pos, rec, loc, wh = source
            available = max(D(0), free_quantity(pos) - held.get(lid, D(0)))
            if rec.item_id != mid or not materials._eligible(lot, pos, rec, loc, wh) or qty > available:
                short = max(D(0), qty - available)
                raise ValueError(f'{prepared[mid]["material"].item_name}, batch {rec.batch}: '
                    f'{available:f} {prepared[mid]["material"].uom_display} available; additional shortfall {short:f}.')
    # All additional positions, units and quantities have passed live validation.
    for lid, (mid, qty) in sorted(all_picks.items()):
        lot, pos, rec, loc, wh = extra_rows[lid]
        sources = grouped[mid]
        found = next((row for row in sources if row[0].lot_id == lid), None)
        if found:
            usage = found[0]
            usage.settled = False
            usage.issued += qty
        else:
            usage = MaterialUsage(batch_id=order.run_batch_id, work_id=order.work_id, material_id=mid,
                material=prepared[mid]['material'], lot_id=lid, expected=0, issued=qty,
                consumed=0, returned=0, loss=0, settled=False)
            db.session.add(usage)
            sources.append((usage, lot, pos, rec, loc, wh))
        materials.movement(pos, rec, -qty, 'RAW_ISSUE', reason, f'Production {order.key if standalone else order.id} completion {completion.id}')
        db.session.flush([usage])
        audit('Additional completion material issued', usage, after={'issued_extra': str(qty),
            'completion_id': str(completion.id), 'lot_id': str(lid), 'position_id': str(pos.id),
            'selection_method': prepared[mid]['method']}, reason=reason, work_id=order.work_id, line_id=order.line_id)
    total_consumed = D(0)
    for mid in sorted(prepared):
        values = prepared[mid]
        target = [values['consumed'], values['loss'], values['returned']]
        # Consume existing issues first. Every portion retains its actual source
        # usage, so a subsequent partial completion cannot issue it twice.
        for usage, lot, pos, rec, loc, wh in grouped[mid]:
            left = usage.issued - usage.consumed - usage.returned - usage.loss
            portions = []
            for index in range(3):
                amount = min(left, target[index])
                portions.append(amount)
                target[index] -= amount
                left -= amount
            consumed, loss, returned = portions
            if returned and not materials._eligible(lot, pos, rec, loc, wh):
                raise ValueError('Unused stock requires an eligible original position or a reviewed stock correction.')
            before = materials._snapshot(usage, 'issued consumed returned loss settled')
            if returned:
                materials.movement(pos, rec, returned, 'RAW_RETURN', reason or 'Unused production material returned',
                    f'Production {order.key if standalone else order.id} completion {completion.id}')
            usage.consumed += consumed
            usage.returned += returned
            usage.loss += loss
            usage.settled = usage.consumed + usage.returned + usage.loss == usage.issued
            if consumed or returned or loss:
                # The operator-entered UOM is stored once in CompletionMaterial.
                # Source portions use exact authoritative stock units, avoiding
                # non-terminating division when a custom conversion is applied.
                db.session.add(ProductionConsumption(completion_id=completion.id, usage_id=usage.id,
                    unit_id=values['material'].uom_id, entered_consumed=consumed, entered_returned=returned,
                    entered_loss=loss, consumed=consumed, returned=returned, loss=loss))
                audit('Production consumption recorded', usage, before,
                    materials._snapshot(usage, 'consumed returned loss settled'), reason,
                    work_id=order.work_id, line_id=order.line_id)
        if any(target):
            raise ValueError('Material sources no longer reconcile with this completion.')
        option = values['option']
        db.session.add(CompletionMaterial(completion_id=completion.id, material_id=mid,
            unit_id=int(option['source']), conversion_id=int(option['conversion']) if option['conversion'] else None,
            booked_qty=values['booked'], entered_consumed=values['amounts'][0],
            entered_returned=values['amounts'][1], entered_loss=values['amounts'][2],
            consumed=values['consumed'], returned=values['returned'], loss=values['loss'],
            extra_issued=values['extra'], selection_method=values['method']))
        total_consumed += values['consumed']
    return total_consumed
