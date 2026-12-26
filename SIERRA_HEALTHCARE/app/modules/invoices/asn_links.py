"""Maintain the invoice's ASN references inside the owning Healthcare transaction.

Connections are financial line IDs or confirmed physical evidence. The JSON
projection is for display and review. It never authorizes a link or delivery.
"""
from collections import defaultdict
from datetime import date
from types import SimpleNamespace

from flask import has_request_context
from flask_login import current_user
from sqlalchemy import event, inspect, select, text
from sqlalchemy.orm import lazyload

from ...core.references import reserve_serial_references
from ...core.timezone import utcnow
from ...extensions import db
from .models import Invoice, InvoiceLine, InvoiceWorkflow


# Keep both directions in one definition. Reconciliation can cover multiple
# physical rows. Only the original booking for the exact invoice line counts.
_SOURCES = (
    ("allocation", """customer_booking_invoice_allocations x
        JOIN operations_bookings b ON b.id=x.booking_id""",
        "x.revoked_correction_id IS NULL AND x.quantity>0"),
    ("transfer", """customer_delivery_coverages x
        JOIN customer_delivery_shipments s ON s.id=x.shipment_id
        JOIN transfer_outs t ON t.id=s.transfer_out_id AND t.status='Confirmed'
        JOIN operations_bookings b ON b.id=s.operations_booking_id""",
        "x.revoked_correction_id IS NULL AND x.covered_qty>0"),
    ("reconciliation", """customer_delivery_reconciliation_coverages x
        JOIN customer_delivery_reconciliations r ON r.id=x.reconciliation_id
        JOIN customer_delivery_reconciliation_physical rp ON rp.reconciliation_id=r.id
        JOIN customer_delivery_physical p ON p.id=rp.delivery_physical_id
        JOIN customer_delivery_shipments s ON s.id=p.shipment_id
        JOIN transfer_outs t ON t.id=s.transfer_out_id AND t.status='Confirmed'
        JOIN operations_bookings b ON b.id=s.operations_booking_id""",
        "r.revoked_correction_id IS NULL AND x.covered_qty>0 AND rp.physical_qty>0"),
)


def _links(by_header=False):
    scope = 'b.booking_header_id=ANY(:ids)' if by_header else 'l.invoice_id=ANY(:ids)'
    arms = [f"""SELECT l.invoice_id, l.id AS line_id, b.id AS booking_id, b.booking_header_id AS aid,
                b.delivery_date, '{kind}' AS source
        FROM {source} JOIN invoice_lines l ON l.id=x.invoice_line_id
        WHERE {condition} AND {scope} AND l.operations_order_line_id=b.operations_entry_id AND l.item_id=b.item_id"""
        for kind, source, condition in _SOURCES]
    # An explicit Status Updates selection and a preserved historical line ID
    # are evidence only when the exact line belongs to this ASN. Never revive a
    # revoked allocation by falling back to an old workflow pointer.
    for kind, source, key in (
            ('explicit', 'invoice_workflows w JOIN invoice_lines l ON l.invoice_id=w.invoice_id',
             "COALESCE(w.asn_sources->>'origin','explicit')='explicit'"),
            ('archive', 'invoice_line_workflows w JOIN invoice_lines l ON l.id=w.invoice_line_id', 'true')):
        arms.append(f"""SELECT l.invoice_id,l.id,b.id,b.booking_header_id,b.delivery_date,'{kind}'
            FROM {source} JOIN operations_bookings b ON b.booking_header_id=w.asn_booking_id
              AND b.operations_entry_id=l.operations_order_line_id AND b.item_id=l.item_id
            WHERE {scope} AND {key} AND NOT EXISTS (
                SELECT 1 FROM customer_booking_invoice_allocations z
                JOIN operations_bookings orig ON orig.id=z.booking_id
                WHERE z.invoice_line_id=l.id AND orig.booking_header_id=b.booking_header_id
                  AND z.revoked_correction_id IS NOT NULL)
              AND NOT EXISTS (
                SELECT 1 FROM customer_delivery_coverages z
                JOIN customer_delivery_shipments s ON s.id=z.shipment_id
                JOIN operations_bookings orig ON orig.id=s.operations_booking_id
                WHERE z.invoice_line_id=l.id AND orig.booking_header_id=b.booking_header_id
                  AND z.revoked_correction_id IS NOT NULL)
              AND NOT EXISTS (
                SELECT 1 FROM customer_delivery_reconciliation_coverages z
                JOIN customer_delivery_reconciliations r ON r.id=z.reconciliation_id
                JOIN customer_delivery_reconciliation_physical rp ON rp.reconciliation_id=r.id
                JOIN customer_delivery_physical p ON p.id=rp.delivery_physical_id
                JOIN customer_delivery_shipments s ON s.id=p.shipment_id
                JOIN operations_bookings orig ON orig.id=s.operations_booking_id
                WHERE z.invoice_line_id=l.id AND orig.booking_header_id=b.booking_header_id
                  AND r.revoked_correction_id IS NOT NULL)""")
    union = ' UNION ALL '.join(arms)
    return f"""SELECT DISTINCT e.invoice_id,e.aid,a.asn_number,e.delivery_date,e.source
        FROM ({union}) e JOIN asn_booking_headers a ON a.id=e.aid
        JOIN invoice_lines il ON il.id=e.line_id
        JOIN operations_order_lines ol ON ol.id=il.operations_order_line_id
          AND ol.operations_order_id=il.operations_order_id AND ol.item_id=il.item_id"""


def _facts(ids):
    facts = defaultdict(dict)
    for iid, aid, number, when, source in db.session.execute(text(_links()), dict(ids=sorted(ids))):
        item = facts[iid].setdefault(aid, {'number':number, 'dates':set(), 'sources':set()})
        item['dates'].add(when)
        item['sources'].add(source)
    return facts


def _date(value):
    return value.isoformat() if value else None


def _values(invoice, workflow):
    return dict(asn_number=invoice.asn_number, asn_booking_id=str(workflow.asn_booking_id) if workflow and workflow.asn_booking_id else None,
                asn_delivery_date=_date(workflow.asn_delivery_date) if workflow else None,
                sources=(workflow.asn_sources if workflow else None) or {})


def _project(before, facts, previous_names, previous_dates):
    old = before['sources']
    number, when, pointer = before['asn_number'],before['asn_delivery_date'],before['asn_booking_id']
    prior = old.get('entries', [])
    prior_numbers = [e['number'] for e in prior]
    prior_dates = [e['date'] for e in prior]
    previous = ' - '.join(prior_numbers)
    known_date = max(prior_dates) if prior_dates and all(prior_dates) else None
    if not facts:
        if not prior:
            return None
        # When the last automated connection is revoked, remove only the
        # fields it supplied. Preserve deliberately maintained references.
        keep_number = bool(old.get('manual') or number != previous)
        keep_date = bool(old.get('manual_date') or when != known_date)
        return dict(asn_number=number if keep_number else None,
                    asn_booking_id=None, asn_delivery_date=when if keep_date else None,
                    sources={})
    pairs, ambiguous = [], False
    for aid, f in sorted(facts.items()):
        if len(f['dates']) != 1:
            ambiguous = True
        pairs.append(dict(id=str(aid), number=f['number'],
                          date=_date(next(iter(f['dates']))) if len(f['dates']) == 1 else None))
    numbers = [e['number'] for e in pairs]
    dates = [e['date'] for e in pairs]
    joined = ' - '.join(numbers) or None
    # Like consolidation, the legacy scalar only represents completion of
    # scheduling. Every distinct reference has its own date in the projection.
    scheduled = max(dates) if dates and all(dates) else None
    manual_number = bool(number and number != previous and number != joined)
    manual_date = bool(when and when != known_date and when != scheduled)
    if not prior:
        # A first-time rename or reschedule can occur before the recovery worker.
        if number and number == ' - '.join(previous_names.get(int(p['id']),p['number']) for p in pairs):
            manual_number = False
        if len(pairs)==1 and when and when in previous_dates.get(int(pairs[0]['id']),set()):
            manual_date = False
    if (number and len(numbers)>1 and number in numbers and
            ((not prior and not pointer) or any(e['number']==number and e['id']==pointer for e in pairs))):
        manual_number = False
        if when == next(p['date'] for p in pairs if p['number']==number):
            manual_date = False
    # A manual correction stays independent until the user resolves the
    # discrepancy. A conflicting manual number cannot inherit a booking date.
    if old.get('manual') and number != joined:
        manual_number = True
    if old.get('manual_date') and when != scheduled:
        manual_date = True
    if manual_number and number:
        import re
        parts = re.split(r'(\s+-\s+|\s*[,;|\n]\s*)', number)
        for pair in pairs:
            was = previous_names.get(int(pair['id']))
            if was:
                for index in range(0, len(parts), 2):
                    if parts[index].strip() == was:
                        parts[index] = pair['number']
        number = ''.join(parts)
        manual_number = number != joined
    has_allocation = any(f['sources'] - {'explicit','archive'} for f in facts.values())
    origin = 'connection' if has_allocation else 'archive' if any('archive' in f['sources'] for f in facts.values()) else 'explicit'
    # A manually selected booking may coexist with another verified
    # connection. Keep its real FK as well as the transactional line links.
    pinned = next((str(k) for k, f in facts.items() if f['sources'] == {'explicit'}), None)
    if pinned:
        origin = 'explicit'
    foreign = bool(pointer and int(pointer) not in facts and pointer not in {p['id'] for p in prior})
    conflict = bool(manual_number or manual_date or ambiguous or foreign)
    snapshot = dict(entries=pairs,origin=origin,review=conflict,manual=manual_number,manual_date=manual_date)
    if conflict:
        snapshot['verified_numbers'] = joined
    return dict(asn_number=number if manual_number or foreign else joined,
                asn_booking_id=pointer if foreign else pinned or (pairs[0]['id'] if len(pairs)==1 else None),
                asn_delivery_date=when if conflict else scheduled, sources=snapshot)


def synchronize(ids, *, actor=None, previous_names=None, previous_dates=None, recovery=False):
    """Lock in ID order, then read all verified relationships in one statement."""
    from .operations_services import record_history
    if not ids:
        return []
    session = db.session
    invs = list(session.scalars(select(Invoice).options(lazyload('*'))
        .where(Invoice.id.in_(ids), Invoice.is_deleted.is_(False), Invoice.status!='CANCELLED')
        .order_by(Invoice.id).with_for_update(of=Invoice).execution_options(populate_existing=True)))
    if not invs:
        return []
    workflows = {w.invoice_id:w for w in session.scalars(select(InvoiceWorkflow)
        .where(InvoiceWorkflow.invoice_id.in_(ids)).order_by(InvoiceWorkflow.invoice_id)
        .with_for_update().execution_options(populate_existing=True))}
    links = _facts(ids)
    actor = actor or SimpleNamespace(id=None,username='APEX · ASN recovery' if recovery else 'APEX · ASN update')
    changed = []
    for invoice in invs:
        wf = workflows.get(invoice.id)
        before = _values(invoice,wf)
        after = _project(before,links[invoice.id],previous_names or {},previous_dates or {})
        if not after or before == after:
            continue
        changed.append((invoice,wf,before,after))
    if not changed:
        return []
    from .reference_workflow import initialize_reference_decisions
    count = sum(wf is None for _,wf,_,_ in changed)
    refs = iter(reserve_serial_references('IWF',count)) if count else None
    histories = iter(reserve_serial_references('IHT',len(changed)))
    now=utcnow()
    for invoice,wf,before,after in changed:
        if wf is None:
            wf = InvoiceWorkflow(invoice_id=invoice.id,workflow_ref=next(refs),
                payment_status='PAID' if invoice.paid else 'PENDING',created_by_user_id=actor.id)
            initialize_reference_decisions(invoice,wf)
            session.add(wf)
        invoice.asn_number=after['asn_number']
        wf.asn_booking_id=int(after['asn_booking_id']) if after['asn_booking_id'] else None
        wf.asn_delivery_date=date.fromisoformat(after['asn_delivery_date']) if after['asn_delivery_date'] else None
        wf.asn_sources=after['sources']
        if invoice.asn_number:
            if not wf.asn_added_at:
                wf.asn_added_at=now
            if not wf.asn_status:
                wf.asn_status='SUBMITTED'
        elif before['asn_number']:
            wf.asn_status=None
        invoice.workflow_version += 1
        if actor.id:
            invoice.updated_by_user_id = wf.updated_by_user_id = actor.id
        if not recovery and (bool(before['asn_number']),bool(before['asn_delivery_date'])) != (bool(after['asn_number']),bool(after['asn_delivery_date'])):
            wf.pending_since=now
        record_history(invoice,actor,'ASN_LINK_REVIEW' if after['sources'].get('review') else 'ASN_LINK_SYNCED',
            before,after,'Reconciled verified invoice links.' if recovery else 'Saved linked ASN booking details.',
            history_reference=next(histories))
    session.flush()
    return [str(invoice.id) for invoice,_,_,_ in changed]


_PENDING = 'hc_invoice_asn_changes'
_ACTIVE = 'hc_projecting_asn'


def _capture(session, *_):
    if session.info.get(_ACTIVE):
        return
    for obj in session.new | session.dirty | session.deleted:
        name = getattr(obj, '__tablename__', '')
        if name not in ('invoice_lines','customer_booking_invoice_allocations','customer_delivery_coverages',
                        'customer_delivery_reconciliation_coverages','customer_delivery_reconciliations',
                        'operations_bookings','invoice_workflows','customer_delivery_shipments'):
            continue
        state = inspect(obj)
        new = obj in session.new
        def touched(key):
            return state.attrs[key].history.has_changes()
        def pending():
            return session.info.setdefault(_PENDING, dict(lines=set(), invoices=set(), headers=set(),
                reconciliations=set(), shipments=set(), dates={}, actor=None))
        if name == 'invoice_lines':
            if not new and any(touched(field) for field in ('operations_order_line_id','item_id','operations_order_id')):
                pending()['invoices'].add(obj.invoice_id)
        elif name == 'operations_bookings':
            if not new and touched('delivery_date') and obj.booking_header_id:
                pending()['headers'].add(obj.booking_header_id)
                old = state.attrs.delivery_date.history.deleted
                if old:
                    pending()['dates'].setdefault(obj.booking_header_id,set()).add(_date(old[0]))
        elif name == 'invoice_workflows':
            if obj.invoice_id and ((touched('asn_booking_id') and (obj.asn_booking_id or obj.asn_sources))
                    or (not new and obj.asn_sources and (touched('asn_delivery_date') or touched('asn_sources')))):
                pending()['invoices'].add(obj.invoice_id)
        elif name == 'customer_delivery_reconciliations':
            if not new and touched('revoked_correction_id'):
                pending()['reconciliations'].add(obj.id)
        elif name == 'customer_delivery_shipments':
            if not new and touched('operations_booking_id'):
                pending()['shipments'].add(obj.id)
        elif obj.invoice_line_id and (new or obj in session.deleted or session.is_modified(obj, include_collections=False)):
            if name == 'customer_booking_invoice_allocations' and not obj.booking_id:
                continue
            pending()['lines'].add(obj.invoice_line_id)
            pending()['lines'].update(state.attrs.invoice_line_id.history.deleted)
            if getattr(obj,'created_by',None):
                pending()['actor']=obj.created_by


def _run(session, pending, actor=None, renames=None):
    if not pending:
        return []
    ids = pending['invoices']
    lines = pending['lines']
    if pending['reconciliations']:
        lines.update(session.scalars(text('SELECT invoice_line_id FROM customer_delivery_reconciliation_coverages '
                                          'WHERE reconciliation_id=ANY(:ids)'),dict(ids=sorted(pending['reconciliations']))))
    if pending['shipments']:
        lines.update(session.scalars(text('SELECT invoice_line_id FROM customer_delivery_coverages '
                                          'WHERE shipment_id=ANY(:ids)'),dict(ids=sorted(pending['shipments']))))
    if lines:
        ids.update(session.scalars(select(InvoiceLine.invoice_id).where(InvoiceLine.id.in_(lines))))
    if pending['headers']:
        ids.update(session.scalars(text(_links(True)),dict(ids=sorted(pending['headers']))))
    if not ids:
        return []
    if actor is None and has_request_context() and current_user.is_authenticated:
        actor=current_user
    if actor is None and pending['actor']:
        from ...core.models import User
        actor=session.get(User,pending['actor'])
    session.info[_ACTIVE]=True
    try:
        return synchronize(ids,actor=actor,previous_names=renames,previous_dates=pending['dates'])
    finally:
        session.info.pop(_ACTIVE,None)


def apply_pending(actor=None, *, renamed=None):
    session = db.session()
    session.flush()
    pending=session.info.pop(_PENDING,None)
    if renamed:
        if pending is None:
            pending=dict(lines=set(),invoices=set(),headers=set(),reconciliations=set(),shipments=set(),dates={},actor=None)
        pending['headers'].update(renamed)
    return _run(session,pending,actor,renamed)


def _before_commit(session):
    if session.in_nested_transaction() or session.info.get(_ACTIVE):
        return
    if session.new or session.dirty or session.deleted:
        session.flush()
    _run(session,session.info.pop(_PENDING,None))


def _savepoint(session, transaction):
    if transaction.nested:
        from copy import deepcopy
        transaction._apex_asn_checkpoint = deepcopy(session.info.get(_PENDING))


def _rollback(session, transaction):
    if transaction.nested:
        saved = getattr(transaction, '_apex_asn_checkpoint', None)
        session.info.pop(_PENDING, None)
        if saved:
            session.info[_PENDING] = saved


def _end(session, transaction):
    if transaction.parent is None:
        session.info.pop(_PENDING,None)
        session.info.pop(_ACTIVE,None)


def install():
    from ...independent.database import IsolatedSession
    if not event.contains(IsolatedSession,'before_flush',_capture):
        event.listen(IsolatedSession,'before_flush',_capture)
        event.listen(IsolatedSession,'before_commit',_before_commit,insert=True)
        event.listen(IsolatedSession,'after_transaction_create',_savepoint)
        event.listen(IsolatedSession,'after_soft_rollback',_rollback)
        event.listen(IsolatedSession,'after_transaction_end',_end)

