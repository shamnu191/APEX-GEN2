"""Finite, resumable Healthcare-only recovery. No request or periodic work."""
from logging import getLogger
from threading import Event, Thread

from sqlalchemy import text

from ...extensions import db
from .asn_links import _facts, synchronize

LOG = getLogger(__name__)
TASK = 'verified-invoice-asn-0376'


def batch(limit=100):
    # The progress record and all history and reference changes commit together.
    # A competing instance can safely finish another batch, never the same one.
    s = db.session
    s.execute(text("SET LOCAL lock_timeout='1500ms'"))
    s.execute(text("SET LOCAL statement_timeout='15s'"))
    if not s.scalar(text('SELECT pg_try_advisory_xact_lock(hashtextextended(:task,0))'),dict(task=TASK)):
        return True
    progress = s.execute(text('SELECT through_id,upper_id,finished_at FROM hc_asn_recovery '
                              'WHERE task=:task FOR UPDATE'), dict(task=TASK)).first()
    if progress and progress.finished_at:
        return True
    if not progress:
        progress=s.execute(text("""INSERT INTO hc_asn_recovery(task,through_id,upper_id)
            SELECT :task,0,coalesce(max(id),0) FROM invoices
            RETURNING through_id,upper_id,finished_at"""),dict(task=TASK)).one()
    ids = list(s.scalars(text("""SELECT id FROM invoices WHERE id>:start AND id<=:end
        ORDER BY id LIMIT :limit"""), dict(start=progress.through_id,end=progress.upper_id,limit=limit)))
    if ids:
        targets = list(_facts(ids))
        if targets:
            synchronize(targets, recovery=True)
    complete = not ids or ids[-1]>=progress.upper_id
    s.execute(text("""UPDATE hc_asn_recovery SET through_id=:pos,
        finished_at=CASE WHEN :done THEN clock_timestamp() END WHERE task=:task"""),
        dict(pos=ids[-1] if ids else progress.upper_id,done=complete,task=TASK))
    return complete


def start(app):
    from apex_runtime.traffic_control import background_slot
    if app.testing or app.extensions.get('invoice_asn_recovery'):
        return
    stop=Event()

    def worker():
        # Give traffic cutover and 0375 in-flight requests their full drain
        # window before freezing the high-water mark for the one-time pass.
        if stop.wait(245):
            return
        failures=0
        while not stop.is_set():
            try:
                with background_slot(app) as admitted:
                    if admitted:
                        with app.app_context():
                            done=batch()
                            db.session.commit()
                            if done:
                                return
                            failures=0
                stop.wait(.35 if admitted else 2)
            except Exception as exc:
                # The app context rolls the unfinished batch back. Retain the
                # previous checkpoint even if this worker must be replaced.
                failures+=1
                LOG.warning('Invoice ASN recovery paused (%s), checkpoint retained.',type(exc).__name__)
                if failures>=8:
                    return
                stop.wait(min(60,2**failures))

    thread=Thread(name='invoice-asn-recovery',target=worker,daemon=True)
    app.extensions['invoice_asn_recovery']={'stop':stop,'thread':thread}
    thread.start()

