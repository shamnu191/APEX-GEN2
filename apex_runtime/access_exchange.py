"""Versioned access updates on the existing signed intercompany outbox/inbox.

Local permission changes and the inbox receipt commit together. A source-side
revision fence denies stale Life capabilities until the acknowledgement returns.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from hashlib import sha256
import hmac
from importlib import import_module
import json
from threading import Lock
from uuid import UUID, uuid5

from flask import current_app, has_request_context
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert

from apex_runtime.shipment_exchange import _modules

PROTOCOL = 'access-v1'
_REQUEST_DELIVERY_LOCK = Lock()
_REQUEST_DELIVERY_LIMIT = 2
_REQUEST_WAIT_SECONDS = 2.0


def enqueue(session, payload, *, identity_id, operation_key):
    here, package, db, models, integration = _modules()
    from apex_runtime.user_access import _access_pair
    workspace, destination, instance, peer = _access_pair(session)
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
    from apex_runtime.user_access import _access_pair
    here, other, instance, peer = _access_pair(session)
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
    event_id = str(event_id)
    session = db.session()
    from apex_runtime.user_access import AccessError, _sync_error
    now = import_module(package + '.core.timezone').utcnow

    # The envelope is immutable. Concurrent deliveries are safe: the destination
    # serializes the identity stream and returns the durable inbox receipt. Never
    # hold a source DB connection or row lock while Life calls back to Healthcare.
    row = session.scalar(select(models.IntercompanyOutbox).where(models.IntercompanyOutbox.event_id == event_id))
    if row is None:
        session.rollback()
        return {'pending': True, 'event_id': event_id, 'result': None,
                'error': 'The saved access operation is missing; review the access outbox.'}
    if row.payload.get('protocol') != PROTOCOL:
        session.rollback()
        raise AccessError('This operation is not a workspace access update.', 409)
    if row.acknowledged_at:
        result = row.result_payload
        session.rollback()
        return {'pending': False, 'event_id': event_id, 'result': result}
    envelope = json.loads(integration.canonical(row.payload))
    signature = row.signature
    identity_id = int(envelope['aggregate'])
    # A repair never retargets an immutable saved event. In particular an event
    # for a previously paired database must not be sent to the replacement.
    from apex_runtime.user_access import _access_pair
    pairing_error = None
    try:
        here, other, instance, peer = _access_pair(session)
        if (envelope.get('source') != here or envelope.get('destination') != other
                or envelope.get('source_instance') != instance
                or envelope.get('destination_instance') != peer):
            raise AccessError('The saved access event belongs to a different database pairing. '
                'Its original identities were preserved. Review the event and the approved pairing; '
                'automatic retargeting is blocked.', 409)
    except Exception as exc:
        pairing_error = exc
    session.rollback()
    db.session.remove()
    try:
        if pairing_error is not None:
            raise pairing_error
        remote = import_module(package + '.federation.transport').remote_call
        value = remote('events', {'envelope': envelope, 'signature': signature})
        if (not isinstance(value, dict) or value.get('event_id') != event_id
                or value.get('status') not in {'delivered', 'duplicate'}
                or not isinstance(value.get('result'), dict)
                or type(value['result'].get('ok')) is not bool):
            raise AccessError('Sierra Life did not return a valid signed access acknowledgement. Retry the original operation.', 409)
        if fail_after_apply:
            raise AccessError('Sierra Life may have applied the change, but its acknowledgement was interrupted. Retry the same operation.', 409)
        session = db.session()
        # Match the lock order of the central editor. A concurrent delivery may
        # have acknowledged this same event while the signed call was running.
        core = import_module(package + '.core.models')
        session.scalar(select(core.User.id).where(core.User.id == identity_id).with_for_update())
        row = session.scalar(select(models.IntercompanyOutbox).where(models.IntercompanyOutbox.event_id == event_id)
            .with_for_update().execution_options(populate_existing=True))
        if row is None:
            raise AccessError('The original access operation disappeared before acknowledgement. Review the access outbox.', 409)
        if row.acknowledged_at:
            result = row.result_payload
            session.rollback()
            return {'pending': False, 'event_id': event_id, 'result': result}
        if row.payload != envelope or row.signature != signature:
            raise AccessError('The original access operation changed unexpectedly. Review the access outbox.', 409)
        from apex_runtime.user_access import apply_life_ack
        # Both the local revision fence and outbox acknowledgement commit in
        # the same transaction. An interrupted commit is safe to replay.
        apply_life_ack(row, value['result'])
        row.retry_after = None
        row.result_payload = value['result']; row.attempts += 1
        row.acknowledged_at = now(); row.last_error = None if value['result']['ok'] else str(value['result'].get('error') or 'Life rejected this access change.')[:400]
        session.commit()
        return {'pending': False, 'event_id': event_id, 'result': value['result']}
    except Exception as exc:
        message = _sync_error(exc)
        current_app.logger.warning('Access synchronization pending: event=%s error_type=%s', event_id, type(exc).__name__)
        # Even recording an error can fail (e.g. connection outage). The already
        # committed pending event remains recoverable; never replace its ID or
        # report the central save as rolled back.
        try:
            db.session.rollback()
            db.session.remove()
            session = db.session()
            row = session.scalar(select(models.IntercompanyOutbox).where(models.IntercompanyOutbox.event_id == event_id)
                .with_for_update().execution_options(populate_existing=True))
            if row and row.acknowledged_at:
                result = row.result_payload
                session.rollback()
                return {'pending': False, 'event_id': event_id, 'result': result}
            if row:
                from .order_delivery import retry_time
                row.attempts += 1
                row.retry_after = retry_time(row.attempts, now())
                row.last_error = message[:400]
                session.commit()
            else:
                session.rollback()
        except Exception as record_error:
            current_app.logger.warning('Access delivery error could not be recorded: event=%s error_type=%s', event_id, type(record_error).__name__)
            db.session.rollback()
        finally:
            db.session.remove()
        return {'pending': True, 'event_id': event_id, 'result': None, 'error': message}



def _request_delivery(application, event_id, run):
    """At most two in-flight request deliveries, with no unbounded task queue.

    The durable PostgreSQL outbox is the queue. This helper only gives a fast
    acknowledgement a short opportunity to complete during Save Access. Slow
    work continues independently; the existing worker and original-operation
    retry also recover it after process restarts.
    """
    with _REQUEST_DELIVERY_LOCK:
        state = application.extensions.get('apex_access_delivery')
        if state is None:
            state = {'lock': Lock(), 'futures': {},
                'executor': ThreadPoolExecutor(max_workers=_REQUEST_DELIVERY_LIMIT,
                    thread_name_prefix='apex-access')}
            application.extensions['apex_access_delivery'] = state
    created = False
    with state['lock']:
        future = state['futures'].get(event_id)
        if future is None:
            if len(state['futures']) >= _REQUEST_DELIVERY_LIMIT:
                return {'pending': True, 'event_id': event_id, 'result': None,
                    'error': 'The access update is saved and waiting for synchronization capacity. '
                        'Use Retry Saved Access to check the original operation.'}
            future = state['executor'].submit(run)
            state['futures'][event_id] = future
            created = True
    def finished(completed):
        with state['lock']:
            if state['futures'].get(event_id) is completed:
                state['futures'].pop(event_id, None)
    if created:
        future.add_done_callback(finished)
    try:
        return future.result(timeout=_REQUEST_WAIT_SECONDS)
    except FutureTimeout:
        return {'pending': True, 'event_id': event_id, 'result': None,
            'error': 'The access update is saved; Sierra Life synchronization is still running. '
                'Use Retry Saved Access to check the same operation.'}


def deliver_event(event_id, *, fail_after_apply=False):
    application = current_app._get_current_object()
    event_id = str(event_id)
    def run():
        with application.app_context():
            workspace, package, db, models, integration = _modules()
            try:
                row = db.session.scalar(select(models.IntercompanyOutbox).where(models.IntercompanyOutbox.event_id == event_id))
                if row is None:
                    raise ValueError('The access operation was not found.')
                identifiers = list(db.session.scalars(select(models.IntercompanyOutbox.event_id).where(
                    models.IntercompanyOutbox.stream == row.stream,
                    models.IntercompanyOutbox.revision <= row.revision,
                    models.IntercompanyOutbox.acknowledged_at.is_(None)).order_by(models.IntercompanyOutbox.revision).limit(25)))
                already_acknowledged = row.acknowledged_at is not None
                db.session.remove()
                for identifier in identifiers:
                    result = _deliver_one(identifier, fail_after_apply=bool(fail_after_apply and identifier == event_id))
                    db.session.remove()
                    if result['pending'] or identifier == event_id:
                        return result
                if identifiers and not already_acknowledged:
                    # Keep every stream revision in order. Do not jump over a
                    # backlog larger than this bounded recovery pass.
                    return {'pending': True, 'event_id': event_id, 'result': None,
                        'error': 'Earlier saved access updates are being recovered in order. '
                            'Retry the same operation to continue the bounded recovery.'}
                return _deliver_one(event_id, fail_after_apply=fail_after_apply)
            finally:
                db.session.remove()
    try:
        if has_request_context():
            return _request_delivery(application, event_id, run)
        return run()
    except Exception as exc:
        from apex_runtime.user_access import _sync_error
        current_app.logger.warning('Access operation could not be delivered: event=%s error_type=%s', event_id, type(exc).__name__)
        return {'pending': True, 'event_id': event_id, 'result': None, 'error': _sync_error(exc)}
