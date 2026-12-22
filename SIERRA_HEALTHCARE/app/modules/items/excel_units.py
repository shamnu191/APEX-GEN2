"""Stock identity checks for the Healthcare Item Master spreadsheet only."""
from decimal import Decimal

from sqlalchemy import select, text

from apex_runtime.stock_units import catalog, resolve
from SIERRA_HEALTHCARE.app.extensions import db

_COMMON = {'H87': 'PCS', 'KGM': 'kg', 'GRM': 'grams', 'MGM': 'mg', 'LTR': 'L', 'MLT': 'mL'}
_METRIC = ({'KGM': 3, 'GRM': 0, 'MGM': -3}, {'LTR': 0, 'MLT': -3})


def display(code, custom=None):
    if not code:
        return 'Unassigned'
    if code in _COMMON:
        return _COMMON[code]
    if custom and code in custom:
        return custom[code]
    return catalog()[0].get(code, (code,))[0]


def resolve_stock(value, custom):
    value = ' '.join(value.split())
    if value in custom:
        return value
    if value.startswith('CUSTOM:'):
        raise ValueError('Register the custom unit in Item Master first.')
    if value in catalog()[0]:
        return value
    # The standard symbol mg also has a case-sensitive catalogue collision.
    # Do not fold a different symbol, such as Mg, into milligrams.
    exact = catalog()[1].get(('symbol', value), set())
    if len(exact) == 1:
        return next(iter(exact))
    if len(exact) > 1:
        raise ValueError('Ambiguous symbol. Use the full unit name or catalogue code.')
    found = [code for code, name in custom.items() if name.casefold() == value.casefold()]
    if found:
        if len(found) == 1 and value.casefold() not in catalog()[1]:
            return found[0]
        raise ValueError('Ambiguous unit. Use the exact catalogue code.')
    return resolve(value)


def _conversion(before, after, names):
    for family in _METRIC:
        if before in family and after in family:
            factor = Decimal(1).scaleb(family[before] - family[after])
            source = 'gram' if before == 'GRM' else display(before, names)
            return f'1 {source} = {factor:f} {display(after, names)}.'
    return 'A conversion between these units requires item-specific evidence.'


# These records either still commit stock, or do not have a separate immutable
# measurement for a later reissue/return. Never treat them as convertible rows.
_DEPENDENCIES = (
    ('sales order', 'operations_order_lines', 'item_id', 'TRUE'),
    ('booking', 'operations_bookings', 'item_id', 'TRUE'),
    ('replacement booking', 'operations_bookings', 'replacement_item_id', 'TRUE'),
    ('delivery request', 'delivery_request_lines', 'item_id', 'TRUE'),
    ('delivery offer', 'delivery_request_offer_lines', 'actual_item_id', 'TRUE'),
    ('stock holding', 'warehouse_stock_holding_lines', 'item_id', 'TRUE'),
    ('batch allocation', 'operations_batch_allocations', 'item_id', 'TRUE'),
    ('transfer or return', 'transfer_out_lines', 'item_id', 'TRUE'),
    ('transfer batch', 'transfer_out_batch_lines', 'item_id', 'TRUE'),
    ('invoice', 'invoice_lines', 'item_id', 'TRUE'),
    ('shipment', 'shipments', 'item_id', 'TRUE'),
    ('incoming shipment', 'incoming_shipment_lines', 'destination_item_id', 'TRUE'),
    ('sales request', 'sales_order_request_lines', 'item_id', 'TRUE'),
    ('ready to ship', 'ready_to_ship_lines', 'item_id', 'TRUE'),
    ('Celiac delivery', 'celiac_note_lines', 'item_id', 'TRUE'),
    ('Celiac denomination', 'celiac_item_denominations', 'item_id', 'TRUE'),
    ('minimum stock', 'minimum_stock_levels', 'item_id', 'TRUE'),
    ('pending adjustment', 'stock_adjustment_requests', 'item_id', "status='PENDING'"),
    ('open raw transfer', 'raw_lines', 'healthcare_item_id', "dispatched < qty OR received+damaged+missing < dispatched"),
    ('pending warehouse receipt', 'inbound_receipt_lines', 'item_id',
        'EXISTS(SELECT FROM inbound_receipt_batches b WHERE b.inbound_receipt_line_id=t.id AND b.inventory_receipt_id IS NULL)'),
    ('open purchase order', 'purchase_order_lines', 'item_id',
        "EXISTS(SELECT FROM purchase_orders p WHERE p.id=t.purchase_order_id AND p.status NOT IN ('CANCELLED','RECEIVED_IN_WAREHOUSE'))"),
)
_FROZEN = ('inventory_receipts', 'stock_activities', 'purchase_order_lines', 'purchase_order_dispatch_lines',
           'shipment_lines', 'inbound_receipt_lines')


def impact(candidates, *, lock):
    """Read scoped physical balances, including expired and held stock, in batches.

    Item FOR UPDATE locks already protect identity and serialize new FK links.
    Existing receipt/position locks also protect against a movement mid-review.
    """
    result = {pk: dict(receipts=0, on_hand=0, unplaced=0, held=0, history=[], links=[], raw_units=[]) for pk in candidates}
    if not candidates:
        return result
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt as Receipt
    from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_receipt_balance_subquery
    ids = sorted(candidates)
    params = dict(ids=ids)
    if lock:
        db.session.execute(text("SELECT id FROM inventory_receipts WHERE item_id=ANY(:ids) ORDER BY id FOR UPDATE"), params).all()
        db.session.execute(text("""SELECT l.id FROM inventory_receipt_locations l
          JOIN inventory_receipts r ON r.id=l.receipt_id WHERE r.item_id=ANY(:ids)
          ORDER BY l.id FOR UPDATE OF l"""), params).all()
        db.session.execute(text("""SELECT id FROM raw_lines WHERE healthcare_item_id=ANY(:ids)
          AND dispatched=0 ORDER BY id FOR UPDATE"""), params).all()
    # The existing raw transfer trigger resolves pending units on first assignment.
    # Never let it replace a different, already specified transfer unit.
    for pk, code, count in db.session.execute(text("""SELECT healthcare_item_id, unit_code, count(*)
        FROM raw_lines WHERE healthcare_item_id=ANY(:ids) AND dispatched=0
        AND original_unit_code IS NOT NULL GROUP BY healthcare_item_id,unit_code"""), params):
        result[pk]['raw_units'].append([code or '', int(count)])
    def balance_rows():
        # The shared balance statement expands item IDs in multiple subqueries.
        # Bound the number of parameters for a large first-time assignment.
        for start in range(0, len(ids), 1000):
            group = ids[start:start+1000]
            balances = inventory_receipt_balance_subquery('item_excel_lots', item_ids=group)
            yield from db.session.execute(select(Receipt.item_id, Receipt.id, balances.c.remaining_qty,
                balances.c.allocated_qty, balances.c.held_stock_qty, balances.c.stock_removed,
                Receipt.inventory_reset_run_id, Receipt.received_qty).join(
                balances, balances.c.receipt_id == Receipt.id).where(Receipt.item_id.in_(group)))

    placements = dict(db.session.execute(text("""SELECT l.receipt_id, sum(l.quantity)
            FROM inventory_receipt_locations l JOIN inventory_receipts r ON r.id=l.receipt_id
            WHERE r.item_id=ANY(:ids) GROUP BY l.receipt_id"""), params).all())
    for pk, rid, qty, allocated, held, removed, reset, received in balance_rows():
        state = result[pk]
        state['receipts'] += 1
        if not removed and reset is None:
            state['on_hand'] += int(qty or 0)
            state['unplaced'] += max(0, int(received) - int(placements.get(rid, 0)))
            state['held'] += int(allocated or 0) + int(held or 0)
    snapshots = ' UNION ALL '.join(
        f"SELECT item_id, '{table}', stock_uom, count(*) FROM {table} "
        "WHERE item_id=ANY(:ids) GROUP BY item_id, stock_uom" for table in _FROZEN)
    for pk, table, code, count in db.session.execute(text(snapshots), params):
        result[pk]['history'].append([table, code or '', int(count)])
    # No per-item round trips, and no disclosure of linked document identities.
    query = ' UNION ALL '.join(
        f"SELECT DISTINCT t.{key}, '{label}' FROM {table} t WHERE t.{key}=ANY(:ids) AND ({condition})"
        for label, table, key, condition in _DEPENDENCIES)
    corrections = [pk for pk in ids if candidates[pk]]
    if corrections:
        for pk, label in db.session.execute(text(query), {'ids': corrections}):
            result[pk]['links'].append(label)
    for state in result.values():
        state['raw_units'].sort()
        state['links'].sort()
        state['history'].sort()
    return result


def review_unit(item, code, usage, custom):
    old = item.stock_uom
    label = display(code, custom)
    remaining = usage['on_hand'] + usage['unplaced']
    history = usage['history']
    if any(unit not in ('PENDING', '', code) for unit, _ in usage['raw_units']):
        raise ValueError('An undispatched transfer has a different unit. Review its unit before this change.')
    if not old:
        if any(unit and unit != code for _, unit, _ in history):
            raise ValueError('Existing records contain another stock unit. Review their conversion before assigning a unit.')
        note = (f'Assign {label} to {remaining:,} recorded units. Quantities stay unchanged.'
                if remaining else f'Assign {label} without changing any quantity.')
        pending = sum(n for unit, n in usage['raw_units'] if unit != code)
        if pending:
            note += f' Pending transfer lines receiving this unit · {pending}.'
        return False, note
    conversion = _conversion(old, code, custom)
    if remaining or usage['held']:
        raise ValueError(f'{remaining:,} {display(old, custom)} on hand or awaiting placement. {conversion} '
                         'Complete the reviewed inventory conversion and clear holds before switching units.')
    if usage['links']:
        raise ValueError('Review linked quantities before changing the unit (' + ', '.join(usage['links']) +
                         '). ' + conversion + ' Resolve active commitments and preserve the original units.')
    if any(not unit for _, unit, _ in history):
        raise ValueError('Historical rows lack a saved unit. Reconcile their unit history before this correction. ' + conversion)
    count = sum(n for _, _, n in history)
    note = f'{display(old, custom)} → {label}. '
    if any(old in family and code in family for family in _METRIC):
        note += conversion + ' '
    note += 'No stock or commitments to convert. '
    if count:
        note += f'{count:,} historical rows retain their units. '
    return bool(item.stock_confirmed or count), note + f'Future entries use {label}.'
