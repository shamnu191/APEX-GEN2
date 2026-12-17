"""Post-commit notifications and bounded recovery for each local signed outbox.

The listener holds no transaction and borrows no web pool connections. Only
durable database rows authorize work. Recovery uses one indexed read on startup,
after reconnect, on a committed signal or deadline, and occasionally for a lost
signal. No request or authentication hook starts or drives a worker.
"""
from contextlib import closing
import threading
from time import monotonic

import psycopg
from sqlalchemy import text

from .traffic_control import background_slot


# The safety probe is independent of reconnect, stalled work and claim deadlines.
IDLE_RECOVERY_SECONDS = 300
ERROR_BACKOFF_CAP_SECONDS = 90
BATCH = 5
# Ignore blocked successors and genuine review items. Catalog snapshots have
# their own signed item revision fence, just as in order_delivery.pending().
_HEAD = """
 SELECT (SELECT coalesce(extract(epoch from o.retry_after - now()), 0)
           FROM intercompany_outbox o
          WHERE o.acknowledged_at IS NULL AND NOT o.review_required
            AND (o.payload->>'protocol'='catalog-v1' OR NOT EXISTS (
                SELECT FROM intercompany_outbox p WHERE p.acknowledged_at IS NULL
                   AND p.stream=o.stream AND p.revision<o.revision))
       ORDER BY o.retry_after NULLS FIRST, o.id LIMIT 1) AS outbox,
"""
_CHECKS = {
    'healthcare': text(_HEAD + """
        EXISTS(SELECT FROM factory_catalog_changes WHERE pending OR signed_refresh) AS catalog,
        EXISTS(SELECT FROM raw_catalog_changes) AS raw,
        EXISTS(SELECT FROM customer_factory_delivery_request r
            WHERE NOT r.recovery_checked AND (r.outbox_id IS NULL OR
              (SELECT o.acknowledged_at IS NOT NULL OR o.review_required
               FROM intercompany_outbox o WHERE o.id=r.outbox_id))) AS repair
    """),
    'life': text(_HEAD + """
        EXISTS(SELECT FROM flow_schedule_reconciliation WHERE state='QUEUED') AS schedule,
        EXISTS(SELECT FROM flow_delivery_request WHERE NOT recovery_checked) AS repair,
        EXISTS(SELECT FROM flow_delivery_request WHERE projection_pending) AS projection,
        EXISTS(SELECT FROM flow_work WHERE reference_pending) AS reference,
        (SELECT extract(epoch from retry_at - now()) FROM flow_catalog_state
          WHERE problem IS NOT NULL AND retry_at IS NOT NULL
          ORDER BY retry_at, id LIMIT 1) AS catalog_retry
    """),
}


def due_work(engine, workspace):
    """Only check queue heads in the local DB. Return ready jobs and next due time."""
    with engine.connect() as connection:
        heads = connection.execute(_CHECKS[workspace]).mappings().one()
    due = set()
    delay = IDLE_RECOVERY_SECONDS
    for name, pending in heads.items():
        if name in ('outbox', 'catalog_retry'):
            if pending is not None:
                if pending <= 0:
                    due.add(name)
                else:
                    delay = min(delay, float(pending))
        elif pending:
            due.add(name)
    return due, delay


def _listener(engine, workspace):
    # Reuse the application's own validated URL and psycopg SSL parameters.
    # A dedicated autocommit session is essential for LISTEN. It never serves
    # queries on behalf of a user or executes business operations.
    args, params = engine.dialect.create_connect_args(engine.url)
    params.update(application_name='apex_signal_' + workspace + ':expand1', autocommit=True)
    params.setdefault('connect_timeout', 5)
    conn = psycopg.connect(*args, **params)
    try:
        conn.execute('LISTEN apex_sync_0330')
        return conn
    except Exception:
        conn.close()
        raise


def _cycle(app, engine, workspace, dispatch):
    with background_slot(app) as admitted:
        if not admitted:
            return 1, False
        check = app.extensions.get('apex_schema_check')
        if check and not check.verified():
            return 10, False
        due, delay = due_work(engine, workspace)
        if not due:
            return delay, False
        started = monotonic()
        with app.app_context():
            result = dispatch(limit=BATCH, jobs=due)
        elapsed = monotonic() - started
        if result['failed'] or elapsed >= 1:
            app.logger.warning(
                'apex_sync workspace=%s jobs=%s elapsed_ms=%d failed=%d delivered=%d',
                workspace, ','.join(sorted(due)), round(elapsed*1000),
                result['failed'], result['delivered'])
        # Read the next head after each bounded transaction group. Suppress
        # spinning on a locked, unpaired or otherwise unprocessable dirty page.
        return min(delay, .1), not result['delivered'] and not result.get('prepared')


def run(app, engine, workspace, dispatch, stop):
    listener = None
    reconnect_at = 0
    reconnect_delay = 2
    stalled = 0
    try:
        while not stop.is_set():
            if listener is None and monotonic() >= reconnect_at:
                try:
                    # Subscribe BEFORE probing. A concurrent commit is either
                    # already visible in the durable queue or wakes this socket.
                    listener = _listener(engine, workspace)
                    app.extensions["apex_intercompany_worker"]["listener"] = listener
                    reconnect_delay = 2
                except Exception as exc:
                    app.logger.warning('apex_sync listener unavailable workspace=%s type=%s; using durable recovery',
                                       workspace, type(exc).__name__)
                    reconnect_at = monotonic() + reconnect_delay
                    reconnect_delay = min(ERROR_BACKOFF_CAP_SECONDS, reconnect_delay*2)
            try:
                delay, blocked = _cycle(app, engine, workspace, dispatch)
            except Exception as exc:
                app.logger.warning('apex_sync recovery deferred workspace=%s type=%s',
                                   workspace, type(exc).__name__)
                delay, blocked = ERROR_BACKOFF_CAP_SECONDS, True
            stalled = min(7, stalled+1) if blocked else 0
            if stalled:
                delay = min(ERROR_BACKOFF_CAP_SECONDS, 2**stalled)
            delay = max(.05, delay)
            if listener is None:
                stop.wait(min(delay, max(.05, reconnect_at-monotonic())))
                continue
            try:
                # Drain notifications in the received packet as a single wake.
                # The payload is never treated as authority, including signals
                # issued by another backend on the same PostgreSQL server.
                if stop.is_set(): break
                for _ in listener.notifies(timeout=delay, stop_after=1):
                    pass
            except Exception as exc:
                if stop.is_set(): break
                app.logger.warning('apex_sync reconnect workspace=%s type=%s', workspace, type(exc).__name__)
                listener.close()
                listener = None
                reconnect_at = monotonic() + reconnect_delay
                reconnect_delay = min(ERROR_BACKOFF_CAP_SECONDS, reconnect_delay*2)
    finally:
        if listener is not None:
            listener.close()


def install(app, dispatch):
    guard = threading.Lock()
    state = {'thread': None, 'stop': threading.Event()}
    workspace = app.config['APPLICATION_WORKSPACE']

    def start():
        if (app.config.get('TESTING') or not app.config.get('FEDERATION_SERVICE_KEY')
                or not app.config.get('INTERCOMPANY_AUTODELIVER', True)):
            return
        with guard:
            if state['thread'] is None or not state['thread'].is_alive():
                with app.app_context():
                    engine = app.extensions['sqlalchemy'].engine
                state['thread'] = threading.Thread(target=run, daemon=True,
                    name='apex-intercompany-' + workspace,
                    args=(app, engine, workspace, dispatch, state['stop']))
                state['thread'].start()

    app.extensions['apex_start_intercompany'] = start
    app.extensions['apex_intercompany_worker'] = state
