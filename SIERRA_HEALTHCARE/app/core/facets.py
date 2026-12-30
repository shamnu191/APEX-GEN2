"""Excel-style choices from the SAME authorized, unpaginated page query.

Only registered categorical controls participate. Every branch drops that facet
(and its alternate header control), retains all other predicates and asks
PostgreSQL for distinct values. One UNION query returns choices and match state;
no business rows, ORM hydration, per-row lookups or cross-user cache are involved.
The caller is the existing authenticated/authorized page route.
"""

from apex_runtime.sql_cte import materialized_cte
from apex_runtime.smart_filters import metadata_args, cascade_args
from datetime import date
from dataclasses import dataclass
from flask import jsonify, request, current_app
from sqlalchemy.sql.selectable import CTE
from sqlalchemy import select, literal, cast, String, func, case, union, union_all
from SIERRA_HEALTHCARE.app.extensions import db


@dataclass
class Facet:
    expression: object = None
    label: object = None
    aliases: tuple = ()
    clear_value: str = ''
    values: tuple = ()
    query: object = None


def choices(values):
    return tuple((str(v), str(label)) for v, label in values)


def enum(*values, clear_value='', aliases=()):
    return Facet(values=choices((v, v.replace('_', ' ').title()) for v in values), clear_value=clear_value, aliases=aliases)


def _projection(stmt, value, label=None):
    return stmt.order_by(None).limit(None).offset(None).with_only_columns(
        cast(value, String).label('value'), cast(value if label is None else label, String).label('label'),
        maintain_column_froms=True).distinct()


def _nest_facet_ctes(statement, shared_ctes=()):
    """Visit each SQL expression once, even when a query shares subexpressions."""
    shared = {id(node) for node in shared_ctes}
    seen, pending = set(), [statement]
    while pending:
        node = pending.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, CTE):
            node.nesting = id(node) not in shared
        pending.extend(node.get_children())


def render_facets(builder, definitions, args=None, *, shared_ctes=(), disable_jit=False, symmetric=False):
    source = request.args if args is None else args
    args = dict(source)
    if request.endpoint in {'operations.order_tracking', 'operations.full_view', 'operations.filter_options_route',
                            'delivery_requests.operations_requests', 'delivery_requests.approval_list',
                            'delivery_requests.list_requests'}:
        from .register_choices import multivalues
        args.update(multivalues(source))
    smart = args.get('_smart') == '1'
    wanted = {k for k in str(args.pop('_facet_fields', '')).split(',') if k}
    args.pop('_facets', None)
    if smart:args = metadata_args(args)
    for key in ('page', 'po_page', 'item_page', 'invoice_page', 'invoice_item_page', 'po_id', 'selected_invoice'):
        args.pop(key, None)
    parts = []
    included = {}
    fixed = {}
    for key, definition in definitions.items():
        if wanted and key not in wanted:
            continue
        included[key] = definition
        other = cascade_args(args,key,definition.aliases) if smart and not symmetric else {k: v for k, v in args.items() if k not in (key, *definition.aliases)}
        other[key] = definition.clear_value
        if definition.values and smart:
            fixed[key] = [{'value':value,'label':label} for value,label in definition.values]
            continue
        if definition.values:
            for value, label in definition.values:
                candidate = builder({**other, key: value}).order_by(None).limit(None).offset(None)
                _nest_facet_ctes(candidate, shared_ctes)
                parts.append(select(literal(key).label('facet'), literal(value).label('value'), literal(label).label('label'))
                    .where(candidate.exists()))
        else:
            stmt = definition.query(other) if definition.query else _projection(builder(other), definition.expression, definition.label)
            _nest_facet_ctes(stmt, shared_ctes)
            source = stmt.subquery()
            bounded = select(source.c.value, source.c.label).where(source.c.value.is_not(None), source.c.value != '')\
                .distinct().order_by(source.c.label, source.c.value).limit(5001).subquery()
            selected = str(args.get(key) or next((args.get(alias) for alias in definition.aliases if args.get(alias)), '') or '')
            if selected and selected != definition.clear_value:
                # A valid saved value must survive the bounded menu even when it
                # sorts after the first 5,001 choices. Still one SQL round trip.
                bounded = union(select(bounded.c.value, bounded.c.label),
                    select(source.c.value, source.c.label).where(source.c.value == selected)).subquery()
            parts.append(select(literal(key).label('facet'), bounded.c.value, bounded.c.label))
    if not smart:
        matching = builder(args).order_by(None).limit(None).offset(None)
        _nest_facet_ctes(matching, shared_ctes)
        parts.append(select(literal('__matches__').label('facet'), literal('1').label('value'), literal('').label('label')).where(matching.exists()))
    if not parts:
        response = jsonify(ok=True,options=fixed,has_matches=None,truncated=False,
            metadata_only=True,complete={key:True for key in fixed},fixed_fields=list(fixed))
        response.headers['Cache-Control'] = 'no-store'
        return response
    statement = union_all(*parts) if len(parts) > 1 else parts[0]
    if shared_ctes:
        statement = statement.add_cte(*shared_ctes)
    # Lifecycle facets combine many small, scoped existence checks. PostgreSQL
    # JIT compilation of their evidence branches can dwarf execution time.
    # Disable it only for this query and restore the connection's prior setting.
    previous_jit = None
    if disable_jit and db.session.get_bind().dialect.name == 'postgresql':
        previous_jit = db.session.scalar(select(func.current_setting('jit')))
        db.session.execute(select(func.set_config('jit', 'off', True)))
    if smart and db.session.get_bind().dialect.name == 'postgresql':
        db.session.execute(select(func.set_config('statement_timeout','8000',True)))
    rows = db.session.execute(statement).all()
    if previous_jit is not None:
        db.session.execute(select(func.set_config('jit', previous_jit, True)))
    options = {key:list(fixed.get(key,())) for key in included}
    matches = False
    for key, value, label in rows:
        if key == '__matches__':
            matches = True
        else:
            # Older optional master labels may be NULL; retain the real filter
            # value and show it as the label instead of failing the whole menu.
            options[key].append({'value': value, 'label': str(label if label is not None else value)})
    for key, values in options.items():
        if not included[key].values:
            values.sort(key=lambda row: (row['label'].casefold(), row['value']))
    response = jsonify(ok=True, options=options, has_matches=None if smart else matches,
        metadata_only=smart, fixed_fields=list(fixed), complete={key:len(values)<=5000 for key,values in options.items()},
        truncated=any(len(values) > 5000 for values in options.values()))
    response.headers['Cache-Control'] = 'no-store'
    return response


def sales_facets(user, args=None):
    from SIERRA_HEALTHCARE.app.modules.operations.queries import FILTER_COLUMNS, _stock_status_expression
    from SIERRA_HEALTHCARE.app.modules.operations.register_queries import line_statement, adapt
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine as L
    from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
    from SIERRA_HEALTHCARE.app.core.security import module_permissions
    builder = lambda a: line_statement(metadata_args(a) if request.args.get('_smart')=='1' else a, user=user, include_sort=False)[0]
    defs = {}
    for key, column in FILTER_COLUMNS.items():
        defs[key] = Facet(column, aliases=('cf_' + key,))
        defs['cf_' + key] = Facet(column, aliases=(key,))
    po_value = func.coalesce(cast(L.po_type_id, String), 'none')
    po_label = func.coalesce(POType.name, 'Not Assigned')
    def po_types(a):
        assigned = _projection(builder(a), po_value, po_label)
        mixed = select(literal('multiple').label('value'),literal('Multiple').label('label')).where(
            builder({**a, 'po_type_id':'multiple', 'cf_po_type':''}).order_by(None).exists())
        return union(assigned, mixed)
    defs['po_type_id'] = Facet(query=po_types, aliases=('cf_po_type',))
    defs['cf_po_type'] = Facet(query=po_types, aliases=('po_type_id',))
    defs['marketplace_asn_po'] = Facet(values=choices((('yes','ASN invoicing'),('no','Standard Marketplace'))))
    defs['cf_vat_rate'] = Facet(L.vat_rate)
    def stock(a):
        a = {**a, 'sort': ''}
        from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
        stmt, quantities = line_statement(a, user=user, quantities=True, include_sort=False, prefix='sales_facet')
        stock = materialized_cte(available_by_item_statement().cte())
        stmt = stmt.outerjoin(stock,stock.c.item_id == L.item_id)
        expr = adapt(_stock_status_expression(func.coalesce(stock.c.available_qty,0)), quantities)
        labels = {'FULL':'Available','PARTIAL':'Partially Available','INSUFFICIENT':'Insufficient Stock',
                  'NONE':'Stock Unavailable','FULFILLED':'Fulfilled / No Open Requirement','CLOSED':'Closed'}
        return _projection(stmt, expr, case(labels, value=expr))
    if request.args.get('_smart')=='1':
        defs['cf_stock_availability_qty'] = Facet(values=choices((('FULL','Available'),('PARTIAL','Partially Available'),('INSUFFICIENT','Insufficient Stock'),('NONE','Stock Unavailable'),('FULFILLED','Fulfilled / No Open Requirement'),('CLOSED','Closed'))))
    else:defs['cf_stock_availability_qty'] = Facet(query=stock)
    from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
    if scope_for_user(user).restricted:
        defs.pop('cf_vat_rate', None)
        defs.pop('line_type', None); defs.pop('cf_line_type', None)
    return render_facets(builder, defs, args)


def invoice_facets(user):
    from SIERRA_HEALTHCARE.app.modules.invoices.queries import invoice_line_list_statement
    from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine as L
    from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
    defs = {key: Facet(case((column.is_(True), 'yes'), else_='no'), case((column.is_(True), 'Yes'), else_='No'))
        for key, column in (('receipt', Invoice.receipt), ('paid', Invoice.paid))}
    defs['status'] = Facet(Invoice.status, clear_value='ALL')
    defs['po_type_id'] = Facet(func.coalesce(cast(InvoiceLine.po_type_id_snapshot, String), 'none'), InvoiceLine.po_type_name_snapshot)
    return render_facets(lambda a: invoice_line_list_statement(user, a), defs)


def inventory_facets(user):
    if request.args.get('_smart') == '1':
        from apex_runtime.smart_filters import inventory_metadata_statement
        from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt as R
        from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
        return render_facets(lambda a:inventory_metadata_statement('SIERRA_HEALTHCARE',a,user),
            {'sfda_status':Facet(R.sfda_status),'flag_status':Facet(R.stock_issue_status),
             'warehouse_id':Facet(Warehouse.id,Warehouse.warehouse_code)})
    from SIERRA_HEALTHCARE.app.modules.inventory.queries import inventory_list_statement
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt as R
    from SIERRA_HEALTHCARE.app.modules.inventory.balances import operational_location_balance_subquery
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
    def builder(a):
        stmt = inventory_list_statement(a.get('q',''), sfda_status=a.get('sfda_status',''),
            flag_status=a.get('flag_status',''), warehouse_id=int(a['warehouse_id']) if a.get('warehouse_id') else None)
        if a.get('open_inventory'): stmt = stmt.where(R.id == int(a['open_inventory']))
        return stmt
    def warehouses(a):
        ids = builder(a).order_by(None).with_only_columns(R.id, maintain_column_froms=True)
        balances = operational_location_balance_subquery('facet_inventory_positions')
        return select(cast(Warehouse.id, String).label('value'), Warehouse.warehouse_code.label('label')).select_from(balances)\
            .join(Location, Location.id == balances.c.location_id).join(Warehouse, Warehouse.id == Location.warehouse_id)\
            .where(balances.c.receipt_id.in_(ids), balances.c.remaining_qty > 0, Warehouse.is_active.is_(True)).distinct()
    return render_facets(builder, {'sfda_status': Facet(R.sfda_status), 'flag_status': Facet(R.stock_issue_status),
        'warehouse_id': Facet(query=warehouses)})


def item_analysis_facets(user):
    from SIERRA_HEALTHCARE.app.core.security import module_permissions
    from SIERRA_HEALTHCARE.app.modules.inventory.item_analysis import item_analysis_statement
    from SIERRA_HEALTHCARE.app.modules.inventory.routes import _item_analysis_filter_values
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
    from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
    from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
    has_operations = module_permissions(user, 'operations_order_tracking').view
    def builder(a):
        filters = _item_analysis_filter_values(a)
        if not has_operations: filters['requirement_status'] = ''
        if request.args.get('_smart') == '1':
            from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
            from sqlalchemy import or_
            stmt = select(Item.id).outerjoin(Supplier,Supplier.id==Item.supplier_id).outerjoin(ItemType,ItemType.id==Item.item_type_id).where(item_cost_visibility_predicate(user))
            if filters.get('supplier_id'):stmt=stmt.where(Item.supplier_id==int(filters['supplier_id']))
            if filters.get('item_type_id'):stmt=stmt.where(Item.item_type_id==int(filters['item_type_id']))
            if filters.get('item_status') in ('ACTIVE','INACTIVE'):stmt=stmt.where(Item.is_active.is_(filters['item_status']=='ACTIVE'))
            if filters.get('search'):
                pattern='%'+str(filters['search'])[:200]+'%'
                stmt=stmt.where(or_(Item.item_name.ilike(pattern),Item.item_code.ilike(pattern),(Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern))))
            return stmt
        if not (filters.get('stock_status') or filters.get('requirement_status')):
            from SIERRA_HEALTHCARE.app.modules.inventory.registers import analysis_id_statement
            return analysis_id_statement(user,filters).outerjoin(Supplier,Supplier.id==Item.supplier_id).outerjoin(ItemType,ItemType.id==Item.item_type_id)
        return item_analysis_statement(user, filters=filters, include_operations=has_operations)
    defs = {'supplier_id': Facet(Item.supplier_id, Supplier.name), 'item_type_id': Facet(Item.item_type_id, ItemType.name),
        'item_status': enum('ACTIVE','INACTIVE'), 'stock_status': enum('IN_STOCK','ZERO_STOCK','AVAILABLE','UNALLOCATED')}
    if has_operations:
        defs['requirement_status'] = enum('HAS_REQUIREMENT','NO_REQUIREMENT','SHORTAGE','FULLY_COVERED','SURPLUS')
    # Item Analysis retains items with zero stock. A warehouse filters its metrics,
    # not membership: retain active warehouse choices even when current stock is zero.
    defs['warehouse_id'] = Facet(query=lambda a: select(cast(Warehouse.id,String).label('value'),Warehouse.warehouse_code.label('label'))
        .where(Warehouse.is_active.is_(True), builder(a).order_by(None).exists()))
    return render_facets(builder, defs)


def procurement_facets(user, *, mode='all'):
    from SIERRA_HEALTHCARE.app.modules.procurement.queries import purchase_orders_statement, open_purchase_orders_statement, pending_purchase_orders_statement
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
    from SIERRA_HEALTHCARE.app.modules.factory.current_status import current_status_statement
    def builder(a):
        if mode == 'open': return open_purchase_orders_statement(a.get('q',''), status=a.get('status',''), supplier=a.get('supplier',''))
        if mode == 'pending': return pending_purchase_orders_statement(a.get('q',''), status=a.get('status',''), supplier=a.get('supplier',''))
        return purchase_orders_statement(a.get('q',''), status=a.get('status',''), supplier=a.get('supplier',''))
    # Current lifecycle status is the same canonical predicate as the table.
    from SIERRA_HEALTHCARE.app.modules.procurement.routes import PO_FILTER_STATUSES
    codes = sorted(set(PO_FILTER_STATUSES) - {'','ALL'})
    if mode == 'open':
        from SIERRA_HEALTHCARE.app.modules.procurement.open_progress import STATUS_LABELS
        defs = {'status': Facet(values=choices(STATUS_LABELS.items()), clear_value='')}
    elif mode == 'pending':
        from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_queries import STAGE_LABELS
        values = ('WAITING', 'PARTIALLY_CONFIRMED', 'AWAITING_REQUESTER_APPROVAL', 'REVISION_REQUIRED', 'CONFIRMED', 'SHORTFALL', 'UNABLE_TO_SUPPLY')
        defs = {'status': Facet(values=choices((code, STAGE_LABELS[code]) for code in values), clear_value='')}
    else:
        defs = {'status': enum(*codes, clear_value='ALL')} if mode == 'all' else {}
    return render_facets(builder, defs)


def ready_facets(user):
    from SIERRA_HEALTHCARE.app.modules.procurement.ready_service import list_statement, active_supplier_statement
    return render_facets(lambda a: list_statement(user, q=a.get('q',''), status='ACTIVE', supplier_id=a.get('supplier_id') or None),
        {'supplier_id': Facet(query=lambda a: active_supplier_statement(user, q=a.get('q','')))})


def factory_facets(user, queue):
    from SIERRA_HEALTHCARE.app.modules.factory.queries import orders_statement
    return render_facets(lambda a: orders_statement(user, search=a.get('q',''), status=a.get('status',''), queue=queue),
        {'status': enum('AWAITING_REQUESTER_CONFIRMATION','WAITING','PARTIALLY_CONFIRMED','SHORTFALL','CONFIRMED','INACTIVE',
            'NEW','ACCEPTED','REJECTED','EDIT_REQUESTED','RECONFIRMATION','ABOVE_ORDERED')})


def shipment_facets(user):
    from SIERRA_HEALTHCARE.app.modules.shipments.queries import upcoming_shipments_statement
    from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment
    from SIERRA_HEALTHCARE.app.modules.shipments.routes import SHIPMENT_FILTER_STATUSES
    return render_facets(lambda a: upcoming_shipments_statement(a.get('q',''),status=a.get('status',''),transport=a.get('transport','')),
        {'status': enum(*sorted(SHIPMENT_FILTER_STATUSES),clear_value='ALL'),'transport':Facet(Shipment.transport_mode)})


def receiving_facets(user):
    from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.queue import receiving_queue_match_statement
    return render_facets(lambda a: receiving_queue_match_statement(a.get('q',''),status=a.get('status','')),
        {'status': enum('ACTION_REQUIRED','AWAITING_WAREHOUSE_ARRIVAL','AWAITING_RECEIPT','AWAITING_ALLOCATION','ALLOCATED')})


def delivery_facets(user, *, warehouse=False):
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import delivery_request_statement, operations_delivery_request_statement
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest as D
    from ..modules.delivery_requests.coordinator_models import AsnTask
    from ..modules.delivery_requests.register_page import status_choices
    def builder(a, *, candidates=False):
        a = {**a, 'status':''} if candidates or request.args.get('_smart')=='1' else a
        raw = a.get('requested_date') or a.get('requested_date_to')
        try:
            day = date.fromisoformat(raw) if raw else None
            last = date.fromisoformat(a.get('requested_date_to') or raw) if raw else None
            if date.max in (day, last):
                raise ValueError
        except ValueError:
            from flask import abort
            abort(400, description='Choose a valid requested date range.')
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.facilities import filter_requests
        stmt = (delivery_request_statement if warehouse else operations_delivery_request_statement)(user=user,
            **{key:a.get(key,'') for key in ('q','request_ref','order_ref','requester','salesman','supervisor','status','request_type')},
            requested_date=day,requested_date_to=last,timezone_name=current_app.config['APP_TIMEZONE'])
        from ..modules.delivery_requests.stages import staged
        return filter_requests(stmt if candidates else staged(stmt), user, a, requester=not warehouse)
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.lifecycle import request_status_options
    kind = case((D.asn_task.has(AsnTask.source == 'REQUEST'), 'ASN_REQUEST'), else_=D.request_type)
    statuses = (Facet(values=choices(request_status_options(warehouse=warehouse).items()), clear_value='ALL')
                if request.args.get('_smart') == '1' else
                Facet(query=lambda args: status_choices(builder(args, candidates=True), warehouse=warehouse), clear_value='ALL'))
    return render_facets(builder, {'status':statuses, 'request_type':Facet(kind)}, disable_jit=True)


def booking_facets(user):
    if request.args.get('_smart') == '1':
        statuses=choices((('PENDING_DELIVERY','Pending Delivery'),('PARTIALLY_DELIVERED','Partially Delivered'),('DELIVERED','Delivered'),('PARTIALLY_RETURNED','Partially Returned'),('RETURNED','Returned'),('CANCELLED','Cancelled'),('NOT_DELIVERED','Not Delivered'),('REVIEW','Review'),('REJECTED','Rejected')))
        return render_facets(lambda a:select(literal(1)),{'status':Facet(values=statuses,aliases=('cf_status',)),
            'cf_status':Facet(values=statuses,aliases=('status',)),
            'cf_allocation_status':enum('ACTIVE','RELEASED','CONSUMED','NOT_ALLOCATED')})
    from SIERRA_HEALTHCARE.app.modules.operations.schedule_queries import (
        schedule_facet_projection, schedule_facet_statement, normalize_schedule_tab,
    )
    args = dict(request.args)
    args['tab'] = normalize_schedule_tab(args)
    candidates = schedule_facet_projection(state=args, user=user)
    # Share the bounded source/evidence graph across small status existence
    # branches; never rebuild physical history for every dropdown option.
    shared, seen, pending = [], set(), [candidates]
    while pending:
        node = pending.pop()
        if id(node) in seen:
            continue
        seen.add(id(node))
        if isinstance(node, CTE):
            # Request lifecycle evidence is correlated to the surrounding
            # DeliveryRequest row. Its explicit nested scope must survive;
            # moving it into the outer WITH loses that authoritative parent.
            if node.nesting:
                continue
            shared.append(node)
        pending.extend(node.get_children())
    builder = lambda values: schedule_facet_statement(candidates, state=values, user=user)
    statuses = choices((('PENDING_DELIVERY', 'Pending Delivery'),
        ('PARTIALLY_DELIVERED', 'Partially Delivered'), ('DELIVERED', 'Delivered'),
        ('PARTIALLY_RETURNED', 'Partially Returned'), ('RETURNED', 'Returned'),
        ('CANCELLED', 'Cancelled'), ('NOT_DELIVERED', 'Not Delivered'),
        ('REVIEW', 'Review'), ('REJECTED', 'Rejected')))
    return render_facets(builder, {
        'status': Facet(values=statuses, aliases=('cf_status',)),
        'cf_status': Facet(values=statuses, aliases=('status',)),
        'cf_allocation_status': enum('ACTIVE', 'RELEASED', 'CONSUMED', 'NOT_ALLOCATED'),
    }, args=args, shared_ctes=shared, disable_jit=True)


def inventory_summary_facets(user):
    if request.args.get('_smart') == '1':
        from apex_runtime.smart_filters import inventory_metadata_statement
        from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt as R
        from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
        from SIERRA_HEALTHCARE.app.modules.items.models import Item
        from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
        from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
        return render_facets(lambda a:inventory_metadata_statement('SIERRA_HEALTHCARE',a,user,summary=True),
            {'warehouse_id':Facet(Warehouse.id,Warehouse.warehouse_code),'supplier_id':Facet(Supplier.id,Supplier.name),
              'item_type_id':Facet(ItemType.id,ItemType.name),'sfda_status':Facet(R.sfda_status),'flag_status':Facet(R.stock_issue_status)})
    from SIERRA_HEALTHCARE.app.modules.inventory.queries import _inventory_summary_conditions
    from SIERRA_HEALTHCARE.app.modules.inventory.routes import _inventory_summary_filter_values
    from SIERRA_HEALTHCARE.app.modules.inventory.balances import operational_location_balance_subquery
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt as R
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
    from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
    def builder(a):
        filters = _inventory_summary_filter_values(a)
        from ..modules.inventory.registers import summary_id_statement
        qualified = Item.id.in_(summary_id_statement(filters)) if filters.get('qty_value') is not None else True
        for key in ('qty_metric','qty_compare','qty_value'):
            filters.pop(key,None)
        filters.pop('sort', None); filters.pop('direction', None)
        balances = operational_location_balance_subquery('facet_summary_positions',include_reservations=False)
        return select(R.id).select_from(R).join(Item, Item.id == R.item_id)\
            .join(Supplier, Supplier.id == Item.supplier_id).join(ItemType, ItemType.id == Item.item_type_id)\
            .join(balances, balances.c.receipt_id == R.id).join(Location, Location.id == balances.c.location_id)\
            .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id).where(qualified,*_inventory_summary_conditions(balances, **filters))
    return render_facets(builder, {'warehouse_id':Facet(Warehouse.id,Warehouse.warehouse_code),
        'supplier_id':Facet(Supplier.id,Supplier.name),'item_type_id':Facet(ItemType.id,ItemType.name),
        'sfda_status':Facet(R.sfda_status),'flag_status':Facet(R.stock_issue_status)})


def delivery_approval_facets(user):
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.approval_routes import approval_filtered_statement
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.approval_models import DeliveryRequestApproval
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.coordinator_models import AsnTask
    kind = case((DeliveryRequest.asn_task.has(AsnTask.source == 'REQUEST'), 'ASN_REQUEST'),
                else_=DeliveryRequest.request_type)
    return render_facets(lambda a:approval_filtered_statement(user,a),
        {'status':Facet(DeliveryRequestApproval.status),'request_type':Facet(kind)})


def item_master_facets(user):
    from SIERRA_HEALTHCARE.app.modules.items.queries import item_list_statement
    return render_facets(lambda a:item_list_statement(a.get('q',''),status=a.get('status',''),user=user),
        {'status':enum('ACTIVE','INACTIVE','REVIEW')})


def location_facets(user):
    from SIERRA_HEALTHCARE.app.modules.locations.queries import location_list_statement
    from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    return render_facets(lambda a:location_list_statement(a.get('q',''),status=a.get('status',''),warehouse_id=a.get('warehouse_id') or None),
        {'warehouse_id':Facet(Location.warehouse_id,Warehouse.warehouse_code),'status':enum('ACTIVE','INACTIVE')})


def pending_facets(user):
    from SIERRA_HEALTHCARE.app.modules.inventory.queries import pending_allocation_lines_statement
    return render_facets(lambda a:pending_allocation_lines_statement(a.get('q',''),source_type=a.get('source','')),
        {'source':enum('PURCHASE','DIRECT')})


def shortage_facets(user):
    from SIERRA_HEALTHCARE.app.modules.shortage_reports.queries import shortage_report_statement
    return render_facets(lambda a:shortage_report_statement(a.get('q',''),source_type=a.get('source','')),
        {'source':enum('PURCHASE','DIRECT')})


def my_procurement_facets(user):
    from SIERRA_HEALTHCARE.app.modules.procurement.queries import (
        accessible_requester_orders_statement, _apply_cancellation_filter,
        _filter_latest_po_status)
    from SIERRA_HEALTHCARE.app.modules.factory.current_status import current_status_statement
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
    from SIERRA_HEALTHCARE.app.modules.procurement.routes import PO_FILTER_STATUSES, PO_CANCELLATION_FILTERS
    # Every status choice uses the same canonical status projection. Build it
    # once within this request instead of compiling the full fulfillment graph
    # separately for each enum value. Nothing is cached between requests.
    current = current_status_statement().cte('request_facet_current_status')
    scopes = {}
    def builder(a):
        search = a.get('q', '')
        if search not in scopes:
            scopes[search] = accessible_requester_orders_statement(user, search, summary_only=True)
        stmt = _filter_latest_po_status(scopes[search], a.get('status', ''), current=current)
        stmt = _apply_cancellation_filter(stmt, a.get('cancellation', ''))
        if a.get('open'):stmt=stmt.where(PurchaseOrder.id==int(a['open']))
        return stmt
    return render_facets(builder, {'status':enum(*sorted(PO_FILTER_STATUSES-{'','ALL'})),
        'cancellation':enum(*sorted(PO_CANCELLATION_FILTERS-{'','ALL'}))}, shared_ctes=(current,))


def holding_facets(user):
    if request.args.get('_smart') == '1':
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding as H
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.reporting import holding_filter_values,apply_holding_filters,STATES
        from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
        def metadata(a):
            values=holding_filter_values(a);values['status']=''
            return apply_holding_filters(select(H.id).join(Warehouse,Warehouse.id==H.warehouse_id),None,values)
        return render_facets(metadata,{'warehouse_id':Facet(H.warehouse_id,Warehouse.warehouse_code),'status':enum(*STATES)})
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.queries import (holding_totals_subquery,
        celiac_quantity_columns, celiac_status_expression)
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.reporting import holding_filter_values,apply_holding_filters
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding as H
    from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
    totals=holding_totals_subquery(include_celiac=True)
    status=celiac_status_expression(celiac_quantity_columns(totals,totals),totals.c.effective_status)
    base=select(H).join(totals,totals.c.holding_id==H.id).join(Warehouse,Warehouse.id==H.warehouse_id)
    return render_facets(lambda a:apply_holding_filters(base,totals,holding_filter_values(a),status_column=status),
        {'warehouse_id':Facet(H.warehouse_id,Warehouse.warehouse_code),'status':Facet(status)})


def movement_facets(user):
    from sqlalchemy import or_,union
    from SIERRA_HEALTHCARE.app.modules.inventory.movements import movement_statement
    from SIERRA_HEALTHCARE.app.modules.inventory.routes import _movement_filters
    from SIERRA_HEALTHCARE.app.modules.inventory.models import StockActivity as A,InventoryReceiptLocation as P
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location
    from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
    def builder(a):
        filters=_movement_filters(a)
        if a.get('open_activity'):return movement_statement(include_current=False).where(A.id==int(a['open_activity']))
        return movement_statement(filters=filters,include_current=False)
    def warehouses(a):
        source=builder(a).order_by(None).with_only_columns(A.from_location_id,A.to_location_id,A.inventory_receipt_id,maintain_column_froms=True).subquery()
        locations=union(select(source.c.from_location_id),select(source.c.to_location_id),
            select(P.location_id).where(P.receipt_id.in_(select(source.c.inventory_receipt_id))))
        return select(cast(Warehouse.id,String).label('value'),Warehouse.warehouse_code.label('label')).join(Location,Location.warehouse_id==Warehouse.id).where(Location.id.in_(locations)).distinct()
    supplier_name=select(Supplier.name).where(Supplier.id==Item.supplier_id).scalar_subquery()
    return render_facets(builder,{'warehouse_id':Facet(query=warehouses),'supplier_id':Facet(Item.supplier_id,supplier_name),
        'movement_type':Facet(A.activity_type),'current_state':enum('IN_WAREHOUSE','TRANSFERRED_OUT','RETURNED','PARTIAL_OUT','DAMAGED','REMOVED','NO_CURRENT_STOCK')})


def hospital_code_facets(user):
    from sqlalchemy import false
    from SIERRA_HEALTHCARE.app.modules.hospitals.routes import _selection_filters,_coded_stmt,HospitalError
    from SIERRA_HEALTHCARE.app.modules.hospitals.models import Hospital,HospitalItemCode
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
    from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
    def builder(a):
        filters=_selection_filters(a)
        try:return _coded_stmt(filters,a.get('code_status','ALL'))
        except HospitalError:return select(Item).outerjoin(HospitalItemCode,HospitalItemCode.item_id==Item.id).where(false())
    def hospital_values(a):
        filters=_selection_filters(a);filters['hospital_id']=Hospital.id
        matching=_coded_stmt(filters,a.get('code_status','ALL')).order_by(None).correlate(Hospital)
        stmt=select(cast(Hospital.id,String).label('value'),Hospital.name.label('label')).where(matching.exists())
        if a.get('hospital_search'):stmt=stmt.where(Hospital.name.ilike('%'+a['hospital_search'][:100]+'%'))
        return stmt
    supplier_name=select(Supplier.name).where(Supplier.id==Item.supplier_id).scalar_subquery()
    type_name=select(ItemType.name).where(ItemType.id==Item.item_type_id).scalar_subquery()
    return render_facets(builder,{'hospital_id':Facet(query=hospital_values),
        'supplier_id':Facet(Item.supplier_id,supplier_name),'item_type_id':Facet(Item.item_type_id,type_name),
        'code_status':enum('ASSIGNED','MISSING',clear_value='ALL')})
