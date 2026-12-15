"""Single local/cloud WSGI entry point for the existing two workspace implementations."""
from apex_runtime.application import create_application

app = create_application()

from apex_runtime.healthcare_maintenance import start
from apex_runtime.background import start_services
start_services(app)
start(app)

