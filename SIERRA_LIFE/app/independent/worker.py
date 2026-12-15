"""Bounded per-process retry worker. PostgreSQL SKIP LOCKED allows multiple web workers.

Starts in the combined server, with lazy fallback for independent WSGI hosts.
The durable outbox survives restarts. CLI/Admin Retry remain available independently.
"""
import threading


def init_worker(app):
    guard=threading.Lock()
    state={'thread':None}
    def work():
        stop=threading.Event()
        while not stop.wait(5):
            try:
                check=app.extensions.get('apex_schema_check')
                if check and (check.engine.pool.checkedout() >= check.engine.pool.size()
                              or not check.verified()):
                    continue
                with app.app_context():
                    from .integration import dispatch_pending
                    from time import monotonic
                    began=monotonic()
                    result=dispatch_pending(limit=20)
                    duration=monotonic()-began
                    if duration>1 or result.get('failed'):
                        app.logger.warning('apex_sync workspace=%s elapsed_ms=%d failed=%d delivered=%d',
                            app.config['APPLICATION_WORKSPACE'], round(duration*1000),
                            result['failed'], result['delivered'])
            except Exception:
                app.logger.warning('Intercompany delivery is waiting for database configuration or connectivity. Check Healthcare Admin → Intercompany Delivery.')
                stop.wait(55)
    def start(response=None):
        if app.config.get('TESTING') or not app.config.get('FEDERATION_SERVICE_KEY') or not app.config.get('INTERCOMPANY_AUTODELIVER',True):
            return response
        with guard:
            if state['thread'] is None or not state['thread'].is_alive():
                state['thread']=threading.Thread(target=work,name='apex-intercompany',daemon=True)
                state['thread'].start()
        return response
    app.extensions['apex_start_intercompany'] = start
    app.after_request(start)
