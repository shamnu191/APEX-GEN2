"""Versioned access updates on the existing signed intercompany outbox/inbox.

Local permission changes and the inbox receipt commit together. A source-side
revision fence denies stale Life capabilities until the acknowledgement returns.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import hmac
from importlib import import_module
import json
from uuid import UUID, uuid5

from flask import current_app, has_request_context
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert

from apex_runtime.shipment_exchange import _modules, _paired

PROTOCOL = 'access-v1'


def enqueue(session, payload, *, identity_id, operation_key):
    here, package, db, models, integration = _modules()
    workspace, destination, instance, peer = _paired(session)
    if here != 'healthcare' or destination != 'life':
        raise ValueError('User access updates originate in the shared User Access screen.')
    identity_id = int(identity_id)
    if identity_id <= 0:
        raise ValueError('A permanent shared User ID is required.')
    operation_key = str(UUID(str(operation_key)))
    clean = json.loads(integration.canonical(payload))
    event_id = str(uuid5(UUID(instance), 'access:' + str(identity_id) + ':' + operation_key))
    session.execute(text('select pg_advisory_xact_lock(hashtext(:key))'), {'key': 'access-operation:' + event_id})
    existing = session.scalar(select(models.IntercompanyOutbox).where(models.IntercompanyOutbox.event_id == event_id))
    if existing:
        if existing.payload.get('protocol') != PROTOCOL or existing.payload.get('payload') != clean:
            raise ValueError('This access operation identity was already used for another change.')
        return existing
    stream = instance + ':access:' + str(identity_id)
    revision = session.execute(insert(models.IntercompanyStream.__table__).values(key=stream, revision=1)
        .on_conflict_do_update(index_elements=['key'], set_={'revision': models.IntercompanyStream.revision + 1})
        .returning(models.IntercompanyStream.revision)).scalar_one()
    envelope = {'schema': 2, 'protocol': PROTOCOL, 'source': here, 'source_instance': instance,
        'destination': destination, 'destination_instance': peer, 'event_id': event_id,
        'stream': stream, 'revision': int(revision), 'aggregate': str(identity_id),
        'operation': 'access.update', 'payload': clean}
    row = models.IntercompanyOutbox(event_id=event_id, stream=stream, revision=revision,
        destination=destination, payload=envelope, signature=integration.sign(envelope))
    session.add(row); session.flush()
    return row


def apply(envelope, signature):
    workspace, package, db, models, integration = _modules()
    session = db.session()
    if (workspace != 'life' or not isinstance(envelope, dict) or not isinstance(signature, str)
            or not hmac.compare_digest(integration.sign(envelope), signature)):
        raise ValueError('The access update signature or destination is invalid.')
    here, other, instance, peer = _paired(session)
    if (envelope.get('schema') != 2 or envelope.get('protocol') != PROTOCOL
            or envelope.get('operation') != 'access.update' or envelope.get('source') != 'healthcare'
            or envelope.get('destination') != 'life' or envelope.get('source_instance') != peer
            or envelope.get('destination_instance') != instance or not isinstance(envelope.get('payload'), dict)):
        raise ValueError('The access update does not match the authorized database pairing.')
    identity_id = envelope.get('aggregate')
    if (not isinstance(identity_id, str) or not identity_id.isdecimal() or int(identity_id) <= 0
            or envelope.get('stream') != peer + ':access:' + identity_id
            or type(envelope.get('revision')) is not int or envelope['revision'] <= 0):
        raise ValueError('The access update has an invalid user stream or revision.')
    try:
        if str(UUID(envelope['event_id'])) != envelope['event_id']:
            raise ValueError()
    except (KeyError, TypeError, ValueError, AttributeError):
        raise ValueError('The access operation identity is invalid.') from None
    session.info['integration_suppress'] = True
    session.execute(text('select pg_advisory_xact_lock(hashtext(:key))'), {'key': envelope['stream']})
    digest = sha256(integration.canonical(envelope)).hexdigest()
    previous = session.scalar(select(models.IntercompanyInbox).where(models.IntercompanyInbox.event_id == envelope['event_id']))
    if previous:
        if previous.payload_sha256 != digest:
            raise ValueError('The repeated access operation differs from the original.')
        result = previous.result_payload
        session.rollback()
        return {'status': 'duplicate', 'event_id': envelope['event_id'], 'result': result}
    latest = session.scalar(select(func.max(models.IntercompanyInbox.revision)).where(
        models.IntercompanyInbox.source_instance == peer, models.IntercompanyInbox.stream == envelope['stream'])) or 0
    if envelope['revision'] != latest + 1:
        raise ValueError('An earlier access update must be acknowledged first.')
    from apex_runtime.user_access import apply_life_command
    try:
        with session.begin_nested():
            result = apply_life_command(envelope['payload'], identity_id=int(identity_id),
                event_id=envelope['event_id'], source_instance=peer)
            result = {'ok': True, **result}
    except (ValueError, PermissionError) as exc:
        result = {'ok': False, 'error': str(exc)[:2000],
            'status': getattr(exc, 'status_code', 403 if isinstance(exc, PermissionError) else 409)}
    result = json.loads(integration.canonical(result))
    session.add(models.IntercompanyInbox(source_instance=peer, event_id=envelope['event_id'],
        stream=envelope['stream'], revision=envelope['revision'], payload_sha256=digest, result_payload=result))
    session.commit()
    return {'status': 'delivered', 'event_id': envelope['event_id'], 'result': result}


def _deliver_one(event_id, *, fail_after_apply=False):
    workspace, package, db, models, integration = _modules()
    if workspace != 'healthcare':
        raise ValueError('The shared identity database owns outgoing access changes.')
    session = db.session()
    row = session.scalar(select(models.IntercompanyOutbox).where(models.IntercompanyOutbox.event_id == str(event_id))
        .with_for_update(skip_locked=True))
    if row is None:
        session.rollback(); return {'pending': True, 'event_id': str(event_id), 'result': None}
    if row.payload.get('protocol') != PROTOCOL:
        raise ValueError('This operation is not a workspace access update.')
    if row.acknowledged_at:
        result = row.result_payload
        session.rollback(); return {'pending': False, 'event_id': row.event_id, 'result': result}
    try:
        remote = import_module(package + '.federation.transport').remote_call
        value = remote('events', {'envelope': row.payload, 'signature': row.signature})
        if (value.get('event_id') != row.event_id or value.get('status') not in {'delivered', 'duplicate'}
                or not isinstance(value.get('result'), dict)):
            raise RuntimeError('Sierra Life did not return an authenticated access acknowledgement.')
        if fail_after_apply:
            raise RuntimeError('Simulated acknowledgement loss after destination commit.')
        from apex_runtime.user_access import apply_life_ack
        with session.begin_nested():
            apply_life_ack(row, value['result'])
        row.result_payload = value['result']; row.attempts += 1
        row.acknowledged_at = import_module(package + '.core.timezone').utcnow(); row.last_error = None
        session.commit()
        return {'pending': False, 'event_id': str(event_id), 'result': value['result']}
    except Exception as exc:
        session.rollback()
        row = session.scalar(select(models.IntercompanyOutbox).where(models.IntercompanyOutbox.event_id == str(event_id)).with_for_update())
        if row and not row.acknowledged_at:
            row.attempts += 1
            row.last_error = str(exc)[:400] if isinstance(exc, (ValueError, RuntimeError)) else 'Access synchronization is pending; retry the same operation.'
            session.commit()
        current_app.logger.warning('Access synchronization pending: event=%s error_type=%s', event_id, type(exc).__name__)
        return {'pending': True, 'event_id': str(event_id), 'result': None,
            'error': 'Sierra Life access synchronization is pending. Retry when its connection is available.'}


def deliver_event(event_id, *, fail_after_apply=False):
    application = current_app._get_current_object()
    def run():
        with application.app_context():
            workspace, package, db, models, integration = _modules()
            row = db.session.scalar(select(models.IntercompanyOutbox).where(models.IntercompanyOutbox.event_id == str(event_id)))
            if row is None:
                raise ValueError('The access operation was not found.')
            identifiers = list(db.session.scalars(select(models.IntercompanyOutbox.event_id).where(
                models.IntercompanyOutbox.stream == row.stream,
                models.IntercompanyOutbox.revision <= row.revision,
                models.IntercompanyOutbox.acknowledged_at.is_(None)).order_by(models.IntercompanyOutbox.revision).limit(25)))
            db.session.remove()
            for identifier in identifiers:
                result = _deliver_one(identifier, fail_after_apply=bool(fail_after_apply and identifier == str(event_id)))
                db.session.remove()
                if result['pending'] or identifier == str(event_id):
                    return result
            return _deliver_one(str(event_id), fail_after_apply=fail_after_apply)
    if has_request_context():
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(run).result()
    return run()
