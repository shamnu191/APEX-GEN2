"""Read original ASN authorship without treating a later edit as creation.

The booking header stores the original creator. The immutable ``asn_created``
audit records whether the successful creation was an Excel import. Both ASN
details and Request Report use this helper; reading it never writes history.
"""
from __future__ import annotations

from sqlalchemy import BigInteger, and_, case, cast, func, or_, select

from SIERRA_HEALTHCARE.app.core.models import AuditEvent, SalesProfile, User
from SIERRA_HEALTHCARE.app.core.timezone import format_business_datetime
from SIERRA_HEALTHCARE.app.core.upload_contracts import chunks
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBookingHeader
from .models import ASNBooking

NOT_RECORDED = 'Not Recorded'


def _created_event_conditions():
    return (AuditEvent.module == 'asn_booking',
        AuditEvent.entity_type == 'asn_booking', AuditEvent.action == 'asn_created')


def _snapshot_id_expression(value):
    """Ignore malformed historical metadata instead of failing a report query."""
    text = value.as_string()
    valid = and_(text.op('~')(r'^[1-9][0-9]{0,18}$'),
        or_(func.length(text) < 19, text <= '9223372036854775807'))
    return case((valid, cast(text, BigInteger)), else_=None)


def asn_original_actor_expression(header=OperationsBookingHeader):
    """Composable ID expression for exact server-side Requested By filters.

    Only the first actual creation event is eligible. Excel updates, approval,
    allocation and Transfer Out actors cannot replace the original attribution.
    ``header`` may be an ORM alias used by the caller's scoped report query.
    """
    after = AuditEvent.event_metadata['after']
    imported_flag = case((func.jsonb_typeof(after['imported']) == 'boolean',
        after['imported'].as_string()), else_=None)
    imported = or_(imported_flag == 'true',
        and_(or_(imported_flag.is_(None), imported_flag.not_in(('true', 'false'))),
            after['creation_method'].as_string() == 'EXCEL_UPLOAD'))
    actor = case((imported, func.coalesce(AuditEvent.actor_id,
        _snapshot_id_expression(after['uploaded_by_user_id']), header.created_by,
        _snapshot_id_expression(after['created_by_user_id']))),
        else_=func.coalesce(header.created_by, AuditEvent.actor_id,
            _snapshot_id_expression(after['created_by_user_id'])))
    original = (select(actor).where(*_created_event_conditions(),
        AuditEvent.entity_id == header.id)
        .order_by(AuditEvent.created_at, AuditEvent.id).limit(1)
        .correlate(header).scalar_subquery())
    return func.coalesce(original, header.created_by)


def _recorded_id(value):
    if isinstance(value, bool):
        return None
    try:
        number = int(str(value))
    except (ValueError, TypeError):
        return None
    return number if 0 < number <= 9223372036854775807 else None


def _creation_method(after):
    if after.get('imported') is True:
        return 'Excel Upload'
    if after.get('imported') is False:
        return 'Manual Entry'
    method = after.get('creation_method')
    return {'EXCEL_UPLOAD': 'Excel Upload', 'MANUAL_ENTRY': 'Manual Entry'}.get(
        method, NOT_RECORDED) if isinstance(method, str) else NOT_RECORDED


def _creation_after(event):
    metadata = event.event_metadata if event and isinstance(event.event_metadata, dict) else {}
    after = metadata.get('after')
    return after if isinstance(after, dict) else {}


def asn_authorship_by_ids(ids, *, session=None):
    """Batch immutable origin information for already-authorized ASN IDs.

    Output keys are integer ASN IDs for existing batch consumers. Persistent
    identities in each value are strings, safe for BIGINT JSON/browser use.
    Reports may supply their own read-only snapshot session.
    """
    session = db.session if session is None else session
    ids = sorted({_recorded_id(value) for value in ids} - {None})
    headers, events = {}, {}
    for batch in chunks(ids):
        for row in session.execute(select(ASNBooking.id,
                OperationsBookingHeader.created_at, OperationsBookingHeader.created_by)
                .join(OperationsBookingHeader, OperationsBookingHeader.id == ASNBooking.id)
                .where(ASNBooking.id.in_(batch))):
            headers[int(row.id)] = row
        statement = (select(AuditEvent.entity_id, AuditEvent.actor_id,
                AuditEvent.created_at, AuditEvent.event_metadata, AuditEvent.id)
            .where(*_created_event_conditions(), AuditEvent.entity_id.in_(batch))
            .order_by(AuditEvent.entity_id, AuditEvent.created_at, AuditEvent.id)
            .distinct(AuditEvent.entity_id))
        for event in session.execute(statement):
            events[int(event.entity_id)] = event
    user_ids = {int(row.created_by) for row in headers.values() if row.created_by}
    for event in events.values():
        if event.actor_id:
            user_ids.add(int(event.actor_id))
        after = _creation_after(event)
        user_ids.update(value for key in ('created_by_user_id', 'uploaded_by_user_id')
            if (value := _recorded_id(after.get(key))) is not None)
    names = {}
    for batch in chunks(sorted(user_ids)):
        names.update(session.execute(select(User.id,
            func.coalesce(func.nullif(SalesProfile.display_name, ''), User.username))
            .outerjoin(SalesProfile, SalesProfile.user_id == User.id)
            .where(User.id.in_(batch))).all())
    result = {}
    for asn_id, header in headers.items():
        event = events.get(asn_id)
        after = _creation_after(event)
        method = _creation_method(after)
        creator_id = (header.created_by or (event.actor_id if event else None)
            or _recorded_id(after.get('created_by_user_id')))
        uploader_id = ((event.actor_id if event else None)
            or _recorded_id(after.get('uploaded_by_user_id')) or creator_id) if method == 'Excel Upload' else None

        def name(user_id, key):
            if user_id is None:
                return NOT_RECORDED
            if user_id in names:
                return names[user_id]
            if _recorded_id(after.get(key + '_user_id')) == user_id:
                recorded = after.get(key + '_name')
                if isinstance(recorded, str) and recorded.strip():
                    return recorded.strip()
            return NOT_RECORDED

        creator = name(creator_id, 'created_by')
        uploader = name(uploader_id, 'uploaded_by') if method == 'Excel Upload' else None
        requester_id = uploader_id if method == 'Excel Upload' else creator_id
        requester = uploader if method == 'Excel Upload' else creator
        created_at = header.created_at or (event.created_at if event else None)
        result[asn_id] = {
            'asn_id': str(asn_id),
            'created_at': created_at.isoformat() if created_at else None,
            'created_at_display': format_business_datetime(created_at) if created_at else NOT_RECORDED,
            'creator_id': str(creator_id) if creator_id else None, 'created_by': creator,
            'creation_method': method,
            'uploader_id': str(uploader_id) if uploader_id else None, 'uploaded_by': uploader,
            'requester_id': str(requester_id) if requester_id else None,
            'requested_by': requester or NOT_RECORDED,
            'attribution_source': ('ASN Uploader' if method == 'Excel Upload' else 'ASN Creator')
                if requester_id else NOT_RECORDED,
            'creation_audit_id': str(event.id) if event else None,
        }
    return result
