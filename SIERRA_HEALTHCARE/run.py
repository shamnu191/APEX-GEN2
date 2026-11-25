"""Compatibility entry point: the root WSGI application owns both workspaces."""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from apex_runtime.application import create_application
app=create_application()

from apex_runtime.healthcare_maintenance import start
start(app)
