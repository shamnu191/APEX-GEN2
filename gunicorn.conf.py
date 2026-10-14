"""APEX GEN2 Gunicorn deployment hooks for DigitalOcean App Platform."""
from __future__ import annotations

import subprocess
import sys


def on_starting(server):
    """Upgrade the attached PostgreSQL database before Gunicorn starts workers.

    Alembic is idempotent: when the DB is already at head this is a quick no-op.
    If a migration fails, Gunicorn startup fails rather than serving new code
    against an incompatible schema.
    """
    server.log.info("APEX GEN2: checking/applying Alembic database migrations before startup...")
    subprocess.run(
        [sys.executable, "-m", "flask", "--app", "run.py", "db", "upgrade"],
        check=True,
    )
    server.log.info("APEX GEN2: database migration check completed successfully.")
