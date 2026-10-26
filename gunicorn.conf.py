"""DigitalOcean Gunicorn initialization. One master invokes migration preflight."""
from __future__ import annotations
import subprocess,sys

def on_starting(server):
    server.log.info("APEX: read-only database revision/schema safety gate")
    subprocess.run([sys.executable, "app/core/predeploy_db_safety.py"], check=True)
    server.log.info("APEX: applying forward-only Alembic migrations if pending")
    subprocess.run([sys.executable,"-m","flask","--app","run.py","db","upgrade"],check=True)
    server.log.info("APEX: migration check completed")
