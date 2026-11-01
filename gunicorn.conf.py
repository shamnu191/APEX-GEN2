"""DigitalOcean runtime; existing Gunicorn run commands remain supported."""
from __future__ import annotations
import os
from pathlib import Path
import subprocess
import sys

_ROOT = Path(__file__).resolve().parent
bind = "0.0.0.0:" + os.getenv("PORT", "8080")
workers = int(os.getenv("GUNICORN_WORKERS", "1"))
threads = int(os.getenv("GUNICORN_THREADS", "4"))
worker_tmp_dir = "/dev/shm"
timeout = int(os.getenv("GUNICORN_TIMEOUT", "600"))
accesslog = "-"
errorlog = "-"
capture_output = True
preload_app = False


def on_starting(server):
    if os.getenv("APEX_MIGRATIONS_MANAGED_BY_JOB", "0").strip() == "1":
        # The native PRE_DEPLOY job must complete before web traffic starts.
        from deploy.source_check import check_source
        from deploy.predeploy_gate import check_database
        manifest = check_source()
        revision = check_database(manifest)
        if revision != manifest["head"]:
            raise RuntimeError("The PRE_DEPLOY migration job has not reached this code's head.")
        server.log.info("APEX: pre-deploy migration job verified; starting workers.")
    else:
        # Retains the user's existing automatic one-container workflow.
        # The runner holds a PostgreSQL advisory lock and an explicit transaction.
        server.log.info("APEX: source checks, read-only database preflight, then guarded migrations.")
        subprocess.run([sys.executable, "-m", "deploy.migrate"], cwd=str(_ROOT), check=True)
        server.log.info("APEX: migration/schema check passed; starting web workers.")
