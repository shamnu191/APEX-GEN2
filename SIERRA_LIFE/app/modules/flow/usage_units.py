"""Record a lot's operator-entered values alongside exact stock-unit movements."""
from collections import defaultdict
from decimal import Decimal, localcontext

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from ...extensions import db
from ..items.models import MeasurementUnit
from .common import audit, tr
from .master_models import UnitConversion
from .uom_conversion import choices, common_units, format_qty


class UsageInput(db.Model):
    __tablename__='flow_usage_input'
    id=db.Column(db.BigInteger,db.Identity(),primary_key=True)
    usage_id=db.Column(db.BigInteger,db.ForeignKey('flow_material_usage.id'),unique=True,nullable=False)
    unit_id=db.Column(db.BigInteger,db.ForeignKey('item_measurement_units.id'),nullable=False)
    conversion_id=db.Column(db.BigInteger,db.ForeignKey('flow_conversion.id'))
    consumed=db.Column(db.Numeric(29,9),nullable=False)
    returned=db.Column(db.Numeric(29,9),nullable=False)
    loss=db.Column(db.Numeric(29,9),nullable=False)
    unit=db.relationship('MeasurementUnit')

    def snapshot(self):
        return {key:str(getattr(self,key)) for key in ('unit_id','conversion_id','consumed','returned','loss')}


def options(usages, *, save=False):
    if not usages:
        return {}, {}
    units = {u.material_id:u.material.uom for u in usages}
    rates = defaultdict(list)
    query = (select(UnitConversion).join(MeasurementUnit,MeasurementUnit.id==UnitConversion.source_id)
             .where(UnitConversion.material_id.in_(units),UnitConversion.active,MeasurementUnit.is_active)
             .options(joinedload(UnitConversion.source)).order_by(UnitConversion.id))
    if save:
        query = query.with_for_update(of=UnitConversion)
    for rate in db.session.scalars(query):
        rates[rate.material_id].append(rate)
    previous = {row.usage_id:row for row in db.session.scalars(select(UsageInput)
                .where(UsageInput.usage_id.in_([u.id for u in usages])).options(joinedload(UsageInput.unit)))}
    return choices(units, rates, common_units()), previous


def normalize(usage, submitted, amounts, units, previous, reason, batch):
    base = str(usage.material.uom_id)
    selected = str(submitted.get('unit') or base)
    option = next((o for o in units[usage.material_id] if o['id']==selected),None)
    if not option:
        raise ValueError(tr('Recheck the material unit and its approval.', 'راجع وحدة المادة واعتمادها.'))
    with localcontext() as ctx:
        ctx.prec=64
        stock = tuple(value*Decimal(option['factor']) for value in amounts)
        if any(n>=10**19 or n!=n.quantize(Decimal('0.000000001')) for n in stock):
            raise ValueError(tr('The converted amount must fit the stock unit to nine decimal places.',
                                'يجب أن تتسع الكمية المحوّلة لتسع خانات عشرية في وحدة المخزون.'))
        if sum(stock)!=usage.issued:
            raise ValueError(tr('Consumption, return and loss must match the issued amount.',
                                'يجب أن يطابق مجموع المستهلك والمرتجع والفاقد الكمية المصروفة.')+
                             ' '+format_qty(usage.issued)+' '+usage.material.uom_display+' · '+batch)
    row = previous.get(usage.id)
    before = row.snapshot() if row else None
    if row is None:
        row=UsageInput(usage_id=usage.id)
        db.session.add(row)
    row.unit_id=int(option['source'])
    row.conversion_id=int(option['conversion']) if option['conversion'] else None
    row.consumed,row.returned,row.loss=amounts
    audit('Material input recorded',usage,before,row.snapshot(),reason,work_id=usage.work_id)
    return stock

