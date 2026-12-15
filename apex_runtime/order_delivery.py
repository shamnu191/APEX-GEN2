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
                earlier.attempts > 0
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
        # Allow an immediate retry after the first lost acknowledgement.
        delay = min(1800, 5 * (2 ** min(row.attempts, 9)))
        row.retry_after = None if row.attempts == 1 else now + timedelta(seconds=delay)
        row.last_error = message[:400]
    current_app.logger.warning('Intercompany delivery pending event=%s attempt=%s review=%s error=%s',
                               row.event_id, row.attempts, permanent, type(error).__name__)
