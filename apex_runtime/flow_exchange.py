"""Transactional delivery of a redacted PO projection and requester decisions.

The transport, signature, peer pin, outbox retry worker and inbox are the existing
APEX ones. This small stream does not serialize recipes, stock or the order graph.
Only the module of the *local* application is ever passed in.
"""
from hashlib import sha256
from hmac import compare_digest
from uuid import uuid4

from sqlalchemy import select, text, func
from sqlalchemy.dialects.postgresql import insert


def queue(local, session, *, customer_instance, customer_po, version, body):
    from importlib import import_module
    entities = import_module(local.__package__ + '.models')
    source = local.target()
    destination = 'life' if source == 'healthcare' else 'healthcare'
    conn = session.connection()
    instance = local.database_identity(conn, source)
    peer = conn.scalar(select(entities.IntercompanyPeer.instance_id).where(
        entities.IntercompanyPeer.workspace == destination).with_for_update(read=True))
    if not peer or customer_instance != (peer if source == 'life' else instance):
        raise ValueError('The original customer identity does not match the paired database.')
    stream = f'{customer_instance}:flow:{customer_po}'
    seq = entities.IntercompanyStream.__table__
    revision = conn.scalar(insert(seq).values(key=stream, revision=1).on_conflict_do_update(
        index_elements=['key'], set_={'revision': seq.c.revision + 1}).returning(seq.c.revision))
    payload = dict(protocol='flow-v1', source=source, destination=destination,
        source_instance=instance, destination_instance=peer, stream=stream, revision=revision,
        event_id=str(uuid4()), po_id=str(customer_po), issued_version=str(version), body=body)
    if source == 'life':
        payload['view_digest'] = sha256(local.canonical([str(version), body])).hexdigest()
    session.add(entities.IntercompanyOutbox(event_id=payload['event_id'], stream=stream,
        revision=revision, destination=destination, payload=payload, signature=local.sign(payload)))
    return payload['event_id']


def receive(local, envelope, signature, handle):
    from importlib import import_module
    if (not isinstance(signature, str) or not compare_digest(local.sign(envelope), signature)
            or envelope['protocol'] != 'flow-v1'):
        raise ValueError('Invalid signed manufacturing event.')
    entities = import_module(local.__package__ + '.models')
    session = local.db.session()
    conn = session.connection()
    here = local.target()
    there = 'life' if here == 'healthcare' else 'healthcare'
    instance = local.database_identity(conn, here)
    peer = conn.scalar(select(entities.IntercompanyPeer.instance_id).where(
        entities.IntercompanyPeer.workspace == there).with_for_update(read=True))
    customer = peer if here == 'life' else instance
    po_id = int(envelope['po_id'])
    stream = f'{customer}:flow:{po_id}'
    if (not peer or peer == instance or envelope['source_instance'] != peer or
            envelope['destination_instance'] != instance or envelope['source'] != there or
            envelope['destination'] != here or envelope['stream'] != stream or
            not 0 < po_id <= 9223372036854775807 or type(envelope['revision']) is not int):
        raise ValueError('Wrong manufacturing event destination or PO identity.')
    conn.execute(text('select pg_advisory_xact_lock(hashtext(:stream))'), {'stream': stream})
    digest = sha256(local.canonical(envelope)).hexdigest()
    event_id = envelope['event_id']
    inbox = entities.IntercompanyInbox
    previous = session.scalar(select(inbox).where(inbox.event_id == event_id))
    if previous:
        if previous.payload_sha256 != digest:
            raise ValueError('Changed manufacturing event cannot reuse an event ID.')
        session.rollback()
        return {'status': 'duplicate', 'event_id': event_id}
    last = conn.scalar(select(func.max(inbox.revision)).where(
        inbox.source_instance == peer, inbox.stream == stream)) or 0
    if envelope['revision'] != last + 1:
        raise ValueError('A preceding update still needs delivery.')
    handle(po_id, int(envelope['issued_version']), envelope['body'], peer, event_id)
    session.add(inbox(source_instance=peer, event_id=event_id, stream=stream,
        revision=envelope['revision'], payload_sha256=digest))
    session.commit()
    return {'status': 'delivered', 'event_id': event_id}


def actions(snapshot):
    """One immutable reviewed proposal per line or multi-line shipment.

    A digest covers exactly the proposed terms, so late responses cannot approve
    a revised settlement or a shipment whose contents have changed.
    """
    import json
    groups = {}
    for row in (snapshot or {}).get('lines', []):
        offer = row.get('offer')
        if offer:
            key = 'change-' + offer['id']
            groups[key] = dict(id=offer['id'], type='change', rows=[dict(
                line=row['line_id'], ordered=row['ordered'], previous=row['confirmed'],
                schedules=row['schedules'], offer=offer)])
        for load in row.get('loads', []):
            if load['status'] not in ('PENDING','SETTLEMENT_PENDING'):
                continue
            key = load['status'] + '-' + load['id']
            entry = groups.setdefault(key, dict(id=load['id'], type='shipping', rows=[]))
            entry['rows'].append(dict(line=row['line_id'], load=load))
    for item in groups.values():
        item['digest'] = sha256(json.dumps(item, sort_keys=True, ensure_ascii=False,
            separators=(',', ':')).encode()).hexdigest()
    return groups
