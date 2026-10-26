"""DigitalOcean Gunicorn initialization. One master invokes migration preflight."""
from __future__ import annotations
import subprocess,sys

def on_starting(server):
    server.log.info("APEX: read-only database revision/schema safety gate")
    # Safe-path mode prevents app/core/email.py from shadowing Python's stdlib email package.
    # Available in Python 3.11+; the DigitalOcean runtime is Python 3.12.
    subprocess.run([sys.executable, "-P", "app/core/predeploy_db_safety.py"], check=True)
    server.log.info("APEX: applying forward-only Alembic migrations if pending")
    subprocess.run([sys.executable,"-m","flask","--app","run.py","db","upgrade"],check=True)
    server.log.info("APEX: migration check completed")
