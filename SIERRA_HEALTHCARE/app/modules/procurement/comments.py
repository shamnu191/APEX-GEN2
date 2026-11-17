"""Authoritative Procurement PO/line comments; never shipment or Sales PO comments.

All callers must verify page permission and PO visibility. Writes reuse the
Shipment Comments audit, author, reason, optimistic-version and soft-delete rules.
"""
from collections import defaultdict
from sqlalchemy import select
from sqlalchemy.orm import joinedload
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.change_control import normalize_reason, ChangeReasonError
from SIERRA_HEALTHCARE.app.core.security import verify_current_password
from SIERRA_HEALTHCARE.app.core.timezone import format_business_datetime, utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from .models import PurchaseOrder, PurchaseOrderLine
from .comments_models import ProcurementPOComment


class POCommentError(ValueError):
    pass


def text_value(value):
    value = str(value or '').strip()
    if not value:
        raise POCommentError('Comment cannot be blank.')
    if len(value) > 4000:
        raise POCommentError('Comment must be 4,000 characters or fewer.')
    return value


def _reason(value):
    try:
        return normalize_reason(value, label='Comment correction/removal reason')
    except ChangeReasonError as error:
        raise POCommentError(str(error)) from None


def canonical_po(po_id, *, locked=False):
    stmt = select(PurchaseOrder).where(PurchaseOrder.id == int(po_id))
    if locked:
        stmt = stmt.with_for_update()
    po = db.session.scalar(stmt)
    if po is None:
        raise POCommentError('Purchase Order was not found.')
    return po


def canonical_line(po_id, line_id):
    line = db.session.scalar(select(PurchaseOrderLine).where(
        PurchaseOrderLine.id == int(line_id), PurchaseOrderLine.purchase_order_id == int(po_id)))
    if line is None:
        raise POCommentError('That line does not belong to this Purchase Order.')
    return line


def serialize(row, viewer):
    owner = int(row.created_by_user_id) == int(viewer.id)
    return {
        'id': str(row.id), 'line_id': str(row.purchase_order_line_id) if row.purchase_order_line_id else None,
        'text': row.comment_text,
        'author': (row.creator.username if row.creator else 'Former user'),
        'created_at': format_business_datetime(row.created_at),
        'edited_at': format_business_datetime(row.updated_at) if row.updated_at else None,
        'version': (row.updated_at or row.created_at).isoformat(),
        'can_manage': bool(owner or viewer.is_admin),
    }


def list_comments(po_id, viewer, *, line_id=None, page=1, page_size=30):
    canonical_po(po_id)
    stmt = select(ProcurementPOComment).options(joinedload(ProcurementPOComment.creator)).where(
        ProcurementPOComment.purchase_order_id == po_id,
        ProcurementPOComment.is_deleted.is_(False))
    if line_id is None:
        stmt = stmt.where(ProcurementPOComment.purchase_order_line_id.is_(None))
    else:
        canonical_line(po_id, line_id)
        stmt = stmt.where(ProcurementPOComment.purchase_order_line_id == line_id)
    stmt = stmt.order_by(ProcurementPOComment.created_at, ProcurementPOComment.id)
    page = max(1, min(100000, int(page)))
    entries = list(db.session.scalars(stmt.offset((page-1)*page_size).limit(page_size+1)))
    return {'comments': [serialize(row, viewer) for row in entries[:page_size]],
            'page': page, 'per_page': page_size, 'has_more': len(entries)>page_size}


def add_comment(po_id, viewer, content, *, line_id=None):
    po = canonical_po(po_id, locked=True)
    if line_id is not None:
        canonical_line(po.id, line_id)
    row = ProcurementPOComment(purchase_order_id=po.id, purchase_order_line_id=line_id,
        comment_text=text_value(content), created_by_user_id=viewer.id, created_at=utcnow())
    db.session.add(row)
    db.session.flush()
    add_audit_event(module='procurement', action='po_line_comment_created' if line_id else 'po_comment_created',
        entity_type='procurement_po_comment', entity_id=row.id, reference=po.po_ref,
        summary=f'Comment added to {po.po_ref}' + (f' line {line_id}' if line_id else ''),
        actor_id=viewer.id, metadata={'purchase_order_id': str(po.id), 'line_id': str(line_id) if line_id else None})
    return row.id


def _editable(po_id, comment_id, viewer, version, *, line_id):
    canonical_po(po_id)
    stmt = select(ProcurementPOComment).where(
        ProcurementPOComment.id == comment_id, ProcurementPOComment.purchase_order_id == po_id,
        ProcurementPOComment.is_deleted.is_(False))
    stmt = stmt.where(ProcurementPOComment.purchase_order_line_id.is_(None) if line_id is None
                      else ProcurementPOComment.purchase_order_line_id == line_id)
    row = db.session.scalar(stmt.with_for_update())
    if not row:
        raise POCommentError('Active comment not found for this PO / line.')
    if not (viewer.is_admin or int(row.created_by_user_id) == int(viewer.id)):
        raise PermissionError('Only the author or Admin can change this comment.')
    if str(version or '') != (row.updated_at or row.created_at).isoformat():
        raise POCommentError('Comment changed. Reload before editing.')
    return row


def edit_comment(po_id, comment_id, viewer, *, line_id=None, content=None, reason=None, version=None):
    row = _editable(po_id, comment_id, viewer, version, line_id=line_id)
    updated = text_value(content)
    if updated == row.comment_text:
        raise POCommentError('No comment changes to save.')
    old = row.comment_text
    row.comment_text = updated
    row.updated_at = utcnow()
    row.updated_by_user_id = viewer.id
    add_audit_event(module='procurement', action='po_comment_updated', entity_type='procurement_po_comment',
        entity_id=row.id, reference=row.purchase_order.po_ref, actor_id=viewer.id,
        summary=f'Comment {row.id} edited.', metadata={'old_text':old,'new_text':updated,'reason':_reason(reason),
        'line_id':str(row.purchase_order_line_id) if row.purchase_order_line_id else None})


def remove_comment(po_id, comment_id, viewer, *, line_id=None, reason=None, version=None, password=None):
    row = _editable(po_id, comment_id, viewer, version, line_id=line_id)
    correction = _reason(reason)
    if not verify_current_password(viewer, password):
        raise POCommentError('Current password is incorrect.')
    row.is_deleted = True
    row.deleted_at = utcnow()
    row.deleted_by_user_id = viewer.id
    row.delete_reason = correction
    add_audit_event(module='procurement', action='po_comment_removed', entity_type='procurement_po_comment',
        entity_id=row.id, reference=row.purchase_order.po_ref, actor_id=viewer.id,
        summary=f'Comment {row.id} removed from active view.',
        metadata={'previous_text':row.comment_text,'reason':correction,
        'line_id':str(row.purchase_order_line_id) if row.purchase_order_line_id else None})


def comments_by_identity(po_ids, *, line_ids=()):
    """Single bounded read for Excel/PDF. Only caller-authorized PO IDs allowed."""
    po_ids = {int(v) for v in po_ids if v is not None}
    if not po_ids:
        return {}, {}
    stmt = select(ProcurementPOComment).options(joinedload(ProcurementPOComment.creator)).where(
        ProcurementPOComment.purchase_order_id.in_(po_ids), ProcurementPOComment.is_deleted.is_(False))
    requested_line_ids = {int(v) for v in line_ids if v is not None}
    # Report calls may supply NULL line IDs (legacy dispatch/receipt rows).
    # Header comments remain visible, but unrelated line comments never leak.
    stmt = stmt.where(ProcurementPOComment.purchase_order_line_id.is_(None) |
        ProcurementPOComment.purchase_order_line_id.in_(requested_line_ids))
    by_po, by_line = defaultdict(list), defaultdict(list)
    for entry in db.session.scalars(stmt.order_by(ProcurementPOComment.created_at, ProcurementPOComment.id)):
        author = entry.creator.username if entry.creator else 'Former user'
        data = f'{format_business_datetime(entry.created_at)} — {author}: {entry.comment_text}'
        if entry.purchase_order_line_id is None:
            by_po[int(entry.purchase_order_id)].append(data)
        else:
            by_line[int(entry.purchase_order_line_id)].append(data)
    return {k:'\n'.join(v) for k,v in by_po.items()}, {k:'\n'.join(v) for k,v in by_line.items()}


def comment_report_records(po_ids, *, line_ids=()):
    """Fresh authorized-identity projection, including whole long comment records."""
    po_ids = {int(v) for v in po_ids if v is not None}
    line_ids = {int(v) for v in line_ids if v is not None}
    if not po_ids:
        return []
    stmt = (select(ProcurementPOComment)
        .options(joinedload(ProcurementPOComment.creator), joinedload(ProcurementPOComment.purchase_order))
        .where(ProcurementPOComment.purchase_order_id.in_(po_ids), ProcurementPOComment.is_deleted.is_(False),
            ProcurementPOComment.purchase_order_line_id.is_(None) |
            ProcurementPOComment.purchase_order_line_id.in_(line_ids))
        .order_by(ProcurementPOComment.created_at, ProcurementPOComment.id)
        .execution_options(populate_existing=True))
    numbers = dict(db.session.execute(select(PurchaseOrderLine.id, PurchaseOrderLine.line_number).where(
        PurchaseOrderLine.id.in_(line_ids), PurchaseOrderLine.purchase_order_id.in_(po_ids))).all()) if line_ids else {}
    records = []
    for entry in db.session.scalars(stmt):
        records.append({'id': int(entry.id), 'po_id': int(entry.purchase_order_id),
            'line_id': int(entry.purchase_order_line_id) if entry.purchase_order_line_id is not None else None,
            'po_ref': entry.purchase_order.po_ref, 'line_number': str(numbers.get(entry.purchase_order_line_id, '') or ''),
            'type': 'PO Line' if entry.purchase_order_line_id is not None else 'PO',
            'text': entry.comment_text, 'author': entry.creator.username if entry.creator else 'Former user',
            'created': format_business_datetime(entry.created_at),
            'edited': format_business_datetime(entry.updated_at) if entry.updated_at else ''})
    return records
