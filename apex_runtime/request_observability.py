"""Low-volume request diagnostics without SQL, parameters or business payloads.

Flask-SQLAlchemy retains responsibility for scoped-session cleanup. This module
observes requests and failures; it never commits, shares or extends transactions.
"""
from time import monotonic

from flask import g, has_request_context, request
from sqlalchemy import event
from .traffic_control import background_metrics


def install_request_observability(app, db):
    if app.extensions.get('apex_request_observability'):
        return
    app.extensions['apex_request_observability'] = True
    workspace = app.config.get('APPLICATION_WORKSPACE', 'healthcare')

    def category():
        endpoint = request.endpoint or 'unmatched'
        if any(word in endpoint for word in ('export', 'report', 'summary', 'analytics')):
            return 'report'
        if request.headers.get('X-APEX-Preview') == 'record' or any(word in endpoint for word in ('detail', 'preview')):
            return 'detail'
        return 'list' if request.method == 'GET' else 'action'

    def start_request_timing():
        g.apex_request_started = monotonic()
        g.apex_request_failure_logged = False

    app.before_request_funcs.setdefault(None,[]).insert(0,start_request_timing)

    @app.after_request
    def log_request_outcome(response):
        if request.endpoint in {'static', 'versioned_static'}:
            return response
        elapsed = monotonic() - getattr(g, 'apex_request_started', monotonic())
        kind = category()
        threshold = {'list': 2.0, 'detail': 1.0, 'report': 5.0, 'action': 2.0}[kind]
        failed = response.status_code >= 500
        info=request.environ.setdefault('apex.http',{})
        request_id=info.setdefault('id',uuid4().hex)
        response.headers['X-APEX-Request-ID']=request_id
        sampled=info['measure']=kind=='report' or request_id.startswith('0')
        sql=round(1000*g.get('apex_sql',0))
        wait=round(1000*g.get('apex_acquire',0))
        count=g.get('apex_sql_count',0)
        response.headers.add('Server-Timing',f'app;dur={round(elapsed*1000)}, sql;dur={sql}, pool;dur={wait}')
        if sampled or failed or elapsed >= threshold or wait>200:
            emit=app.logger.warning if failed or elapsed>=threshold or wait>200 else app.logger.info
            emit('apex_metrics request=%s workspace=%s endpoint=%s status=%d elapsed_ms=%d queries=%d sql_ms=%d '
                 'slowest_ms=%d checkout_ms=%d acquisitions=%d pool_checked_out=%d',
                 request_id,workspace,request.endpoint or 'unmatched',response.status_code,
                 round(elapsed*1000),count,sql,round(1000*g.get('apex_slowest',0)),wait,
                 g.get('apex_connections',0),db.engine.pool.checkedout())
        if failed or elapsed >= threshold:
            app.logger.warning(
                'apex_request workspace=%s endpoint=%s kind=%s status=%d elapsed_ms=%d outcome=%s',
                workspace, request.endpoint or 'unmatched', kind, response.status_code,
                round(elapsed * 1000), 'failure' if failed else 'slow')
            g.apex_request_failure_logged = failed
        return response

    @app.teardown_request
    def log_unhandled_failure(error):
        if error is None:
            return
        # Exception text can contain SQL parameters or uploaded values.
        kind = 'memory_exhaustion' if isinstance(error, MemoryError) else 'request_failure'
        if type(error).__name__ == 'TimeoutError' and type(error).__module__.startswith('sqlalchemy'):
            kind = 'connection_pool_exhaustion'
        app.logger.error('apex_failure workspace=%s endpoint=%s category=%s error_type=%s',
            workspace, request.endpoint or 'unmatched', kind, type(error).__name__)

    def database_failure(context):
        original = context.original_exception
        code = str(getattr(original, 'sqlstate', '') or getattr(original, 'pgcode', ''))
        kind = {'57014': 'query_timeout_or_cancel', '53300': 'database_connection_exhaustion',
                '53200': 'database_memory_exhaustion', '55P03': 'lock_timeout'}.get(code)
        if kind is None:
            return
        endpoint = (request.endpoint or 'unmatched') if has_request_context() else 'background'
        app.logger.warning('apex_database_failure workspace=%s endpoint=%s category=%s sqlstate=%s',
            workspace, endpoint, kind, code)

    with app.app_context():
        # A workspace owns its own engine and error observer. No connection is
        # acquired merely to register this listener.
        @event.listens_for(db.engine,'before_cursor_execute')
        def query_started(conn,cursor,statement,parameters,context,many):
            metrics=background_metrics.get()
            if has_request_context() or metrics is not None:
                context.apex_start=monotonic()
            if has_request_context():
                g.apex_sql_count=g.get('apex_sql_count',0)+1
            if metrics is not None:
                metrics['queries']+=1

        @event.listens_for(db.engine,'after_cursor_execute')
        def query_finished(conn,cursor,statement,parameters,context,many):
            if hasattr(context,'apex_start'):
                elapsed=monotonic()-context.apex_start
                if has_request_context():
                    g.apex_sql=g.get('apex_sql',0.)+elapsed
                    g.apex_slowest=max(g.get('apex_slowest',0.),elapsed)
                metrics=background_metrics.get()
                if metrics is not None:
                    metrics['sql']+=elapsed

        @event.listens_for(db.engine,'checkout')
        def checked_out(connection,record,proxy):
            record.info['apex_leased']=(monotonic(),request.environ.get('apex.http',{}).get('id','local')
                                        if has_request_context() else 'background')

        @event.listens_for(db.engine,'checkin')
        def checked_in(connection,record):
            previous=record.info.pop('apex_leased',None)
            if previous and (elapsed:=monotonic()-previous[0])>=2:
                app.logger.warning('apex_checkout workspace=%s request=%s held_ms=%d',
                                   workspace,previous[1],round(elapsed*1000))

        db.engine.hide_parameters = True
        event.listen(db.engine, 'handle_error', database_failure)


from sqlalchemy.pool import QueuePool
from uuid import uuid4
import logging


class MeasuredPool(QueuePool):
    """Measure total checkout latency including connect and pre-ping."""
    def connect(self):
        started = monotonic()
        try:
            return super().connect()
        finally:
            elapsed=monotonic()-started
            if has_request_context():
                g.apex_acquire = g.get('apex_acquire',0.) + elapsed
                g.apex_connections = g.get('apex_connections',0)+1
            metrics=background_metrics.get()
            if metrics is not None:
                metrics['pool']+=elapsed
                metrics['acquisitions']+=1


class _ObservedStream:
    def __init__(self, body, info, started):
        self.body, self.info, self.started = body, info, started
        self.first = None
        self.complete = self.closed = False

    def __iter__(self):
        for part in self.body:
            if self.first is None and part:
                self.first = monotonic()
            yield part
        self.complete = True

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            close = getattr(self.body,'close',None)
            if close:
                close()
        finally:
            release = self.info.pop('admission_release', None)
            if release:
                release()
            elapsed = monotonic()-self.started
            if elapsed>2 or self.info.get('measure'):
                log = logging.getLogger('apex.http')
                emit = log.warning if elapsed>2 and not self.complete else log.info
                emit('apex_stream request=%s status=%s first_ms=%s full_ms=%d complete=%s',
                     self.info.get('id','unknown'), self.info.get('status','unknown'),
                     round((self.first-self.started)*1000) if self.first else '-',
                     round(elapsed*1000), self.complete)


def observe_stream(application, environ, start_response):
    if '/static/' in environ.get('PATH_INFO',''):
        return application(environ,start_response)
    info=environ['apex.http']={'id': uuid4().hex}
    start=monotonic()
    def begin(status,headers,exc_info=None):
        info['status']=status[:3]
        return start_response(status,headers,exc_info)
    try:
        return _ObservedStream(application(environ,begin),info,start)
    except BaseException:
        release = info.pop('admission_release', None)
        if release:
            release()
        raise


def sample_backend_activity(check):
    """Sample only aggregate application activity in the current database."""
    try:
        with check.engine.connect() as conn:
            conn.exec_driver_sql("SET LOCAL statement_timeout='350ms'")
            counts = conn.exec_driver_sql("""
                SELECT count(*), count(*) FILTER (WHERE state='active'),
                    count(*) FILTER (WHERE state LIKE 'idle in transaction%%'),
                    count(*) FILTER (WHERE wait_event_type='Lock'),
                    count(*) FILTER (WHERE xact_start<now()-interval '5 seconds')
                FROM pg_stat_activity WHERE datname=current_database()
                AND pid<>pg_backend_pid() AND application_name IN
                    ('apex_gen2_healthcare:expand1','apex_gen2_life:expand1')""").one()
        log = check.app.logger.warning if any(counts[2:]) else check.app.logger.info
        log('apex_activity workspace=%s clients=%d active=%d idle_tx=%d lock_waits=%d '
            'long_tx=%d pool_out=%d pool_size=%d pool_overflow=%d schema_hits=%d probes=%d failures=%d',
            check.workspace, *counts, check.engine.pool.checkedout(), check.engine.pool.size(),
            check.engine.pool.overflow(), check.hits, check.probes, check.failures)
    except Exception as exc:
        check.app.logger.info('apex_activity skipped workspace=%s type=%s',
                              check.workspace,type(exc).__name__)
