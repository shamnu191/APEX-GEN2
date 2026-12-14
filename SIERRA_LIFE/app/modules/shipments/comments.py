from SIERRA_LIFE.app.core.identity_presentation import actor_label
"""Canonical Shipment Comments: access checked by route and on every mutation."""
from sqlalchemy import select, func
from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.core.change_control import normalize_reason, ChangeReasonError
from SIERRA_LIFE.app.core.security import verify_current_password
from SIERRA_LIFE.app.core.timezone import format_business_datetime, format_business_date, utcnow
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.shipments.models import Shipment, ShipmentComment
from SIERRA_LIFE.app.modules.shipments.services import ShipmentValidationError


def _text(value):
    text = str(value or "").strip()
    if not text:
        raise ShipmentValidationError("Comment cannot be blank.")
    if len(text) > 4000:
        raise ShipmentValidationError("Comment must be 4,000 characters or fewer.")
    return text

def _reason(value):
    try:
        return normalize_reason(value, label="Comment correction/removal reason")
    except ChangeReasonError as exc:
        raise ShipmentValidationError(str(exc)) from None

def _shipment(shipment_id, *, locked=False):
    stmt = select(Shipment).where(Shipment.id == int(shipment_id), Shipment.is_active.is_(True))
    if locked:
        stmt = stmt.with_for_update()
    shipment = db.session.execute(stmt).scalar_one_or_none()
    if shipment is None:
        raise ShipmentValidationError("Shipment not found.")
    return shipment

def _serialize(row, *, viewer, can_edit):
    owner = int(row.created_by_user_id) == int(viewer.id)
    manager = bool(viewer.is_admin)
    return {
        "id": row.id, "text": row.comment_text,
        "date": format_business_date(row.created_at),
        "created_at": format_business_datetime(row.created_at),
        "version": row.updated_at.isoformat() if row.updated_at else row.created_at.isoformat(),
        "author": actor_label(row.creator) if row.creator else "Former user",
        "edited": bool(row.updated_at),
        "can_manage": bool(can_edit and (owner or manager)),
    }

def list_comments(*, shipment_id, viewer, can_edit, page=1, page_size=20):
    from sqlalchemy.orm import joinedload
    _shipment(shipment_id)
    page = min(100000, max(1, int(page or 1)))
    stmt = select(ShipmentComment).options(joinedload(ShipmentComment.creator)).where(
        ShipmentComment.shipment_id == int(shipment_id), ShipmentComment.is_deleted.is_(False)
    ).order_by(ShipmentComment.created_at.desc(), ShipmentComment.id.desc())
    count = db.session.execute(select(func.count(ShipmentComment.id)).where(
        ShipmentComment.shipment_id == int(shipment_id), ShipmentComment.is_deleted.is_(False)
    )).scalar_one()
    pages=max(1,(int(count)+page_size-1)//page_size)
    if page>pages:page=1
    rows = db.session.execute(stmt.offset((page-1)*page_size).limit(page_size)).scalars().all()
    return {"comments": [_serialize(r, viewer=viewer, can_edit=can_edit) for r in rows],
            "count": int(count), "page": page, "pages": pages, "per_page": page_size, "has_more": count > page*page_size}

def add_comment(*, shipment_id, viewer, value):
    shipment = _shipment(shipment_id, locked=True)
    row = ShipmentComment(shipment_id=shipment.id, comment_text=_text(value),
                          created_by_user_id=viewer.id, created_at=utcnow())
    db.session.add(row)
    db.session.flush()
    add_audit_event(module="shipments", action="shipment_comment_created",
                    summary=f"Comment added to Shipment {shipment.shipment_ref}.",
                    entity_type="shipment_comment", entity_id=row.id, reference=shipment.shipment_ref,
                    actor_id=viewer.id, metadata={"shipment_id": shipment.id, "comment_id": row.id})
    db.session.commit()
    return row.id

def _for_edit(shipment_id, comment_id, viewer):
    _shipment(shipment_id)
    row = db.session.execute(select(ShipmentComment).where(
        ShipmentComment.id == int(comment_id), ShipmentComment.shipment_id == int(shipment_id),
        ShipmentComment.is_deleted.is_(False)
    ).with_for_update()).scalar_one_or_none()
    if row is None:
        raise ShipmentValidationError("Active comment not found in this Shipment.")
    if not (viewer.is_admin or int(row.created_by_user_id) == int(viewer.id)):
        raise PermissionError("Only the author or an authorized Admin can change this comment.")
    return row

def _check_version(row, version):
    expected = row.updated_at.isoformat() if row.updated_at else row.created_at.isoformat()
    if str(version or "") != expected:
        raise ShipmentValidationError("Comment has changed. Reload comments before editing.")

def edit_comment(*, shipment_id, comment_id, viewer, value, reason, version):
    row = _for_edit(shipment_id, comment_id, viewer)
    _check_version(row, version)
    new_value = _text(value)
    if new_value == row.comment_text:
        raise ShipmentValidationError("No comment changes to save.")
    correction = _reason(reason)
    previous = row.comment_text
    row.comment_text = new_value
    row.updated_by_user_id = viewer.id
    row.updated_at = utcnow()
    add_audit_event(module="shipments", action="shipment_comment_updated",
                    summary=f"Shipment comment {row.id} edited.", entity_type="shipment_comment",
                    entity_id=row.id, reference=row.shipment.shipment_ref, actor_id=viewer.id,
                    metadata={"shipment_id": row.shipment_id, "old_text": previous,
                              "new_text": new_value, "reason": correction})
    db.session.commit()

def remove_comment(*, shipment_id, comment_id, viewer, reason, version, password):
    row = _for_edit(shipment_id, comment_id, viewer)
    _check_version(row, version)
    correction = _reason(reason)
    if not verify_current_password(viewer, password):
        raise ShipmentValidationError("Current password is incorrect.")
    row.is_deleted = True
    row.deleted_by_user_id = viewer.id
    row.deleted_at = utcnow()
    row.delete_reason = correction
    add_audit_event(module="shipments", action="shipment_comment_removed",
                    summary=f"Shipment comment {row.id} removed from active view.",
                    entity_type="shipment_comment", entity_id=row.id,
                    reference=row.shipment.shipment_ref, actor_id=viewer.id,
                    metadata={"shipment_id": row.shipment_id, "previous_text": row.comment_text,
                              "reason": correction})
    db.session.commit()
