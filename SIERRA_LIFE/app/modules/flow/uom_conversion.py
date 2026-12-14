"""Resolve entered quantities to the canonical raw stock UOM.

The factors below use the official codes of the local unit catalog. A display
symbol, name or user-defined abbreviation never establishes compatibility.
"""
from decimal import Decimal, localcontext
from sqlalchemy import select

from ...extensions import db
from ..items.models import MeasurementUnit

# Decimal power relative to common reference units (gram and litre).
_FAMILIES = (
    {'KGM':3, 'GRM':0, 'MGM':-3},
    {'LTR':0, 'MLT':-3},
)
_SCALES = {code:group for group in _FAMILIES for code in group}


def standard_factor(source, stock):
    if not source or not stock or source.kind != 'STANDARD' or stock.kind != 'STANDARD':
        return None
    scales = _SCALES.get(stock.code,{})
    if source.code not in scales:
        return None
    return Decimal(1).scaleb(scales[source.code]-scales[stock.code])


def format_qty(qty):
    value = format(qty, 'f')
    return value.rstrip('0').rstrip('.') if '.' in value else value


def common_units():
    return list(db.session.scalars(select(MeasurementUnit).where(
        MeasurementUnit.kind=='STANDARD', MeasurementUnit.is_active,
        MeasurementUnit.code.in_([*_SCALES,'H87'])).order_by(MeasurementUnit.priority, MeasurementUnit.id)))


def choices(material_units, rates, standard_units):
    """Bounded catalog query upstream. No per-material database round trips."""
    result = {}
    for mid,base in material_units.items():
        def option(source, factor, rate=None):
            return dict(id='rate:'+str(rate.id) if rate else str(source.id),
                        source=str(source.id), conversion=str(rate.id) if rate else None,
                        unit=source.display, factor=format_qty(factor))
        values = [option(base, Decimal(1))]
        for unit in standard_units:
            factor = standard_factor(unit,base)
            if unit.id != base.id and factor is not None:
                values.append(option(unit,factor))
        defaults = {r['source'] for r in values}
        for rate in rates.get(mid,()):
            if rate.target_id==base.id and str(rate.source_id) not in defaults:
                values.append(option(rate.source,rate.factor,rate))
        result[mid] = values
    return result


def in_stock_units(quantity, option):
    # NUMERIC(22,9) × NUMERIC(22,9) requires up to 44 significant digits.
    with localcontext() as ctx:
        ctx.prec = 50
        canonical = quantity * Decimal(option['factor'])
        if (canonical <= 0 or canonical >= 10**13
                or canonical != canonical.quantize(Decimal('0.000000001'))):
            raise ValueError('Conversion requires a positive stock quantity with at most nine decimal places and thirteen whole digits.')
        return canonical
