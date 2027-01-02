"""Compact Sales PO card aggregates after parent identities have been selected."""
from sqlalchemy import and_, case, func, literal, select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_operations_line_predicate
from SIERRA_HEALTHCARE.app.modules.facility_types.models import FacilityType
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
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
        Order.created_at,Order.updated_at,Order.is_closed,Order.po_status,
        *[column for column in grouped.c if column.key != 'order_id'])
        .join(grouped,grouped.c.order_id == Order.id).where(Order.id.in_(ids)))
    records = {row['id']:dict(row) for row in db.session.execute(statement).mappings()}
    return [records[identity] for identity in ids if identity in records]


def metadata_for_orders(order_ids, user, *, fields=None, filters=None):
    """One aggregate row per authorized page PO, never child ORM histories.

    ``fields=None`` retains the complete existing selected-record presentation.
    Lists pass their saved card fields so unselected availability is not read.
    """
    from .card_presentation import _classification, _date_label
    from .schedule_presentation import area_summary
    from .queries import total_financial_value_expression, _stock_status_expression
    ids = list(dict.fromkeys(order_ids))
    if not ids:
        return {}
    requested = None if fields is None else set(fields)
    wants = lambda key: requested is None or key in requested
    needs_quantities = any(wants(key) for key in ('schedule_date','invoiced_qty','remaining_qty','stock_availability'))
    base,quantities = line_statement(filters or {},user=user,order_ids=ids,quantities=needs_quantities,
        include_sort=False,prefix='sales_metadata')
    base = base.outerjoin(FacilityType,FacilityType.id == Line.facility_type_id)
    from ..invoices.destination import destination_sql
    from ..invoices.line_workflows import canonical_source_operation_expr
    marketplace = canonical_source_operation_expr()=='marketplace'
    place = destination_sql()
    columns = [Line.operations_order_id.label('order_id'),func.count().label('line_count'),
        func.sum(Line.quantity).label('ordered_qty'),func.bool_or(and_(marketplace,place=='nupco')).label('marketplace_asn_po'),
        func.bool_or(and_(marketplace,place.in_(('hospital','other')))).label('standard_mp')]
    classifications = {'delivery_mode':Line.delivery_mode,'facility_name':Line.facility_name,
        'facility_type':FacilityType.name,'hospital':Line.hospital,'tender':Line.tender,
        'po_type':POType.name,'legacy_type':Line.type,'area':Line.area}
    for key,column in classifications.items():
        aggregate = func.array_agg(func.distinct(column))
        if key in {'po_type', 'legacy_type'}:
            aggregate = aggregate.filter(and_(Line.line_type == 'NORMAL', Line.item_id.is_not(None)))
        columns.append(aggregate.label(key))
    financial = not scope_for_user(user).restricted
    if financial and wants('po_value'):
        columns.append(func.sum(total_financial_value_expression()).label('po_value'))
    if wants('invoiced_qty'):
        columns.append(func.sum(quantities['invoiced_qty']).label('invoiced_qty'))
    if wants('remaining_qty'):
        columns.append(func.sum(quantities['remaining_qty']).label('remaining_qty'))
    if wants('schedule_date'):
        applicable = and_(Line.line_type == 'NORMAL',Line.item_id.is_not(None),
            delivery_cost_operations_line_predicate().is_(False),Line.is_cancelled.is_(False))
        outstanding = and_(applicable,Order.is_closed.is_(False),quantities['remaining_qty'] > 0)
        columns.extend((
            func.count().filter(outstanding).label('outstanding_count'),
            func.min(Line.schedule_date).filter(outstanding).label('outstanding_date'),
            func.min(Line.schedule_date).filter(applicable).label('applicable_date'),
            func.array_agg(func.distinct(Line.schedule_date)).filter(and_(applicable,Line.schedule_date.is_not(None))).label('dates'),
            func.count().filter(and_(outstanding,Line.schedule_date.is_(None))).label('outstanding_missing'),
            func.count().filter(and_(applicable,Line.schedule_date.is_(None))).label('applicable_missing')))
    if wants('stock_availability'):
        from SIERRA_HEALTHCARE.app.modules.inventory.availability import available_by_item_statement
        stock_qty = quantities.get('stock_qty')
        if stock_qty is None:
            permitted_items = base.with_only_columns(Line.item_id).order_by(None).distinct()
            stock = available_by_item_statement(user=user,item_id_query=permitted_items).subquery('sales_metadata_stock')
            base = base.outerjoin(stock,stock.c.item_id == Line.item_id)
            stock_qty = func.coalesce(stock.c.available_qty,0)
        code = adapt(_stock_status_expression(stock_qty),quantities)
        columns.append(func.array_agg(func.distinct(code)).label('stock_codes'))
    rows = db.session.execute(base.with_only_columns(*columns).order_by(None).group_by(Line.operations_order_id)).mappings()
    result = {}
    plurals = {'delivery_mode':'Multiple delivery modes','facility_name':'Multiple facilities',
        'facility_type':'Multiple facility types','hospital':'Multiple destinations','tender':'Multiple tenders'}
    stock_labels = {'CANCELLED':'Cancelled','CLOSED':'Closed','FULFILLED':'Fulfilled / No Open Requirement',
        'FULL':'Available','PARTIAL':'Partially Available','INSUFFICIENT':'Insufficient Stock','NONE':'Stock Unavailable'}
    for row in rows:
        metadata = {'card_titles':{}}
        titles = metadata['card_titles']
        for key,plural in plurals.items():
            metadata[key + '_summary'],titles[key] = _classification([{key:value} for value in row[key] or ()],key,plural)
        types = row['po_type'] if any(str(value or '').strip() for value in row['po_type'] or ()) else row['legacy_type']
        metadata['po_type_summary'],titles['po_type'] = _classification([{'po_type':value} for value in types or ()],'po_type','Multiple')
        from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import operation_key
        asn_po = bool(row['marketplace_asn_po']) and any(operation_key(str(value or '')) == 'marketplace' for value in types or ())
        metadata['marketplace_asn_po'] = asn_po
        route_label = ('Mixed' if row['standard_mp'] else 'ASN') if asn_po else ('Marketplace' if row['standard_mp'] else '—')
        titles['marketplace_asn_po'] = route_label
        metadata['area_summary'] = area_summary(row['area'] or ())
        _,titles['area'] = _classification([{'area':value} for value in row['area'] or ()],'area','Multiple Areas')
        if wants('schedule_date'):
            dates = sorted(row['dates'] or ())
            outstanding = bool(row['outstanding_count'])
            effective = row['outstanding_date'] if outstanding else row['applicable_date']
            label = _date_label(effective) if effective else '—'
            if effective and len(dates) > 1:
                label += f' (+{len(dates)-1} dates)'
            if outstanding:
                hint = 'Earliest outstanding line Schedule Date.' if effective else 'Outstanding lines have no assigned Schedule Date.'
            else:
                hint = 'No outstanding lines; earliest recorded applicable line Schedule Date.' if effective else 'No applicable line Schedule Date assigned.'
            if dates:
                hint += ' Line dates: ' + ', '.join(_date_label(value) for value in dates[:8])
                if len(dates) > 8:
                    hint += f'; {len(dates)-8} more dates'
                hint += ". Open Item Lines for each line's full details."
            if row['outstanding_missing'] if outstanding else row['applicable_missing']:
                hint += ' Some applicable lines have no assigned Schedule Date.'
            metadata.update(schedule_date=effective,schedule_date_count=len(dates),
                schedule_scope='outstanding' if outstanding else 'historical',schedule_date_label=label,schedule_date_hint=hint)
            titles['schedule_date'] = hint
        values = {'po_type':metadata['po_type_summary'],'delivery_mode':metadata['delivery_mode_summary'],
            'marketplace_asn_po':route_label,
            'facility_name':metadata['facility_name_summary'],'facility_type':metadata['facility_type_summary'],
            'hospital':metadata['hospital_summary'],'area':metadata['area_summary'],'tender':metadata['tender_summary'],
            'item_count':str(row['line_count']) + (' line' if row['line_count'] == 1 else ' lines'),
            'ordered_qty':str(row['ordered_qty'] or 0)}
        for key in ('invoiced_qty','remaining_qty'):
            if wants(key):
                values[key] = str(row[key] or 0)
        if wants('schedule_date'):
            values['schedule_date'] = metadata['schedule_date_label']
        if wants('stock_availability'):
            values['stock_availability'],titles['stock_availability'] = _classification(
                [{'stock':stock_labels[code]} for code in row['stock_codes'] or ()],'stock','Multiple stock statuses')
        if financial and wants('po_value'):
            values['po_value'] = str(row['po_value']) if row['po_value'] is not None else None
        metadata['card_values'] = values
        result[int(row['order_id'])] = metadata
    return result
