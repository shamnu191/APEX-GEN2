"""Factory-owned production without a customer, PO or sales schedule."""
from collections import defaultdict
from decimal import Decimal
from uuid import uuid4

from flask import abort, jsonify, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import joinedload

from ...extensions import db
from ..items.models import Item, MeasurementUnit as Unit
from . import bp, materials, production as ops, production_orders as runs
from .common import audit, require, scope, serialize, tr
from .direct_models import DirectBooking, DirectOrder
from .master_models import AlternativeLine, Bom, FactoryItem, ProductionLine, UnitConversion
from .models import TeamAccess
from .order_units import PACK_CODES


def _line(line_id, lock=False):
    line_id = ops._whole(line_id, minimum=1)
    require('production', edit=True, line_id=line_id)
    query = select(ProductionLine).join(TeamAccess, TeamAccess.line_id == ProductionLine.id).where(
        TeamAccess.user_id == current_user.id, TeamAccess.active, ProductionLine.id == line_id,
        ProductionLine.active)
    if lock:
        query = query.with_for_update(read=True, of=(ProductionLine, TeamAccess))
    line = db.session.scalar(query)
    if not line:
        abort(403)
    return line


def _products(line):
    alternative = exists(select(AlternativeLine.id).where(
        AlternativeLine.item_id == Item.id, AlternativeLine.line_id == line.id, AlternativeLine.active))
    rate = exists(select(UnitConversion.id).join(Unit, Unit.id == UnitConversion.target_id).where(
        UnitConversion.material_id == Item.id, UnitConversion.source_id == Item.uom_id,
        UnitConversion.active, UnitConversion.factor >= 1, UnitConversion.factor == func.floor(UnitConversion.factor),
        Unit.code == 'H87', Unit.kind == 'STANDARD', Unit.is_active).correlate(Item))
    return (select(Item, Bom).select_from(Item)
        .join(FactoryItem, FactoryItem.item_id == Item.id).join(Bom, Bom.item_id == Item.id)
        .join(Unit, Unit.id == Item.uom_id)
        .where(Item.is_active, ~Item.uom_correction_required, FactoryItem.kind == 'FINISHED',
               or_(FactoryItem.line_id == line.id, alternative),
               Bom.status == 'APPROVED', Bom.approved_at.is_not(None), Bom.entries.any(),
               Unit.kind == 'STANDARD', Unit.is_active,
               or_(Unit.code == 'H87', Unit.code.in_(PACK_CODES) & rate))
        .options(joinedload(Item.uom)))


def _prepare(line, item_id, qty, lock=False):
    stmt = _products(line).where(Item.id == ops._whole(item_id, minimum=1))
    if lock:
        stmt = stmt.with_for_update(read=True, of=(FactoryItem, Bom, Item, Unit))
    row = db.session.execute(stmt).first()
    if not row:
        raise ValueError('Select an active finished product with an approved BOM and valid unit for this line.')
    item, bom = row
    factor, rate_id = 1, None
    if item.uom.code in PACK_CODES:
        query = select(UnitConversion).join(Unit, Unit.id == UnitConversion.target_id).where(
            UnitConversion.material_id == item.id, UnitConversion.source_id == item.uom_id, UnitConversion.active,
            Unit.code == 'H87', Unit.kind == 'STANDARD', Unit.is_active)
        rate = db.session.scalar(query.with_for_update(read=True) if lock else query)
        if not rate or rate.factor < 1 or int(rate.factor) != rate.factor:
            raise ValueError('Review the approved pieces per pack.')
        factor, rate_id = int(rate.factor), rate.id
    order = DirectOrder(line_id=line.id, line=line, item_id=item.id, item=item, qty=qty, bom=bom,
        bom_id=bom.id, pieces_per_unit=factor, pack_rate_id=rate_id, created_by=current_user.id)
    needs = runs._needs(order, qty)
    lots = runs._lots(order, needs, lock=lock)
    return order, needs, lots


def _book(data):
    serialize()
    materials._lock()
    line = _line(data.get('line_id'), True)
    item_id, qty, bom_id = [ops._whole(data.get(k), minimum=1) for k in ('item_id','qty','bom_id')]
    method = data.get('booking_method')
    if method not in ('FEFO', 'MANUAL'):
        raise ValueError('Select the booking method.')
    picks = {ops._whole(k[4:], minimum=1): materials.measure(v, True)
             for k,v in data.items() if k.startswith('lot_') and v.strip()} if method=='MANUAL' else {}
    if len(picks) > 500:
        raise ValueError('Select up to 500 manual lots.')
    key = runs.idempotency_key(data.get('request_key'))
    digest = runs._digest([line.id,item_id,qty,bom_id,data.get('rate'),method,sorted(picks.items()),data.get('proposal')])
    prior = db.session.scalar(select(DirectOrder).where(DirectOrder.request_key == key))
    if prior:
        if prior.created_by != current_user.id or prior.digest != digest:
            raise ValueError('This booking key belongs to a different submission.')
        return prior
    order, needs, lots = _prepare(line, item_id, qty, lock=True)
    if order.bom_id != bom_id or data.get('rate') != str(order.pack_rate_id or ''):
        raise ValueError('The approved BOM or unit conversion changed. Recalculate the materials.')
    remaining = {mid: n for mid, (entry,n) in needs.items()}
    booked = []
    for lot,pos,rec,loc,wh,free in lots:
        amount = min(remaining[rec.item_id], free) if method=='FEFO' else picks.pop(lot.id, Decimal(0))
        if amount < 0 or amount > free or amount > remaining[rec.item_id]:
            raise ValueError(f'Check batch {rec.batch}. The quantity exceeds the available or required balance.')
        if amount:
            booked.append(DirectBooking(material_id=rec.item_id, lot_id=lot.id, qty=amount))
            remaining[rec.item_id] -= amount
    if any(picks.values()):
        raise ValueError('A selected lot is no longer eligible. Recalculate the material selection.')
    if any(remaining.values()):
        missing = [f'{needs[mid][0].material.item_name} · {n:f} {needs[mid][0].material.uom_display}'
                   for mid,n in remaining.items() if n]
        raise ValueError('Additional material required — ' + ', '.join(missing))
    if method == 'FEFO' and data.get('proposal') != _proposal([(b.lot_id,b.qty) for b in booked]):
        raise ValueError('The proposed FEFO lots changed. Recalculate and check the selection.')
    order.request_key, order.digest, order.bookings = key, digest, booked
    db.session.add(order)
    db.session.flush()
    audit('Direct Production materials booked', order, after={
        'reference':order.reference, 'qty':str(qty), 'method':method, 'item':str(item_id),
        'bom':str(order.bom_id), 'pieces_per_unit':str(order.pieces_per_unit),
        'lots':[{'lot':str(b.lot_id),'qty':str(b.qty)} for b in booked]}, line_id=line.id)
    materials.reconcile(material_ids=set(needs))
    return order


def _proposal(rows):
    return runs._digest([(lot, format(n, '.9f')) for lot,n in rows if n])


@bp.route('/production/direct', methods=['GET','POST'])
def direct_production():
    require('production', edit=True)
    if request.method == 'POST':
        order = _book(request.form)
        db.session.commit()
        return jsonify(ok=True, id=order.key, production_access=True,
                       url=url_for('flow.production', line_id=order.line_id, order_id=order.key))
    line = _line(request.args.get('line_id'))
    title = tr('Direct Production','إنتاج مباشر')
    if not request.args.get('item_id'):
        lines = list(db.session.scalars(select(ProductionLine).where(
            ProductionLine.active, scope(ProductionLine.id)).order_by(ProductionLine.name)))
        term = request.args.get('q','').strip()[:120]
        stmt = _products(line)
        if term:
            stmt = stmt.where(or_(Item.item_name.icontains(term,autoescape=True),
                                  Item.item_code.icontains(term,autoescape=True)))
        stmt = stmt.order_by(Item.item_name, Item.id)
        page = max(1, request.args.get('page',1,type=int))
        products = db.session.execute(stmt.offset((page-1)*20).limit(21)).all()
        return render_template('flow/direct.html', title=title, products=products[:20], more=len(products)>20,
                               line=line, lines=lines, page=page, term=term)
    qty = ops._whole(request.args.get('qty'), minimum=1)
    order, needs, lots = _prepare(line, request.args.get('item_id'), qty)
    from .floor_routes import _qty
    projected, available = defaultdict(list), defaultdict(Decimal)
    automatic, shortage = {}, {mid:n for mid,(entry,n) in needs.items()}
    for index,(lot,pos,rec,loc,wh,free) in enumerate(lots):
        available[rec.item_id] += free
        if index < 500:
            projected[rec.item_id].append((lot,pos,rec,loc,wh,free))
        automatic[lot.id] = min(free,shortage[rec.item_id])
        shortage[rec.item_id] -= automatic[lot.id]
    return render_template('flow/production_booking.html', title=title, direct=True,w=order,
        amount=qty,needs=needs,automatic=automatic,projected=projected,available=available,fmt=_qty,
        can_book=not any(shortage.values()),truncated=len(lots)>500,shortage=shortage,
        key=uuid4().hex,proposal=_proposal(automatic.items()))


def load_order(key, edit=False):
    query = select(DirectOrder).where(DirectOrder.id == ops._whole(key, minimum=1),
        scope(DirectOrder.line_id)).options(joinedload(DirectOrder.item).joinedload(Item.uom),
                                            joinedload(DirectOrder.bom),joinedload(DirectOrder.line))
    if edit:
        serialize()
        query = query.with_for_update(of=DirectOrder).execution_options(populate_existing=True)
    order = db.session.scalar(query)
    if not order:
        abort(404)
    require('production', edit=edit, line_id=order.line_id)
    if edit:
        _line(order.line_id, True)
    return order

