"""One document and one signed event per confirmed action. No shadow stock."""
from datetime import datetime

from .exchange import number, require, wire
from .stock import sources, links, issue, current_labels


def submit(w, uid, key, quantities):
    require(0 < len(quantities) <= 250, 'Select materials and enter positive quantities.')
    old, _ = w.retry('requests', uid, key, quantities, False)
    if old:
        return old
    active = w.remote('available', ids=list(map(str, quantities)))['rows']
    old, history = w.retry('requests', uid, key, quantities)
    if old:
        return old
    require(len(active) == len(quantities), 'Availability changed. Refresh to review the eligible materials.')
    pair = w.pair(True)
    rid = w.next_id('requests')
    doc = w.add('requests', id=rid, life_id=rid, life_instance=pair['life'],
                healthcare_instance=pair['healthcare'], reference=f'RMR-{rid:07}', **history)
    lines = []
    for item in active:
        i = number(item['id'])
        qty = number(quantities[i])
        require(qty <= number(item['available_qty']), 'Request exceeds current Healthcare availability.')
        lid = w.next_id('lines')
        line = dict(life_line_id=lid, healthcare_item_id=i, item_code=item['item_code'],
                    item_name=item['item_name'], unit_code=item['unit_code'] or 'PENDING', qty=qty)
        w.add('lines', id=lid, request_id=rid, **line)
        lines.append(wire(line))
    w.publish(doc, 'requests', doc, dict(kind='request', lines=lines))
    return doc


def add_lot(w, dispatch, line, values, **local):
    require(values['qty'] <= line['qty'] - line['dispatched'], 'Dispatch exceeds open demand, including stock in transit.')
    w.add('lots', dispatch_id=dispatch, line_id=line['id'], **values, **local)
    w.sql('UPDATE raw_lines SET dispatched=dispatched+:qty WHERE id=:i', qty=values['qty'], i=line['id'])
    line['dispatched'] += values['qty']


def dispatch(w, uid, key, rid, picks):
    require(picks, 'Select at least one batch and enter a positive quantity.')
    payload = [str(rid), picks]
    old, _ = w.retry('dispatches', uid, key, payload, False)
    if old:
        return old
    request = w.request(rid)
    mapped = w.remote('mapping', request_id=str(request['life_id']))['rows']
    old, history = w.retry('dispatches', uid, key, payload)
    if old:
        return old
    request = w.request(rid, True)
    lines = {x['id']: x for x in w.rows('SELECT * FROM raw_lines WHERE request_id=:i ORDER BY id FOR UPDATE', i=rid)}
    current_labels(w, lines.values())
    positions = sources(w, list(lines.values()), picks)
    did = w.next_id('dispatches')
    doc = w.add('dispatches', id=did, request_id=rid, healthcare_id=did, reference=f'RMD-{did:07}', **history)
    lots = []
    for pos, (lid, qty, seen) in sorted(picks.items()):
        source = positions.get(pos)
        line = lines.get(lid)
        require(line and source and source['item_id'] == line['healthcare_item_id'] and
                seen == lot_signature(w, source) and 0 < qty <= source['available_qty'],
                'This batch or available quantity changed. Refresh to review the current stock.')
        target = mapped.get(str(line['life_line_id']))
        require(target, 'Stock unit pending or incompatible. Review the Healthcare and Life stock units.')
        lot_id = w.next_id('lots')
        values = dict(healthcare_lot_id=lot_id, position_id=pos, life_item_id=number(target), qty=qty,
                      batch=source['batch'], mfg_date=source['mfg_date'], exp_date=source['exp_date'])
        movement = issue(w, uid, doc['reference'], source, qty, line)
        add_lot(w, did, line, values, id=lot_id, activity_id=movement)
        lots.append(wire(dict(values, life_line_id=line['life_line_id'],
                             healthcare_item_id=line['healthcare_item_id'], unit_code=line['unit_code'])))
    w.publish(request, 'dispatches', doc, dict(kind='dispatch', lots=lots))
    return doc


def lot_signature(w, source):
    return w.local.sign(wire({k: source[k] for k in (
        'allocation_id', 'inventory_id', 'location_id', 'item_id', 'batch', 'mfg_date', 'exp_date', 'unit_code')}))


def add_part(w, receipt, lot, values, **local):
    received = values['good'] + values['damage']
    missing = values['missing']
    require(0 < received + missing <= lot['qty'] - lot['received'] - lot['missing'],
            'This quantity exceeds the shipment still awaiting receipt.')
    require(not (values['damage'] or missing) or values['reason'].strip(), 'Explain any damage or shortage.')
    w.add('parts', receipt_id=receipt, lot_id=lot['id'], **values, **local)
    for table, field in [('lots', 'id'), ('lines', 'line_id')]:
        w.sql(f"""UPDATE raw_{table} SET received=received+:r, damaged=damaged+:d,
                  missing=missing+:m WHERE id=:i""", r=received, d=values['damage'], m=missing, i=lot[field])


def received_amount(value,zero=True):
    import re
    from decimal import Decimal
    raw=str(value)
    require(re.fullmatch(r'[0-9]{1,19}(?:[.][0-9]{1,9})?',raw),'Use up to nine decimal places.')
    amount=Decimal(raw)
    require(zero or amount>0,'Use a positive allocation quantity.')
    return int(amount) if amount==int(amount) else amount


def receipt_input(value,zero=True):
    amount=received_amount(value,zero)
    return amount if isinstance(amount,int) else format(amount.normalize(),'f')


def confirm(w, uid, key, did, warehouse_id, rows):
    from sqlalchemy import select
    require(rows, 'Enter at least one actual quantity or shortage.')
    old, history = w.retry('receipts', uid, key, [str(did), str(warehouse_id), rows])
    if old:
        return old
    inventory = w.mod('modules.inventory.services')
    models = w.mod('modules.inventory.models')
    wh = w.mod('modules.warehouses.destinations')
    w.mod('modules.flow.common').serialize()
    w.mod('modules.flow.materials')._lock()
    dispatch = w.one('SELECT * FROM raw_dispatches WHERE id=:i FOR UPDATE', i=did)
    require(dispatch, 'Shipment was not found.')
    request = w.request(dispatch['request_id'], True)
    lots = {x['id']: x for x in w.rows("""SELECT t.*,l.healthcare_item_id,l.unit_code FROM raw_lots t
        JOIN raw_lines l ON l.id=t.line_id WHERE t.dispatch_id=:i ORDER BY t.id FOR UPDATE""", i=did)}
    mapped = links(w, [l['healthcare_item_id'] for l in lots.values()], True)
    current_labels(w, lots.values())
    warehouse = w.db.scalar(select(wh.Warehouse).where(wh.Warehouse.id == warehouse_id,
                            wh.destination_warehouse_clause()).with_for_update())
    require(warehouse, 'Select an active receiving warehouse outside quarantine.')
    source = w.mod('modules.locations.services').ensure_unallocated_location(
        warehouse_id=warehouse.id, actor_id=uid, lock=True)
    inbound = models.InboundReceipt(receipt_ref=inventory.next_serial_reference('INB', pad=6),
        source_type='RAW_TRANSFER', created_by=uid, status=models.INBOUND_AWAITING_ALLOCATION)
    w.db.add(inbound)
    w.db.flush()
    receipt_id = w.next_id('receipts')
    doc = w.add('receipts', id=receipt_id, dispatch_id=did, life_id=receipt_id, reference=inbound.receipt_ref,
                inbound_id=inbound.id, **history)
    parts, placements = [], []
    for k, entry in sorted(rows.items()):
        lot = lots.get(k)
        require(lot, 'A batch does not belong to this dispatch.')
        mapping = mapped.get(lot['healthcare_item_id'])
        require(mapping and mapping['life_item_id'] == lot['life_item_id'] and mapping['unit_code'] == lot['unit_code'],
                'Check the linked raw material, its active status and unit.')
        values = {n: received_amount(entry[n], True) for n in ('good', 'damage', 'missing')}
        values['reason'] = entry['reason'].strip()
        good, damage, missing = values['good'], values['damage'], values['missing']
        require(good + damage + missing <= lot['qty'] - lot['received'] - lot['missing'],
                'Receipt exceeds the quantity awaiting arrival.')
        allocations=[dict(a,quantity=received_amount(a['quantity'],False)) for a in entry['allocations']]
        if lot['unit_code'] not in ('GRM','KGM','MGM','LTR','MLT'):
            require(all(isinstance(x,int) for x in [good,damage,missing,*[a['quantity'] for a in allocations]]),
                    'Use whole quantities for this unit.')
        require(sum(a['quantity'] for a in allocations) <= good, 'Only good stock can be placed.')
        from .stock import conversion
        factor=conversion(lot['unit_code'],mapping['local_code'])
        original_good=good
        good,damage,missing=(n*factor for n in (good,damage,missing))
        allocations=[dict(a,quantity=a['quantity']*factor) for a in allocations]
        from decimal import Decimal
        require(all(x==x.quantize(Decimal('0.000000001')) for x in
                    [good,damage,missing,*[a['quantity'] for a in allocations]]),
                'Conversion exceeds the nine decimal places supported by Life.')
        line = models.InboundReceiptLine(inbound_receipt_id=inbound.id, item_id=lot['life_item_id'],
            received_qty=good + damage + missing, good_qty=good, damage_qty=damage, missing_qty=missing,
            damage_remarks=values['reason'] or None)
        w.db.add(line)
        w.db.flush()
        w.sql("""INSERT INTO raw_receipt_units(line_id,source_unit,stock_unit,factor,source_good,stock_good)
            VALUES(:i,:s,:t,:f,:g,:q)""",i=line.id,s=lot['unit_code'],t=mapping['local_code'],
            f=factor,g=original_good,q=good)
        stock_id = None
        if good:
            receipt, _ = inventory.create_receipt_in_transaction(actor_id=uid, item_id=line.item_id,
                allocations=[dict(location_id=source.id, quantity=good)], received_qty=good, batch=lot['batch'],
                mfg_date=lot['mfg_date'].isoformat(), exp_date=lot['exp_date'].isoformat())
            stock_id = receipt.id
            batch = models.InboundReceiptBatch(inbound_receipt_line_id=line.id, inventory_receipt_id=stock_id,
                quantity=good, batch=lot['batch'], mfg_date=lot['mfg_date'], exp_date=lot['exp_date'])
            w.db.add(batch)
            event = inventory.record_stock_activity(receipt=receipt, activity_type='RAW_RECEIPT', actor_id=uid,
                reason='Sierra Healthcare ' + dispatch['reference'], old_quantity=0, new_quantity=good,
                quantity_in=good, to_location_id=source.id, metadata=wire(dict(dispatch_id=did, lot_id=k,
                inbound_id=inbound.id, healthcare_item_id=lot['healthcare_item_id'])))
            event.source_reference = inbound.receipt_ref
            w.db.flush()
            if allocations:
                placements.append((line, batch, allocations))
        add_part(w, receipt_id, lot, values, inbound_line_id=line.id, inventory_receipt_id=stock_id)
        parts.append(wire(dict(values, healthcare_lot_id=lot['healthcare_lot_id'])))
    for line, batch, allocations in placements:
        inventory._place_purchase_batches_from_unallocated(inbound=inbound, line=line, actor_id=uid,
            raw_rows=[dict(batch_id=batch.id, allocations=allocations)], commit=False, placement_token=key)
    inventory._refresh_inbound_allocation_status(inbound)
    w.publish(request, 'receipts', doc, dict(kind='receipt', dispatch_id=str(dispatch['healthcare_id']), parts=parts))
    return doc


def apply(w, pair, rid, body):
    """Mirror signed documents only. A delivered event can never issue or receive physical inventory."""
    kind = body['kind']
    source_id = number(body['id'])
    meta = dict(origin_actor_id=number(body['actor']), created_at=datetime.fromisoformat(body['created_at']),
                reference=body['reference'])
    if kind == 'request' and not w.life:
        require(source_id == rid and body['lines'], 'Invalid material request.')
        request = w.add('requests', life_id=rid, life_instance=pair['life'],
                        healthcare_instance=pair['healthcare'], **meta)
        for row in body['lines']:
            w.add('lines', request_id=request['id'], life_line_id=number(row['life_line_id']),
                  healthcare_item_id=number(row['healthcare_item_id']), unit_code=row['unit_code'],
                  item_name=row['item_name'], item_code=row['item_code'], qty=number(row['qty']))
        return
    req = w.one("""SELECT * FROM raw_requests WHERE life_instance=:life AND healthcare_instance=:healthcare
                   AND life_id=:rid FOR UPDATE""", rid=rid, **pair)
    require(req, 'Waiting for the original material request.')
    if kind == 'dispatch' and w.life:
        require(body['lots'], 'Empty dispatch.')
        doc = w.add('dispatches', request_id=req['id'], healthcare_id=source_id, **meta)
        lines = {x['life_line_id']: x for x in w.rows(
            'SELECT * FROM raw_lines WHERE request_id=:r ORDER BY id FOR UPDATE', r=req['id'])}
        proof = current_labels(w, lines.values())
        for x in body['lots']:
            line = lines.get(number(x['life_line_id']))
            source = number(x['healthcare_item_id'])
            # An earlier signed dispatch can arrive after its correction.
            target, prior = proof.get(source, (None, ()))
            unit = target if x['unit_code'] in prior else x['unit_code']
            require(line and line['healthcare_item_id'] == source
                    and line['unit_code'] == unit and w.one("""SELECT id FROM raw_links
                WHERE healthcare_instance=:s AND healthcare_item_id=:h AND life_item_id=:l AND unit_code=:u""",
                s=pair['healthcare'], h=line['healthcare_item_id'], l=number(x['life_item_id']), u=unit),
                'The dispatch does not match the verified request line.')
            add_lot(w, doc['id'], line, dict(healthcare_lot_id=number(x['healthcare_lot_id']),
                position_id=number(x['position_id']), life_item_id=number(x['life_item_id']), qty=number(x['qty']),
                batch=x['batch'], mfg_date=x['mfg_date'], exp_date=x['exp_date']))
        return
    require(kind == 'receipt' and not w.life and body['parts'], 'Unexpected transfer event.')
    dispatch = w.one('SELECT id FROM raw_dispatches WHERE request_id=:r AND healthcare_id=:d FOR UPDATE',
                     r=req['id'], d=number(body['dispatch_id']))
    require(dispatch, 'Waiting for the original dispatch.')
    receipt = w.add('receipts', life_id=source_id, dispatch_id=dispatch['id'], **meta)
    for row in body['parts']:
        lot = w.one('SELECT * FROM raw_lots WHERE dispatch_id=:d AND healthcare_lot_id=:l FOR UPDATE',
                    d=dispatch['id'], l=number(row['healthcare_lot_id']))
        require(lot, 'The receipt does not match a dispatched batch.')
        add_part(w, receipt['id'], lot, dict(good=received_amount(row['good']), damage=received_amount(row['damage']),
                 missing=received_amount(row['missing']), reason=row['reason']))
