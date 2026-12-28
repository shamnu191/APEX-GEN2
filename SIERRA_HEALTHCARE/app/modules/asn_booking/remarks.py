"""Read-only ASN line remarks shared by the editor and the Excel writer."""
from sqlalchemy import and_, case, func, select

from SIERRA_HEALTHCARE.app.core.models import AuditEvent
from .models import STATUSES, UNSUCCESSFUL


LABELS = {
    'Cancelled': 'Cancellation reason',
    'Rejected': 'Rejection reason',
    'Not Delivered': 'Non-delivery reason',
}
_PLACEHOLDERS = {s.casefold() for s in STATUSES} | {
    'no reason recorded', 'no cancellation reason recorded', 'cancelled asn',
    'asn cancelled', 'asn booking cancelled', 'canceled', 'asn canceled',
    'canonical outstanding asn reservation and po commitment reconciliation',
    'none', 'n/a', '-', '—',
}


def recorded_reason(value, number):
    from .lifecycle import NO_REASON
    if not isinstance(value, str):
        return ''
    clean = value.strip()
    folded = ' '.join(clean.casefold().replace('_', ' ').split()).rstrip('.')
    if not folded or folded in _PLACEHOLDERS or folded == NO_REASON.casefold().rstrip('.'):
        return ''
    reference = ' '.join(str(number or '').casefold().replace('_', ' ').split()).rstrip('.')
    if folded in {reference, 'asn ' + reference, 'asn: ' + reference}:
        return ''
    return clean


def line_remarks(original_remarks, status, closure_information, cancellation_reason, asn_number):
    """A legacy reason belongs only to its own authorized child booking."""
    note = (original_remarks or '').strip()
    if status not in LABELS:
        return note
    closure = closure_information or {}
    if closure.get('final_status')==status and closure.get('reason')=='—':
        return note or '—'
    reason = recorded_reason(closure.get('reason'), asn_number) if closure.get('final_status') == status else ''
    if not reason and status == 'Cancelled':
        reason = recorded_reason(cancellation_reason, asn_number)
    if reason:
        message = f'{LABELS[status]} — {reason}'
    elif status == 'Cancelled':
        message = 'No cancellation reason recorded'
    else:
        return note
    return '\n'.join(part for part in (note, message) if part)


def current_cycle():
    """Omit all closures that have since been reopened, including legacy ones."""
    later = AuditEvent.__table__.alias('asn_later_reopen')
    return ~select(later.c.id).where(
        later.c.entity_type == 'asn_booking',
        later.c.entity_id == AuditEvent.entity_id,
        later.c.action == 'asn_reopened',
        later.c.id > AuditEvent.id,
    ).correlate(AuditEvent).exists()


def closure_rows(headers):
    """Bulk equivalent of lifecycle.closure_information for the filtered export.

    Prefer the last actual transition, then the first historical creation or
    status fact within this cycle. Resolve one row per ASN before joining any
    booking lines or batch positions. Reconciliation descriptions are excluded.
    """
    event = AuditEvent
    meta = event.event_metadata
    transition = and_(event.action == 'asn_status',
                      func.coalesce(meta['before']['status'].astext, '') != headers.c.status)
    return (select(event.entity_id.label('asn_id'),
                   case((and_(meta['after']['excel_import'].astext=='true',
                              meta['after']['reason'].astext==''),'—'),
                        else_=meta['after']['reason'].astext).label('reason'))
            .select_from(event).join(headers, headers.c.id == event.entity_id)
            .where(headers.c.status.in_(UNSUCCESSFUL), event.entity_type == 'asn_booking',
                   event.action.in_(('asn_status', 'asn_created')),
                   meta['after']['status'].astext == headers.c.status, current_cycle())
            .distinct(event.entity_id)
            .order_by(event.entity_id, case((transition, event.id)).desc().nulls_last(), event.id)
            .subquery('asn_export_closure'))
