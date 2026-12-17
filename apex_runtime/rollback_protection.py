"""Protect rows introduced by a newer writer during drain or code rollback."""
from flask import current_app
from sqlalchemy import event, inspect, text
from werkzeug.exceptions import Conflict
from .evolution import BASE


def install(workspace):
    from .notification_state import module
    Session = module('independent.database',workspace).IsolatedSession
    if getattr(Session,'_rollback_protection',False):
        return
    Session._rollback_protection=True

    @event.listens_for(Session,'before_flush')
    def protect(session,*_):
        check = current_app.extensions.get('apex_schema_check')
        if not check or check.observed == BASE[workspace]:
            return
        requests, invoices, lines, adjustments = set(),set(),set(),set()
        for obj in session.dirty | session.deleted | session.new:
            name = getattr(getattr(obj,'__table__',None),'name','')
            state = inspect(obj)
            def changed(*fields):
                return (obj in session.deleted or obj in session.new
                        or any(state.attrs[key].history.has_changes() for key in fields if key in state.attrs))
            if name=='stock_adjustment_requests' and obj.id and changed('status','decided_by'):
                adjustments.add(obj.id)
            if workspace!='healthcare':
                continue
            if name=='delivery_requests' and obj.id and session.is_modified(obj,include_collections=False):
                requests.add(obj.id)
            elif name in ('delivery_request_lines','delivery_request_offers','customer_delivery_shipments'):
                requests.add(obj.delivery_request_id)
            elif name=='invoices' and obj.id and changed('is_deleted','invoice_number'):
                invoices.add(obj.id)
            elif name=='invoice_lines' and changed('invoice_qty','cancelled_qty','amendment_qty_delta',
                    'item_id','operations_order_line_id','operations_order_id'):
                invoices.add(obj.invoice_id)
            elif name in ('invoice_cancellations','customer_delivery_connection_corrections'):
                invoices.add(obj.invoice_id)
            elif name in ('customer_delivery_coverages','customer_delivery_reconciliation_coverages',
                          'customer_booking_invoice_allocations','customer_delivery_reconciliation_commitments'):
                lines.add(obj.invoice_line_id)
        if not any((requests, invoices, lines, adjustments)):
            return
        connection=session.connection()
        reason='This record uses a newer workflow. Reopen it on the upgraded application before making changes.'
        if adjustments and connection.scalar(text("""
            SELECT EXISTS (SELECT FROM public.stock_adjustment_requests
              WHERE id=ANY(:ids) AND remarks IS NOT NULL)
            """),{'ids':sorted(adjustments)}):
            raise Conflict(reason)
        if workspace!='healthcare':
            return
        if requests and connection.scalar(text("""
            SELECT EXISTS (SELECT FROM public.delivery_requests
              WHERE id=ANY(:ids) AND celiac_hospital_id IS NOT NULL)
            """),{'ids':sorted(requests-{None})}):
            raise Conflict(reason)
        if not (invoices or lines or requests):
            return
        if not connection.scalar(text("SELECT to_regclass('public.celiac_note_invoices') IS NOT NULL")):
            return
        if connection.scalar(text("""
            SELECT EXISTS (SELECT FROM public.celiac_note_invoices a WHERE a.active AND
              (a.invoice_id=ANY(CAST(:invoices AS bigint[])) OR a.invoice_id IN
                (SELECT invoice_id FROM public.invoice_lines WHERE id=ANY(CAST(:lines AS bigint[])))))
              OR EXISTS (SELECT FROM public.delivery_requests WHERE id=ANY(CAST(:requests AS bigint[]))
                         AND celiac_note_id IS NOT NULL)
            """),{'invoices':sorted(invoices-{None}), 'lines':sorted(lines-{None}),
                  'requests':sorted(requests-{None})}):
            raise Conflict(reason)

