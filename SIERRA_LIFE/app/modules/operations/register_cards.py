"""Compact Sales PO card aggregates after parent identities have been selected."""
from sqlalchemy import and_, case, func, literal, select

from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.core.delivery_cost_access import delivery_cost_operations_line_predicate
from SIERRA_LIFE.app.modules.po_types.models import POType
from .models import OperationsOrder as Order, OperationsOrderLine as Line
from .register_queries import adapt, line_statement
from .sales_scope import scope_for_user


def cards_for_orders(order_ids, args, user):
    ids = list(dict.fromkeys(order_ids))
    if not ids:
        return []
    base,quantities = line_statement(args,user=user,order_ids=ids,quantities=True,include_sort=False,prefix='sales_cards')
    source = base.with_only_columns(Line.operations_order_id.label('order_id'),Line.id,
        Line.hospital,Line.delivery_location,Line.area,Line.type,
        POType.name.label('po_type'),quantities['remaining_qty'].label('remaining')).order_by(None).subquery('sales_card_lines')
    grouped = (select(source.c.order_id,func.count().label('count'),func.sum(source.c.remaining).label('remaining'),
        func.min(source.c.hospital).label('hospital'),func.count(func.distinct(source.c.hospital)).label('destinations'),
        func.min(source.c.delivery_location).label('location'),func.count(func.distinct(source.c.delivery_location)).label('locations'),
        func.min(source.c.area).label('area'),func.min(source.c.type).label('delivery_type'),
        func.min(source.c.po_type).label('po_type'),func.count(func.distinct(source.c.po_type)).label('po_types'),
        func.max(case((source.c.remaining > 0,1),else_=0)).label('has_open'))
        .group_by(source.c.order_id)).subquery('sales_card_totals')
    statement = (select(Order.id,Order.external_po_number.label('number'),Order.po_date,
        Order.created_at,Order.updated_at,Order.is_closed,
        *[column for column in grouped.c if column.key != 'order_id'])
        .join(grouped,grouped.c.order_id == Order.id).where(Order.id.in_(ids)))
    records = {row['id']:dict(row) for row in db.session.execute(statement).mappings()}
    return [records[identity] for identity in ids if identity in records]

