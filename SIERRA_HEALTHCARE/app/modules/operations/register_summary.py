"""Explicitly requested full-filter Sales PO summaries, independent of paging."""
from sqlalchemy import and_, func, select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_operations_line_predicate
from .models import OperationsOrder as Order, OperationsOrderLine as Line
from .register_queries import line_statement


def summary_data(args, user):
    from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
    base,quantities = line_statement(args,user=user,quantities=True,include_sort=False,prefix='sales_summary')
    source = base.with_only_columns(Line.id,Line.operations_order_id.label('order_id'),Line.quantity,
        Line.item_id,Line.line_type,Order.is_closed,Order.po_status,
        delivery_cost_operations_line_predicate().label('cost_only'),
        quantities['invoiced_qty'].label('invoiced_qty'),quantities['booked_qty'].label('booked_qty'),
        quantities['on_hold_qty'].label('on_hold_qty'),quantities['remaining_qty'].label('remaining_qty')).order_by(None)
    projected = quantities.get('stock_qty')
    if projected is not None:
        source = source.add_columns(projected.label('available_qty'))
    source = source.cte('sales_summary_lines').prefix_with('MATERIALIZED')
    eligible = and_(source.c.is_closed.is_(False),source.c.po_status == 'Active',
        source.c.remaining_qty > 0,source.c.line_type == 'NORMAL',source.c.cost_only.is_(False),source.c.item_id.is_not(None))
    # This endpoint explicitly requests a complete filtered summary. Compute
    # the canonical stock roll-up once, independently of the calculated Sales
    # membership CTE; pushing that low-estimate scope into every stock ledger
    # caused repeated nested scans on dense historical datasets. Authorization
    # and all matching line predicates remain on the final Sales source.
    dataset = source
    if projected is None:
        available = available_by_item_statement(user=user).cte('sales_summary_stock').prefix_with('MATERIALIZED')
        dataset = source.outerjoin(available,available.c.item_id == source.c.item_id)
        stock = func.coalesce(available.c.available_qty,0)
    else:
        stock = source.c.available_qty
    columns = [func.count(func.distinct(source.c.order_id)).label('po_count'),func.count().label('line_count'),
        func.count(func.distinct(source.c.order_id)).filter(and_(source.c.remaining_qty > 0,source.c.is_closed.is_(False))).label('open_orders'),
        func.count(func.distinct(source.c.order_id)).filter(and_(eligible,stock < source.c.remaining_qty)).label('attention')]
    columns.extend(func.coalesce(func.sum(source.c[key]),0).label(key) for key in ('quantity','invoiced_qty','booked_qty','on_hold_qty','remaining_qty'))
    row = db.session.execute(select(*columns).select_from(dataset)).mappings().one()
    result = {key:int(value or 0) for key,value in row.items()}
    result['total_qty'] = result.pop('quantity')
    return result
