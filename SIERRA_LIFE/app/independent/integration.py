"""Transactional, signed intercompany outbox/inbox over explicit order aggregates.

The source commits its outbox with the business change. A separate delivery
transaction applies a bounded, allow-listed aggregate and records the inbox.
Acknowledgement is a third transaction, so a crash after delivery is harmless.
No stock, receipts, sales orders, credentials or arbitrary tables are replicated.
"""
from __future__ import annotations
from base64 import b64encode, b64decode
from datetime import date, datetime
from decimal import Decimal
import hashlib
import hmac
import json
from uuid import uuid4

from flask import current_app
from sqlalchemy import and_, event, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.core.timezone import utcnow
from .database import IsolatedSession, business_context, database_identity, engine, new_session, target
from .models import IntercompanyInbox, IntercompanyMapping, IntercompanyOutbox, IntercompanyStream, IntercompanyPeer

ORDER_TABLES = frozenset(('purchase_orders', 'purchase_order_lines', 'purchase_order_amendments',
    'purchase_order_amendment_lines', 'purchase_order_corrections', 'purchase_order_correction_lines',
    'purchase_order_cancellation_requests', 'purchase_order_cancellation_request_lines',
    'purchase_order_cancellation_actions', 'purchase_order_updates', 'factory_purchase_order_documents',
    'factory_internal_sends', 'factory_quantity_decisions'))
FACTORY_TABLES = frozenset(('factory_order_requests', 'factory_order_actions', 'factory_response_draft_lines',
    'supplier_responses', 'supplier_response_lines', 'supplier_confirmation_events',
    'supplier_confirmation_event_lines', 'factory_quantity_proposals', 'factory_quantity_proposal_lines',
    'purchase_order_ready_events', 'ready_to_ship', 'ready_to_ship_lines', 'ready_to_ship_releases',
    'ready_dispatch_batches', 'ready_dispatch_allocations', 'purchase_order_dispatches',
    'purchase_order_dispatch_lines', 'factory_dispatch_submissions', 'factory_dispatch_line_batches'))
MASTERS = frozenset(('users', 'suppliers', 'items', 'item_types'))
ALLOWED = ORDER_TABLES | FACTORY_TABLES | MASTERS
MAX_ROWS = 10000
MAX_BYTES = 25 * 1024 * 1024
# Life owns its canonical UOM catalog. Ordinary Factory order replication must
# neither copy those local IDs to Healthcare nor invent units for imported
# Healthcare masters. Shipment verification uses explicit unit descriptors.
LOCAL_ITEM_FIELDS = frozenset(('uom_id', 'uom_legacy_value', 'uom_correction_required'))


def _key():
    value = current_app.config.get('INTERCOMPANY_SIGNING_KEY', '')
    if len(value) < 32:
        raise RuntimeError('Configure INTERCOMPANY_SIGNING_KEY (at least 32 characters) before intercompany processing.')
    return value.encode()


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()


def sign(payload):
    encoded = canonical(payload)
    if len(encoded) > MAX_BYTES: raise ValueError('Order integration envelope exceeds the reviewed size limit.')
    return hmac.new(_key(), encoded, hashlib.sha256).hexdigest()


def fk_target(column):
    if column.name in ('purchase_order_id', 'legacy_purchase_order_id'):
        return 'purchase_orders'
    return next((fk.column.table.name for fk in column.foreign_keys if fk.column.name == 'id'), None)


def _encode(value):
    if isinstance(value, bytes): return {'binary': b64encode(value).decode()}
    if isinstance(value, (date, datetime)): return value.isoformat()
    if isinstance(value, Decimal): return str(value)
    return value


def _decode(value, column):
    from sqlalchemy import Date, DateTime, LargeBinary, Numeric
    if value is None: return None
    if isinstance(column.type, DateTime): return datetime.fromisoformat(value)
    if isinstance(column.type, Date): return date.fromisoformat(value)
    if isinstance(column.type, LargeBinary): return b64decode(value['binary'], validate=True)
    if isinstance(column.type, Numeric): return Decimal(value)
    return value


def _identity(conn):
    return database_identity(conn, target())


def origin_map(conn, instance, graph):
    result = {(r.table_name, int(r.local_id)): (r.origin_instance, int(r.external_id))
              for r in conn.execute(select(IntercompanyMapping.__table__).where(or_(*(and_(IntercompanyMapping.table_name == name, IntercompanyMapping.local_id.in_(tuple(rows))) for name, rows in graph.items())))).mappings()}
    # Identity is a shared external principal, never copied credentials.
    if target() == 'life':
        from .models import LifeIdentity
        healthcare = conn.scalar(select(IntercompanyPeer.instance_id).where(IntercompanyPeer.workspace=='healthcare').with_for_update(read=True))
        if not healthcare: raise RuntimeError('The shared identity database has not been paired.')
        for row in conn.execute(select(LifeIdentity.__table__).where(LifeIdentity.user_id.in_(tuple(graph.get('users', {}))))).mappings():
            result[('users', int(row.user_id))] = (healthcare, int(row.healthcare_identity_id))
    return result


def order_graph(conn, po_id):
    tables = db.metadata.tables
    records = {'purchase_orders': {int(po_id): dict(conn.execute(select(tables['purchase_orders']).where(
        tables['purchase_orders'].c.id == po_id)).mappings().one())}}
    descendants = ORDER_TABLES | FACTORY_TABLES
    # All child lookups use indexed foreign keys and IDs from this one aggregate.
    for _ in range(16):
        added = 0
        for name in sorted(descendants - {'purchase_orders', 'ready_dispatch_batches'}):
            table = tables[name]
            conditions = []
            for col in table.c:
                parent = fk_target(col)
                if parent in records and parent in descendants and parent != 'ready_dispatch_batches':
                    conditions.append(col.in_(tuple(records[parent])))
            if not conditions: continue
            query = select(table).where(or_(*conditions))
            known = records.get(name, {})
            if known: query = query.where(table.c.id.not_in(tuple(known)))
            rows = conn.execute(query.limit(MAX_ROWS + 1)).mappings().all()
            if rows:
                records.setdefault(name, {}).update({int(r.id): dict(r) for r in rows})
                added += len(rows)
        if sum(map(len, records.values())) > MAX_ROWS: raise ValueError('Order history exceeds the bounded integration limit; archive/review before transition.')
        if not added: break
    # Pull only the referenced master/parent dependencies, never whole tables.
    for _ in range(12):
        missing = {}
        for name, rows in list(records.items()):
            # Customer-owned item identity is sufficient on the return trip.
            # Never traverse into a Life product's local supplier or category.
            if name == 'items':
                continue
            for col in tables[name].c:
                if name == 'items' and col.name in LOCAL_ITEM_FIELDS:
                    continue
                parent = fk_target(col)
                if not parent: continue
                ids = {int(row[col.name]) for row in rows.values() if row.get(col.name) is not None}
                if not ids: continue
                if parent not in ALLOWED:
                    raise ValueError(f'Unsupported intercompany dependency: {name}.{col.name} → {parent}.')
                missing.setdefault(parent, set()).update(ids - set(records.get(parent, {})))
        added = 0
        for name, ids in missing.items():
            if not ids: continue
            rows = conn.execute(select(tables[name]).where(tables[name].c.id.in_(ids))).mappings().all()
            records.setdefault(name, {}).update({int(r.id): dict(r) for r in rows}); added += len(rows)
        if not added: break
    if sum(map(len, records.values())) > MAX_ROWS: raise ValueError('Order integration limit exceeded.')
    return records


def enqueue_order(session, po_id, changed=None, *, transition=False):
    conn = session.connection()
    from .return_orders import customer_order, customer_rows, WRITABLE
    # Require the imported PO mapping and paired customer, independently of
    # supplier spelling. Local raw purchases and other clients stay local.
    order_origin = customer_order(conn, po_id)
    if order_origin is None:
        return None
    if changed and not any(table in WRITABLE for table, _ in changed):
        return None
    from SIERRA_LIFE.app.modules.flow.bridge import _save_verified
    _save_verified(session)
    graph = order_graph(conn, po_id)
    po = graph['purchase_orders'][int(po_id)]
    supplier = graph.get('suppliers', {}).get(int(po['supplier_id']))
    if not supplier or 'sierra' not in supplier['name'].lower() or int(po['issued_version']) < 1: return None
    instance = _identity(conn)
    origins = origin_map(conn, instance, graph)
    from apex_runtime.historical_actors import archive_for_outbound
    historical_fields = archive_for_outbound(conn,graph,instance,origins) if target()=='life' else {}
    if order_origin != origins.get(('purchase_orders', int(po_id))):
        raise ValueError('Customer order mapping changed. Reopen the order before saving.')
    stream = f'{order_origin[0]}:po:{order_origin[1]}'
    revision = conn.execute(insert(IntercompanyStream.__table__).values(key=stream, revision=1)
        .on_conflict_do_update(index_elements=['key'], set_={'revision': IntercompanyStream.revision+1})
        .returning(IntercompanyStream.revision)).scalar_one()
    rows = []
    for name, records in graph.items():
        if name == 'factory_response_draft_lines' and not (transition and target() == 'healthcare'): continue
        for local_id, record in records.items():
            origin, external = origins.get((name, local_id), (instance, local_id))
            fields = historical_fields.get(local_id,{}) if name=='users' else {}
            # The receiver validates existence of mapped items and ignores
            # master contents. An unmatched line cannot create dispatch detail.
            if name not in ('users', 'items'):
                for col in db.metadata.tables[name].c:
                    if col.name == 'id': continue
                    if name == 'items' and col.name in LOCAL_ITEM_FIELDS:
                        continue
                    value = record.get(col.name)
                    parent = fk_target(col)
                    if parent and value is not None:
                        peer, key = origins.get((parent, int(value)), (instance, int(value)))
                        fields[col.name] = {'reference': [parent, peer, key]}
                    else:
                        fields[col.name] = _encode(value)
                # Local image references are not transferable attachments.
                if name == 'items': fields['product_image_path'] = None
            rows.append({'table': name, 'origin': origin, 'external_id': external, 'fields': fields,
                         'source_local_id': local_id, 'changed': bool(transition or (name, local_id) in (changed or set()))})
    rows = customer_rows(rows, instance, order_origin)
    destination = 'life' if target() == 'healthcare' else 'healthcare'
    peer = conn.scalar(select(IntercompanyPeer.instance_id).where(IntercompanyPeer.workspace == destination).with_for_update(read=True))
    if not peer: raise RuntimeError('Intercompany database pairing is missing. Run the reviewed pairing-only diagnostics and repair; a Factory history transition is not required.')
    envelope = {'schema': 1, 'destination_instance': peer, 'source': target(), 'source_instance': instance,
        'destination': 'life' if target() == 'healthcare' else 'healthcare', 'event_id': str(uuid4()),
        'stream': stream, 'revision': int(revision), 'order': list(order_origin),
        'document_version': int(po['issued_version']), 'transition': bool(transition), 'records': rows}
    from .order_references import build_order_references
    envelope['order_references'] = build_order_references(conn, graph, origins, instance, order_origin)
    if target() == 'healthcare':
        from .receipts import source_acknowledgements
        envelope['receipt_acknowledgements'] = [{k:_encode(v) for k,v in row.items()} for row in source_acknowledgements(conn, po_id)]
    if target() == 'life':
        from SIERRA_LIFE.app.modules.flow.schedule_lines import acknowledgements as schedule_acknowledgements
        envelope['factory_schedule_amendments']=schedule_acknowledgements(po_id)
        from SIERRA_LIFE.app.modules.flow.shipping_models import Load
        envelope['factory_destinations'] = [dict(dispatch=str(d),warehouse=str(w)) for d,w in conn.execute(
            select(Load.dispatch_id,Load.destination_warehouse_id).where(Load.dispatch_id.in_(graph.get('purchase_order_dispatches',{})),Load.destination_warehouse_id.is_not(None)))]
    session.add(IntercompanyOutbox(event_id=envelope['event_id'], stream=stream, revision=revision,
        destination=envelope['destination'], payload=envelope, signature=sign(envelope)))
    return envelope['event_id']


def _referenced_orders(conn, touched):
    pending = {name: set(ids) for name, ids in touched.items()}
    seen = {}; result = set()
    for _ in range(12):
        next_ids = {}
        for name, ids in pending.items():
            ids -= seen.setdefault(name, set())
            if not ids: continue
            seen[name].update(ids)
            if name == 'purchase_orders': result.update(ids); continue
            if name not in ORDER_TABLES | FACTORY_TABLES | {'warehouse_receipts'}: continue
            table = db.metadata.tables[name]
            cols = [c for c in table.c if fk_target(c) in ORDER_TABLES | FACTORY_TABLES]
            if not cols: continue
            for row in conn.execute(select(*cols).where(table.c.id.in_(ids))).mappings():
                for col in cols:
                    if row[col.name] is not None: next_ids.setdefault(fk_target(col), set()).add(int(row[col.name]))
        pending = next_ids
        if not pending: break
    return result


def register_capture():
    if getattr(IsolatedSession, '_intercompany_capture', False): return
    IsolatedSession._intercompany_capture = True
    @event.listens_for(IsolatedSession, 'before_flush')
    def track(session, *_):
        if session.info.get('integration_suppress'): return
        watched = session.info.setdefault('intercompany_objects', [])
        for obj in session.new | session.dirty:
            if getattr(obj, '__tablename__', '') in (ORDER_TABLES | FACTORY_TABLES | {'warehouse_receipts'}) - {'factory_response_draft_lines'}:
                watched.append(obj)
    @event.listens_for(IsolatedSession, 'before_commit')
    def capture(session):
        if session.info.get('integration_suppress') or session.in_nested_transaction(): return
        session.flush()
        objects = session.info.pop('intercompany_objects', [])
        if not objects: return
        touched = {}
        for obj in objects:
            if obj.id is not None: touched.setdefault(obj.__tablename__, set()).add(int(obj.id))
        conn = session.connection()
        orders = _referenced_orders(conn, touched)
        changed = {(name, key) for name, ids in touched.items() for key in ids}
        for po_id in sorted(orders): enqueue_order(session, po_id, changed)
    @event.listens_for(IsolatedSession, 'after_rollback')
    def forget(session):
        if not session.in_nested_transaction(): session.info.pop('intercompany_objects', None)
    @event.listens_for(IsolatedSession, 'after_commit')
    def clear_committed(session):
        if not session.in_nested_transaction(): session.info.pop('intercompany_objects', None)


def _next_reference(conn, value):
    """The existing atomic reference-counter algorithm, in the destination transaction."""
    from SIERRA_LIFE.app.core.models import ReferenceCounter
    prefix = str(value).split('-')[0]
    if not prefix or len(prefix) > 16: raise ValueError('Unsupported transferred reference format.')
    table = ReferenceCounter.__table__
    number = conn.execute(insert(table).values(prefix=prefix, business_date=date(1970,1,1),last_value=1)
        .on_conflict_do_update(constraint='uq_reference_counter_prefix_date',
            set_={'last_value': table.c.last_value+1, 'updated_at': utcnow()}).returning(table.c.last_value)).scalar_one()
    return f'{prefix}-{number:06d}'


def _apply(envelope, signature):
    if not hmac.compare_digest(sign(envelope), signature): raise ValueError('Integration signature is invalid.')
    if envelope['schema'] != 1 or envelope['destination'] != target(): raise ValueError('Wrong integration destination/schema.')
    if len(envelope['records']) > MAX_ROWS: raise ValueError('Integration row limit exceeded.')
    session = db.session()
    session.info['integration_suppress'] = True
    conn = session.connection()
    local_instance = _identity(conn)
    if local_instance == envelope['source_instance']: raise ValueError('Source and destination databases are identical.')
    peer = conn.scalar(select(IntercompanyPeer.instance_id).where(IntercompanyPeer.workspace == envelope['source']).with_for_update(read=True))
    if envelope.get('destination_instance') != local_instance or peer != envelope['source_instance']:
        raise ValueError('Delivery does not match the reviewed database pairing. No data were applied.')
    order_identity = envelope.get('order')
    if (not isinstance(order_identity, (list, tuple)) or len(order_identity) != 2
            or not isinstance(order_identity[0], str) or type(order_identity[1]) is not int
            or order_identity[1] <= 0):
        raise ValueError('Invalid canonical customer PO identity.')
    customer_instance = envelope['source_instance'] if target() == 'life' else local_instance
    if (order_identity[0] != customer_instance
            or envelope.get('stream') != f'{order_identity[0]}:po:{order_identity[1]}'):
        raise ValueError('The event stream does not match its canonical customer PO identity.')
    if type(envelope.get('revision')) is not int or envelope['revision'] < 1:
        raise ValueError('Invalid integration event revision.')
    # Same lock ordering as factory actions: serialize before taking an order
    # or stock row lock. Identity and signature were already verified.
    from SIERRA_LIFE.app.modules.flow.common import serialize
    serialize()
    conn.execute(text('select pg_advisory_xact_lock(hashtext(:stream))'), {'stream': envelope['stream']})
    digest = hashlib.sha256(canonical(envelope)).hexdigest()
    previous = session.scalar(select(IntercompanyInbox).where(IntercompanyInbox.event_id == envelope['event_id']))
    if previous:
        if previous.payload_sha256 != digest: raise ValueError('Duplicate event payload does not match its original.')
        session.rollback(); return 'duplicate'
    latest = session.scalar(select(func.max(IntercompanyInbox.revision)).where(
        IntercompanyInbox.source_instance == envelope['source_instance'], IntercompanyInbox.stream == envelope['stream'])) or 0
    if int(envelope['revision']) != latest+1: raise ValueError('Earlier stream revision must be delivered before this event.')
    from sqlalchemy import tuple_
    envelope_keys = [(r['origin'], r['table'], int(r['external_id'])) for r in envelope['records']]
    mappings = {(r.origin_instance, r.table_name, int(r.external_id)): int(r.local_id)
                for r in conn.execute(select(IntercompanyMapping.__table__).where(tuple_(
                    IntercompanyMapping.origin_instance, IntercompanyMapping.table_name,
                    IntercompanyMapping.external_id).in_(envelope_keys))).mappings()}
    by_key = {(r['origin'], r['table'], int(r['external_id'])): r for r in envelope['records']}
    if len(by_key) != len(envelope['records']) or any(r['table'] not in ALLOWED for r in by_key.values()):
        raise ValueError('Unsupported or repeated table in integration envelope.')
    resolved = {}; visiting = set(); historical_voided = set()
    from SIERRA_LIFE.app.core.models import User, AuditEvent
    from .identity import local_actor
    from .models import LifeCustomer, LifeCustomerOrder

    remote_principals = {}; repaired_identities = set(); retired_actors = {}
    if target() == 'life':
        from SIERRA_LIFE.app.federation.identity import remote_identities
        identity_ids = sorted({int(r['external_id']) for r in envelope['records'] if r['table'] == 'users'})
        remote_principals = remote_identities(identity_ids)
        from apex_runtime.historical_actors import inbound_identity_history, preserve_mirror_actor
        repaired_identities,retired_actors=inbound_identity_history(conn,identity_ids)

    from SIERRA_LIFE.app.modules.flow.bridge import match_masters
    if not envelope.get('transition'):
        resolved.update(match_masters(conn, by_key, mappings, peer))

    def resolve(key):
        if key in resolved: return resolved[key]
        origin, name, external = key
        if key not in by_key: raise ValueError('Integration dependency is missing.')
        row = by_key[key]; table = db.metadata.tables[name]
        if name == 'users':
            if target() == 'healthcare':
                if origin != local_instance or session.get(User, external) is None:
                    raise ValueError('Unknown shared login identity.')
                value = external
            else:
                principal = remote_principals.get(external)
                if origin != peer or principal is None: raise ValueError('Unknown authenticated identity mapping.')
                from apex_runtime.identity_binding import principal_stamp
                birth = row.get('fields',{}).get('identity_created_at')
                if (birth is not None and birth != principal_stamp(principal)) or (birth is None and external in repaired_identities):
                    raise ValueError('Historical order event refers to an unverified shared account incarnation after identity repair. The signed event is retained; review the original user reference.')
                value = local_actor(session, principal).id
            resolved[key] = value; return value
        local_id = external if origin == local_instance else mappings.get(key)
        existing = conn.execute(select(table).where(table.c.id == local_id).with_for_update()).mappings().one_or_none() if local_id else None
        if origin == local_instance and existing is None: raise ValueError('Source-owned mapped record was removed; reconciliation is required.')
        # No Life event may create/replace Healthcare order or master data.
        if target() == 'healthcare' and name in ORDER_TABLES | MASTERS and name != 'factory_quantity_decisions':
            if not existing: raise ValueError('Life cannot create Healthcare orders or business master records.')
            resolved[key] = int(existing.id); return int(existing.id)
        if key in visiting: raise ValueError('Unsupported cyclic integration relationship.')
        visiting.add(key)
        fields = {}
        for col in table.c:
            if col.name == 'id': continue
            if name == 'items' and col.name in LOCAL_ITEM_FIELDS:
                if col.name == 'uom_correction_required':
                    fields[col.name] = True
                continue
            value = row['fields'].get(col.name)
            if isinstance(value, dict) and 'reference' in value:
                parent, parent_origin, parent_id = value['reference']
                if fk_target(col) != parent: raise ValueError('Integration foreign key does not match the reviewed schema.')
                if retired_actors and preserve_mirror_actor(existing,col.name,value['reference'],peer,retired_actors,name,ORDER_TABLES,MASTERS):
                    fields[col.name] = existing[col.name]
                else:
                    fields[col.name] = resolve((parent_origin, parent, int(parent_id)))
            else:
                if retired_actors and value is None and fk_target(col)=='users' and preserve_mirror_actor(existing,col.name,None,peer,retired_actors,name,ORDER_TABLES,MASTERS):
                    fields[col.name] = existing[col.name]
                else:
                    fields[col.name] = _decode(value, col)
        if existing:
            resolved[key] = int(existing.id)
            # Referenced dependencies are insert-only; update only actual source changes.
            update = row['changed'] and name not in MASTERS
            if target() == 'life' and name in FACTORY_TABLES:
                # HC may apply a decision or reissue, never stale Factory snapshots.
                update = update and (name in {'supplier_responses','supplier_response_lines','supplier_confirmation_events','supplier_confirmation_event_lines','factory_quantity_proposals','factory_order_requests'})
                if name == 'factory_order_requests' and int(fields.get('document_version',0)) < int(existing.document_version):
                    raise ValueError('Stale Factory request document version.')
            if name == 'factory_quantity_proposals' and existing['status'] != 'PENDING' and fields.get('status') == 'PENDING':
                update = False
            if update:
                # Preserve destination references once allocated/mapped.
                fields = {k:v for k,v in fields.items() if not k.endswith('_ref')}
                conn.execute(table.update().where(table.c.id == existing.id).values(**fields))
        else:
            if target() == 'healthcare' and name.endswith('_decisions'):
                raise ValueError('Only Healthcare may create requester decisions.')
            # A target sequence allocates its own reference; the external reference stays in the message/mapping.
            for col in table.c:
                if col.name.endswith('_ref') and fields.get(col.name):
                    if name == 'purchase_orders' and col.name == 'po_ref':
                        from SIERRA_LIFE.app.modules.factory.numbering import allocate_factory_po_reference
                        fields[col.name] = allocate_factory_po_reference(conn)
                    else:
                        fields[col.name] = _next_reference(conn, {'supplier_ref':'SUP','item_ref':'ITM','response_ref':'SPR','dispatch_ref':'DSP','ready_ref':'RTS','batch_ref':'RTD'}.get(col.name, fields[col.name]))
            if name == 'items' and not envelope.get('transition'):
                # Missing code: retain the PO's required item FK as an unclassified
                # mirror. Never create a finished product or infer one by NUPCO.
                fields['nupco_code'] = None
            historical_allocation_dispatch = None
            if envelope.get('transition') and name == 'purchase_order_dispatches' and fields.get('is_active') is False:
                fields['is_active'] = True
            if envelope.get('transition') and name == 'ready_dispatch_allocations':
                dispatch_lines = db.metadata.tables['purchase_order_dispatch_lines']
                historical_allocation_dispatch = conn.scalar(select(dispatch_lines.c.dispatch_id).where(dispatch_lines.c.id == fields['dispatch_line_id']))
                if historical_allocation_dispatch in historical_voided:
                    conn.execute(db.metadata.tables['purchase_order_dispatches'].update().where(
                        db.metadata.tables['purchase_order_dispatches'].c.id == historical_allocation_dispatch).values(is_active=True))
            local_id = conn.execute(table.insert().values(**fields).returning(table.c.id)).scalar_one()
            if envelope.get('transition') and name == 'purchase_order_dispatches' and row['fields'].get('is_active') is False:
                historical_voided.add(int(local_id))
            if historical_allocation_dispatch in historical_voided:
                conn.execute(db.metadata.tables['purchase_order_dispatches'].update().where(
                    db.metadata.tables['purchase_order_dispatches'].c.id == historical_allocation_dispatch).values(is_active=False))
            resolved[key] = int(local_id)
            if origin != local_instance and (name != 'items' or envelope.get('transition')):
                conn.execute(IntercompanyMapping.__table__.insert().values(origin_instance=origin,
                    table_name=name, external_id=external, local_id=local_id))
        visiting.remove(key)
        return resolved[key]

    # Resolve order first, then preserve every historical aggregate relationship.
    order_key = (envelope['order'][0], 'purchase_orders', int(envelope['order'][1]))
    po_id = resolve(order_key)
    po_table = db.metadata.tables['purchase_orders']
    current_version = conn.scalar(select(po_table.c.issued_version).where(po_table.c.id == po_id))
    if target() == 'healthcare' and int(current_version) != int(envelope['document_version']):
        raise ValueError('Factory event refers to a superseded Healthcare PO document; reconcile before retry.')
    if envelope.get('transition'):
        # Recreate historical allocations in event order, then restore the actual
        # void state in the same transaction. Operational lineage triggers remain
        # enabled; no half-replayed history can be observed or committed.
        late = {'ready_dispatch_allocations','ready_to_ship_releases','factory_dispatch_line_batches'}
        for key in by_key:
            if key[1] not in late:resolve(key)
        dispatch_table=db.metadata.tables['purchase_order_dispatches']
        if historical_voided:conn.execute(dispatch_table.update().where(dispatch_table.c.id.in_(historical_voided)).values(is_active=False))
        events=[(key,row) for key,row in by_key.items() if key[1] in {'ready_dispatch_allocations','ready_to_ship_releases'}]
        events.sort(key=lambda pair:(pair[1]['fields'].get('created_at') or '',pair[1]['external_id']))
        for key,row in events:resolve(key)
        for key in by_key:
            if key[1]=='factory_dispatch_line_batches':resolve(key)
    else:
        for key in by_key: resolve(key)
    if target() == 'life':
        from .receipts import apply_acknowledgements
        source_origins={(r['table'],int(r['source_local_id'])):(r['origin'],int(r['external_id'])) for r in envelope['records']}
        apply_acknowledgements(session,po_id,envelope.get('receipt_acknowledgements',[]),resolve,envelope['source_instance'],source_origins)
        from SIERRA_LIFE.app.modules.factory.numbering import ensure_customer_order_identity
        from SIERRA_LIFE.app.modules.factory.departments import route_order_lines
        ensure_customer_order_identity(session, po_id, envelope['order'][0],
            int(envelope['order'][1]), by_key[order_key]['fields']['po_ref'])
        # Only legacy requests retain the old categorical department router.
        # FactoryFlow routes each new PO line through the product's saved line.
        if envelope.get('transition'):
            route_order_lines(po_id)
        else:
            from SIERRA_LIFE.app.modules.flow.bridge import managed, snapshot, publish
            from SIERRA_LIFE.app.modules.flow.request_queue import can_route_unanswered
            if order_key not in mappings or managed(po_id) or can_route_unanswered(po_id):
                snapshot(po_id, envelope, by_key, resolved)
                session.expire_all()
                from SIERRA_LIFE.app.modules.flow.orders import intake
                intake(po_id)
                publish(po_id)
                session.flush()
            else:
                route_order_lines(po_id)
    # Recompute display status through the existing canonical calculation, never stock.
    session.expire_all()
    from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder
    from SIERRA_LIFE.app.modules.procurement.services import refresh_po_status
    po = session.get(PurchaseOrder, po_id)
    from .order_references import validate_order_references
    order_references = validate_order_references(envelope, by_key, po)
    refresh_po_status(po)
    if target() == 'healthcare':
        from .validation import validate_received_commitments, synchronize_healthcare_shortfalls
        validate_received_commitments(session,po_id,envelope)
        synchronize_healthcare_shortfalls(session,po,envelope,resolved)
    from .validation import notify_destination
    notify_destination(session,po,envelope,resolved)
    session.add(AuditEvent(module='intercompany', action='event_received', reference=po.po_ref,
        entity_type='purchase_order', entity_id=po_id, summary='Intercompany order revision applied; inventory unchanged.',
        event_metadata={'event_id': envelope['event_id'], 'source_instance': envelope['source_instance'],
            'revision': envelope['revision'], 'stream': envelope['stream'], 'transition': envelope['transition'],
            'order_references': order_references}))
    session.add(IntercompanyInbox(source_instance=envelope['source_instance'], event_id=envelope['event_id'],
        stream=envelope['stream'], revision=envelope['revision'], payload_sha256=digest))
    from apex_runtime.notification_changes import touch_sources
    touch_sources(session, po=[po_id])
    session.commit()
    return 'delivered'


def dispatch_pending(limit=50, *, fail_after_apply=False, manual=False):
    """Bounded worker; duplicate delivery after a lost acknowledgement is safe."""
    from flask import has_request_context
    if has_request_context():
        from concurrent.futures import ThreadPoolExecutor
        application = current_app._get_current_object()
        def isolated_delivery():
            with application.app_context():
                return dispatch_pending(limit, fail_after_apply=fail_after_apply, manual=manual)
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(isolated_delivery).result()
    # Recover bounded reminder status after historical dispatch backfill as well
    # as current changes. This worker owns independent local transactions.
    from ..modules.flow.delivery_repair import reconcile_existing
    try:
        reconcile_existing(min(25,max(1,limit)))
    except Exception:
        current_app.logger.exception('Historical dispatch request identity reconciliation paused; existing delivery remains available.')
    from ..modules.flow.delivery import publish_pending_status
    publish_pending_status(min(10,max(1,limit)))
    results = {'delivered': 0, 'failed': 0}
    from apex_runtime import order_delivery
    for source_name in (target(),):
        if source_name=='life':
            try:
                from SIERRA_LIFE.app.modules.flow.catalog import retry_pending
                retry_pending(limit)
            except Exception:
                db.session.rollback()
                current_app.logger.exception('Signed product retry deferred. Existing deliveries remain available.')
                results['failed'] += 1
            finally:
                db.session.info.pop('integration_suppress',None)
            try:
                from SIERRA_LIFE.app.modules.flow.bridge import publish_reference_backfill
                publish_reference_backfill(min(limit,10))
            except Exception:
                db.session.rollback()
                current_app.logger.exception('Item reference publication deferred for review.')
                results['failed'] += 1
            try:
                from SIERRA_LIFE.app.modules.flow.schedule_lines import publish_existing
                publish_existing(min(limit,20))
            except Exception:
                db.session.rollback()
                current_app.logger.exception('Schedule reconciliation publishing halted; existing deliveries remain available.')
                results['failed'] += 1
        try:
            with new_session(source_name) as source:
                ids = list(source.execute(order_delivery.pending(IntercompanyOutbox, limit, manual)))
        except Exception:
            current_app.logger.exception('Intercompany source queue unavailable: %s', source_name)
            results['failed'] += 1
            continue
        for identifier, event_id, protocol in ids:
            if protocol == 'access-v1':
                from apex_runtime.access_exchange import deliver_event
                acknowledgement = deliver_event(event_id, fail_after_apply=fail_after_apply)
                results['failed' if acknowledgement['pending'] else 'delivered'] += 1
                continue
            if protocol == 'shipment-v1':
                from apex_runtime.shipment_exchange import deliver_event
                acknowledgement = deliver_event(event_id, fail_after_apply=fail_after_apply)
                results['failed' if acknowledgement['pending'] else 'delivered'] += 1
                continue
            with new_session(source_name) as source:
                row = source.scalar(select(IntercompanyOutbox).where(IntercompanyOutbox.id==identifier).with_for_update(skip_locked=True))
                if row is None or not order_delivery.ready(source, IntercompanyOutbox, row, utcnow(), manual):
                    continue
                row.attempts += 1
                try:
                    from SIERRA_LIFE.app.federation.transport import remote_call
                    payload = {'envelope': row.payload, 'signature': row.signature}
                    if protocol is None:
                        from .return_orders import delivery_packet
                        payload = delivery_packet(source, row)
                    acknowledgement = remote_call('events', payload)
                    if acknowledgement.get('event_id') != row.event_id or acknowledgement.get('status') not in {'delivered','duplicate'}:
                        raise ValueError('Invalid delivery acknowledgement; retry is required.')
                    if fail_after_apply: raise RuntimeError('Simulated lost acknowledgement after destination commit.')
                    row.acknowledged_at = utcnow()
                    row.retry_after = row.last_error = None
                    row.review_required = False
                    results['delivered'] += 1
                except Exception as exc:
                    order_delivery.failed(row, exc, utcnow())
                    results['failed'] += 1
                source.commit()
    return results
