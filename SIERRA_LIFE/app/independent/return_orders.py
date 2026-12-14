"""Ownership fence for the standard Sierra Life -> Healthcare PO graph.

A native supply PO never enters this stream. Older aggregates sometimes
included Life's own display dependencies, for instance a local supplier,
item category or regenerated PDF. These cannot be created in Healthcare.
The outbound projection excludes those shadows ONLY if no writable Factory
record needs them. The received guard, stream, original signed outbox body,
canonical IDs and every writable business row remain intact.
"""
from hashlib import sha256
from hmac import compare_digest

from sqlalchemy import select

from apex_runtime.order_delivery import OwnershipReview

from .models import IntercompanyMapping, IntercompanyPeer, LifeCustomer, LifeCustomerOrder
from . import integration

WRITABLE = integration.FACTORY_TABLES | {'factory_quantity_decisions'}
_LOCAL_DEPENDENCIES = frozenset((
    'items', 'suppliers', 'item_types', 'factory_purchase_order_documents', 'factory_internal_sends',
))


def customer_order(conn, po_id):
    """A local name match cannot turn a purchase into a customer order."""
    link, customer = LifeCustomerOrder.__table__.c, LifeCustomer.__table__.c
    mapping, peer = IntercompanyMapping.__table__.c, IntercompanyPeer.__table__.c
    proof = conn.execute(select(link.source_instance, mapping.external_id, peer.instance_id)
        .select_from(LifeCustomerOrder.__table__)
        .join(LifeCustomer.__table__, customer.id == link.customer_id)
        .outerjoin(IntercompanyMapping.__table__, (mapping.table_name == 'purchase_orders')
            & (mapping.local_id == link.purchase_order_id)
            & (mapping.origin_instance == link.source_instance))
        .outerjoin(IntercompanyPeer.__table__, peer.workspace == 'healthcare')
        .where(link.purchase_order_id == po_id, customer.intercompany.is_(True))).one_or_none()
    if proof is None:
        return None
    if not proof.external_id or proof.instance_id != proof.source_instance:
        raise OwnershipReview('Missing customer PO mapping or verified Healthcare peer. Review the original order.')
    return proof.source_instance, proof.external_id


def customer_rows(rows, instance, order):
    """Never infer a destination FK. Exclude only proven mirror-only leaves."""
    customer, identifier = order
    result = []
    missing = set()
    parents = []
    for r in rows:
        name, owner = r['table'], r['origin']
        if owner == instance and name in _LOCAL_DEPENDENCIES:
            missing.add((name, owner, r['external_id']))
            continue
        if name in integration.ORDER_TABLES and name not in WRITABLE and owner != customer:
            raise OwnershipReview(f'Unmapped {name} on a customer order. Review its canonical Healthcare identity.')
        if name == 'purchase_orders':
            parents.append((owner, r['external_id']))
        if name == 'purchase_order_lines' and r['fields'].get('purchase_order_id') != {
                'reference': ['purchase_orders', customer, identifier]}:
            raise OwnershipReview('The order contains an unrelated purchase line. Review its original order.')
        result.append(r)
    if parents != [(customer, identifier)]:
        raise OwnershipReview('Only the mapped customer order may be returned to Healthcare.')
    if not missing:
        return result
    needed = set()
    for r in result:
        if r['table'] not in WRITABLE:
            continue
        for value in r['fields'].values():
            if isinstance(value, dict) and 'reference' in value:
                needed.add(tuple(value['reference']))
    if needed & missing:
        raise OwnershipReview('A Factory action depends on a Life-only record. Check product and order identities.')
    return result


def delivery_packet(session, row):
    """Revalidate the permanent identity before dispatch, including old retries.

    An old affected packet is projected deterministically and re-signed. No
    change to the source event, delivery state or sequence is made here. On a
    lost acknowledgement the exact same projection is submitted again.
    """
    body = row.payload
    packet = {'envelope': body, 'signature': row.signature}
    if (not compare_digest(integration.sign(body), row.signature)
            or body.get('event_id') != row.event_id or body.get('revision') != row.revision
            or body.get('stream') != row.stream or body.get('schema') != 1
            or body.get('source') != 'life' or body.get('destination') != 'healthcare'
            or row.destination != 'healthcare' or body.get('transition')):
        raise OwnershipReview('Invalid original signed customer order event. Check its identity and source.')
    rows = body.get('records', [])
    po = next((r for r in rows if r.get('table') == 'purchase_orders'), None)
    if not po or type(po.get('source_local_id')) is not int:
        raise OwnershipReview('Missing signed Life order identity. Review the original event.')
    conn = session.connection()
    order = customer_order(conn, po['source_local_id'])
    if (not order or list(order) != body.get('order') or order[0] != body.get('destination_instance')
            or body.get('source_instance') != integration._identity(conn)
            or row.stream != f'{order[0]}:po:{order[1]}'):
        raise OwnershipReview('This event has no matching intercompany order. Life purchasing stays local.')
    records = customer_rows(rows, body['source_instance'], order)
    if len(records) == len(rows):
        return packet
    if not any(r.get('changed') and r['table'] in WRITABLE for r in records):
        raise OwnershipReview('No changed Factory record to deliver. Review local-only order dependencies.')
    digest = sha256(integration.canonical(body)).hexdigest()
    projected = dict(body, records=records, original_payload_sha256=digest)
    return {'envelope': projected, 'signature': integration.sign(projected)}
