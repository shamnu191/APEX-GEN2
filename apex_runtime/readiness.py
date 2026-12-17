"""Bounded per-engine schema leases. No session, user or grant data is shared."""
import os
from threading import Event, Lock, Thread
from time import monotonic
from uuid import UUID

from alembic.script import ScriptDirectory
from flask import g, request
from sqlalchemy import event
from sqlalchemy.exc import TimeoutError as PoolTimeout
from werkzeug.exceptions import ServiceUnavailable
from .database import migration_config
from .overlap import capabilities
from .evolution import plan
from .proof import accepts
from .release import BUILD
from .configuration import production

# Start renewal with 10 s left on the original positive lease. A transient
# busy pool or canceled renewal cannot destroy it and cannot extend it.
# A negative capability/identity result or disconnect revokes it immediately.
LEASE = 15.0
RENEW = 10.0
LIMIT = 1.8


class SchemaCheck:
    def __init__(self, app, workspace, head):
        self.app, self.workspace, self.head = app, workspace, head
        with app.app_context():
            self.engine = app.extensions['sqlalchemy'].engine
        self.database = os.getenv('HEALTHCARE_EXPECTED_DATABASE' if workspace == 'healthcare'
                                  else 'LIFE_EXPECTED_DATABASE') or self.engine.url.database
        self.peer = self.observed = None
        if head != plan(workspace)[0][-1]:
            raise ValueError('Unreviewed migration head in release.')
        self.key = (BUILD, workspace, self.database, head, id(self.engine))
        self.lock = Lock()
        self.generation = self.until = self.retry = 0
        self.job = self.instance = None
        self.hits = self.probes = self.failures = 0
        self.last_http_use = 0.0
        event.listen(self.engine, 'handle_error', self.on_error)

    def on_error(self, context):
        code = getattr(context.original_exception, 'sqlstate', '') or ''
        if (context.is_disconnect or code.startswith('08') or
                code in ('42P01','42703','42883','3F000','3D000','57P01','57P02','57P03')):
            self.invalidate()

    def invalidate(self):
        with self.lock:
            self.generation += 1
            self.until = self.retry = 0

    def _probe(self, job, generation, start):
        verified = None
        transient = False
        try:
            with self.engine.connect() as conn:
                conn.exec_driver_sql("SET LOCAL statement_timeout = '1200ms'")
                row = conn.execute(capabilities(self.workspace)).one()
                schema = accepts(self.workspace, row)
                paired = row.peers == 1 and row.peer and row.peer != row.identity
                if (row.dbname == self.database and row.workspace == self.workspace and
                        schema and (paired or not production())):
                    verified = str(UUID(row.identity))
        except Exception as error:
            code = getattr(getattr(error, 'orig', None), 'sqlstate', '')
            transient = isinstance(error, PoolTimeout) or code in ('57014','55P03')
            # Failure logging must never include driver or credential details.
            verified = None
        finally:
            now = monotonic()
            with self.lock:
                ok = (verified and generation == self.generation and now - start < LIMIT
                      and (self.instance is None or (self.instance == verified and self.peer == row.peer)))
                if ok:
                    self.instance = verified
                    self.observed = row.heads[0]
                    self.peer = row.peer
                    self.until, self.retry = now + LEASE, 0
                elif (generation == self.generation and self.until > now and
                      (transient or (verified and verified == self.instance and row.peer == self.peer))):
                    self.retry = min(self.until, now + .5)
                    self.failures += 1
                else:
                    self.until, self.retry = 0, now + .35
                    self.failures += 1
                self.job = None
                job.set()
            if not ok or now - start > .4:
                self.app.logger.warning('apex_schema workspace=%s verified=%s elapsed_ms=%d',
                                        self.workspace, bool(ok), round((now-start)*1000))

    def begin(self, lead=0):
        with self.lock:
            now = monotonic()
            if self.until > now + lead or now < self.retry:
                self.hits += 1
                return None
            if self.job is None:
                self.probes += 1
                self.job = Event()
                Thread(target=self._probe, args=(self.job, self.generation, now),
                       daemon=True, name='schema-' + self.workspace).start()
            return self.job

    def result(self, job, deadline):
        if job is not None and not job.wait(max(0, deadline - monotonic())):
            self.invalidate()
            return None
        with self.lock:
            return self.instance if monotonic() < self.until else None

    def verified(self):
        deadline = monotonic()+LIMIT
        return self.result(self.begin(), deadline)


def install(app, workspace):
    expected = ScriptDirectory.from_config(migration_config(workspace)).get_current_head()
    from .rollback_protection import install as protect_advanced_rows
    protect_advanced_rows(workspace)
    app.extensions['apex_schema_head'] = expected
    check = app.extensions['apex_schema_check'] = SchemaCheck(app, workspace, expected)

    def ready():
        if request.endpoint in {'static','versioned_static'}:
            return
        check.last_http_use = monotonic()
        g.apex_verified_identity = check.verified()
        if not g.apex_verified_identity:
            raise ServiceUnavailable('The workspace database or migration version could not be verified. '
                                     'Retry shortly. If this continues, review deployment readiness.')
    hooks=app.before_request_funcs.setdefault(None,[])
    hooks.insert(1 if hooks and hooks[0].__name__=='start_request_timing' else 0, ready)


def databases_ready(applications):
    deadline = monotonic() + LIMIT
    checks = [app.extensions['apex_schema_check'] for app in applications.values()]
    # Reuse the same short verified lease; expired/invalidated states probe both independently.
    jobs = [check.begin() for check in checks]
    ids = [check.result(job, deadline) for check, job in zip(checks, jobs)]
    if len(ids) != 2 or not all(ids):
        return False
    if ids[0] == ids[1] or checks[0].peer != ids[1] or checks[1].peer != ids[0]:
        for check in checks:
            check.invalidate()
        return False
    return True


def start(combined):
    checks = [app.extensions['apex_schema_check'] for app in combined.applications.values()]
    def refresh():
        from .request_observability import sample_backend_activity
        from .background import draining as pause
        next_sample = monotonic()+45
        while not pause.wait(1.5):
            for check in checks:
                if (monotonic()-check.last_http_use < 10
                        and check.engine.pool.checkedout() < check.engine.pool.size()):
                    check.begin(RENEW)
            if monotonic() >= next_sample:
                next_sample = monotonic()+45
                for check in checks:
                    if check.until > monotonic() and check.engine.pool.checkedout() < check.engine.pool.size():
                        sample_backend_activity(check)
    Thread(target=refresh, daemon=True, name='apex-readiness').start()
