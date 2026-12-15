"""The WSGI and local launchers share one post-startup schedule."""
def start_services(combined):
    from . import readiness, stock_projection
    from .notification_changes import start_delivery_refresh
    readiness.start(combined)
    start_delivery_refresh(combined)
    stock_projection.install(combined)
