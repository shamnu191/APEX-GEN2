"""0329 process-local workload admission; no new database or external service.

Background jobs share one slot across the paired workspaces. This prevents
opposing signed delivery workers and maintenance/projection jobs from all
competing for the small web connection pools. The existing durable queues,
PostgreSQL locks, transaction validation and retry semantics remain unchanged.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from threading import BoundedSemaphore, Lock
from time import monotonic
import logging
import os

LOG = logging.getLogger(__name__)
_background = Lock()
background_metrics = ContextVar("apex_background_metrics", default=None)


@contextmanager
def background_slot(app):
    """Do not queue a background job behind another job or a full pool."""
    if not _background.acquire(blocking=False):
        yield False
        return
    start = monotonic()
    metrics = {'queries':0, 'sql':0.0, 'pool':0.0, 'acquisitions':0}
    token = background_metrics.set(metrics)
    try:
        checks = app.extensions.get('apex_paired_schema_checks')
        if checks is None:
            check = app.extensions.get('apex_schema_check')
            checks = (check,) if check is not None else ()
        # At least one normal pool connection remains available before starting
        # a job. A single job may legitimately use both independent databases.
        available = all(c.engine.pool.checkedout() < c.engine.pool.size() for c in checks)
        from .background import draining
        yield available and not draining.is_set()
    finally:
        background_metrics.reset(token)
        _background.release()
        elapsed = monotonic() - start
        if elapsed >= 2:
            LOG.warning('apex_background job_ms=%d workspace=%s queries=%d sql_ms=%d pool_ms=%d acquisitions=%d',
                        round(elapsed*1000), app.config.get('APPLICATION_WORKSPACE','unknown'),
                        metrics['queries'],round(metrics['sql']*1000),round(metrics['pool']*1000),metrics['acquisitions'])


# Endpoint identities, not untrusted URL text. These optional reads and long
# reports must not consume all four Gunicorn threads while normal pages wait.
OPTIONAL = frozenset({
    'home.widget_data', 'home.widget_details',
    'notifications.count_api', 'notifications.feed_api', 'notifications.action_records_api',
    'browser_cache.business_revisions',
})

def workload(endpoint, method):
    if not endpoint or endpoint in {'static', 'versioned_static'}:
        return None
    if endpoint in OPTIONAL and method == 'GET':
        return 'optional'
    action = endpoint.rsplit('.', 1)[-1]
    if method == 'GET' and ('template' in action or action in {'excel_workspace','upload','upload_inventory','upload_items','upload_locations'}):
        return None
    # Include both legacy .xlsx and newer .csv routes by their real endpoint.
    if (action.startswith(('export_', 'download_', 'report_', 'analytics_'))
            or action.endswith(('_excel', '_csv', '_export', '_workbook'))
            or action in {'export', 'export_excel', 'export_csv', 'widget_excel', 'analytics_excel'}):
        return 'heavy'
    # Do not throttle ordinary navigation to upload screens. Only submitted
    # import/report work is classified; existing POST transaction semantics stay.
    if method == 'POST' and (endpoint in {'independent.integration_retry','invoices.excel_preview','invoices.excel_save'} or 'import' in endpoint or action.startswith(('upload_', 'confirm_upload'))
                            or action in {'upload','import_preview','validate_upload'}):
        return 'heavy'
    return None


class Admission:
    def __init__(self, threads=4):
        self.threads = max(1, int(threads))
        # On the standard 4-thread deployment, at most one optional read and
        # one heavy request execute per worker. Normal navigation is unthrottled.
        # Smaller deployments share a single nonessential slot.
        self.heavy = BoundedSemaphore(1)
        self.nonessential = BoundedSemaphore(max(1, self.threads - 2))

    def acquire(self, kind):
        if kind is None or self.threads == 1:
            return None, True
        if not self.nonessential.acquire(blocking=False):
            return None, False
        if kind == 'heavy' and not self.heavy.acquire(blocking=False):
            self.nonessential.release()
            return None, False
        def release():
            if kind == 'heavy':
                self.heavy.release()
            self.nonessential.release()
        return release, True


def install(combined):
    from flask import request, jsonify, make_response
    try:
        threads = int(os.getenv('GUNICORN_THREADS') or os.getenv('WEB_THREADS') or '4')
    except ValueError:
        threads = 4
    admission = Admission(threads)
    checks = tuple(app.extensions['apex_schema_check'] for app in combined.applications.values())
    for app in combined.applications.values():
        app.extensions['apex_paired_schema_checks'] = checks
        def admit():
            # Signed in-process messages and CLI operations use their existing
            # authorization and durable retry logic, not the public HTTP gate.
            if not request.environ.get('apex.http') or request.environ.get('apex.internal_transport'):
                return None
            if request.environ.get('apex.document_executor') and request.blueprint=='documents':
                # The ASGI adapter has already taken a dedicated document slot.
                return None
            kind = workload(request.endpoint, request.method)
            release, ok = admission.acquire(kind)
            if ok:
                if release:
                    request.environ['apex.http']['admission_release'] = release
                return None
            LOG.info('apex_admission deferred=%s endpoint=%s', kind, request.endpoint)
            message = 'The server is busy with another report or background read. Please retry this request shortly.'
            if request.is_json or request.headers.get('Accept','').find('application/json') >= 0 or request.headers.get('X-Requested-With'):
                response = jsonify(ok=False, error=message, message=message)
            else:
                response = make_response(message)
            response.status_code = 503
            response.headers['Retry-After'] = '1'
            response.headers['X-APEX-Admission'] = kind
            response.headers['Cache-Control'] = 'private, no-store'
            if request.method != 'GET' or kind == 'heavy':
                response.headers['X-APEX-Retry'] = 'never'
            response.headers['X-ERP-Download-Error'] = message
            return response
        from sqlalchemy.exc import TimeoutError as PoolTimeout
        def pool_busy(_error, owner=app):
            owner.extensions['sqlalchemy'].session.rollback()
            message = ('The database connection pool is busy. Retry the read shortly.' if request.method == 'GET'
                       else 'The database connection pool is busy. Check the saved transaction status before repeating a confirmation.')
            if request.is_json or 'application/json' in request.headers.get('Accept',''):
                response = jsonify(ok=False, error=message, message=message)
            else:
                response = make_response(message)
            response.status_code = 503
            response.headers['Retry-After'] = '1'
            response.headers['Cache-Control'] = 'private, no-store'
            if request.method != 'GET':
                response.headers['X-APEX-Retry'] = 'never'
            return response
        app.register_error_handler(PoolTimeout, pool_busy)
        hooks = app.before_request_funcs.setdefault(None, [])
        # Admission happens before a database checkout, not after a queued
        # request has already consumed its scarce connection.
        hooks.insert(1 if hooks and hooks[0].__name__=='start_request_timing' else 0, admit)
