"""Native, bounded PostgreSQL CSV downloads for Healthcare registers."""
import csv
from datetime import date, datetime
from decimal import Decimal
from io import TextIOWrapper
from tempfile import TemporaryFile
from time import monotonic
import re

from flask import Response, g, jsonify, request
from flask_login import current_user
from sqlalchemy import text

from ..extensions import db

# Protect textual input even when a spreadsheet removes a leading control,
# whitespace or directional character. Numeric negatives are typed values.
_FORMULA = re.compile(r'^[\s\x00-\x1f\ufeff\u200b-\u200f\u202a-\u202e\u2060-\u206f]*[=+@\-＝＋＠－\t\r\n]')


def _field(value):
    if isinstance(value, str):
        return "'" + value if _FORMULA.match(value) else value
    if isinstance(value, Decimal):
        return format(value, 'f')
    if isinstance(value, datetime):
        return value.strftime('%d-%m-%Y %H:%M:%S')
    if isinstance(value, date):
        return value.strftime('%d-%m-%Y')
    return value


def csv_control():
    """Read progress or cancel only this authenticated user's preparation.

    Same route and grants as the download. POST is CSRF protected. Job references
    locate progress only, never a file or a reusable download capability.
    """
    ref = request.args.get('csv_job', '')
    if ref and not re.fullmatch('[0-9a-f]{32}', ref):
        return jsonify(error='Invalid CSV preparation reference.'), 400
    if request.method != 'POST' and 'csv_status' not in request.args:
        return None
    if not ref:
        return jsonify(error='Missing CSV preparation reference.'), 400
    params = {'actor': int(current_user.id), 'ref': ref}
    if request.method == 'POST':
        # Cancellation can beat the browser's download GET to the server.
        db.session.execute(text("""
            INSERT INTO healthcare_csv_jobs (actor_id,job_ref,phase)
            VALUES (:actor,:ref,'cancelled')
            ON CONFLICT (actor_id,job_ref) DO UPDATE SET phase='cancelled',updated_at=now()
            WHERE healthcare_csv_jobs.phase='preparing'
        """), params)
    row = db.session.execute(text("""
        SELECT phase, prepared_rows FROM healthcare_csv_jobs
        WHERE actor_id=:actor AND job_ref=:ref
    """), params).first()
    db.session.commit()
    return jsonify(phase=row.phase if row else 'starting', rows=row.prepared_rows if row else 0), 200, {
        'Cache-Control': 'private, no-store'}


def _advance(connection, job, phase, count):
    return connection.execute(text("""
        UPDATE healthcare_csv_jobs SET phase=:phase, prepared_rows=:count,updated_at=now()
        WHERE actor_id=:actor AND job_ref=:ref AND phase='preparing'
        RETURNING id
    """), dict(job, phase=phase, count=count)).scalar() is not None


def _authorized(actor, version, scope, permission):
    # The export query is built under the request's grant and Sales scope.
    # Do not release the file if either changed during preparation.
    from apex_runtime.user_access import central_access_state, invalidate_user
    from ..modules.operations.sales_scope import scope_for_user
    from .security import module_permissions
    from .models import User
    invalidate_user(actor)
    g.pop(f'sales_profile_{actor}', None)
    user = db.session.get(User, actor)
    if not user or not user.is_active or user.auth_version != version or user.access_status != 'ACTIVE':
        return False
    setattr(g, f'workspace_access_{actor}', central_access_state(user, bootstrap=False))
    return (module_permissions(user, permission).view
            and (permission != 'invoices' or module_permissions(user, 'invoices_export').view)
            and scope_for_user(user) == scope)


class _Stopped(Exception):
    def __init__(self, phase, status):
        self.phase, self.status = phase, status


def _prepare(file, headers, rows, job):
    """One bounded, read-only snapshot. Never yield to the client from here."""
    db.session.connection(execution_options={
        'isolation_level': 'REPEATABLE READ', 'postgresql_readonly': True,
    })
    db.session.execute(text('SET LOCAL jit = off'))
    db.session.execute(text("SET LOCAL statement_timeout = '45s'"))
    db.session.execute(text("SET LOCAL lock_timeout = '2s'"))
    # Transaction locks cap concurrent preparations across all WSGI workers
    # and release automatically on rollback, timeout, or worker loss.
    if not any(db.session.scalar(text('SELECT pg_try_advisory_xact_lock(327201, :slot)'),
                                 {'slot': slot}) for slot in (1, 2)):
        raise _Stopped('busy', 429)
    output = TextIOWrapper(file, encoding='utf-8-sig', newline='')
    count = 0
    try:
        writer = csv.writer(output)
        writer.writerow(headers)
        checkpoint = monotonic() + .65
        for count, row in enumerate(rows, 1):
            if len(row) != len(headers):
                raise ValueError('CSV columns do not match the report headings.')
            writer.writerow(_field(value) for value in row)
            if job and count % 256 == 0 and monotonic() >= checkpoint:
                # Use a separate short transaction only with spare capacity.
                # The snapshot itself cannot observe cancellation commits.
                pool = db.engine.pool
                if getattr(pool, 'checkedout', lambda: 0)() < getattr(pool, 'size', lambda: 0)():
                    with db.engine.begin() as connection:
                        if not _advance(connection, job, 'preparing', count):
                            raise _Stopped('cancelled', 204)
                checkpoint = monotonic() + .65
    finally:
        output.detach()
    return count


def _download(file, filename):
    def chunks():
        with file:
            yield from iter(lambda: file.read(32768), b'')
    response = Response(chunks(), content_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename="{filename}.csv"',
                                 'Cache-Control': 'private, no-store', 'X-Accel-Buffering': 'no',
                                 'X-Content-Type-Options': 'nosniff'})
    # Also close on HEAD, response replacement or a disconnect before iterating.
    response.call_on_close(file.close)
    return response


def csv_download(filename, headers, rows, *, permission):
    """Stage privately so a slow socket can hold no cursor or transaction."""
    from ..modules.operations.sales_scope import scope_for_user
    actor, version = int(current_user.id), current_user.auth_version
    scope = scope_for_user(current_user)
    ref = request.args.get('csv_job')
    job = {'ref': ref, 'actor': actor} if ref else None
    if job:
        db.session.execute(text("DELETE FROM healthcare_csv_jobs WHERE updated_at < now() - interval '2 hours'"))
        started = db.session.execute(text("""
            INSERT INTO healthcare_csv_jobs(actor_id,job_ref,phase) VALUES (:actor,:ref,'preparing')
            ON CONFLICT (actor_id,job_ref) DO NOTHING RETURNING id
        """), job).scalar()
        if not started:
            db.session.rollback()
            rows.close()
            return Response(status=204)
    db.session.commit()  # Commit the request audit, independent of the snapshot.
    db.session.remove()
    file = None
    try:
        file = TemporaryFile(mode='w+b')
        try:
            count = _prepare(file, headers, rows, job)
        finally:
            try:
                rows.close()
            finally:
                db.session.remove()
        if not _authorized(actor, version, scope, permission):
            raise _Stopped('denied', 403)
        file.seek(0)
        if job and not _advance(db.session, job, 'ready', count):
            raise _Stopped('cancelled', 204)
        db.session.commit()
        response = _download(file, filename)
        file = None  # Ownership now belongs to the WSGI response.
        return response
    except _Stopped as exc:
        db.session.rollback()
        if job:
            _advance(db.session, job, exc.phase, 0)
            db.session.commit()
            return Response(status=204)
        if exc.phase == 'busy':
            return jsonify(error='Two CSV reports are already being prepared. Try again shortly.'), 429, {'Retry-After': '5'}
        return jsonify(error='Download access changed. Reopen the register.'), exc.status
    except Exception:
        db.session.rollback()
        if job:
            _advance(db.session, job, 'failed', 0)
            db.session.commit()
        raise
    finally:
        if file is not None:
            file.close()
        db.session.remove()
