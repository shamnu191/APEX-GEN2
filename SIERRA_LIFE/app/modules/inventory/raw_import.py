"""Raw openings in Inventory Excel use the same canonical posting as Direct Entry."""
from decimal import Decimal, localcontext
from hashlib import sha256
from sqlalchemy import select
from ...extensions import db
from ...core.timezone import business_today
from flask_login import current_user
from ...core.security import module_permissions
from ..locations.selection import storage_eligible
from ..flow.master_models import FactoryItem
from ..flow.materials import measure
from ..flow.uom_conversion import common_units, standard_factor, format_qty

EXTRA_HEADERS = ('Receipt Date', 'Quantity UOM', 'Receipt Reference')


def raw_ids(item_ids):
    return set(db.session.scalars(select(FactoryItem.item_id).where(
        FactoryItem.kind=='RAW', FactoryItem.item_id.in_(item_ids)))) if item_ids else set()


def source_unit(item, entered, units):
    base = item.uom
    if base is None or not base.is_active or item.uom_correction_required:
        raise ValueError('Review the stock unit in Raw Materials.')
    key = str(entered or '').strip().casefold()
    if not key:
        return base
    candidates = {u.id:u for u in (base,*units)
                  if (u.id == base.id or standard_factor(u,base) is not None)
                  and key in {str(s).strip().casefold() for s in (u.code,u.name,u.symbol,u.display) if s}}
    if len(candidates)!=1:
        raise ValueError(f'Use {base.display} or a compatible standard quantity unit.')
    return next(iter(candidates.values()))


def stock_quantity(item, amount, unit):
    with localcontext() as ctx:
        ctx.prec = 64
        factor = Decimal(1) if unit.id==item.uom_id else standard_factor(unit,item.uom)
        stock = amount * factor
        if stock >= 10**19 or stock != stock.quantize(Decimal('0.000000001')):
            raise ValueError('The converted stock quantity must fit nine decimal places.')
        return stock


def preview(entry, item, location, mfg, exp, units, default_date, errors):
    from .services import _parse_date, _text
    if not module_permissions(current_user, 'inventory').edit:
        errors.append('Inventory edit permission is required to upload stock.')
    if location and (not location.is_active or not (location.location_kind=='PHYSICAL' or storage_eligible(location)) or not location.warehouse or not location.warehouse.is_active or location.warehouse.warehouse_code=='SL-QUARANTINE'):
        errors.append('Raw materials require an active physical warehouse location.')
    result = dict(raw_material=True, stock_unit=item.uom_display, source_unit_id='',
                  entered_qty=_text(entry['location_qty_raw']), received_on='',
                  supplier_id=str(item.supplier_id or ''), receipt_reference=entry.get('receipt_reference',''))
    if isinstance(entry['location_qty_raw'],float):
        result['entered_qty']=format(Decimal(result['entered_qty']), 'f')
    if len(result['receipt_reference'])>255:
        errors.append('Receipt reference exceeds 255 characters.')
    try:
        day = _parse_date(entry.get('receipt_date') or default_date,'Raw material receipt date')
        result['received_on'] = day.isoformat()
        if day>business_today() or (mfg and mfg>day) or (exp and mfg and exp<=mfg):
            errors.append('Check manufacture, receipt and expiry dates.')
    except ValueError as exc:
        errors.append(str(exc))
    try:
        unit = source_unit(item, entry.get('quantity_uom'), units)
        result.update(source_unit_id=str(unit.id), entered_unit=unit.display)
        amount=measure(result['entered_qty'])
        return format_qty(stock_quantity(item,amount,unit)), result
    except ValueError as exc:
        errors.append(str(exc))
        return '', result


def receipt_arguments(row,item,location,units,digest):
    if not digest or not row.get('raw_material'):
        raise ValueError('The material setup changed. Upload the workbook again.')
    if (str(item.id)!=row['item_id'] or str(location.id)!=row['location_id']
            or str(item.uom_id)!=row['stock_unit_id'] or str(item.supplier_id or '')!=row['supplier_id']
            or str(location.warehouse_id)!=row['warehouse_id']):
        raise ValueError('The item, supplier, unit or location changed. Review the workbook again.')
    unit=source_unit(item,row['entered_unit'],units)
    amount=measure(row['entered_qty'])
    if str(unit.id)!=row['source_unit_id'] or stock_quantity(item,amount,unit)!=Decimal(row['location_qty']):
        raise ValueError('The material conversion changed. Review the workbook again.')
    key=sha256(f"inventory-excel:{digest}:{row['excel_row']}:{row['received_on']}".encode()).hexdigest()
    return dict(item_id=item.id, quantity=row['entered_qty'], entered_uom=unit.id,
                location_id=location.id, warehouse_id=location.warehouse_id, key=key,
                batch=row['batch'], received=row['received_on'], manufactured=row['mfg_date'] or None,
                expires=row['exp_date'] or None, owner='FACTORY', state='INVENTORY',
                reason=f"Inventory Excel row {row['excel_row']} · {row['receipt_reference'] or 'Raw material opening'}")


def post(rows):
    from ..flow.material_routes import receive_controlled_lots
    return [receipt for receipt,lot in receive_controlled_lots(rows)]
