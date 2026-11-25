"""Healthcare response maintenance. Manual physical Holdings are never timed out.

Each process may run a worker; a PostgreSQL transaction advisory lock selects
one worker per database/cycle. Offer services independently lock/recheck request
and offer ownership against concurrent acceptance or rejection.
"""
from __future__ import annotations
import logging
import os
import threading

_LOCK = 216031
_LOG = logging.getLogger(__name__)


def run_cycle(app, *, now=None, limit=100):
    if app.config.get('APEX_WORKSPACE', 'healthcare') not in ('healthcare', 'HEALTHCARE'):
        raise RuntimeError('Response maintenance must target Healthcare.')
    with app.app_context():
        from sqlalchemy import select, func, text
        from SIERRA_HEALTHCARE.app.extensions import db
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.offer_services import expire_delivery_request_offers
        try:
            identity = db.session.execute(text('SELECT workspace FROM public.apex_database_identity WHERE id=1')).scalar_one()
            if identity != 'healthcare':
                raise RuntimeError('Response maintenance requires an identified Healthcare database.')
            if not db.session.scalar(select(func.pg_try_advisory_xact_lock(_LOCK))):
                db.session.rollback()
                return 0
            count = expire_delivery_request_offers(now=now, limit=limit)
            db.session.commit()
            return count
        except Exception:
            db.session.rollback()
            raise
        finally:
            db.session.remove()


def start(application):
    """Start once per process, after forking/launch. No HTTP request is required."""
    app = application.applications['healthcare'] if hasattr(application, 'applications') else application
    if app.config.get('TESTING') or app.extensions.get('response_maintenance_0216'):
        return
    # A short polling interval preserves the established stored three-day cutoff.
    # This changes only processing latency, never the deadline calculation.
    try:
        interval = max(10, min(300, int(os.environ.get('APEX_RESPONSE_MAINTENANCE_SECONDS', '60'))))
    except ValueError:
        interval = 60
    stop = threading.Event()
    def work():
        while not stop.is_set():
            try:
                run_cycle(app)
            except Exception as error:
                # Never log connection strings or SQL parameter values.
                _LOG.warning('Healthcare response maintenance deferred (%s); will retry.', type(error).__name__)
            stop.wait(interval)
    thread = threading.Thread(target=work, name='apex-healthcare-response-expiry', daemon=True)
    app.extensions['response_maintenance_0216'] = {'thread': thread, 'stop': stop}
    thread.start()
