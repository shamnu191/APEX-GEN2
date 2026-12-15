"""Peer-pinned raw material exchange. Only the owning workspace opens a session."""
from hashlib import sha256
from hmac import compare_digest
from importlib import import_module
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert


def require(test, message):
    if not test:
        raise ValueError(message)


def number(value, zero=False):
    s = str(value)
    require(s.isascii() and s.isdigit() and len(s) <= 19 and
            (0 if zero else 1) <= int(s) <= 9223372036854775807,
            'Use whole stock quantities within the available balance and valid record IDs.')
    return int(s)


def wire(row):
    return {k: None if v is None else format(v,'f') if isinstance(v,Decimal) else v.isoformat() if hasattr(v, 'isoformat') else str(v)
            for k, v in row.items()}


class Local:
    def __init__(self, workspace):
        self.here = workspace
        self.life = workspace == 'life'
        self.other = 'healthcare' if self.life else 'life'
        self.prefix = ('SIERRA_LIFE' if self.life else 'SIERRA_HEALTHCARE') + '.app.'
        self.local = self.mod('independent.integration')
        self.model = self.mod('independent.models')
        self.db = self.local.db.session()
        require(self.local.target() == workspace, 'Wrong local workspace.')

    def mod(self, name):
        return import_module(self.prefix + name)

    def sql(self, statement, **params):
        return self.db.execute(text(statement), params)

    def rows(self, statement, **params):
        return [dict(r) for r in self.sql(statement, **params).mappings()]

    def one(self, statement, **params):
        return self.sql(statement, **params).mappings().one_or_none()

    def add(self, table, **values):
        # Table and field names are internal constants. Values are always bound.
        names = ','.join(values)
        params = ','.join(':' + n for n in values)
        return self.one(f'INSERT INTO raw_{table} ({names}) VALUES ({params}) RETURNING *', **values)

    def next_id(self, table):
        return self.sql(f"SELECT nextval(pg_get_serial_sequence('raw_{table}','id'))").scalar_one()

    def pair(self, lock=False):
        instance = self.local.database_identity(self.db.connection(), self.here)
        peer = self.sql('SELECT instance_id FROM intercompany_peers WHERE workspace=:ws' +
                        (' FOR SHARE' if lock else ''), ws=self.other).scalar()
        require(peer and peer != instance, 'Check the workspace pairing before transferring materials.')
        return {self.here: instance, self.other: peer}

    def request(self, rid, lock=False):
        r = self.one('SELECT * FROM raw_requests WHERE id=:rid' + (' FOR UPDATE' if lock else ''), rid=rid)
        require(r, 'The material request was not found.')
        if lock:
            pair = self.pair(True)
            require(all(pair[k] == r[k + '_instance'] for k in pair), 'The request belongs to a different pair.')
        return r

    def remote(self, op, **values):
        pair = self.pair()
        self.db.rollback()  # never retain stock or connection locks while waiting
        result = self.mod('federation.transport').remote_call('raw/' + op, dict(pair=pair, **values))
        require(result['pair'] == pair == self.pair(), 'Workspace pairing changed. Refresh the list.')
        return result

    def publish(self, request, table, doc, body):
        pair = self.pair(True)
        stream = f"{pair['life']}:raw:{request['life_id']}"
        seq = self.model.IntercompanyStream.__table__
        revision = self.db.scalar(insert(seq).values(key=stream, revision=1).on_conflict_do_update(
            index_elements=['key'], set_={'revision': seq.c.revision + 1}).returning(seq.c.revision))
        body.update(reference=doc['reference'], created_at=doc['created_at'].isoformat(),
                    actor=str(doc['origin_actor_id']), id=str(doc['id']))
        payload = dict(protocol='raw-v1', source=self.here, destination=self.other,
                       source_instance=pair[self.here], destination_instance=pair[self.other],
                       stream=stream, revision=revision, event_id=str(uuid4()),
                       request_id=str(request['life_id']), body=body)
        event = self.model.IntercompanyOutbox(event_id=payload['event_id'], stream=stream,
            revision=revision, destination=self.other, payload=payload, signature=self.local.sign(payload))
        self.mod('core.audit').add_audit_event(module='inventory' if table == 'requests' else 'warehouse',
            action='raw_' + body['kind'], entity_type='raw_' + table, entity_id=doc['id'],
            summary=f"Recorded raw material {body['kind']} {doc['reference']}.",
            reference=doc['reference'], actor_id=doc['actor_id'],
            metadata=dict(request_id=str(request['id']), life_request_id=str(request['life_id']),
                          event_id=payload['event_id'], peer=pair[self.other]))
        self.db.add(event)
        self.db.flush()
        self.sql(f'UPDATE raw_{table} SET outbox_id=:event WHERE id=:i', event=event.id, i=doc['id'])

    def retry(self, table, uid, key, payload, lock=True):
        key = str(UUID(key))
        digest = sha256(self.local.canonical(payload)).hexdigest()
        if lock:
            self.sql('SELECT pg_advisory_xact_lock(hashtext(:key))', key='raw:' + key)
        old = self.one(f'SELECT * FROM raw_{table} WHERE request_key=:key', key=key)
        require(not old or (old['actor_id'] == uid and old['digest'] == digest),
                'This submission was already used. Refresh to check the recorded quantities.')
        return old, dict(request_key=key, digest=digest, actor_id=uid, origin_actor_id=uid)


def receive(here, envelope, signature):
    from .documents import apply
    w = Local(here)
    require(isinstance(signature, str) and compare_digest(w.local.sign(envelope), signature)
            and envelope['protocol'] == 'raw-v1', 'Invalid material transfer signature.')
    pair = w.pair(True)
    rid = number(envelope['request_id'])
    stream = f"{pair['life']}:raw:{rid}"
    require(envelope['source_instance'] == pair[w.other] and envelope['destination_instance'] == pair[here]
            and envelope['source'] == w.other and envelope['destination'] == here
            and envelope['stream'] == stream and type(envelope['revision']) is int,
            'Invalid material transfer destination or stream.')
    w.sql('SELECT pg_advisory_xact_lock(hashtext(:stream))', stream=stream)
    digest = sha256(w.local.canonical(envelope)).hexdigest()
    event_id = str(UUID(envelope['event_id']))
    old = w.one('SELECT payload_sha256 FROM intercompany_inbox WHERE event_id=:e', e=event_id)
    if old:
        require(old['payload_sha256'] == digest, 'Changed transfer event.')
        w.db.rollback()
        return dict(status='duplicate', event_id=event_id)
    last = w.sql('SELECT max(revision) FROM intercompany_inbox WHERE source_instance=:s AND stream=:k',
                 s=pair[w.other], k=stream).scalar() or 0
    require(envelope['revision'] == last + 1, 'Waiting for a preceding material update.')
    apply(w, pair, rid, envelope['body'])
    w.db.add(w.model.IntercompanyInbox(source_instance=pair[w.other], event_id=event_id,
             stream=stream, revision=envelope['revision'], payload_sha256=digest))
    w.db.commit()
    return dict(status='delivered', event_id=event_id)
