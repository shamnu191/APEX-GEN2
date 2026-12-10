"""Bounded authorized demand and stock reads for the allocation workspace."""
from __future__ import annotations
from collections import defaultdict
from datetime import date

from sqlalchemy import String, cast, func, literal, or_, select, union_all
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate, delivery_cost_operations_line_predicate
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder as PO, OperationsOrderLine as Line, SalesArea
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.hospitals.models import Hospital
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import additional_note_delivery_commitments_by_line_ids
from .exclusions import active_predicate
from . import workspace_rules as rules, queries, services


def facility_expression():
    return func.coalesce(func.nullif(func.btrim(Line.facility_name), ''), func.nullif(func.btrim(Line.hospital), ''), '')


def normalized_name(expression):
    return func.lower(func.regexp_replace(func.btrim(expression), r'\s+', ' ', 'g'))


def base_statement(user):
    return apply_operations_scope(select(Line).select_from(Line).join(PO, PO.id == Line.operations_order_id)
        .join(Item, Item.id == Line.item_id).where(Line.is_active.is_(True), Line.is_cancelled.is_(False),
        PO.po_status == 'Active', PO.is_closed.is_(False), Item.is_active.is_(True),
        Line.line_type == 'NORMAL', Line.quantity > 0, item_cost_visibility_predicate(user),
        ~delivery_cost_operations_line_predicate(), ~active_predicate(PO.id, Line.id),
        func.length(func.btrim(func.coalesce(Line.area, ''))) > 0,
        func.length(func.btrim(func.coalesce(Line.type, ''))) > 0), user)


def apply_filters(statement, user, filters):
    excluded = filters.get('excluded_filters', {})
    for key, column in (('area_ids',Line.area_id),('tender_type_ids',Line.po_type_id),
                        ('item_ids',Line.item_id),('item_type_ids',Item.item_type_id)):
        if filters.get(key) is not None:statement = statement.where(column.in_([int(x) for x in filters[key]]))
        if excluded.get(key):statement = statement.where(or_(column.is_(None),column.not_in([int(x) for x in excluded[key]])))
    if filters.get('po_search'):
        pattern = '%' + filters['po_search'].replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        statement = statement.where(or_(PO.external_po_number.ilike(pattern, escape='\\'),
            Line.area.ilike(pattern, escape='\\'), facility_expression().ilike(pattern, escape='\\'),
            Line.type.ilike(pattern, escape='\\'), Item.item_name.ilike(pattern, escape='\\'),
            Item.item_code.ilike(pattern, escape='\\')))
    for ids, negate in ((filters['facility_ids'],False),(excluded.get('facility_ids'),True)):
        if ids is None or (negate and not ids):continue
        hospital_ids = [int(x[2:]) for x in ids if x.startswith('h:')]
        line_ids = [int(x[2:]) for x in ids if x.startswith('l:')]
        names = select(Hospital.name_key.label('name')).where(Hospital.id.in_(hospital_ids)).union(
            base_statement(user).with_only_columns(normalized_name(facility_expression()).label('name')).where(Line.id.in_(line_ids)))
        match = normalized_name(facility_expression()).in_(names)
        statement = statement.where(~match if negate else match)
    today = business_today()
    if filters['date_from']:
        after = Line.schedule_date >= date.fromisoformat(filters['date_from'])
        if filters['include_overdue']:after = or_(after, Line.schedule_date < today)
        statement = statement.where(after)
    if filters.get('date_to'):statement = statement.where(Line.schedule_date <= date.fromisoformat(filters['date_to']))
    if not filters['include_overdue']:statement = statement.where(or_(Line.schedule_date.is_(None), Line.schedule_date >= today))
    return statement


def load_lines(user, filters=None, *, po_ids=None, item_ids=None, line_ids=None, require_all=False):
    filters = rules.filters(filters)
    stmt = apply_filters(base_statement(user), user, filters)
    if po_ids is not None:stmt = stmt.where(Line.operations_order_id.in_([int(x) for x in po_ids]))
    if item_ids is not None:stmt = stmt.where(Line.item_id.in_([int(x) for x in item_ids]))
    if line_ids is not None:stmt = stmt.where(Line.id.in_([int(x) for x in line_ids]))
    records = list(db.session.scalars(stmt.options(joinedload(Line.order), joinedload(Line.item),
        joinedload(Line.po_type), joinedload(Line.sales_area)).order_by(Line.id).limit(rules.MAX_LINES + 1)).unique())
    if len(records) > rules.MAX_LINES:raise rules.AllocationError('More than 20,000 eligible PO lines match. Narrow the demand filters before allocating.')
    quantities, physical_commitments = {}, {}
    # The canonical balance query repeats an ID set across several aggregates.
    # Bound every set below PostgreSQL's parameter limit without per-row SQL.
    ids = [row.id for row in records]
    for offset in range(0,len(ids),1000):
        chunk = ids[offset:offset + 1000]
        quantities.update(tracking_quantity_snapshots_by_line_ids(chunk))
        physical_commitments.update(additional_note_delivery_commitments_by_line_ids(chunk))
    rows = []
    for row in records:
        snapshot = quantities.get(row.id)
        if snapshot is None:continue
        remaining = max(0, int(snapshot.bookable_qty) - physical_commitments.get(row.id, 0))
        if not remaining:continue
        rows.append({'operations_line_id':str(row.id), 'po_id':str(row.operations_order_id),
            'po_number':row.order.external_po_number, 'line_number':row.line_number,
            'item_id':str(row.item_id), 'item_type_id':str(row.item.item_type_id), 'item_name':row.item.item_name, 'item_code':row.item.item_code or '',
            'area_id':str(row.area_id) if row.area_id else None, 'area':row.sales_area.name if row.sales_area else row.area or '',
            'facility':row.facility_name or row.hospital or '', 'tender_type_id':str(row.po_type_id) if row.po_type_id else None,
            'tender_type':row.po_type.name if row.po_type else row.type or '',
            'schedule_date':row.schedule_date.isoformat() if row.schedule_date else None,
            'ordered_qty':str(snapshot.quantity), 'invoiced_qty':str(snapshot.invoiced_qty),
            'booked_qty':str(snapshot.booked_qty), 'on_hold_qty':str(snapshot.on_hold_qty),
            'existing_coverage':str(snapshot.invoiced_qty + snapshot.booked_qty + snapshot.on_hold_qty),
            'operational_remaining_qty':str(max(0, snapshot.remaining_qty)), 'open_qty':str(remaining)})
    if require_all and {str(x) for x in line_ids or ()} != {row['operations_line_id'] for row in rows}:
        raise rules.AllocationError('An uploaded or selected PO line is closed, unavailable, fully committed or outside your current access. Revalidate the demand.')
    return rows


def sources_for(item_ids):
    ids = sorted({int(x) for x in item_ids}); rows = []
    for offset in range(0,len(ids),1000):
        rows.extend(queries.source_rows(ids[offset:offset + 1000],maximum=rules.MAX_SOURCES - len(rows)))
        if len(rows) > rules.MAX_SOURCES:
            raise rules.AllocationError('More than 60,000 stock sources match. Narrow the selected demand before allocating.')
    return services.source_payloads(rows)


OPTION_FIELDS = ('area_ids', 'facility_ids', 'tender_type_ids', 'item_type_ids', 'item_ids')
OPTION_NAMES = dict(zip(OPTION_FIELDS, ('areas', 'facilities', 'tender_types', 'item_types', 'items')))
OPTION_LIMIT = 250


def options(user, value=None):
    """One bounded metadata query. Never calculate demand, stock or coverage.

    A field is constrained by its upstream classifications, dates and PO query.
    Existing downstream selections cannot hide compatible upstream values.
    Selected values have their own bounded union so truncation never erases a
    valid selection merely because it sorts after the first option window.
    """
    value = value or {}
    selected = rules.filters(value.get('filters'))
    wanted = value.get('field')
    if wanted is not None and wanted not in OPTION_FIELDS:
        raise rules.AllocationError('Choose a registered allocation filter.')
    search = str(value.get('search') or '').strip()[:100]
    # Materialize authorized metadata once. Every menu reuses the same narrow
    # ID/label relation; no repeated eligibility scans or ORM line hydration.
    facility = facility_expression()
    source = base_statement(user).outerjoin(SalesArea,SalesArea.id==Line.area_id)\
        .outerjoin(POType,POType.id==Line.po_type_id).join(ItemType,ItemType.id==Item.item_type_id)\
        .with_only_columns(Line.id.label('line_id'),Line.area_id,Line.po_type_id,
            Line.item_id,Item.item_type_id,Line.schedule_date,PO.external_po_number.label('po_number'),
            SalesArea.name.label('area'),POType.name.label('tender_type'),
            facility.label('facility'),normalized_name(facility).label('facility_key'),
            Item.item_name,Item.item_code,ItemType.name.label('item_type'))\
        .cte('allocation_option_metadata').prefix_with('MATERIALIZED')
    facility_ids = select(source.c.facility_key,func.min(source.c.line_id).label('line_id'))\
        .where(source.c.facility_key!='').group_by(source.c.facility_key).cte('allocation_facility_ids')
    def narrowed(scope):
        stmt = select(source)
        excluded = scope.get('excluded_filters', {})
        for key,column in (('area_ids',source.c.area_id),('tender_type_ids',source.c.po_type_id),
                           ('item_type_ids',source.c.item_type_id),('item_ids',source.c.item_id)):
            if scope.get(key) is not None:stmt=stmt.where(column.in_([int(x) for x in scope[key]]))
            if excluded.get(key):stmt=stmt.where(or_(column.is_(None),column.not_in([int(x) for x in excluded[key]])))
        for ids,negate in ((scope.get('facility_ids'),False),(excluded.get('facility_ids'),True)):
            if ids is None or (negate and not ids):continue
            hospital_ids=[int(x[2:]) for x in ids if x.startswith('h:')]
            line_ids=[int(x[2:]) for x in ids if x.startswith('l:')]
            allowed_names=select(Hospital.name_key.label('key')).where(Hospital.id.in_(hospital_ids)).union(
                select(source.c.facility_key.label('key')).where(source.c.line_id.in_(line_ids)))
            match=source.c.facility_key.in_(allowed_names)
            stmt=stmt.where(~match if negate else match)
        if scope.get('date_from'):
            after=source.c.schedule_date>=date.fromisoformat(scope['date_from'])
            if scope['include_overdue']:after=or_(after,source.c.schedule_date<business_today())
            stmt=stmt.where(after)
        if scope.get('date_to'):stmt=stmt.where(source.c.schedule_date<=date.fromisoformat(scope['date_to']))
        if not scope['include_overdue']:stmt=stmt.where(or_(source.c.schedule_date.is_(None),source.c.schedule_date>=business_today()))
        if scope.get('po_search'):
            pattern='%' + scope['po_search'].replace('\\','\\\\').replace('%','\\%').replace('_','\\_') + '%'
            stmt=stmt.where(or_(*(column.ilike(pattern,escape='\\') for column in
                (source.c.po_number,source.c.area,source.c.facility,source.c.tender_type,source.c.item_name,source.c.item_code))))
        return stmt
    pieces=[]
    included=[wanted] if wanted else list(OPTION_FIELDS)
    columns={'area_ids':(source.c.area_id,source.c.area),'tender_type_ids':(source.c.po_type_id,source.c.tender_type),
             'item_type_ids':(source.c.item_type_id,source.c.item_type),'item_ids':(source.c.item_id,source.c.item_name)}
    for field in included:
        rank=OPTION_FIELDS.index(field);scope=dict(selected)
        scope['excluded_filters']=dict(selected['excluded_filters'])
        for downstream in OPTION_FIELDS[rank:]:
            scope[downstream]=None
            scope['excluded_filters'].pop(downstream,None)
        statement=narrowed(scope);code=source.c.item_code if field=='item_ids' else literal('')
        if field=='facility_ids':
            statement=statement.join(facility_ids,facility_ids.c.facility_key==source.c.facility_key)\
                .outerjoin(Hospital,Hospital.name_key==source.c.facility_key)
            identity=func.coalesce(literal('h:')+cast(Hospital.id,String),literal('l:')+cast(facility_ids.c.line_id,String))
            label=source.c.facility
        else:
            identity,label=columns[field];identity=cast(identity,String)
        options=statement.with_only_columns(identity.label('id'),label.label('label'),code.label('code'),
            maintain_column_froms=True).where(identity.is_not(None),label.is_not(None),label!='').distinct().subquery()
        menu=select(options.c.id,options.c.label,options.c.code)
        if search and wanted==field:
            pattern='%' + search.replace('\\','\\\\').replace('%','\\%').replace('_','\\_') + '%'
            menu=menu.where(or_(options.c.label.ilike(pattern,escape='\\'),options.c.code.ilike(pattern,escape='\\')))
        bounded=menu.order_by(options.c.label,options.c.id).limit(OPTION_LIMIT+1).subquery()
        pieces.append(select(literal(field).label('field'),literal('option').label('kind'),bounded.c.id,bounded.c.label,bounded.c.code))
        for kind,ids in (('selected',selected.get(field)),('excluded',selected['excluded_filters'].get(field))):
            if ids:
                chosen=select(options.c.id,options.c.label,options.c.code).where(options.c.id.in_(ids)).subquery()
                pieces.append(select(literal(field),literal(kind),chosen.c.id,chosen.c.label,chosen.c.code))
    rows = db.session.execute(union_all(*pieces) if len(pieces) > 1 else pieces[0]).all()
    menus = {field:[] for field in included}; valid = {field:[] for field in included}; excluded_valid = {field:[] for field in included}
    for field, kind, identity, label, code in rows:
        row = {'id':str(identity), 'label':str(label or ''), 'code':str(code or '')}
        if kind == 'selected':valid[field].append(row)
        elif kind == 'excluded':excluded_valid[field].append(row)
        else:menus[field].append(row)
    complete = {field:len(menus[field]) <= OPTION_LIMIT for field in included}
    result = {}
    for field in included:
        choices = {row['id']:row for row in menus[field][:OPTION_LIMIT]}
        choices.update((row['id'],row) for row in valid[field])
        choices.update((row['id'],row) for row in excluded_valid[field])
        result[OPTION_NAMES[field]] = sorted(choices.values(), key=lambda row:(row['label'].casefold(), row['id']))
    return {**result, 'complete':complete,
        'valid_selected':{field:[row['id'] for row in valid[field]] for field in included},
        'valid_excluded':{field:[row['id'] for row in excluded_valid[field]] for field in included},
        'relationship_scope':selected, 'defaults':dict(rules.DEFAULTS),
        'business_date':business_today().isoformat()}


def paginate(rows, page=1, per_page=10):
    try:page, per_page = max(1, int(page or 1)), int(per_page or 10)
    except (ValueError, TypeError):raise rules.AllocationError('Page and page size must be whole numbers.') from None
    if not 1 <= per_page <= 1000:raise rules.AllocationError('Page size must be between 1 and 1,000.')
    pages = max(1, (len(rows) + per_page - 1) // per_page); page = min(page, pages)
    return rows[(page - 1) * per_page:page * per_page], {'page':page,'pages':pages,'per_page':per_page,'total':len(rows)}


def demand(user, value):
    scope = rules.filters(value.get('filters'))
    if value.get('q') and not scope.get('po_search'):scope['po_search'] = str(value['q']).strip()[:200]
    rows = load_lines(user, scope)
    items = {}
    for row in rows:
        item = items.setdefault(row['item_id'], {'id':row['item_id'],'name':row['item_name'],'code':row['item_code'],'open_qty':0,'line_count':0})
        item['open_qty'] += int(row['open_qty']); item['line_count'] += 1
    selected_items = rules.identities(value.get('selected_item_ids'), 'Item', allow_none=True)
    if selected_items is not None:rows = [row for row in rows if row['item_id'] in selected_items]
    pos = {}
    for row in rows:
        po = pos.setdefault(row['po_id'], {'id':row['po_id'],'number':row['po_number'],'tenders':set(),'facilities':set(),'areas':set(),'item_names':set(),'line_count':0,'next_schedule':None,'status':'Open'})
        po['tenders'].add(row['tender_type']); po['facilities'].add(row['facility']); po['areas'].add(row['area']); po['item_names'].add(row['item_name']);po['line_count'] += 1
        if row['schedule_date'] and (not po['next_schedule'] or row['schedule_date'] < po['next_schedule']):po['next_schedule'] = row['schedule_date']
    for po in pos.values():
        for key, result in [('tenders','tender_type'),('facilities','facility'),('areas','area')]:po[result] = ', '.join(sorted(po.pop(key)))
        po['item_names'] = sorted(po['item_names'])
    selected = set(rules.identities(value.get('selected_po_ids', []), 'Sales PO')).intersection(pos)
    selected_lines = [row for row in rows if row['po_id'] in selected]
    visible = list(pos.values())
    visible.sort(key=lambda po:(po['next_schedule'] or '9999-12-31', int(po['id'])))
    page, pagination = paginate(visible, value.get('page'), value.get('per_page'))
    selection_index = {}
    for row in rows:
        entry = selection_index.setdefault(row['po_id'], {'id':row['po_id'],'line_count':0,'item_ids':set()})
        entry['line_count'] += 1; entry['item_ids'].add(row['item_id'])
    return {'committed_filters':scope,
        'selection_index':[{**entry,'item_ids':sorted(entry['item_ids'],key=int)} for entry in selection_index.values()],
        'items':[{**item,'open_qty':str(item['open_qty'])} for item in sorted(items.values(), key=lambda item:(item['name'].casefold(),int(item['id'])))],
        'pos':page,'pagination':pagination,'all_matching_po_ids':[po['id'] for po in visible],
        'selected_po_ids':sorted(selected,key=int), 'selected_item_ids':selected_items,
        'selection':{'po_count':len(selected),'line_count':len(selected_lines),'item_count':len({r['item_id'] for r in selected_lines})}}
