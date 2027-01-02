"""The approved two-pass allocation calculation; no stock or database writes."""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR
import re

from .rules import AllocationError, digest

MAX_LINES = 20000
MAX_SOURCES = 60000
MAX_QUANTITY = 9223372036854775807
DEFAULTS = {'min_shelf_life': '40', 'coverage_percent': '60',
            'distribution_percent': '40', 'small_line_threshold': '50'}


def identity(value, label='Record'):
    if isinstance(value, bool) or not re.fullmatch(r'[0-9]{1,19}', str(value or '')):
        raise AllocationError(label + ' must use a permanent record ID.')
    result = int(value)
    if not 0 < result <= MAX_QUANTITY:raise AllocationError(label + ' is outside the supported range.')
    return result


def identities(value, label='Selection', *, allow_none=False):
    if value is None and allow_none:return None
    if not isinstance(value, (list, tuple)) or len(value) > MAX_LINES:
        raise AllocationError(label + ' must be a bounded list of record IDs.')
    return sorted({str(identity(entry, label)) for entry in value}, key=int)


def whole(value, label='Quantity', *, zero=True):
    if isinstance(value, bool):raise AllocationError(label + ' must be a whole number.')
    try:number = Decimal(str(value).strip().replace(',', ''))
    except (InvalidOperation, ValueError):raise AllocationError(label + ' must be a whole number.') from None
    if not number.is_finite() or number != number.to_integral_value() or not (0 if zero else 1) <= number <= MAX_QUANTITY:
        raise AllocationError(label + ' must be a ' + ('nonnegative' if zero else 'positive') + ' whole number.')
    return int(number)


def percentage(value, label):
    try:number = Decimal(str(value))
    except (InvalidOperation, ValueError):raise AllocationError(label + ' must be a percentage from 0 to 100.') from None
    if not number.is_finite() or not 0 <= number <= 100:
        raise AllocationError(label + ' must be a percentage from 0 to 100.')
    return format(number.quantize(Decimal('0.01')), 'f')


def normalized_rules(value=None, *, method='choose'):
    if value is None:value = {}
    if not isinstance(value, dict):raise AllocationError('Provide valid allocation rules.')
    if method == 'excel':
        return {'min_shelf_life':percentage(value.get('min_shelf_life',DEFAULTS['min_shelf_life']),'Minimum Shelf Life'),
            'coverage_percent':None,'distribution_percent':None,'small_line_threshold':None}
    result = {key: percentage(value.get(key, DEFAULTS[key]), key.replace('_', ' ').title())
              for key in ('min_shelf_life', 'coverage_percent', 'distribution_percent')}
    result['small_line_threshold'] = str(whole(value.get('small_line_threshold', DEFAULTS['small_line_threshold']), 'Small-line threshold'))
    return result


def iso_date(value, label='Date'):
    if value in (None, ''):return None
    try:return date.fromisoformat(str(value)).isoformat()
    except (ValueError, TypeError):raise AllocationError(label + ' must be a valid date.') from None


def filters(value=None):
    if value is None:value = {}
    if not isinstance(value, dict):raise AllocationError('Provide valid demand filters.')
    result = {key: identities(value.get(key), key.replace('_', ' ').title(), allow_none=True)
              for key in ('area_ids', 'tender_type_ids', 'item_type_ids', 'item_ids')}
    def facility_ids(values):
        if values is None:return None
        if not isinstance(values, list) or len(values) > MAX_LINES:
            raise AllocationError('Select valid facility records.')
        for key in values:
            if not re.fullmatch(r'[hl]:[1-9][0-9]{0,18}', str(key)):
                raise AllocationError('Select a facility from the current authorized demand.')
            identity(key[2:], 'Facility')
        return sorted(set(values))
    result['facility_ids'] = facility_ids(value.get('facility_ids'))
    # A bounded option window is never the full selection universe. All minus
    # one option remains an exclusion over the authorized SQL scope, including
    # matching records beyond the displayed window.
    excluded = value.get('excluded_filters', {})
    if excluded is None:excluded = {}
    fields = ('area_ids', 'facility_ids', 'tender_type_ids', 'item_type_ids', 'item_ids')
    if not isinstance(excluded, dict) or set(excluded) - set(fields):
        raise AllocationError('Choose registered allocation filter exclusions.')
    result['excluded_filters'] = {}
    for key in fields:
        if key not in excluded:continue
        ids = facility_ids(excluded[key]) if key == 'facility_ids' else identities(excluded[key], 'Excluded '+key.replace('_', ' '))
        if ids:
            if result[key] is not None:
                raise AllocationError('Use either selected values or All with exclusions for each filter.')
            result['excluded_filters'][key] = ids
    # One range calendar supplies both inclusive bounds. Keep older plans'
    # open-ended filters unchanged when they have no upper bound.
    result['date_from'] = iso_date(value.get('date_from'), 'Schedule Date start')
    result['include_overdue'] = value.get('include_overdue', True) is True
    result['po_search'] = str(value.get('po_search') or '').strip()[:200]
    if value.get('date_to') not in (None, ''):
        result['date_to'] = iso_date(value['date_to'], 'Schedule Date end')
        if result['date_from'] and result['date_from'] > result['date_to']:
            raise AllocationError('The schedule date range is invalid. Select an end date on or after the start date.')
    return result


def configuration(value):
    if not isinstance(value, dict):raise AllocationError('Provide a valid allocation configuration.')
    method = str(value.get('method') or 'choose').lower()
    if method not in ('choose', 'excel'):raise AllocationError('Choose POs or Excel Upload.')
    limits = (value.get('item_limits') or {}) if method == 'choose' else {}
    if not isinstance(limits, dict) or len(limits) > MAX_LINES:raise AllocationError('Provide valid item quantity limits.')
    area_order = value.get('area_priority', []) if method == 'choose' else []
    if not isinstance(area_order, list) or len(area_order) > MAX_LINES:raise AllocationError('Provide a valid Area Priority order.')
    area_order = list(dict.fromkeys(str(identity(key, 'Area')) for key in area_order))
    return {'method': method, 'filters': filters(value.get('filters') if method == 'choose' else None),
        'selected_po_ids': identities(value.get('selected_po_ids', []), 'Sales PO') if method == 'choose' else [],
        'selected_item_ids': identities(value.get('selected_item_ids'), 'Item', allow_none=True) if method == 'choose' else None,
        'rules': normalized_rules(value.get('rules'), method=method),
        'item_limits': {str(identity(key, 'Item')): str(whole(qty, 'Item allocation limit')) for key, qty in limits.items()},
        'area_priority': area_order if method == 'choose' else [],
        'excluded_line_ids': identities(value.get('excluded_line_ids', []), 'Excluded PO line')}


def shelf_life(source, today):
    try:start, end = date.fromisoformat(source['mfg_date']), date.fromisoformat(source['exp_date'])
    except (ValueError, TypeError, KeyError):return None
    if end <= start or end <= today:return None
    return max(Decimal(0), min(Decimal(100), Decimal((end - today).days) * 100 / Decimal((end - start).days)))


def eligible_sources(sources, minimum, today):
    threshold = Decimal(str(minimum))
    result = []
    for source in sources:
        shelf = shelf_life(source, today)
        if shelf is None or shelf < threshold or int(source['available_qty']) <= 0:continue
        result.append({**source, 'batch_number': source.get('batch') or source.get('batch_number') or '',
            'shelf_life': format(shelf.quantize(Decimal('0.01')), 'f')})
    return sorted(result, key=lambda row: (row['exp_date'], int(row['inventory_id']), int(row['allocation_id'])))


def due_key(row):
    return (row.get('schedule_date') or '9999-12-31', int(row['po_id']), int(row['operations_line_id']))


def first_target(row, rules):
    remaining = int(row['open_qty'])
    coverage = max(0, int((Decimal(row['ordered_qty']) * Decimal(rules['coverage_percent']) / 100).to_integral_value(rounding=ROUND_CEILING)) - int(row['existing_coverage']))
    distributed = int((Decimal(remaining) * Decimal(rules['distribution_percent']) / 100).to_integral_value(rounding=ROUND_FLOOR))
    small = int(rules['small_line_threshold'])
    return min(remaining, max(coverage, distributed, remaining if small and remaining <= small else 0))


def reporting_coverage(allocated_qty, open_qty):
    """Percentage points for the current plan, not the engine coverage target.

    The denominator is the same operational open quantity shown on the row.
    A stale pending allocation can exceed its live open quantity; do not hide
    that ratio (the UI caps only the visual bar). A zero denominator is 0%.
    """
    allocated = Decimal(str(allocated_qty or 0))
    opened = Decimal(str(open_qty or 0))
    value = allocated * 100 / opened if allocated > 0 and opened > 0 else Decimal(0)
    return format(value.quantize(Decimal('0.01')), 'f')


def allocate(lines, sources, config, today, *, excel_targets=None):
    """One item/stock pool per plan; FEFO cursors never scan exhausted stock again."""
    from .pools import attach, pool as stock_key
    lines = attach(lines,sources)
    excluded = set(config['excluded_line_ids'])
    rows = [{**line, 'batches': [], 'allocated_qty': '0',
             'requested_qty': str((excel_targets or {}).get(line['operations_line_id'], line['open_qty'])),
             'state': 'REMOVED' if line['operations_line_id'] in excluded else 'PENDING'} for line in lines]
    relevant = [row for row in rows if row['state'] != 'REMOVED']
    sources = eligible_sources(sources, config['rules']['min_shelf_life'], today)
    pools, stock, demand = defaultdict(list), defaultdict(int), defaultdict(int)
    for source in sources:
        pools[stock_key(source)].append(source)
        stock[stock_key(source)] += int(source['available_qty'])
    for row in relevant:demand[stock_key(row)] += min(int(row['open_qty']), int(row['requested_qty']))
    limits = {item: min(stock[item], qty, int(config['item_limits'].get(item, stock[item])) if config['method'] == 'choose' else qty)
              for item, qty in demand.items()}
    free = {row['allocation_id']: int(row['available_qty']) for row in sources}
    budgets = dict(limits); cursors = defaultdict(int)
    def assign(row, wanted):
        item = stock_key(row); wanted = min(max(0, wanted), budgets.get(item, 0))
        cursor = cursors[item]; pool = pools[item]
        by_source = {batch['allocation_id']: batch for batch in row['batches']}
        assigned = 0
        while wanted and cursor < len(pool):
            source = pool[cursor]; aid = source['allocation_id']; take = min(wanted, free[aid])
            if take:
                if aid in by_source:by_source[aid]['qty'] = str(int(by_source[aid]['qty']) + take)
                else:
                    batch = {**source, 'qty': str(take)}; row['batches'].append(batch); by_source[aid] = batch
                free[aid] -= take; wanted -= take; budgets[item] -= take; assigned += take
            if free[aid] == 0:cursor += 1
        cursors[item] = cursor
        row['allocated_qty'] = str(int(row['allocated_qty']) + assigned)
    if config['method'] == 'excel':
        for row in sorted(relevant, key=due_key):assign(row, min(int(row['open_qty']), int(row['requested_qty'])))
    else:
        priorities = {key: index for index, key in enumerate(config['area_priority'])}
        for row in sorted(relevant, key=lambda r: (priorities.get(r.get('area_id'), len(priorities)), *due_key(r))):
            row['first_pass_target'] = str(first_target(row, config['rules']))
            assign(row, int(row['first_pass_target']))
        for row in sorted(relevant, key=due_key):assign(row, int(row['open_qty']) - int(row['allocated_qty']))
    totals = {}
    for row in rows:
        qty = int(row['allocated_qty'])
        row.update(unfulfilled_qty=str(max(0, int(row['requested_qty']) - qty)),
            coverage_percent=reporting_coverage(qty, row['open_qty']),
            original_open_qty=row['open_qty'], batch_count=len(row['batches']))
        item = stock_key(row); entry = totals.setdefault(item, {'id':item, 'name':row['item_name'], 'code':row['item_code'],
            'eligible_stock':str(stock[item]), 'effective_limit':str(limits.get(item, 0)), 'allocated_qty':0,
            'line_count':0, 'allocated_line_count':0, 'open_qty':0})
        if row['state'] != 'REMOVED':
            entry['allocated_qty'] += qty; entry['line_count'] += 1; entry['allocated_line_count'] += bool(qty); entry['open_qty'] += int(row['open_qty'])
    for entry in totals.values():
        entry['remaining_stock'] = str(int(entry['eligible_stock']) - entry['allocated_qty'])
        entry['remaining_limit'] = str(max(0, int(entry['effective_limit']) - entry['allocated_qty']))
        entry['allocated_qty'] = str(entry['allocated_qty']); entry['open_qty'] = str(entry['open_qty'])
    return {'rows':sorted(rows, key=due_key), 'item_totals':sorted(totals.values(), key=lambda row:(row['name'].casefold(), int(row['id']))),
            'calculated_on':today.isoformat(), 'configuration':config}
