"""Phone/tablet reads. Reuse each workspace's physical and commitment queries.

The list is grouped by item, the detail by receipt, never by printed batch.
The ordinary inventory register supplies its own authorized receipt membership.
"""
from decimal import Decimal
from importlib import import_module
from math import ceil

from flask import abort, jsonify, request, url_for
from flask_login import current_user
from sqlalchemy import func, select

from .stock_units import label
from .submodule_access import endpoint_access


def identity(key):
    value = request.args.get(key, type=int)
    if key in request.args and (value is None or not 0 < value < 2**63):
        abort(400)
    return value


def _local_date(package, stamp):
    return import_module(package + 'core.timezone').to_business_tz(stamp).date().isoformat() if stamp else None


def number(value):
    return format(Decimal(value or 0), 'f')


def stock_view(workspace, filters, *, size=10, receipt_scope=None):
    package = 'SIERRA_' + workspace.upper() + '.app.'
    query = import_module(package + 'modules.inventory.queries')
    routes = import_module(package + 'modules.inventory.routes')
    order = import_module(package + 'core.queue_sort')
    session = routes.db.session
    item, receipt = query.Item, query.InventoryReceipt
    life = workspace == 'life'
    summary = receipt_scope is None
    can = lambda name: endpoint_access(current_user, workspace, name)
    show = not life and routes.module_permissions(current_user, 'operations_order_tracking').view
    which = identity('_item')
    focus = identity('_receipt')
    if focus:
        source = select(receipt.item_id).where(receipt.id == focus)
        if which and not life:
            from SIERRA_HEALTHCARE.app.modules.inventory.product_scope import members
            source = source.where(receipt.item_id.in_(members([which])))
        which_id = session.scalar(source)
        if not which_id or (life and which and which != which_id):
            abort(404)
        which = which or which_id
    is_detail = which is not None
    page = min(10000000, max(1, request.args.get('_p', 1, type=int)))
    keys = ['life_qty'] if life else ['total_qty', 'available_qty', 'held_stock']
    if show:
        keys += ['booked_qty', 'on_hold_qty']
    statement = query.inventory_summary_statement(**filters, include_booked=show,
        booked_user=current_user if show else None, mobile=True, receipt_scope=receipt_scope,
        item_ids=[which] if which else None)
    scope = filters.get('warehouse_id')
    warehouse = (session.scalar(select(query.Warehouse.warehouse_name).where(
        query.Warehouse.id == scope)) or str(scope)) if scope else None
    data = dict(ok=True, life=life, warehouse=warehouse, summary=summary, operations=show)

    def unit(u):
        return (u or '') if life else (label(u) if u else '')

    def item_data(row):
        return dict(id=str(row.item_id), code=row.item_code, name=row.item_name,
            supplier=row.supplier_name, kind=row.item_type_name, nupco=row.nupco_code,
            unit=unit(row.stock_unit), pack=None if life else row.pack, count=int(row.receipt_count),
            **{k: number(getattr(row, k)) for k in keys})

    if not is_detail:
        # One row per unit for totals. No summing a mass and a piece count.
        source = statement.order_by(None).subquery()
        grouping = [source.c.stock_unit]
        if life:
            grouping.append(source.c.stock_unit_id)
        totals = session.execute(select(source.c.stock_unit, func.count().label('items'),
            func.sum(source.c.receipt_count).label('receipts'),
            *(func.sum(source.c[k]).label(k) for k in keys))
            .group_by(*grouping).order_by(*grouping)).all()
        count = sum(row.items for row in totals)
        pages = max(1, ceil(count / size))
        if page > pages:
            page = 1
        if order.current_order():
            statement = order.chronological(statement.order_by(None).join(item,
                item.id == statement.selected_columns.item_id), item.created_at, item.id, retain_priority=False)
        rows = session.execute(statement.offset((page-1)*size).limit(size)).all() if count else []
        return jsonify(**data, rows=[item_data(row) for row in rows], total=count,
            pages=pages, page=page, size=size, batches=sum(int(r.receipts) for r in totals),
            totals=[dict(unit=unit(row.stock_unit), **{k:number(getattr(row,k)) for k in keys}) for row in totals])
    selected = session.execute(statement).one_or_none()
    if not selected:
        return jsonify(**data, missing=True, rows=[])
    details = item_data(selected)
    if not life:
        from SIERRA_HEALTHCARE.app.modules.items.stock_match import conflicts
        details.update(id=str(which),other_stock_units=bool(conflicts([which])))
    options = {k:v for k,v in filters.items() if k not in ('sort','direction','qty_metric','qty_compare','qty_value')}
    if not life and summary and not focus:
        from SIERRA_HEALTHCARE.app.modules.inventory.flavour_stock import describe
        group_query={k:v for k,v in request.args.items()
            if k in ('q','warehouse_id','supplier_id','item_type_id','batch','location','sfda_status','flag_status','expiry_operator','expiry_from','expiry_to')}
        group_data=describe(session.get(item,which),group_query,options)
        if group_data:
            return jsonify(**data,**group_data,item=details,item_id=str(which),rows=[],page=1,
                stock_url=url_for('inventory.inventory_summary_details',item_id=which,_stock='0',**group_query),
                pages=1,total=details['count'],size=size)
    position_query = query.inventory_summary_detail_statement(which, **options,
        include_booked=show, booked_user=current_user if show else None,
        exact_positions=True, include_lot_references=False)
    if receipt_scope is not None:
        position_query = position_query.where(receipt.id.in_(receipt_scope))
    # Window by receipt rather than position, so a page ends on a complete lot.
    positions = position_query.order_by(None).subquery()
    pos = positions.c
    ranked = select(*pos, func.dense_rank().over(order_by=(
        pos.exp_date, pos.batch, pos.receipt_id)).label('rn')).subquery()
    p = ranked.c
    pages = max(1, ceil(details['count']/size))
    if page > pages:
        page = 1
    in_page = p.receipt_id == focus if focus else p.rn.between((page-1)*size+1, page*size)
    ref = receipt.inventory_ref if life else receipt.display_reference
    result = session.execute(select(*p, ref.label('ref'), receipt.created_at,
        receipt.sfda_status, receipt.stock_issue_status, query.Warehouse.warehouse_name)
        .join(receipt, receipt.id == p.receipt_id)
        .join(query.Location, query.Location.id == p.location_id)
        .outerjoin(query.Warehouse, query.Warehouse.id == query.Location.warehouse_id)
        .where(in_page).order_by(p.rn, p.warehouse_code, p.rack, p.level, p.location_id, p.position_id)).all()
    by_receipt = {}
    today = import_module(package + 'core.timezone').business_today()
    date = lambda d: d.isoformat() if d else None
    for r in result:
        if r.receipt_id not in by_receipt:
            shelf = None
            if r.mfg_date and r.exp_date and r.exp_date > r.mfg_date:
                shelf = min(100, max(0, round(100*(r.exp_date-today).days/(r.exp_date-r.mfg_date).days, 1)))
            by_receipt[r.receipt_id] = dict(id=str(r.receipt_id), batch=r.batch, ref=r.ref,
                received=_local_date(package, r.created_at), mfg=date(r.mfg_date), exp=date(r.exp_date),
                shelf=shelf, sfda=r.sfda_status, flag=r.stock_issue_status, positions=[])
        loc = routes.format_location_display(r.warehouse_code or r.main_location, r.rack, r.level,
            location_kind=r.location_kind, aisle_name=r.aisle_name)
        values = {k:number(getattr(r, 'qty' if k == 'total_qty' else k)) for k in keys}
        by_receipt[r.receipt_id]['positions'].append(dict(position=str(r.position_id),
            location=str(r.location_id), warehouse=r.warehouse_name or r.warehouse_code or r.main_location,
            path=loc, **values))
    if not life and by_receipt:
        from SIERRA_HEALTHCARE.app.modules.items.models import ItemFlavour
        for r in session.execute(select(receipt.id,receipt.item_id,item.item_code,item.item_name,
                ItemFlavour.code,ItemFlavour.name)
                .join(item,item.id==receipt.item_id).outerjoin(ItemFlavour,ItemFlavour.id==receipt.flavour_id)
                .where(receipt.id.in_(by_receipt))):
            by_receipt[r.id].update(source_item_id=str(r.item_id),
                variant=r.item_name + (' — '+r.name if r.name else ''),
                code=r.item_code + (' · '+r.code if r.code else ''))
    for lot in by_receipt.values():
        for key in keys:
            lot[key] = number(sum(Decimal(v[key]) for v in lot['positions']))
    if show:
        commits = session.execute(query.inventory_summary_item_commitments_statement(which, current_user)).one()
        assigned = session.execute(query.inventory_summary_position_commitment_totals_statement(which, current_user)).one()
        data['commitments'] = {k:dict(all=number(getattr(commits,k)), assigned=number(getattr(assigned,k)))
                               for k in ('booked_qty','on_hold_qty')}
        if can('operations.order_tracking'):
            data['orders'] = url_for('operations.order_tracking', _item=which)
    if can('inventory.list_inventory'):
        data['inventory'] = url_for('inventory.list_inventory')
    return jsonify(**data, item=details, rows=list(by_receipt.values()), page=page, pages=pages,
                   size=size, total=details['count'])

