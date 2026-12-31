"""The WSGI and local launchers share one post-startup schedule."""
def start_services(combined):
    from . import readiness, stock_projection
    from .notification_changes import start_delivery_refresh
    readiness.start(combined)
    from .documents import recovery
    recovery.start(combined)
    start_delivery_refresh(combined)
    stock_projection.install(combined)
    from SIERRA_HEALTHCARE.app.modules.invoices.asn_recovery import start as recover_asn_links
    recover_asn_links(combined.applications['healthcare'])
    # The signed transport and both destinations are in place. Start from
    # both local and WSGI server entry points, independently of page traffic.
    for application in combined.applications.values():
        application.extensions['apex_start_intercompany']()

from threading import Event
draining = Event()


def quiesce(combined, finish=False):
    from .notification_transport import shutdown
    from time import monotonic
    draining.set()
    shutdown()
    deadline = monotonic() + 8
    for application in combined.applications.values():
        for key in ('apex_intercompany_worker', 'response_maintenance_0216', 'invoice_asn_recovery', 'document_recovery'):
            state = application.extensions.get(key)
            if not state:
                continue
            state['stop'].set()
            listener = state.get('listener')
            if listener is not None:
                try:
                    import socket
                    # Wake the idle libpq read without taking its connection lock.
                    with socket.fromfd(listener.fileno(), socket.AF_INET, socket.SOCK_STREAM) as sock:
                        sock.shutdown(socket.SHUT_RDWR)
                except Exception:
                    pass
            if finish and state.get('thread'):
                state['thread'].join(max(0, deadline - monotonic()))
        if finish:
            with application.app_context():
                db = application.extensions['sqlalchemy']
                db.session.remove()
                db.engine.dispose()

