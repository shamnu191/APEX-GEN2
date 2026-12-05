"""Bounded server-side Saudi-midnight processing. Each ASN commits independently."""
import logging
from sqlalchemy import select, exists, text, func
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking as B
from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
from apex_runtime.business_dates import today
from .models import ASNBooking
from .lifecycle import locked_bookings, evidence, transition
LOG=logging.getLogger(__name__)

def run(app, *, now=None, limit=100):
    with app.app_context():
        result={'closed':0,'review':0,'delivered':0,'needs_review':[]}
        try:
            if db.session.scalar(text('SELECT workspace FROM public.apex_database_identity WHERE id=1'))!='healthcare':
                raise RuntimeError('ASN maintenance requires the Healthcare database.')
            day=today(now)
            cursor=app.extensions.get('asn_overdue_cursor_0235',0)
            candidates=list(db.session.scalars(select(ASNBooking.id).where(ASNBooking.status.in_(('New','Approved')),
                ASNBooking.id>cursor, exists(select(B.id).where(B.booking_header_id==ASNBooking.id,B.delivery_date<day)))
                .order_by(ASNBooking.id).limit(limit)))
            db.session.rollback()
            for identity in candidates:
                try:
                    # A process that loses the per-ASN lock leaves work to the winner.
                    if not db.session.scalar(select(func.pg_try_advisory_xact_lock(235001,int(identity)%2147483647))):
                        db.session.rollback();continue
                    from SIERRA_HEALTHCARE.app.modules.invoices.booking_locks import lock_booking_sources
                    lock_booking_sources((('booking',int(identity)),))
                    asn=db.session.scalar(select(ASNBooking).where(ASNBooking.id==identity).with_for_update().execution_options(populate_existing=True))
                    bookings=locked_bookings(identity)
                    if asn.status not in ('New','Approved') or not bookings or not all(b.delivery_date and b.delivery_date<day for b in bookings):
                        db.session.rollback();continue
                    if any(lifecycle.booking_returned(b) for b in bookings):
                        db.session.rollback();continue
                    synchronized=set()
                    for b in bookings:
                        owner=lifecycle._owner(b)
                        if b.status!='DELIVERED' and owner.transfer_out_id and owner.transfer_out_id not in synchronized:
                            transfer=owner.transfer_out
                            if transfer and transfer.status=='Confirmed' and lifecycle._verified_delivery(owner,lifecycle.booking_lines([b])):
                                lifecycle.synchronize(transfer,actor_id=None,repair=True)
                                synchronized.add(transfer.id)
                    if all(evidence(b) for b in bookings):
                        transition(asn,bookings,'Delivered',actor=None,description='Confirmed physical delivery synchronized before overdue processing.',system_generated=True)
                        outcome='delivered'
                    else:
                        dates=', '.join(sorted({b.delivery_date.strftime('%d-%m-%Y') for b in bookings}))
                        reason=f'Automatically moved to Review because the scheduled Delivery Date of {dates} passed without successful delivery completion (Asia/Riyadh). Applicable stock reservations and Sales PO commitments released.'
                        transition(asn,bookings,'Review',actor=None,description=reason,system_generated=True,_overdue=True)
                        outcome='review'
                    db.session.commit();result[outcome]+=1
                    if outcome=='review':result['closed']+=1
                except ValueError:
                    db.session.rollback();result['needs_review'].append(str(identity))
                except Exception:
                    db.session.rollback();raise
            app.extensions['asn_overdue_cursor_0235']=candidates[-1] if len(candidates)==limit else 0
            app.extensions['asn_overdue_backlog_0235']=len(candidates)==limit
            if result['needs_review']:LOG.warning('Overdue ASN history requires review for IDs: %s', ', '.join(result['needs_review']))
            return result
        finally:db.session.remove()
