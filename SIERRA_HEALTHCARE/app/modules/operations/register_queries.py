"""Sales PO identity selection and page-scoped canonical quantity projections.

The legacy quantity expressions remain the authority. Plain register membership
does not join their ledgers; calculated filters explicitly opt into them before
paging, with their aggregate legs bounded to permitted candidate line IDs.
"""

from apex_runtime.sql_cte import materialized_cte
from sqlalchemy import asc, desc, func, select
from sqlalchemy.orm import joinedload, with_expression
from sqlalchemy.sql.visitors import replacement_traverse

from apex_runtime.action_registry import destination as action_destination
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
from . import queries as legacy
from .models import OperationsOrder as Order, OperationsOrderLine as Line
from .sales_scope import apply_operations_scope
from .tracking_quantities import active_booked_qty_subquery, active_on_hold_qty_subquery, remaining_qty_expression
from .fulfillment_aggregates import effective_doe_qty_subquery

QUANTITY_FIELDS = frozenset(('invoiced_qty','booked','on_hold','remaining',
    'total_price_on_hold','total_price_booked','total_price_remaining','stock_availability_qty'))


def quantities_required(args, *, include_sort=True):
    return (args.get('home_filter') == 'open'
        or any(args.get('cf_' + key) not in (None, '') for key in QUANTITY_FIELDS)
        or (include_sort and args.get('sort') in QUANTITY_FIELDS))


def quantity_projection(line_ids, *, prefix='sales_page'):
    invoices = effective_invoiced_qty_subquery(prefix + '_invoices', line_ids=line_ids)
    bookings = active_booked_qty_subquery(prefix + '_bookings', line_ids=line_ids)
    holds = active_on_hold_qty_subquery(prefix + '_holds', line_ids=line_ids)
    doe = effective_doe_qty_subquery(prefix + '_doe', line_ids=line_ids)
    result = dict(invoices=invoices, bookings=bookings, holds=holds, doe=doe,
        invoiced_qty=func.coalesce(invoices.c.invoiced_qty, 0),
        historical_invoiced_qty=func.coalesce(invoices.c.historical_invoiced_qty, 0),
        booked_qty=func.coalesce(bookings.c.booked_qty, 0),
        on_hold_qty=func.coalesce(holds.c.on_hold_qty, 0), doe_qty=func.coalesce(doe.c.doe_qty, 0))
    result['remaining_qty'] = remaining_qty_expression(invoiced=result['invoiced_qty'],
        historical_invoiced=result['historical_invoiced_qty'],booked=result['booked_qty'],
        held=result['on_hold_qty'],doe=result['doe_qty'])
    result['total_price_remaining'] = func.coalesce(Line.price_w_vat, 0) * result['remaining_qty']
    result['replacements'] = {}
    for old, new in ((legacy._ACTIVE_INVOICE_TOTALS,invoices),(legacy._ACTIVE_BOOKING_TOTALS,bookings),
                     (legacy._ACTIVE_HOLD_TOTALS,holds),(legacy._ACTIVE_DOE_TOTALS,doe)):
        result['replacements'][old] = new
        result['replacements'].update({column:new.c[column.key] for column in old.c})
    return result


def adapt(expression, quantities):
    if quantities is None:
        return expression
    return replacement_traverse(expression, {}, lambda node: quantities['replacements'].get(node))


def _bare(columns):
    return (select(*columns).select_from(Line).join(Order,Order.id == Line.operations_order_id)
        .outerjoin(Item,Item.id == Line.item_id).outerjoin(POType,POType.id == Line.po_type_id))


def _conditions(args):
    return legacy._apply_filters(select(Line.id),args)._where_criteria


def _scope(statement, user, line_ids=None, order_ids=None):
    if line_ids is not None:
        statement = statement.where(Line.id.in_(line_ids))
    if order_ids is not None:
        statement = statement.where(Line.operations_order_id.in_(order_ids))
    if user is not None:
        statement = apply_operations_scope(statement,user)
    return statement


def line_statement(args, *, user, line_ids=None, order_ids=None, quantities=False,
                   include_sort=True, eager=False, prefix='sales_page'):
    """Return a SQL statement and its optional authoritative quantity expressions."""
    needed = quantities or quantities_required(args,include_sort=include_sort)
    projection = None
    if needed:
        simple = dict(args)
        for key in QUANTITY_FIELDS:
            simple.pop('cf_' + key,None)
        simple.pop('home_filter',None)
        candidates = _scope(_bare((Line.id,)).where(*_conditions(simple)),user,line_ids,order_ids)
        candidates = action_destination(candidates,'operations_line',Line.id,user=user)
        projection = quantity_projection(candidates,prefix=prefix)
    statement = _scope(_bare((Line,)),user,line_ids,order_ids)
    if projection:
        for key in ('invoices','bookings','holds','doe'):
            table = projection[key]
            statement = statement.outerjoin(table,table.c.operations_order_line_id == Line.id)
    statement = statement.where(*(adapt(clause,projection) for clause in _conditions(args)))
    stock = None
    if args.get('cf_stock_availability_qty') or (include_sort and args.get('sort') == 'stock_availability_qty'):
        from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
        # An explicitly requested stock filter/sort is global. Keep its
        # canonical roll-up independent of low-selectivity computed Sales
        # predicates, which otherwise caused repeated nested inventory scans.
        available = materialized_cte(available_by_item_statement(user=user).cte())
        stock = func.coalesce(available.c.available_qty,0)
        if projection is not None:
            projection['stock_qty'] = stock
        statement = statement.outerjoin(available,available.c.item_id == Line.item_id)
        # Reuse the same status aliases and exact boundaries as the existing UI.
        filtered = legacy._stock_filter(select(Line.id),args,stock)
        statement = statement.where(*(adapt(clause,projection) for clause in filtered._where_criteria))
    if include_sort:
        sort_key = str(args.get('sort') or '').strip()
        direction = str(args.get('dir') or 'desc').lower()
        if sort_key == 'line_number':
            from .line_ordering import po_line_ordering
            statement = statement.order_by(*po_line_ordering(descending=direction != 'asc'))
        else:
            expression = legacy._stock_status_expression(stock) if sort_key == 'stock_availability_qty' else legacy.SORT_COLUMNS.get(sort_key)
            if expression is not None:
                expression = adapt(expression,projection)
                statement = statement.order_by(asc(expression) if direction == 'asc' else desc(expression),Line.id.desc())
            else:
                statement = statement.order_by(Line.created_at.desc(),Line.id.desc())
    if eager:
        statement = statement.options(joinedload(Line.order),joinedload(Line.item),joinedload(Line.po_type),joinedload(Line.facility_type))
        if projection:
            statement = statement.options(*[with_expression(getattr(Line,'tracking_' + key),projection[key])
                for key in ('invoiced_qty','historical_invoiced_qty','doe_qty','booked_qty','on_hold_qty','remaining_qty','total_price_remaining')])
    statement = action_destination(statement,'operations_line',Line.id,user=user)
    return statement.execution_options(populate_existing=True),projection


def matching_parent_ids(args, user):
    statement,_ = line_statement(args,user=user,include_sort=False)
    return statement.with_only_columns(Line.operations_order_id).order_by(None).distinct()


def parent_page(args, user):
    from SIERRA_HEALTHCARE.app.core.pagination import Page
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    from SIERRA_HEALTHCARE.app.core.queue_sort import current_order
    from flask import request
    size = list_size('po_page')
    page = max(1,request.args.get('po_page',1,type=int) or 1)
    order = current_order()
    if order:
        matching = matching_parent_ids(args,user).subquery('sales_matching_parent_ids')
        statement = select(Order.id).where(Order.id.in_(select(matching.c.operations_order_id)))
        statement = statement.order_by(Order.created_at.asc().nullslast(),Order.id.asc()) if order == 'oldest' else statement.order_by(Order.created_at.desc().nullslast(),Order.id.desc())
    else:
        # Explicit custom line sorting retains each parent's first matching rank.
        lines,_ = line_statement(args,user=user,include_sort=True)
        ranks = lines.with_only_columns(Line.operations_order_id.label('order_id'),
            func.row_number().over(order_by=lines._order_by_clauses).label('line_rank')).order_by(None).subquery('sales_parent_ranks')
        statement = select(ranks.c.order_id).group_by(ranks.c.order_id).order_by(func.min(ranks.c.line_rank),ranks.c.order_id)
    selected,page,total = _page_ids(statement,page,size)
    return Page(selected,page,size,total)


def _page_ids(statement,page,size):
    """Count and select under one snapshot, including expensive stock filters."""
    window = statement.add_columns(func.count().over().label('matching_count')).limit(size)
    selected = list(db.session.execute(window.offset((page-1)*size)))
    if not selected and page > 1:
        page = 1
        selected = list(db.session.execute(window))
    total = int(selected[0].matching_count) if selected else 0
    return [int(row[0]) for row in selected],page,total


def selected_line_page(args, user, order_id, *, page_key='item_page'):
    from flask import request
    from SIERRA_HEALTHCARE.app.core.pagination import Page
    from .line_ordering import po_line_ordering
    membership,_ = line_statement(args,user=user,order_ids=[order_id],include_sort=False)
    # Narrow this one order's authorized line set before counting and paging.
    # A search must never leak into a different card, register, export or total.
    if request.args.get('line_for') == str(order_id):
        term=request.args.get('line_find','').strip()[:120]
        if term:
            from sqlalchemy import or_
            membership=membership.where(or_(*(column.icontains(term,autoescape=True) for column in (
                Line.line_number,Line.item_code,Line.product_description,
                Item.item_code,Item.item_name,Item.nupco_code))))
    ids = membership.with_only_columns(Line.id).order_by(None)
    size = 10
    page = max(1,request.args.get(page_key,request.args.get('page',1,type=int),type=int) or 1)
    selected,page,total = _page_ids(ids.order_by(*po_line_ordering()),page,size)
    rows = []
    if selected:
        statement,_ = line_statement({},user=user,line_ids=selected,eager=True,include_sort=False,prefix='sales_preview')
        rows = list(db.session.scalars(statement.order_by(*po_line_ordering())).unique())
    return Page(rows,page,size,total)


def full_line_page(args, user, *, open_line=None):
    from flask import request
    from SIERRA_HEALTHCARE.app.core.pagination import Page
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    size = list_size(default=10)
    membership,_ = line_statement({} if open_line else args,user=user,line_ids=[open_line] if open_line else None)
    ids = membership.with_only_columns(Line.id)
    page = max(1,request.args.get('page',1,type=int) or 1)
    selected,page,total = _page_ids(ids,page,size)
    rows = []
    if selected:
        statement,_ = line_statement({},user=user,line_ids=selected,eager=True,include_sort=False,prefix='sales_full_page')
        records = {row.id:row for row in db.session.scalars(statement).unique()}
        rows = [records[identity] for identity in selected if identity in records]
    return Page(rows,page,size,total)


def prepare_display_quantities(lines):
    """Hydrate the bounded visible rows once from the canonical immutable snapshot.

    Reuse this snapshot in templates and stock coverage; never mark a read-only
    query-expression field dirty or recalculate the same ledger for each use.
    """
    from sqlalchemy import inspect
    from sqlalchemy.orm.attributes import set_committed_value
    from .tracking_quantities import tracking_quantity_snapshots_by_line_ids
    rows=list(lines)
    snapshots=tracking_quantity_snapshots_by_line_ids(row.id for row in rows)
    for row in rows:
        snapshot=snapshots[row.id]
        attrs=inspect(row).mapper.attrs
        for key in ('invoiced_qty','historical_invoiced_qty','booked_qty','on_hold_qty','doe_qty','remaining_qty'):
            name='tracking_'+key
            if name in attrs and hasattr(snapshot,key):
                set_committed_value(row,name,getattr(snapshot,key))
        set_committed_value(row,'tracking_total_price_remaining',(row.price_w_vat or 0)*snapshot.remaining_qty)
    return snapshots
