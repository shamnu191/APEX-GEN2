"""Low-volume request diagnostics without SQL, parameters or business payloads.

Flask-SQLAlchemy retains responsibility for scoped-session cleanup. This module
observes requests and failures; it never commits, shares or extends transactions.
"""
from time import monotonic

from flask import g, has_request_context, request
from sqlalchemy import event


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

    @app.before_request
    def start_request_timing():
        g.apex_request_started = monotonic()
        g.apex_request_failure_logged = False

    @app.after_request
    def log_request_outcome(response):
        if request.endpoint in {'static', 'versioned_static'}:
            return response
        elapsed = monotonic() - getattr(g, 'apex_request_started', monotonic())
        kind = category()
        threshold = {'list': 2.0, 'detail': 1.0, 'report': 5.0, 'action': 2.0}[kind]
        failed = response.status_code >= 500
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
        db.engine.hide_parameters = True
        event.listen(db.engine, 'handle_error', database_failure)
