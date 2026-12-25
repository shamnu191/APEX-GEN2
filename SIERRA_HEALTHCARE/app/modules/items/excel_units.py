"""Shared Healthcare Stock UOM review, audit evidence and operational labels."""
from collections import defaultdict
from hashlib import sha256
from functools import lru_cache
import json

from sqlalchemy import select, text

from apex_runtime.stock_units import catalog, resolve
from SIERRA_HEALTHCARE.app.extensions import db

_COMMON = {'H87': 'PCS', 'KGM': 'kg', 'KGS': 'kg/s', 'GRM': 'grams', 'MGM': 'mg', 'LTR': 'L', 'MLT': 'mL'}
def display(code, custom=None):
    if not code:
        return 'Unassigned'
    if code in _COMMON:
        return _COMMON[code]
    if custom and code in custom:
        return custom[code]
    return _readable(code)


@lru_cache(maxsize=3000)
def _readable(code):
    # A few catalogue symbols are themselves another unit's identifier. Use
    # the catalogue's qualified label only where the bare label cannot round-trip.
    label = catalog()[0].get(code, (code,))[0]
    try:
        if resolve_stock(label,{}) == code:
            return label
    except ValueError:
        pass
    return f'{label} [{code}]' 


def resolve_stock(value, custom):
    value = ' '.join(value.split())
    if value == _COMMON['KGM']:
        return 'KGM'
    if value == _COMMON['KGS']:
        return 'KGS'
    if value in custom:
        return value
    if value.startswith('CUSTOM:'):
        raise ValueError('Register the custom unit in Item Master first.')
    if value in ('kg','kg/s','PCS','grams','mg','mL','L'):
        return {v:k for k,v in _COMMON.items()}[value]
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


# Count related records for review. Their quantities never enter a conversion.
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
    ('open raw transfer', 'raw_lines', 'healthcare_item_id', "dispatched < qty OR received+missing < dispatched"),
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
    result = {pk: dict(receipts=0, on_hand=0, unplaced=0, held=0, history=[], links={}, records={}, raw_units=[], open_pos=0, raw_pending=0) for pk in candidates}
    if not candidates:
        return result
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt as Receipt
    from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_receipt_balance_subquery
    ids = sorted(candidates)
    params = dict(ids=ids)
    if lock:
        db.session.execute(text("SELECT id FROM purchase_order_lines WHERE item_id=ANY(:ids) ORDER BY id FOR SHARE"), params).all()
        db.session.execute(text("SELECT id FROM inventory_receipts WHERE item_id=ANY(:ids) ORDER BY id FOR UPDATE"), params).all()
        db.session.execute(text("""SELECT l.id FROM inventory_receipt_locations l
          JOIN inventory_receipts r ON r.id=l.receipt_id WHERE r.item_id=ANY(:ids)
          ORDER BY l.id FOR UPDATE OF l"""), params).all()
        db.session.execute(text("""SELECT id FROM raw_lines WHERE healthcare_item_id=ANY(:ids)
          AND (dispatched < qty OR received + missing < dispatched) ORDER BY id FOR UPDATE"""), params).all()
    signatures = defaultdict(sha256)
    for pk, line, po, qty, status, modified, parent_modified in db.session.execute(text("""
        SELECT l.item_id,l.id,p.id,l.ordered_qty,p.status,l.updated_at,p.updated_at
        FROM purchase_order_lines l JOIN purchase_orders p ON p.id=l.purchase_order_id
        WHERE l.item_id=ANY(:ids) ORDER BY l.item_id,l.id"""), params):
        signatures[pk].update(repr((line, po, qty, status, modified, parent_modified)).encode())
        result[pk]['records'].setdefault('purchase_order_lines', []).append([str(po), str(line)])
    # The existing raw transfer trigger resolves pending units on first assignment.
    for pk, rid, code, qty, sent, received, missing in db.session.execute(text("""SELECT
        healthcare_item_id, id, unit_code, qty, dispatched, received, missing
        FROM raw_lines WHERE healthcare_item_id=ANY(:ids)
        AND (dispatched < qty OR received + missing < dispatched) ORDER BY id"""), params):
        signatures[pk].update(repr((rid, code, qty, sent, received, missing)).encode())
        result[pk]['raw_units'].append([code or '', str(rid)])
        result[pk]['raw_pending'] += 1
    def balance_rows():
        # The shared balance statement expands item IDs in multiple subqueries.
        # Bound the number of parameters for a large first-time assignment.
        for start in range(0, len(ids), 1000):
            group = ids[start:start+1000]
            balances = inventory_receipt_balance_subquery('item_excel_lots', item_ids=group)
            yield from db.session.execute(select(Receipt.item_id, Receipt.id, balances.c.remaining_qty,
                balances.c.allocated_qty, balances.c.held_stock_qty, balances.c.warehouse_held_qty, balances.c.stock_removed,
                Receipt.inventory_reset_run_id, Receipt.received_qty).join(
                balances, balances.c.receipt_id == Receipt.id).where(Receipt.item_id.in_(group)).order_by(Receipt.id))

    placements = dict(db.session.execute(text("""SELECT l.receipt_id, sum(l.quantity)
            FROM inventory_receipt_locations l JOIN inventory_receipts r ON r.id=l.receipt_id
            WHERE r.item_id=ANY(:ids) GROUP BY l.receipt_id"""), params).all())
    for pk, rid, qty, allocated, held, warehouse_hold, removed, reset, received in balance_rows():
        state = result[pk]
        state['receipts'] += 1
        state['records'].setdefault('inventory_receipts', []).append(str(rid))
        signatures[pk].update(repr((rid, qty, allocated, held, warehouse_hold, removed, reset, received,
                                    placements.get(rid, 0))).encode())
        if not removed and reset is None:
            state['on_hand'] += int(qty or 0)
            state['unplaced'] += max(0, int(received) - int(placements.get(rid, 0)))
            state['held'] += int(allocated or 0) + int(warehouse_hold or 0)
    snapshots = ' UNION ALL '.join(
        f"SELECT item_id, '{table}', stock_uom, count(*) FROM {table} "
        "WHERE item_id=ANY(:ids) GROUP BY item_id, stock_uom" for table in _FROZEN)
    for pk, table, code, count in db.session.execute(text(snapshots), params):
        result[pk]['history'].append([table, code or '', int(count)])
    # Exact, ordered link IDs stay in the review evidence. Only authorized
    # summaries go to the browser. The minimum-stock PK is the item itself.
    def linked(label, table, key, condition):
        pk = 'item_id' if table == 'minimum_stock_levels' else 'id'
        return (f"SELECT t.{key}, '{label}', array_agg(CAST(t.{pk} AS text) ORDER BY t.{pk}) "
                f"FROM {table} t WHERE t.{key}=ANY(:ids) AND ({condition}) GROUP BY t.{key}")
    query = ' UNION ALL '.join(linked(*row) for row in _DEPENDENCIES)
    for pk, label, identifiers in db.session.execute(text(query), params):
        result[pk]['links'][label] = len(identifiers)
        result[pk]['records'][label] = identifiers
    for pk, state in result.items():
        state['open_pos'] = state['links'].get('open purchase order', 0)
        state['revision'] = signatures[pk].hexdigest()
        state['raw_units'].sort()
        state['history'].sort()
    return result


AUTO_REASON = 'Stock UOM entry error corrected by user confirmation'
CONFIRM = 'correct_label'


def visible_scope(actor):
    """Restrict summaries independently of the right to edit an item."""
    from ...core.security import module_permissions
    from ...core.workspaces import access_state
    if not actor:
        return False, False, False
    admin = access_state(actor).get('admin')
    inventory = module_permissions(actor, 'inventory').view and getattr(actor, 'warehouse_ids', None) is None
    orders = module_permissions(actor, 'procurement').view and getattr(actor, 'supplier_ids', None) is None
    return bool(inventory), bool(orders), bool(admin)


def review_unit(item, code, usage, custom, scope):
    """A proposal changes the label only. Never infer a quantity conversion."""
    if not code or code == item.stock_uom:
        raise ValueError('Select a different Stock UOM.')
    stock, orders, admin = scope
    note = []
    if stock:
        amount = usage['on_hand'] + usage['unplaced']
        note.extend([f"Stock including unplaced · {amount:,}", f"Reserved or held · {usage['held']:,}",
                     f"Receipts · {usage['receipts']:,}"])
    if orders:
        note.append(f"Open PO lines · {usage['open_pos']:,}")
    if admin:
        other = [f"{label} × {n}" for label, n in sorted(usage['links'].items())
                 if label != 'open purchase order']
        if other:
            note.append("Linked records include " + ", ".join(other[:3]) + ("…" if len(other)>3 else ""))
    if not note:
        note.append('The label will apply to current stock and open records. Posted documents keep the original unit.')
    return True, '  |  '.join(note)


def review_record(item, code, actor, usage, *, row=None, preserve=False, reason=None):
    payload = dict(decision='preserve' if preserve else 'reviewed',
                   purpose='retain_default' if preserve else 'label_correction',
                   source='excel' if row is not None else 'item_editor',
                   row=row, confirmed_before=item.stock_confirmed, usage=usage,
                   change_reason=reason, quantities_unchanged=True)
    return dict(item=item.id, actor=actor, old=item.stock_uom, new=code,
                reason=reason if preserve else AUTO_REASON, evidence=json.dumps(payload))


def record_reviews(pending):
    if pending:
        db.session.execute(text("""INSERT INTO item_stock_unit_reviews
            (item_id,actor_id,transaction_id,old_unit,new_unit,reason,evidence,reviewed_at)
            VALUES(:item,:actor,txid_current(),:old,:new,:reason,CAST(:evidence AS json),clock_timestamp())"""), pending)
    return [r['item'] for r in pending]


def verify_reviews(ids):
    if not ids:
        return
    applied = db.session.scalar(text("""SELECT count(*) FROM item_stock_unit_reviews
        WHERE transaction_id=txid_current() AND item_id=ANY(:ids) AND applied_at IS NOT NULL"""), dict(ids=ids))
    if applied != len(ids):
        from .services import ItemValidationError
        raise ItemValidationError('The Stock UOM review was not applied. Please reopen the item.')


def valid_labels(pairs):
    """Resolve only explicit label corrections, in order, per permanent item.

    A 0362 prospective change, a conversion or a gap in the history breaks the chain.
    No compatibility is inferred from dimensions, codes or item names.
    """
    ids = sorted({pk for pk, before, now in pairs if before and now and before != now})
    return {(pk, old, new) for pk, (new, codes) in label_history(db.session, ids).items()
            for old in codes}


def label_history(session, ids):
    """Build a bounded set of previous labels, using only the caller's local session."""
    if not ids:
        return {}
    history = session.execute(text("""SELECT item_id,old_unit,new_unit,evidence->>'purpose'
        FROM item_stock_unit_reviews WHERE item_id=ANY(:ids) AND applied_at IS NOT NULL
          AND old_unit IS DISTINCT FROM new_unit ORDER BY item_id,id"""), dict(ids=sorted(ids)))
    aliases = defaultdict(set)
    current = {}
    for pk, old, new, purpose in history:
        if purpose != 'label_correction' or current.get(pk, old) != old:
            aliases[pk].clear()
        if purpose == 'label_correction' and old:
            aliases[pk].add(old)
        aliases[pk].discard(new)
        current[pk] = new
    return {pk: (current[pk], sorted(codes)) for pk, codes in aliases.items() if codes}


def effective_unit(item, saved):
    """For one open position. Posted documents use the saved field directly."""
    live = item.stock_uom
    if not saved or saved == live:
        return live or saved
    # Multiple positions for one receipt share proof within this request.
    from flask import g, has_request_context
    cache = g.setdefault('_stock_label_proof', {}) if has_request_context() else {}
    key = item.id, live, item.updated_at
    if key not in cache:
        cache[key] = label_history(db.session, [item.id]).get(item.id, (None, ()))
    target, prior = cache[key]
    return live if target == live and saved in prior else saved
