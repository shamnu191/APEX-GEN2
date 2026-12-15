"""Bind only this workspace's delivery service to its local database signals."""
def init_worker(app):
    from apex_runtime.intercompany_signal import install
    from .integration import dispatch_pending
    install(app, dispatch_pending)
