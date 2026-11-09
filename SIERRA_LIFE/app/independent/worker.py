"""Bounded per-process retry worker. PostgreSQL SKIP LOCKED allows multiple web workers.

Starts lazily after ordinary requests; never delays rendering or workspace animation.
The durable outbox survives restarts. CLI/Admin Retry remain available independently.
"""
import threading
from flask import current_app


def init_worker(app):
    guard=threading.Lock()
    state={'thread':None}
    def work():
        stop=threading.Event()
        while not stop.wait(5):
            try:
                with app.app_context():
                    from .integration import dispatch_pending
                    dispatch_pending(limit=20)
            except Exception:
                app.logger.warning('Intercompany delivery is waiting for database configuration or connectivity. Check Healthcare Admin → Intercompany Delivery.')
                stop.wait(55)
    @app.after_request
    def start(response):
        if app.config.get('TESTING') or not app.config.get('FEDERATION_SERVICE_KEY') or not app.config.get('INTERCOMPANY_AUTODELIVER',True):
            return response
        with guard:
            if state['thread'] is None or not state['thread'].is_alive():
                state['thread']=threading.Thread(target=work,name='apex-intercompany',daemon=True)
                state['thread'].start()
        return response
