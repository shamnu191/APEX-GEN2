"""DigitalOcean runtime hook for APEX GEN2 (single web instance recommended)."""
from __future__ import annotations
import os
from pathlib import Path
import subprocess
import sys

_ROOT = Path(__file__).resolve().parent

def on_starting(server):
    server.log.info("APEX: verifying migration files and checking PostgreSQL state (READ ONLY)")
    subprocess.run([sys.executable, "-m", "deploy.predeploy_gate"], cwd=str(_ROOT), check=True)
    # One migration runner per deployment is preferable. This hook supports the
    # existing DigitalOcean web run command with ONE container. Do not scale out
    # without moving this command to a dedicated DigitalOcean PRE_DEPLOY Job.
    server.log.info("APEX: applying forward Alembic migrations (if pending)")
    subprocess.run([sys.executable, "-m", "flask", "--app", "run.py", "db", "upgrade"], cwd=str(_ROOT), check=True)
    server.log.info("APEX: Alembic check/upgrade finished")
