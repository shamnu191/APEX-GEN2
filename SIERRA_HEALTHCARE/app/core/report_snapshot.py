"""One read-only PostgreSQL snapshot per multi-sheet report.

Uses the application's existing SQLAlchemy engine/pool and configured database.
No additional engine, database or runtime schema creation. Never import from
write services: this helper is for the two read-only export routes only.
"""
from contextlib import contextmanager
from SIERRA_HEALTHCARE.app.extensions import db


@contextmanager
def report_snapshot():
    report_engine = db.session.get_bind()
    if report_engine.dialect.name != "postgresql":
        raise RuntimeError("APEX reports require the configured PostgreSQL engine.")
    with report_engine.connect().execution_options(
        isolation_level="REPEATABLE READ", postgresql_readonly=True
    ) as connection:
        with connection.begin():
            yield connection
