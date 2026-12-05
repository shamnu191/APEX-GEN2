"""Bounded Saudi-date catch-up through the existing Healthcare scheduler."""
from __future__ import annotations

import logging

from sqlalchemy import func, select, text

from apex_runtime.business_dates import today
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from .models import DeliveryRequest, DeliveryRequestOffer
from .schedule_lifecycle import expire_request

LOG = logging.getLogger(__name__)


def run(app, *, now=None, limit=100):
    """One atomic request at a time; a failed candidate does not block catch-up."""
    limit = max(1, min(500, int(limit)))
    now = now or utcnow()
    with app.app_context():
        result = {'review': 0, 'unchanged': 0, 'needs_review': []}
        try:
            if db.session.scalar(text('SELECT workspace FROM public.apex_database_identity WHERE id=1')) != 'healthcare':
                raise RuntimeError('Delivery Request expiry requires the Healthcare database.')
            day = today(now)
            cursor = int(app.extensions.get('drq_overdue_cursor_0270', 0))
            candidates = list(db.session.execute(select(DeliveryRequestOffer.id, DeliveryRequest.id)
                .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id)
                .where(DeliveryRequestOffer.status.in_(('ACCEPTED', 'CONVERTED_TO_BOOKING')),
                    DeliveryRequestOffer.confirmed_delivery_to < day,
                    DeliveryRequestOffer.id > cursor,
                    DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle,
                    DeliveryRequest.status == 'ACCEPTED')
                .order_by(DeliveryRequestOffer.id).limit(limit)))
            db.session.rollback()
            for offer_id, request_id in candidates:
                try:
                    if not db.session.scalar(select(func.pg_try_advisory_xact_lock(270021, int(request_id) % 2147483647))):
                        db.session.rollback()
                        continue
                    row = expire_request(int(request_id), day=day, now=now)
                    if row is None:
                        db.session.rollback()
                        result['unchanged'] += 1
                    else:
                        db.session.commit()
                        result['review'] += 1
                except ValueError:
                    db.session.rollback()
                    result['needs_review'].append(str(request_id))
                except Exception:
                    db.session.rollback()
                    raise
            app.extensions['drq_overdue_cursor_0270'] = int(candidates[-1][0]) if len(candidates) == limit else 0
            app.extensions['drq_overdue_backlog_0270'] = len(candidates) == limit
            if result['needs_review']:
                LOG.warning('Delivery Request overdue release requires review for IDs: %s', ', '.join(result['needs_review']))
            return result
        finally:
            db.session.remove()
