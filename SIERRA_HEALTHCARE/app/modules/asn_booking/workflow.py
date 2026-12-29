"""Bounded, read-only ASN lifecycle facts for the existing workflow bar."""
from collections import defaultdict

from sqlalchemy import case, func, select, union_all
from sqlalchemy.orm import joinedload

from apex_runtime.workflow import StageAccumulator, line, workflow
from SIERRA_HEALTHCARE.app.core.models import AuditEvent, User
from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import booking_positions_statement
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsBatchAllocation, OperationsBatchAllocationLine, OperationsBooking, OperationsOrderLine,
)
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import (
    TransferOut, TransferOutLine, TransferOutReplacementOriginalLine,
    TransferOutReturn, TransferOutReturnLine,
)
from . import services


def _physical(bookings):
    # The same explicit-owner, replacement-owner and legacy header FKs used by
    # the canonical stock lifecycle; no reference or batch text is matched.
    owners = {b.fulfillment_owner_booking_id or b.id:
        b.fulfillment_owner_booking or b for b in bookings}
    transfers = {b.transfer_out_id: b.id for b in owners.values() if b.transfer_out_id}
    L, P = TransferOutLine, TransferOutReplacementOriginalLine
    explicit = select(L.id).where(L.operations_booking_id.in_(owners))
    replacement = (select(L.id).join(P, P.id == L.replacement_pair_id)
        .where(L.operations_booking_id.is_(None), P.operations_booking_id.in_(owners)))
    legacy = (select(L.id).outerjoin(P, P.id == L.replacement_pair_id)
        .where(L.operations_booking_id.is_(None), P.operations_booking_id.is_(None),
            L.transfer_out_id.in_(transfers)))
    ids = union_all(explicit, replacement, legacy).subquery()
    physical = list(db.session.scalars(select(L).join(TransferOut,
        TransferOut.id == L.transfer_out_id).options(joinedload(L.replacement_pair))
        .where(L.id.in_(select(ids.c.id)), TransferOut.status == 'Confirmed').order_by(L.id)))
    returned = list(db.session.scalars(select(TransferOutReturnLine)
        .join(TransferOutReturn, TransferOutReturn.id == TransferOutReturnLine.return_id)
        .options(joinedload(TransferOutReturnLine.return_transaction))
        .where(TransferOutReturnLine.transfer_out_line_id.in_([p.id for p in physical]),
            TransferOutReturn.status == 'Confirmed')
        .order_by(TransferOutReturn.confirmed_at, TransferOutReturn.id, TransferOutReturnLine.id))) if physical else []
    back_by_line = defaultdict(int)
    for row in returned:
        back_by_line[row.transfer_out_line_id] += row.return_qty
    issued, back = defaultdict(int), defaultdict(int)
    for row in physical:
        owner = row.operations_booking_id or (
            row.replacement_pair.operations_booking_id if row.replacement_pair else None) or transfers.get(row.transfer_out_id)
        issued[owner] += row.quantity
        back[owner] += back_by_line[row.id]
    return issued, back, returned


def _event(asn_id, *conditions, newest=True):
    A = AuditEvent
    reason = func.coalesce(func.nullif(A.event_metadata['after']['reason'].astext, ''),
        func.nullif(A.event_metadata['after']['system_description'].astext, ''))
    return db.session.execute(select(A.id, A.created_at, User.username, reason.label('reason'),
        A.event_metadata['after']['system_generated'].astext.label('system_generated'),
        A.event_metadata['after']['reason'].astext.label('raw_reason'),
        A.event_metadata['after']['excel_import'].astext.label('excel_import'),
        A.event_metadata['after']['system_description'].astext.label('description'))
        .outerjoin(User, User.id == A.actor_id)
        .where(A.entity_type == 'asn_booking', A.entity_id == asn_id, *conditions)
        .order_by(A.id.desc() if newest else A.id.asc()).limit(1)).one_or_none()


def project(provider, identity, *, detail_key=None, page=1):
    asn = services.get_header(provider.user, identity)
    status = services.effective_status(asn)
    A, B = AuditEvent, OperationsBooking
    approved = status == 'Approved' or (status != 'New' and bool(db.session.scalar(
        select(A.id).where(A.entity_type == 'asn_booking', A.entity_id == identity,
            A.event_metadata['after']['status'].astext == 'Approved').limit(1))))
    names = (('created', 'Created'), ('approved', 'Approved'), ('allocated', 'Allocated'),
        ('delivered', 'Delivered'), ('released_allocations', 'Released Allocations'),
        ('consumed_allocations', 'Allocation Used'), ('returned', 'Returned'), ('net', 'Net Delivered'))
    notes = {
        'allocated': 'Current active allocation. Consumed and released reservations are not active stock.',
        'delivered': 'Confirmed physical Transfer Out evidence.',
        'released_allocations': 'Historical reservation transactions; excluded from current active allocation. Reallocation cycles remain separate.',
        'consumed_allocations': 'Historical reservation transactions; excluded from current active allocation. Reallocation cycles remain separate.',
        'returned': 'Confirmed returned quantity, not the whole original delivery.',
        'net': 'Original physical delivery less confirmed returns.',
    }
    accumulators = {key: StageAccumulator(key, label, detail=key == detail_key, page=page,
        note=notes.get(key), **({'state': 'completed'} if key in ('released_allocations', 'consumed_allocations')
            else {'state': 'returned'} if key == 'returned' else {})) for key, label in names}
    membership = (select(B.id).join(OperationsOrderLine,
        OperationsOrderLine.id == B.operations_entry_id).where(B.booking_header_id == identity))
    scope = services.line_visibility_predicate(provider.user)
    if scope is not None:
        membership = membership.where(scope)
    cursor, scheduled = 0, None
    return_events = {}
    while True:
        ids = list(db.session.scalars(membership.where(B.id > cursor).order_by(B.id).limit(250)))
        if not ids:
            break
        bookings = list(db.session.scalars(select(B).options(
            joinedload(B.operations_entry).joinedload(OperationsOrderLine.item),
            joinedload(B.replacement_item), joinedload(B.transfer_out),
            joinedload(B.fulfillment_owner_booking)).where(B.id.in_(ids)).order_by(B.id)))
        positions = booking_positions_statement(booking_ids=ids).subquery()
        allocated = dict(db.session.execute(select(positions.c.booking_id,
            func.sum(positions.c.quantity)).group_by(positions.c.booking_id)).all())
        issued, returned, events = _physical(bookings)
        for event in events:
            record = event.return_transaction
            return_events[record.id] = (record.return_ref, record.confirmed_at, record.reason)
        for b in bookings:
            entry = b.operations_entry
            scheduled = scheduled or b.delivery_date
            label = provider.label(entry)
            for key, done in (('created', b.booked_qty), ('approved', b.booked_qty if approved else 0)):
                accumulators[key].add(line(b.id, label, b.booked_qty, done, unit=provider.unit(entry)))
            owner = b.fulfillment_owner_booking_id or b.id
            qty = int(b.actual_fulfillment_qty or b.booked_qty)
            for key, done in (('allocated', allocated.get(b.id, 0)), ('delivered', issued[owner]),
                    ('returned', returned[owner]), ('net', max(0, issued[owner] - returned[owner]))):
                accumulators[key].add(line(b.id, label, issued[owner] if key in ('returned', 'net') else qty,
                    done, unit=provider.unit(b.replacement_item or entry),
                    reference=b.transfer_out.transfer_ref if key != 'allocated' and b.transfer_out else b.booking_ref,
                    at=b.delivered_at if key in ('delivered', 'net') else None,
                    reason=b.cancellation_reason if b.status == 'CANCELLED' else None))
        cursor = ids[-1]
    # Allocation history has its own permanent-ID cursor. One busy ASN cannot
    # materialize thousands of old allocation objects just to render its bar.
    G, S = OperationsBatchAllocation, OperationsBatchAllocationLine
    # Earlier issues on a partially fulfilled reservation are still delivered.
    # Count only the unissued remainder in Released Allocations, as in the
    # per-location history. Keep the bounded group cursor and one SQL statement.
    issued_units = (select(func.sum(S.issued_qty)).where(S.allocation_id == G.id)
                    .correlate(G).scalar_subquery())
    amount = case((G.status == 'RELEASED',
                   func.greatest(0, G.allocated_qty - func.coalesce(issued_units, 0))),
                  else_=G.allocated_qty)
    cursor = 0
    while True:
        groups = list(db.session.execute(select(G, amount).options(joinedload(G.item), joinedload(G.releaser))
            .where(G.operations_booking_id.in_(membership), G.status.in_(('RELEASED', 'CONSUMED')), G.id > cursor)
            .order_by(G.id).limit(250)))
        if not groups:
            break
        for group, quantity in groups:
            key = 'released_allocations' if group.status == 'RELEASED' else 'consumed_allocations'
            accumulators[key].add(line(group.id, group.allocation_ref, int(quantity), int(quantity),
                unit=provider.unit(group), reference=group.allocation_ref, at=group.released_at,
                actor=group.releaser.username if group.releaser else None, reason=group.release_reason))
        cursor = groups[-1][0].id
    created = accumulators['created'].result()
    created['evidence'].update(at=str(asn.header.created_at), reference=asn.asn_number)
    if asn.header.creator:
        created['evidence']['actor'] = asn.header.creator.username
    stages = [created, accumulators['approved'].result()]
    if status == 'Review':
        review = _event(identity, A.action.in_(('asn_status', 'asn_reconciled', 'asn_reopened')),
            A.event_metadata['after']['status'].astext == 'Review',
            func.coalesce(A.event_metadata['before']['status'].astext, '') != 'Review')
        stages.append(provider.event('review', 'Review Required', False, state='review',
            reason=((review.description or review.raw_reason) if review else None) or 'Non-delivery reason is required.'))
    stages.append(provider.event('scheduled', 'Scheduled', bool(scheduled), at=scheduled))
    stages.extend(accumulators[key].result() for key in ('allocated', 'delivered'))
    stages.extend(accumulators[key].result() for key in ('released_allocations', 'consumed_allocations')
        if accumulators[key].total)
    if return_events:
        result = accumulators['returned'].result()
        result['evidence'].update(history='; '.join(f'{ref} · {when} · {reason}'
            for ref, when, reason in return_events.values()),
            returns='; '.join(sorted({row[0] for row in return_events.values()})))
        stages.extend((result, accumulators['net'].result()))
    if status in ('Cancelled', 'Rejected', 'Not Delivered'):
        closure = _event(identity, A.action == 'asn_status',
            A.event_metadata['after']['status'].astext == asn.status,
            func.coalesce(A.event_metadata['before']['status'].astext, '') != asn.status)
        if closure is None:
            closure = _event(identity, A.action.in_(('asn_status', 'asn_created')),
                A.event_metadata['after']['status'].astext == asn.status, newest=False)
        from .lifecycle import NO_REASON
        stages.append(provider.event('closed', status, False,
            state='cancelled' if status == 'Cancelled' else 'rejected' if status == 'Rejected' else 'review',
            at=to_business_tz(closure.created_at).strftime('%d %b %Y') if closure else '—',
            actor=(closure.username or ('System' if closure.system_generated == 'true' else '—')) if closure else '—',
            reason=(closure.raw_reason if closure else None) or ('—' if closure and closure.excel_import=='true' else NO_REASON)))
    reopened = _event(identity, A.action.in_(('asn_status', 'asn_reopened')),
        A.event_metadata['before']['status'].astext.in_(('Cancelled', 'Rejected', 'Not Delivered')),
        A.event_metadata['after']['status'].astext.in_(('New', 'Approved')),
        func.coalesce(func.nullif(A.event_metadata['after']['reason'].astext, ''),
            func.nullif(A.event_metadata['after']['system_description'].astext, '')).is_not(None))
    if reopened:
        stages.append(provider.event('reopened', 'Reopened', True, state='reopened',
            at=to_business_tz(reopened.created_at).strftime('%d %b %Y %I:%M %p %Z'),
            actor=reopened.username or 'System', reason=reopened.reason, reference=asn.asn_number))
    return workflow('asn', identity, asn.asn_number, stages,
        note='One ASN, one PO line. Allocations and physical delivery are separate.')
