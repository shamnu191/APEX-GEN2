"""Bounded authorized demand and stock reads for the allocation workspace."""
from __future__ import annotations
from collections import defaultdict
from datetime import date

from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate, delivery_cost_operations_line_predicate
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder as PO, OperationsOrderLine as Line, SalesArea
from SIERRA_HEALTHCARE.app.modules.items.models import Item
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
    if filters['area_ids'] is not None:statement = statement.where(Line.area_id.in_([int(x) for x in filters['area_ids']]))
    if filters['tender_type_ids'] is not None:statement = statement.where(Line.po_type_id.in_([int(x) for x in filters['tender_type_ids']]))
    if filters['item_ids'] is not None:statement = statement.where(Line.item_id.in_([int(x) for x in filters['item_ids']]))
    if filters['facility_ids'] is not None:
        hospital_ids = [int(x[2:]) for x in filters['facility_ids'] if x.startswith('h:')]
        line_ids = [int(x[2:]) for x in filters['facility_ids'] if x.startswith('l:')]
        names = list(db.session.scalars(select(Hospital.name).where(Hospital.id.in_(hospital_ids)))) if hospital_ids else []
        if line_ids:
            names += list(db.session.scalars(base_statement(user).with_only_columns(facility_expression()).where(Line.id.in_(line_ids))))
        normalized = {' '.join(str(name).split()).lower() for name in names if name}
        statement = statement.where(normalized_name(facility_expression()).in_(normalized))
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
            'item_id':str(row.item_id), 'item_name':row.item.item_name, 'item_code':row.item.item_code or '',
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


def options(user):
    base = base_statement(user)
    areas = db.session.execute(base.with_only_columns(SalesArea.id, SalesArea.name)
        .join(SalesArea, SalesArea.id == Line.area_id).distinct().order_by(SalesArea.name)).all()
    tenders = db.session.execute(base.with_only_columns(POType.id, POType.name)
        .join(POType, POType.id == Line.po_type_id).distinct().order_by(POType.name)).all()
    items = db.session.execute(base.with_only_columns(Item.id, Item.item_name, Item.item_code)
        .distinct().order_by(Item.item_name, Item.id)).all()
    facility = facility_expression()
    facets = db.session.execute(base.with_only_columns(func.min(Line.id), facility)
        .where(facility != '').group_by(facility).order_by(facility)).all()
    hospitals = {str(name).strip().lower():str(identity) for identity,name in db.session.execute(select(Hospital.id, Hospital.name))}
    return {'areas':[{'id':str(row.id),'label':row.name} for row in areas],
        'tender_types':[{'id':str(row.id),'label':row.name} for row in tenders],
        'items':[{'id':str(row.id),'label':row.item_name,'code':row.item_code or ''} for row in items],
        'facilities':[{'id':'h:'+hospitals[name.strip().lower()] if name.strip().lower() in hospitals else 'l:'+str(identity), 'label':name} for identity,name in facets],
        'defaults':dict(rules.DEFAULTS), 'business_date':business_today().isoformat()}


def paginate(rows, page=1, per_page=10):
    try:page, per_page = max(1, int(page or 1)), int(per_page or 10)
    except (ValueError, TypeError):raise rules.AllocationError('Page and page size must be whole numbers.') from None
    if not 1 <= per_page <= 1000:raise rules.AllocationError('Page size must be between 1 and 1,000.')
    pages = max(1, (len(rows) + per_page - 1) // per_page); page = min(page, pages)
    return rows[(page - 1) * per_page:page * per_page], {'page':page,'pages':pages,'per_page':per_page,'total':len(rows)}


def demand(user, value):
    rows = load_lines(user, value.get('filters'))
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
    term = str(value.get('q') or '').strip().casefold()[:200]
    visible = [po for po in pos.values() if not term or term in ' '.join([po['number'],po['area'],po['facility'],po['tender_type'],*po['item_names']]).casefold()]
    visible.sort(key=lambda po:(po['next_schedule'] or '9999-12-31', int(po['id'])))
    page, pagination = paginate(visible, value.get('page'), value.get('per_page'))
    return {'items':[{**item,'open_qty':str(item['open_qty'])} for item in sorted(items.values(), key=lambda item:(item['name'].casefold(),int(item['id'])))],
        'pos':page,'pagination':pagination,'all_matching_po_ids':[po['id'] for po in visible],
        'selected_po_ids':sorted(selected,key=int), 'selected_item_ids':selected_items,
        'selection':{'po_count':len(selected),'line_count':len(selected_lines),'item_count':len({r['item_id'] for r in selected_lines})}}
