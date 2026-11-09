"""Audited, field-only order plan updates on the existing centralized DB."""
from sqlalchemy import select
from sqlalchemy.orm import selectinload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PO_STATUS_CANCELLED
from SIERRA_HEALTHCARE.app.modules.procurement.planned_etd import parse_planned_etd


class OrderEtdValidationError(ValueError):
    pass


class OrderEtdConflictError(OrderEtdValidationError):
    pass


def update_order_planned_etd(*, po_id: int, actor_id: int, planned_etd,
                             expected_planned_etd, remarks: str, commit: bool = True):
    """Caller checks authorization; lock/re-read/revalidate/commit one field.

    expected_planned_etd is the actual stored PO value, not the read-only
    supplier response fallback. An explicit NULL is a valid expected value.
    """
    if not isinstance(remarks, str) or not remarks.strip():
        raise OrderEtdValidationError("A reason for changing Planned ETD is required.")
    reason = remarks.strip()
    if len(reason) > 1000:
        raise OrderEtdValidationError("The change reason must be at most 1,000 characters.")
    try:
        new_date = parse_planned_etd(planned_etd)
        expected = parse_planned_etd(expected_planned_etd)
    except ValueError as exc:
        raise OrderEtdValidationError(str(exc)) from None
    try:
        po = db.session.execute(
            select(PurchaseOrder).where(PurchaseOrder.id == int(po_id))
            .options(selectinload(PurchaseOrder.supplier_response))
            .with_for_update(of=PurchaseOrder)
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if po is None:
            raise OrderEtdValidationError("Purchase Order was not found.")
        if po.status == PO_STATUS_CANCELLED:
            raise OrderEtdValidationError("Planned ETD cannot be changed on a cancelled order.")
        if po.planned_etd != expected:
            raise OrderEtdConflictError("Planned ETD changed in another session. Reopen the order before editing.")
        if po.planned_etd == new_date:
            db.session.commit() if commit else db.session.flush()  # no duplicate audit/event
            return po
        from SIERRA_HEALTHCARE.app.modules.factory.documents import prepare_factory_po_change, mark_factory_po_changed
        prepare_factory_po_change(po, actor_id)
        previous = po.planned_etd
        po.planned_etd = new_date
        po.updated_by = actor_id
        po.updated_at = utcnow()
        mark_factory_po_changed(po, actor_id, reason=reason)
        add_audit_event(
            module="procurement", action="purchase_order_planned_etd_updated",
            summary=f"Order-level Planned ETD updated for {po.po_ref}.",
            entity_type="purchase_order", entity_id=po.id, reference=po.po_ref,
            metadata={"purchase_order_id": po.id,
                      "previous_planned_etd": previous.isoformat() if previous else None,
                      "planned_etd": new_date.isoformat() if new_date else None,
                      "reason": reason}, actor_id=actor_id,
        )
        db.session.commit() if commit else db.session.flush()
        return po
    except Exception:
        db.session.rollback()
        raise
