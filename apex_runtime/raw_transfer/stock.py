"""Scoped availability, verified unit mappings and physical position issues."""
from sqlalchemy import select, func, or_
from .exchange import Local, require, number, wire


def current_labels(w, rows):
    """Project confirmed Healthcare labels onto active demand, never onto saved documents.

    Healthcare uses the local review ledger. Life requires a signed receipt
    on the exact peer, item, catalog stream, revision and unit of its raw link.
    The local manufacturing unit and conversion checks remain independent.
    """
    active = [r for r in rows if r.get('dispatched', 0) < r['qty']
              or r['received'] + r['missing'] < r.get('dispatched', 0)]
    ids = sorted({r['healthcare_item_id'] for r in active})
    if not ids:
        return {}
    if not w.life:
        proof = w.mod('modules.items.excel_units').label_history(w.db, ids)
    else:
        proof = {}
        peer = w.pair()['healthcare']
        for saved in w.rows("""SELECT m.healthcare_item_id, m.unit_code,
                b.result_payload->'stock_labels'->CAST(m.healthcare_item_id AS text) AS evidence
            FROM raw_links m JOIN intercompany_inbox b
              ON b.source_instance=m.healthcare_instance AND b.revision=m.source_revision
              AND b.stream=:stream
            WHERE m.healthcare_instance=:peer AND m.healthcare_item_id=ANY(:ids)
              AND b.result_payload ? 'stock_labels'""", peer=peer, stream=f"{peer}:finished-products", ids=ids):
            attested = saved['evidence']
            if attested and attested[0] == saved['unit_code']:
                proof[saved['healthcare_item_id']] = attested
    for row in active:
        target, previous = proof.get(row['healthcare_item_id'], (None, ()))
        if row['unit_code'] in previous:
            row['unit_code'] = target
    return proof


def conversion(source,target):
    from decimal import Decimal
    if source==target and source and source!='PENDING':
        return Decimal(1)
    for family in ({'KGM':1000000,'GRM':1000,'MGM':1},{'LTR':1000,'MLT':1}):
        if source in family and target in family:
            return Decimal(family[source])/Decimal(family[target])
    raise ValueError('A verified stock unit conversion is required.')


def healthcare_items(w, ids=(), search='', offset=0, size=10):
    Item = w.mod('modules.items.models').Item
    Type = w.mod('modules.item_types.models').ItemType
    base = select(Item.id).join(Type, Type.id == Item.item_type_id).where(
        Type.raw_material, Type.is_active, Item.is_active)
    if ids:
        base = base.where(Item.id.in_(ids))
    if search:
        base = base.where(or_(Item.item_name.icontains(search, autoescape=True),
                              Item.item_code.icontains(search, autoescape=True)))
    availability = w.mod('modules.inventory.availability')
    stock = availability.available_by_item_statement(item_id_query=base).subquery()
    query = select(Item.id, Item.item_code, Item.item_name, Item.stock_uom.label('unit_code'),
                   func.coalesce(stock.c.available_qty,0).label('available_qty'), func.count().over().label('total')).outerjoin(
                   stock, stock.c.item_id == Item.id).where(Item.id.in_(base))
    return [wire(r) for r in w.db.execute(query.order_by(Item.item_name, Item.id)
            .limit(len(ids) or size).offset(offset)).mappings()]


ACTIVE_RAW = """ JOIN items i ON i.id=m.life_item_id
    JOIN flow_item f ON f.item_id=i.id AND f.kind='RAW'
    JOIN item_measurement_units u ON u.id=i.uom_id AND (u.kind='STANDARD' OR u.custom_identity_key='apex:'||m.healthcare_instance||':'||m.unit_code)
    AND u.is_active AND (u.code=m.unit_code OR
      (u.code IN ('KGM','GRM','MGM') AND m.unit_code IN ('KGM','GRM','MGM')) OR
      (u.code IN ('LTR','MLT') AND m.unit_code IN ('LTR','MLT')))
    WHERE i.is_active AND NOT i.uom_correction_required """


def links(w, ids, lock=False):
    if not ids:
        return {}
    result = w.rows("""SELECT m.*, i.item_code, i.item_name,u.code AS local_code FROM raw_links m""" + ACTIVE_RAW + """
        AND m.healthcare_instance=:peer AND m.healthcare_item_id=ANY(:ids) ORDER BY m.id""" +
        (' FOR SHARE OF m,i,f,u' if lock else ''), peer=w.pair()['healthcare'], ids=sorted(ids))
    return {r['healthcare_item_id']: r for r in result}


def candidates(w, code, search, offset, size):
    return w.rows("""SELECT i.id,i.item_name,i.item_code, u.code, count(*) over() AS total FROM items i
        JOIN flow_item f ON f.item_id=i.id AND f.kind='RAW'
        JOIN item_measurement_units u ON u.id=i.uom_id AND u.kind='STANDARD' AND u.code=:code AND u.is_active
        WHERE i.is_active AND NOT i.uom_correction_required AND
        NOT EXISTS(SELECT 1 FROM raw_links m WHERE m.life_item_id=i.id)
        AND (i.item_name ILIKE :term OR i.item_code ILIKE :term) ORDER BY i.item_name,i.id
        OFFSET :offset LIMIT :size""", code=code, term='%' + search + '%', offset=offset, size=size)


def bind(w, uid, item_id, local_id, code):
    active = w.remote('available', ids=[str(item_id)])['rows']
    if active:
        require(active[0]['unit_code'] == code, 'Healthcare stock unit changed. Refresh before verifying.')
    else:
        require(w.one("""SELECT l.id FROM raw_lines l JOIN raw_requests r ON r.id=l.request_id
                    WHERE l.healthcare_item_id=:i AND r.healthcare_instance=:peer AND l.unit_code=:code
                    AND r.actor_id=:uid LIMIT 1""", i=item_id, peer=w.pair()['healthcare'], uid=uid, code=code),
                'No current Healthcare item or request matches that stock unit.')
    peer = w.pair(True)['healthcare']
    created = w.sql("""INSERT INTO raw_links(healthcare_instance,healthcare_item_id,life_item_id,unit_code,verified_by)
             VALUES(:peer,:i,:local,:unit,:uid) ON CONFLICT DO NOTHING""",
          peer=peer, i=item_id, local=local_id, unit=code, uid=uid)
    saved = links(w, [item_id], lock=True).get(item_id)
    require(saved and saved['life_item_id'] == local_id and saved['unit_code'] == code,
            'This mapping conflicts with another link, an inactive raw material or a different stock unit.')
    if created.rowcount:
        w.mod('core.audit').add_audit_event(module='inventory', action='raw_link_verified',
            entity_type='raw_links', entity_id=saved['id'], actor_id=uid, reference=saved['item_code'],
            summary='Verified a Healthcare material against the exact Life raw item and stock unit.',
            metadata=wire(dict(peer=peer, healthcare_item_id=item_id, life_item_id=local_id, unit=code)))


def read_service(here, operation, payload):
    w = Local(here)
    pair = w.pair()
    require(payload.get('pair') == pair, 'The verified database identities have changed.')
    if here == 'healthcare' and operation == 'raw/available':
        ids = [number(i) for i in payload.get('ids', [])]
        require(len(ids) <= 250, 'Request at most 250 materials at once.')
        rows = healthcare_items(w, ids, str(payload.get('q', ''))[:120],
            number(payload.get('offset', 0), True), min(number(payload.get('size', 10)), 250))
        return dict(pair=pair, rows=rows)
    require(here == 'life' and operation == 'raw/mapping', 'Wrong material operation.')
    rid = number(payload['request_id'])
    r = w.request(rid)
    require(r['healthcare_instance'] == pair['healthcare'] and r['life_instance'] == pair['life'],
            'The request belongs to another pair.')
    lines = w.rows('SELECT * FROM raw_lines WHERE request_id=:rid', rid=rid)
    current_labels(w, lines)
    current = links(w, [x['healthcare_item_id'] for x in lines])
    return dict(pair=pair, rows={str(x['life_line_id']): str(m['life_item_id']) for x in lines
        if (m := current.get(x['healthcare_item_id'])) and m['unit_code'] == x['unit_code']})


def sources(w, lines, picks=None):
    units = {x['healthcare_item_id']: x['unit_code'] for x in lines}
    ids = sorted(units)
    if picks is not None:
        # Share the canonical receipt/position locks with reservation and movement services.
        positions = sorted(picks)
        w.rows("""SELECT i.id FROM items i JOIN item_types t ON t.id=i.item_type_id
                WHERE i.id=ANY(:ids) ORDER BY i.id FOR SHARE OF i,t""", ids=ids)
        w.rows("""SELECT id FROM inventory_receipts WHERE item_id=ANY(:ids)
             AND id IN (SELECT receipt_id FROM inventory_receipt_locations WHERE id=ANY(:pos))
             ORDER BY id FOR UPDATE""", ids=ids, pos=positions)
        w.rows("""SELECT p.id FROM inventory_receipt_locations p JOIN locations l ON l.id=p.location_id
             WHERE p.id=ANY(:pos) ORDER BY p.id FOR UPDATE OF p FOR SHARE OF l""", pos=positions)
        w.rows("""SELECT id FROM warehouses WHERE id IN (SELECT l.warehouse_id FROM locations l
              JOIN inventory_receipt_locations p ON p.location_id=l.id WHERE p.id=ANY(:pos))
              ORDER BY id FOR SHARE""", pos=positions)
    q = w.mod('modules.transfer_out.queries')
    eligible = q._active_source_statement(today=q.business_today(), item_ids=ids,
                allocation_ids=sorted(picks) if picks else None).subquery()
    Item = w.mod('modules.items.models').Item
    Type = w.mod('modules.item_types.models').ItemType
    stmt = select(eligible, Item.stock_uom.label('unit_code')).join(
        Item, Item.id == eligible.c.item_id).join(Type, Type.id == Item.item_type_id).where(
        Type.is_active, Type.raw_material, eligible.c.item_id.in_(ids)).order_by(
        eligible.c.exp_date, eligible.c.mfg_date, eligible.c.allocation_id)
    return {x['allocation_id']: dict(x) for x in w.db.execute(stmt).mappings()
            if x['unit_code'] and units.get(x['item_id']) == x['unit_code']}


def issue(w, uid, ref, position, qty, line):
    receipt = w.db.get(w.mod('modules.inventory.models').InventoryReceipt, position['inventory_id'])
    movement = w.mod('modules.inventory.services').record_stock_activity(receipt=receipt,
        activity_type='RAW_DISPATCH', reason='Sierra Life material dispatch ' + ref, actor_id=uid,
        from_location_id=position['location_id'], quantity_out=qty,
        metadata=dict(request_line_id=str(line['id']), position_id=str(position['allocation_id']),
                      life_line_id=str(line['life_line_id']), unit=line['unit_code'], dispatch=ref))
    movement.source_reference = ref
    w.db.flush()
    return movement.id
