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
            from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
            stock_cursor=app.extensions.get('stock_reconcile_cursor_0232',0)
            stock_repaired=lifecycle.reconcile_batch(limit=limit,after_id=stock_cursor)
            from SIERRA_HEALTHCARE.app.modules.asn_booking.lifecycle import reconcile_batch
            cursor=app.extensions.get('asn_reconcile_cursor_0229',0)
            repaired=reconcile_batch(limit=limit,after_id=cursor)
            db.session.commit()
            app.extensions['asn_reconcile_cursor_0229']=repaired['next_id']
            app.extensions['stock_reconcile_cursor_0232']=stock_repaired['next_id']
            if stock_repaired['needs_review']:
                _LOG.warning('Healthcare stock lifecycle requires review for transfer IDs: %s', ', '.join(stock_repaired['needs_review']))
            if repaired['needs_review']:
                _LOG.warning('ASN reconciliation requires review for canonical header IDs: %s', ', '.join(repaired['needs_review']))
            from SIERRA_HEALTHCARE.app.modules.asn_booking.overdue import run as close_overdue
            close_overdue(app,now=now,limit=limit)
            from SIERRA_HEALTHCARE.app.modules.delivery_requests.overdue import run as close_overdue_requests
            close_overdue_requests(app,now=now,limit=limit)
            from .notification_state import reconcile_pending_batch
            reconcile_pending_batch(workspace='healthcare', source_limit=limit, user_limit=1, include_dates=True)
            return count
        except Exception:
            db.session.rollback()
            raise
        finally:
            db.session.remove()


def run_life_stock_cycle(app, *, limit=100):
    """Equivalent existing Life bookings; independent session, identity and lock."""
    with app.app_context():
        from sqlalchemy import select, func, text
        from SIERRA_LIFE.app.extensions import db
        from SIERRA_LIFE.app.modules.operations.stock_lifecycle import lifecycle
        try:
            identity=db.session.scalar(text('SELECT workspace FROM public.apex_database_identity WHERE id=1'))
            if identity!='life':raise RuntimeError('Life stock maintenance requires its identified database.')
            if not db.session.scalar(select(func.pg_try_advisory_xact_lock(232012))):
                db.session.rollback();return None
            result=lifecycle.reconcile_batch(limit=limit,after_id=app.extensions.get('stock_reconcile_cursor_0232',0))
            from SIERRA_LIFE.app.modules.flow.material_refresh import drain_pending
            result['material_pools_refreshed'] = len(drain_pending(limit=min(limit, 10)))
            db.session.commit()
            app.extensions['stock_reconcile_cursor_0232']=result['next_id']
            if result['needs_review']:
                _LOG.warning('Life stock lifecycle requires review for transfer IDs: %s', ', '.join(result['needs_review']))
            from .notification_state import reconcile_pending_batch
            reconcile_pending_batch(workspace='life', source_limit=limit, user_limit=1, include_dates=True)
            return result
        except Exception:
            db.session.rollback();raise
        finally:db.session.remove()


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
            from .traffic_control import background_slot
            deferred = False
            try:
                with background_slot(app) as admitted:
                    check=app.extensions.get("apex_schema_check")
                    if admitted and (check is None or check.verified()):
                        run_cycle(app)
                    else:
                        deferred = True
            except Exception as error:
                # Never log connection strings or SQL parameter values.
                _LOG.warning('Healthcare response maintenance deferred (%s); will retry.', type(error).__name__)
            life = application.applications.get('life') if hasattr(application, 'applications') else None
            if life is not None and not life.config.get('TESTING'):
                try:
                    with background_slot(life) as admitted:
                        check=life.extensions.get("apex_schema_check")
                        if admitted and (check is None or check.verified()):
                            run_life_stock_cycle(life)
                        else:
                            deferred = True
                except Exception as error:
                    _LOG.warning('Life stock maintenance deferred (%s); will retry.', type(error).__name__)
            from apex_runtime.business_dates import seconds_to_midnight
            backlog = app.extensions.get('asn_overdue_backlog_0235') or app.extensions.get('drq_overdue_backlog_0270')
            stop.wait(min(3 if deferred else (1 if backlog else interval),seconds_to_midnight()))
    thread = threading.Thread(target=work, name='apex-healthcare-response-expiry', daemon=True)
    app.extensions['response_maintenance_0216'] = {'thread': thread, 'stop': stop}
    thread.start()
