"""Single local/cloud WSGI entry point for the existing two workspace implementations."""
from apex_runtime.application import create_application

app = create_application()
