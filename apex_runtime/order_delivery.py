"""Bounded order workers. Keep delivery state apart from the signed payload.

A rejected revision blocks its own stream, never all customers. Explicit
administrator retry consults the same live ownership and signature checks.
"""
from datetime import timedelta
from sqlalchemy import exists, func, or_, select

from flask import current_app


class OwnershipReview(ValueError):
    """The source cannot prove that this revision belongs to the customer."""


def pending(model, limit, manual):
    outbox = model.__table__
    row = outbox.c
    eligible = [row.acknowledged_at.is_(None)]
    if not manual:
        blocked = outbox.alias('waiting')
        earlier = blocked.c
        eligible.extend((
            row.review_required.is_(False),
            or_(row.retry_after.is_(None), row.retry_after <= func.now()),
            # Catalog snapshots have an independent, signed revision fence
            # per item. An old failed page must never block a fresher page.
            or_(row.payload['protocol'].astext == 'catalog-v1', ~exists(select(1).where(
                earlier.stream == row.stream, earlier.revision < row.revision,
                earlier.acknowledged_at.is_(None),
                # Let an attempted predecessor be selected by the pending
                # delivery index before any newer unattempted revisions.
                or_(earlier.attempts > 0, earlier.review_required.is_(True),
                    earlier.retry_after > func.now())
            ).correlate(outbox)))
        ))
    return (select(row.id, row.event_id, row.payload['protocol'].astext.label('protocol'))
            .where(*eligible).order_by(*([row.id] if manual else [row.attempts, row.id])).limit(limit))


def ready(source, model, row, now, manual):
    """Recheck after SKIP LOCKED. Never attempt N+1 while N is unacknowledged."""
    if row.acknowledged_at or (not manual and (
            row.review_required or (row.retry_after and row.retry_after > now))):
        return False
    if (row.payload or {}).get('protocol') == 'catalog-v1':
        return True
    return row.revision == 1 or source.scalar(select(model.id).where(
        model.stream == row.stream, model.revision < row.revision,
        model.acknowledged_at.is_(None)).limit(1)) is None


def retry_time(attempts, now):
    # First acknowledgement loss can be retried immediately. Subsequent
    # transient failures use the same bounded backoff for all protocols.
    if attempts <= 1:
        return None
    return now + timedelta(seconds=min(1800, 5 * (2 ** min(attempts, 9))))


def failed(row, error, now):
    """Do not spin on permanent denials. Transport outages keep automatic retry."""
    message = str(error) if isinstance(error, (ValueError, RuntimeError)) else (
        type(error).__name__ + ': destination transaction rolled back. Inspect local server logs.')
    permanent = (isinstance(error, OwnershipReview)
                 or message.startswith('Life cannot create Healthcare orders or business master records.')
                 or getattr(error, 'status', None) in (401, 403, 413, 422)
                 or (getattr(error, 'status', None) == 400 and row.attempts >= 3
                     and 'has not yet arrived' not in message and 'Earlier stream revision' not in message))
    row.review_required = permanent
    if permanent:
        row.last_error = ('Review required. Automatic retry paused. ' + message)[:400]
        row.retry_after = None
    else:
        row.retry_after = retry_time(row.attempts, now)
        row.last_error = message[:400]
    current_app.logger.warning('Intercompany delivery pending event=%s attempt=%s review=%s error=%s',
                               row.event_id, row.attempts, permanent, type(error).__name__)


def deliver(local, limit, manual, fail_after_apply, results):
    """Deliver committed stream heads without holding a source session over I/O.

    retry_after acts as a short, durable claim. attempts fences a late response
    if a process stalls beyond its lease or an administrator starts a manual
    retry. The receiving stream's revision lock and signed inbox protect the
    destination even when an acknowledgement is lost.
    """
    from importlib import import_module
    source_name = local.target()
    model = local.IntercompanyOutbox
    packet = local.__package__
    transport = import_module(packet.rsplit('.', 1)[0] + '.federation.transport')
    try:
        with local.new_session(source_name) as source:
            events = list(source.execute(pending(model, limit, manual)))
    except Exception:
        current_app.logger.exception('Intercompany source queue unavailable: %s', source_name)
        results['failed'] += 1
        return
    from .background import draining
    for identifier, event_id, protocol in events:
        if draining.is_set():
            break
        handler = None
        with local.new_session(source_name) as source:
            row = source.scalar(select(model).where(model.id == identifier)
                                .with_for_update(skip_locked=True))
            now = local.utcnow()
            if row is None or not ready(source, model, row, now, manual):
                continue
            if protocol in ('access-v1', 'shipment-v1'):
                # Dedicated exchanges retain their own result and ack logic.
                # Reserve only the due time, they record their own attempts.
                handler = import_module('apex_runtime.' + protocol.split('-')[0] + '_exchange')
            else:
                row.attempts += 1
                try:
                    payload = {'envelope': row.payload, 'signature': row.signature}
                    if source_name == 'life' and protocol is None:
                        payload = import_module(packet + '.return_orders').delivery_packet(source, row)
                    elif (source_name == 'healthcare' and protocol == 'flow-v1'
                          and row.payload.get('body', {}).get('kind') == 'delivery_request'):
                        from SIERRA_HEALTHCARE.app.modules.procurement.factory_delivery_repair import delivery_packet
                        payload = delivery_packet(source, row)
                except Exception as error:
                    failed(row, error, now)
                    source.commit()
                    results['failed'] += 1
                    continue
            row.retry_after = now + timedelta(seconds=90)
            claim = row.attempts
            signature = row.signature
            source.commit()
        if handler:
            result = handler.deliver_event(event_id, fail_after_apply=fail_after_apply)
            results['failed' if result['pending'] else 'delivered'] += 1
            continue
        failure = None
        try:
            acknowledgement = transport.remote_call('events', payload)
            if (acknowledgement.get('event_id') != event_id
                    or acknowledgement.get('status') not in {'delivered', 'duplicate'}):
                raise ValueError('Invalid delivery acknowledgement; retry is required.')
            if fail_after_apply:
                raise RuntimeError('Simulated lost acknowledgement after destination commit.')
        except Exception as error:
            failure = error
        with local.new_session(source_name) as source:
            row = source.scalar(select(model).where(model.id == identifier).with_for_update())
            if (row is None or row.acknowledged_at or row.attempts != claim or
                    row.event_id != event_id or row.signature != signature):
                continue
            if failure is None:
                row.acknowledged_at = local.utcnow()
                row.retry_after = row.last_error = None
                row.review_required = False
                results['delivered'] += 1
            else:
                failed(row, failure, local.utcnow())
                if (source_name == 'healthcare' and
                        (row.payload or {}).get('body', {}).get('kind') == 'delivery_request_reconcile'):
                    from SIERRA_HEALTHCARE.app.modules.procurement.factory_delivery import FactoryDeliveryRequest
                    original = source.scalar(select(FactoryDeliveryRequest).where(
                        FactoryDeliveryRequest.recovery_event_id == row.id))
                    if original:
                        original.recovery_note = 'Original Dispatch Request reconciliation requires review: ' + str(failure)[:220]
                results['failed'] += 1
            source.commit()
