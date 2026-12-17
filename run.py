"""Combined application. Both entry points are constructed after worker fork."""
from apex_runtime.application import create_application
from apex_runtime.configuration import production
from apex_runtime.notification_transport import ASGI
from apex_runtime.readiness import databases_ready
from apex_runtime.healthcare_maintenance import start
from apex_runtime.background import start_services

app = create_application()
if production() and not databases_ready(app.applications):
    raise RuntimeError('Both paired database contracts must verify before serving.')
asgi = ASGI(app)
start_services(app)
start(app)
