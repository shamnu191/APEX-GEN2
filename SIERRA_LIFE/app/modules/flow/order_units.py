"""Only an explicitly identified pack SKU can have a non-unit BOM multiplier.

Orders, schedules and shipped stock retain their authenticated selling unit.
The piece multiplier is applied once to the raw-material requirement. Rates are
never inferred from a label, a product description or net content.
"""
from flask import request, redirect, url_for, flash
from flask_login import current_user
from sqlalchemy import select

from ...extensions import db
from ..items.models import MeasurementUnit
from ..items.units import clean_name, match_values
from . import bp, bridge
from .common import require, work_for, tr, audit
from .master_models import UnitConversion, FactoryItem

PACK_CODES = frozenset({'XCT', 'XPK', 'XBX'})
MISSING_RATE = 'Approve pieces per pack or carton'


@bp.app_template_global()
def ff_order_unit(item):
    """Keep piece-only screens compact and label non-piece quantities."""
    return ' · '+item.uom.code if item.uom and item.uom.code in PACK_CODES else ''


def approved_rates(item_ids, matches):
    sources = {u.id for units in matches.values() for u in units
               if u.kind == 'STANDARD' and u.code in PACK_CODES and u.is_active}
    if not sources:
        return {}
    rows = db.session.scalars(select(UnitConversion)
        .join(MeasurementUnit, MeasurementUnit.id == UnitConversion.target_id)
        .where(UnitConversion.material_id.in_(item_ids), UnitConversion.source_id.in_(sources),
               UnitConversion.active, MeasurementUnit.kind=='STANDARD',
               MeasurementUnit.is_active, MeasurementUnit.code=='H87'))
    return {(r.material_id, r.source_id):r for r in rows}


def pin(work, source, matches, rates):
    """Called after the item and unit check, only while resolving fresh work."""
    units = matches.get(clean_name(source.uom), [])
    if len(units)!=1 or not units[0].is_active or units[0].kind!='STANDARD':
        return 'UOM Mismatch'
    unit = units[0]
    work.pieces_per_unit, work.pack_rate_id = 1, None
    if unit.code == 'H87':
        return None
    if unit.code not in PACK_CODES:
        return 'UOM Mismatch'
    rate = rates.get((work.item_id, unit.id))
    if not rate or rate.factor != int(rate.factor) or rate.factor < 1:
        return MISSING_RATE
    work.pieces_per_unit, work.pack_rate_id = int(rate.factor), rate.id
    return None


@bp.post('/orders/<int:work_id>/pieces')
def approve_pieces(work_id):
    from .orders import revalidate, READ
    require(READ)
    w=work_for(work_id,True)
    require('bom',True,w.line_id)
    if (request.form.get('version')!=w.updated_at.isoformat() or
        w.status!='SETUP' or w.error!=MISSING_RATE or w.bom_id or w.confirmed):
        raise ValueError(tr('Review the latest order and its unit.', 'راجع آخر طلب ووحدته.'))
    source=db.session.scalar(select(bridge.SourceLine).where(
        bridge.SourceLine.po_line_id==w.po_line_id,bridge.SourceLine.item_id==w.item_id,
        bridge.SourceLine.verified,~bridge.SourceLine.conflict))
    product=db.session.get(FactoryItem,w.item_id)
    if not source or not product or product.kind!='FINISHED' or not product.item.is_active:
        raise ValueError(tr('Check the product identity.', 'تحقق من هوية المنتج.'))
    unit=match_values([source.uom]).get(clean_name(source.uom),[])
    piece=db.session.scalar(select(MeasurementUnit.id).where(MeasurementUnit.code=='H87',
        MeasurementUnit.kind=='STANDARD',MeasurementUnit.is_active))
    if (len(unit)!=1 or not piece or unit[0].code not in PACK_CODES or
        unit[0].kind!='STANDARD' or not unit[0].is_active or product.item.uom_id!=unit[0].id):
        raise ValueError(tr('Check the signed order unit.', 'تحقق من وحدة الطلب.'))
    count=request.form.get('pieces','')
    reason=request.form.get('reason','').strip()
    if (not count.isascii() or not count.isdigit() or len(count)>13 or int(count)<1
        or not reason or len(reason)>500 or request.form.get('verified')!='yes'):
        raise ValueError(tr('Verify whole pieces per unit and record approval evidence.',
                            'تحقق من عدد القطع في الوحدة وسجّل مستند الموافقة.'))
    rate=UnitConversion(material_id=w.item_id,source_id=unit[0].id,target_id=piece,
        approved_by=current_user.id, factor=int(count))
    db.session.add(rate)
    db.session.flush()
    audit('Finished product pack conversion approved', rate, after={
        'product':str(w.item_id),'unit':str(rate.source_id),'pieces':str(count)},
        reason=reason,work_id=w.id,line_id=w.line_id)
    revalidate(w.item_id)
    db.session.commit()
    flash(tr('Order unit verified.', 'تم التحقق من وحدة الطلب.'),'success')
    return redirect(url_for('flow.order_detail',work_id=w.id))

