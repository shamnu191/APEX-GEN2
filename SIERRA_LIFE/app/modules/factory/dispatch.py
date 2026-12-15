"""Authorized local Factory dispatch using the canonical Procurement entities.

Dispatch records promise physical delivery; they do not create Inventory. All
quantity gates are evaluated after locking the same parent PO used by receiving,
confirmation revisions and amendments.
"""
from __future__ import annotations

from SIERRA_LIFE.app.independent.tokens import business_signing_key

from dataclasses import dataclass
from datetime import date
from hashlib import sha256
import json

from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import and_, case, exists, func, select
from sqlalchemy.exc import IntegrityError

from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.core.models import User
from SIERRA_LIFE.app.core.references import next_serial_reference
from SIERRA_LIFE.app.core.security import module_permissions
from SIERRA_LIFE.app.core.timezone import utcnow
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.procurement.confirmation_queries import confirmation_lines_statement
from SIERRA_LIFE.app.modules.procurement.confirmation_rules import MAX_BIGINT, exact_qty, idempotency_key
from SIERRA_LIFE.app.modules.procurement.models import (PurchaseOrder, PurchaseOrderDispatch,
    PurchaseOrderDispatchLine, PurchaseOrderLine, SupplierResponse, SupplierResponseLine)
from SIERRA_LIFE.app.modules.procurement.receiving_balance import (commitment_totals_by_po_line,
    receipt_totals_by_po_line, require_resolved_receipt_lineage)
from SIERRA_LIFE.app.modules.shipments.models import WarehouseReceipt
from .dispatch_models import FactoryDispatchSubmission
from .routing import factory_lines_statement

CONFIRMED_PERMISSION = "factory_confirmed_orders"


class FactoryDispatchValidationError(ValueError):
    pass


class FactoryDispatchConflictError(FactoryDispatchValidationError):
    pass


@dataclass(frozen=True)
class FactoryDispatchResult:
    dispatch: PurchaseOrderDispatch
    replayed: bool = False


def _authority_formula(active_ordered, confirmed, response_ordered, *, least, greatest):
    # Keep the existing min(confirmed, active order) rule for a Shortfall response.
    # Additional local production was authorized against the response's actual
    # ordered basis; a later cancellation cannot retain cancelled base units.
    return greatest(least(confirmed, active_ordered + greatest(confirmed-response_ordered, 0)), 0)


def factory_dispatch_authority(active_ordered, confirmed, response_ordered, responded):
    """SQL expression shared by local dispatch, receipt queues and reports."""
    amount = _authority_formula(active_ordered, confirmed,
        func.coalesce(response_ordered, active_ordered), least=func.least, greatest=func.greatest)
    return case((responded & (active_ordered > 0), amount), else_=0)


def factory_dispatch_authority_value(active_ordered, confirmed, response_ordered, responded=True):
    """Same formula for already-loaded canonical PO-line progress rows."""
    if not responded or int(active_ordered) <= 0:
        return 0
    return _authority_formula(int(active_ordered), int(confirmed),
        int(response_ordered) if response_ordered is not None else int(active_ordered), least=min, greatest=max)


def require_dispatch_actor(actor, *, edit=False):
    if (not actor or not actor.is_active or actor.access_status != "ACTIVE"
            or not getattr(module_permissions(actor, CONFIRMED_PERMISSION), "edit" if edit else "view")):
        raise PermissionError("Factory Confirmed Orders access is not authorized.")


def authorized_dispatch_po(actor, po_id, *, edit=False, lock=False):
    require_dispatch_actor(actor, edit=edit)
    try:
        po_pk = exact_qty(po_id, "Purchase Order", positive=True)
    except ValueError as exc:
        raise FactoryDispatchValidationError(str(exc)) from exc
    from ..flow.common import require_parent_visibility
    require_parent_visibility(actor,po_pk)
    eligible = factory_lines_statement(actor, po_ids=(po_pk,)).with_only_columns(PurchaseOrderLine.id)
    stmt = select(PurchaseOrder).where(PurchaseOrder.id == po_pk, exists(eligible))
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    po = db.session.execute(stmt).scalar_one_or_none()
    if po is None:
        if db.session.get(PurchaseOrder, po_pk) is None:
            raise LookupError("Purchase Order was not found.")
        raise PermissionError("This Purchase Order is not available in your Factory scope.")
    return po


def require_dispatchable_order(po, actor):
    from ..flow.shipping import managed
    if managed(po.id):
        raise FactoryDispatchValidationError("Select released batches in Sierra Life → Factory → Ready to Dispatch.")
    from .proposals import pending_proposal_exists
    if db.session.scalar(select(pending_proposal_exists(po.id))):
        raise FactoryDispatchValidationError("A Factory quantity proposal is awaiting requester confirmation. It cannot be dispatched before approval.")
    if po.status in {"CANCELLED", "CANCELLATION_REQUESTED"}:
        raise FactoryDispatchValidationError("This Purchase Order cannot be dispatched in its current state.")
    if int(po.issued_version or 0) != int(po.document_version or 1):
        raise FactoryDispatchConflictError("The current PO revision has not been issued to Factory.")
    from .lifecycle import require_current_factory_review
    try:
        require_current_factory_review(po, actor, accepted=True)
    except PermissionError:
        raise
    except ValueError as exc:
        raise FactoryDispatchConflictError(str(exc)) from exc
    quantities = confirmation_lines_statement((po.id,)).subquery("dispatch_confirmation_gate")
    if db.session.scalar(select(exists(select(quantities.c.line_id).where(
            quantities.c.ordered > 0, quantities.c.responded.is_(False))))):
        raise FactoryDispatchValidationError("Respond to every active PO line before dispatching this order.")
    if not db.session.scalar(select(exists(select(quantities.c.line_id).where(
            quantities.c.ordered > 0, quantities.c.responded.is_(True), quantities.c.confirmed > 0)))):
        raise FactoryDispatchValidationError("The order has no positive submitted quantity to dispatch.")
    from SIERRA_LIFE.app.modules.procurement.services import _pending_cancellation_count
    if _pending_cancellation_count(po.id):
        raise FactoryDispatchConflictError("Complete the pending cancellation review before dispatching goods.")
    require_resolved_receipt_lineage((po.id,))


def local_dispatch_receipt_values(*, line_ids=None, po_ids=None):
    """One SQL projection of actual LOCAL Dispatch lines and their receipts."""
    physical = func.greatest(WarehouseReceipt.received_qty - func.coalesce(WarehouseReceipt.missing_qty, 0), 0)
    receipts = (select(WarehouseReceipt.dispatch_line_id.label("dispatch_line_id"),
        func.sum(physical).label("received"), func.sum(WarehouseReceipt.accepted_qty).label("good"))
        .where(WarehouseReceipt.dispatch_line_id.is_not(None))
        .group_by(WarehouseReceipt.dispatch_line_id).subquery("factory_dispatch_receipt_totals"))
    from SIERRA_LIFE.app.independent.database import target
    if target() == 'life':
        from SIERRA_LIFE.app.independent.models import LifeReceiptAcknowledgement as Ack
        receipts = (select(Ack.dispatch_line_id.label('dispatch_line_id'),func.sum(Ack.received).label('received'),
            func.sum(Ack.good).label('good')).where(Ack.dispatch_line_id.is_not(None))
            .group_by(Ack.dispatch_line_id).subquery('factory_dispatch_receipt_totals'))
    stmt = (select(PurchaseOrderDispatchLine.id.label("dispatch_line_id"),
        PurchaseOrderDispatchLine.purchase_order_id.label("po_id"),
        PurchaseOrderDispatchLine.purchase_order_line_id.label("line_id"),
        PurchaseOrderDispatchLine.item_id.label("item_id"),
        PurchaseOrderDispatch.id.label("dispatch_id"), PurchaseOrderDispatch.dispatch_ref.label("dispatch_ref"),
        PurchaseOrderDispatch.dispatch_date.label("dispatch_date"),
        PurchaseOrderDispatchLine.dispatched_qty.label("dispatched"),
        func.coalesce(receipts.c.received, 0).label("received"),
        func.coalesce(receipts.c.good, 0).label("good"),
        func.greatest(PurchaseOrderDispatchLine.dispatched_qty - func.coalesce(receipts.c.received, 0), 0).label("remaining"))
        .select_from(PurchaseOrderDispatchLine)
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == PurchaseOrderDispatchLine.dispatch_id)
        .outerjoin(receipts, receipts.c.dispatch_line_id == PurchaseOrderDispatchLine.id)
        .where(PurchaseOrderDispatch.is_active.is_(True), PurchaseOrderDispatch.transport_mode == "LOCAL"))
    if line_ids is not None:
        stmt = stmt.where(PurchaseOrderDispatchLine.purchase_order_line_id.in_(tuple(line_ids)))
    if po_ids is not None:
        stmt = stmt.where(PurchaseOrderDispatchLine.purchase_order_id.in_(tuple(po_ids)))
    return stmt


def local_dispatch_totals_by_po_line(*, line_ids=None, po_ids=None):
    values = local_dispatch_receipt_values(line_ids=line_ids, po_ids=po_ids).subquery("factory_dispatch_receipt_values")
    return (select(values.c.line_id, func.sum(values.c.dispatched).label("dispatched"),
        func.sum(values.c.received).label("received"), func.sum(values.c.remaining).label("remaining"))
        .group_by(values.c.line_id).subquery("factory_dispatch_line_totals"))


def dispatch_line_payloads(po_id, line_ids):
    """Page-bounded canonical quantities for Factory detail and dispatch forms."""
    return dispatch_line_payloads_many((int(po_id),), line_ids)


def dispatch_line_payloads_many(po_ids, line_ids):
    """The same authoritative projection for a bounded multi-order selection."""
    po_ids = tuple(sorted({int(value) for value in po_ids}))
    ids = tuple(int(value) for value in line_ids)
    if not ids or not po_ids:
        return {}
    quantities = (confirmation_lines_statement(po_ids).where(PurchaseOrderLine.id.in_(ids))
        .add_columns(SupplierResponseLine.ordered_qty.label("response_ordered"))
        .subquery("factory_dispatch_quantities"))
    commitments = commitment_totals_by_po_line(ids, po_ids)
    receipts = receipt_totals_by_po_line(ids, po_ids)
    dispatched = local_dispatch_totals_by_po_line(line_ids=ids, po_ids=po_ids)
    from SIERRA_LIFE.app.modules.procurement.ready_queries import raw_ready_by_po_line
    ready = raw_ready_by_po_line(ids)
    statement = (select(quantities, func.coalesce(commitments.c.committed, 0).label("committed"),
        func.coalesce(ready.c.raw_ready_qty, 0).label("ready_reserved"),
        func.coalesce(receipts.c.received, 0).label("received"),
        func.coalesce(dispatched.c.dispatched, 0).label("local_dispatched"),
        func.coalesce(dispatched.c.received, 0).label("dispatch_received"),
        func.coalesce(dispatched.c.remaining, 0).label("dispatch_remaining_receipt"))
        .outerjoin(commitments, commitments.c.line_id == quantities.c.line_id)
        .outerjoin(receipts, receipts.c.line_id == quantities.c.line_id)
        .outerjoin(dispatched, dispatched.c.line_id == quantities.c.line_id)
        .outerjoin(ready, ready.c.line_id == quantities.c.line_id))
    result = {}
    for row in db.session.execute(statement):
        authority = factory_dispatch_authority_value(row.ordered, row.confirmed, row.response_ordered, row.responded)
        remaining = max(authority - int(row.committed), 0)
        direct_remaining = max(remaining - int(row.ready_reserved), 0)
        shipped = int(row.local_dispatched)
        received = int(row.dispatch_received)
        status = ("Received" if shipped > 0 and received >= shipped and remaining == 0 else
                  "Partially Received" if received > 0 else
                  "Dispatched" if shipped > 0 and remaining == 0 else
                  "Partially Dispatched" if shipped > 0 else "Not Dispatched")
        result[int(row.line_id)] = {
            "dispatched_qty": str(shipped), "received_qty": str(int(row.received)),
            "dispatch_received_qty": str(received), "remaining_to_receive": str(int(row.dispatch_remaining_receipt)),
            "remaining_to_dispatch": str(remaining), "available_for_direct_dispatch": str(direct_remaining),
            "permitted_confirmed_qty": str(authority),
            "ready_reserved_qty": str(int(row.ready_reserved)), "canonical_remaining_to_dispatch": str(remaining),
            "committed_qty": str(int(row.committed)), "dispatch_status": status,
        }
    return result


def _form_state(po, actor, line_ids):
    ids = tuple(sorted(int(value) for value in line_ids))
    if not ids or len(ids) > 200:
        raise FactoryDispatchValidationError("Select between 1 and 200 PO lines.")
    lines = list(db.session.scalars(factory_lines_statement(actor, po_ids=(po.id,)).where(PurchaseOrderLine.id.in_(ids))))
    if {int(line.id) for line in lines} != set(ids):
        raise PermissionError("A selected line is outside your issued Factory scope.")
    response_rows = {int(row.purchase_order_line_id): row for row in db.session.scalars(select(SupplierResponseLine)
        .join(SupplierResponse).where(SupplierResponse.purchase_order_id == po.id,
                                     SupplierResponseLine.purchase_order_line_id.in_(ids)))}
    quantities = dispatch_line_payloads(po.id, ids)
    return {"po_id": int(po.id), "actor_id": int(actor.id), "version": int(po.document_version),
        "issued_version": int(po.issued_version), "po_updated_at": po.updated_at.isoformat(),
        "line_ids": list(ids), "lines": [[line_id, quantities[line_id],
            response_rows[line_id].updated_at.isoformat() if line_id in response_rows else None]
            for line_id in ids]}


def dispatch_form_token(po, actor, line_ids):
    return URLSafeTimedSerializer(business_signing_key(), salt="factory-dispatch-0121").dumps(
        _form_state(po, actor, line_ids))


def _normalize_dispatch_rows(rows):
    if not isinstance(rows, list) or not rows or len(rows) > 200:
        raise FactoryDispatchValidationError("Select between 1 and 200 Dispatch lines.")
    values = {}; total = 0
    for row in rows:
        if not isinstance(row, dict):
            raise FactoryDispatchValidationError("Invalid Dispatch line.")
        try:
            line_id = exact_qty(row.get("purchase_order_line_id"), "PO Line", positive=True)
            quantity = exact_qty(row.get("dispatched_qty"), "Dispatch Quantity", positive=True)
        except ValueError as exc:
            raise FactoryDispatchValidationError(str(exc)) from exc
        if line_id in values:
            raise FactoryDispatchValidationError("A PO line can appear only once in a Dispatch.")
        values[line_id] = quantity; total += quantity
    if total > MAX_BIGINT:
        raise FactoryDispatchValidationError("Dispatch total exceeds the supported quantity range.")
    return values


def create_factory_dispatch(*, po_id, actor_id, lines, dispatch_date, remarks, request_key, state_token,
                            _commit=True, _ready_allowance=None, batches_required=False):
    if _ready_allowance is None:
        raise FactoryDispatchValidationError("Stage quantities in Factory Ready to Ship, then dispatch the selected Ready entries.")
    quantities = _normalize_dispatch_rows(lines)
    from SIERRA_LIFE.app.modules.procurement.dispatch_batches import normalize_dispatch_batches, persist_dispatch_batch_groups
    try:
        batches_by_line = {int(row['purchase_order_line_id']): normalize_dispatch_batches(
            row.get('batches'), dispatch_qty=quantities[int(row['purchase_order_line_id'])],
            required=batches_required) for row in lines}
    except ValueError as exc:
        raise FactoryDispatchValidationError(str(exc)) from exc
    try:
        key = idempotency_key(request_key)
        if not isinstance(dispatch_date, str) or len(dispatch_date) != 10:
            raise ValueError("Dispatch Date must be a valid date.")
        from apex_runtime.business_dates import actual
        day = actual(dispatch_date,"Dispatch Date")
    except ValueError as exc:
        raise FactoryDispatchValidationError(str(exc)) from exc
    note = str(remarks or "").strip()
    if len(note) > 2000:
        raise FactoryDispatchValidationError("Dispatch Remarks must be at most 2,000 characters.")
    digest_value = {"po_id": int(po_id), "actor_id": int(actor_id),
        "lines": sorted(quantities.items()), "date": day.isoformat(), "remarks": note}
    # Preserve retry hashes for historical service requests without batch data.
    if any(batches_by_line.values()):
        digest_value['batches'] = [[key, batches_by_line[key]] for key in sorted(batches_by_line)]
    digest = sha256(json.dumps(digest_value,
        sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    try:
        actor = db.session.get(User, int(actor_id))
        po = authorized_dispatch_po(actor, po_id, edit=True, lock=True)
        replay = db.session.scalar(select(FactoryDispatchSubmission).where(
            FactoryDispatchSubmission.purchase_order_id == po.id, FactoryDispatchSubmission.request_key == key))
        if replay is not None:
            if int(replay.actor_id) != int(actor_id) or replay.payload_sha256 != digest:
                raise FactoryDispatchConflictError("This Dispatch token was already used with different values. Reload the order.")
            dispatch = db.session.get(PurchaseOrderDispatch, replay.dispatch_id)
            if _commit: db.session.commit()
            return FactoryDispatchResult(dispatch, True)
        require_dispatchable_order(po, actor)
        try:
            expected = URLSafeTimedSerializer(business_signing_key(), salt="factory-dispatch-0121").loads(state_token, max_age=3600)
        except (BadSignature, SignatureExpired, TypeError):
            raise FactoryDispatchConflictError("Reopen Dispatch to obtain the current order quantities.") from None
        ids = expected.get("line_ids") if isinstance(expected, dict) else None
        if not isinstance(ids, list) or set(quantities) - set(ids):
            raise FactoryDispatchConflictError("Dispatch lines do not match the reviewed form. Reopen the order.")
        if expected != _form_state(po, actor, ids):
            raise FactoryDispatchConflictError("This order or its quantities changed. Reopen Dispatch before submitting.")
        balances = dispatch_line_payloads(po.id, tuple(quantities))
        for line_id, quantity in quantities.items():
            allowance = int((_ready_allowance or {}).get(line_id, 0))
            if allowance < 0 or allowance > int(balances[line_id]['ready_reserved_qty']):
                raise FactoryDispatchValidationError('Invalid reviewed Ready reservation allowance.')
            capacity = int(balances[line_id]['canonical_remaining_to_dispatch'])
            remaining = min(capacity, max(0, capacity - min(capacity, int(balances[line_id]['ready_reserved_qty'])) + allowance))
            if quantity > remaining:
                raise FactoryDispatchValidationError(f"PO line {line_id} has only {remaining:,} confirmed units remaining to dispatch.")
        selected = list(db.session.scalars(select(PurchaseOrderLine).where(
            PurchaseOrderLine.purchase_order_id == po.id, PurchaseOrderLine.id.in_(tuple(quantities)))
            .order_by(PurchaseOrderLine.id).with_for_update()))
        now = utcnow()
        dispatch = PurchaseOrderDispatch(dispatch_ref=next_serial_reference("DSP", pad=6),
            purchase_order_id=po.id, purchase_order_line_id=selected[0].id,
            dispatched_qty=sum(quantities.values()), transport_mode="LOCAL", dispatch_date=day,
            expected_arrival_date=None, created_by=actor.id, updated_by=actor.id, created_at=now, updated_at=now)
        db.session.add(dispatch); db.session.flush()
        created = []
        for line in selected:
            value = PurchaseOrderDispatchLine(dispatch_id=dispatch.id, purchase_order_id=po.id,
                purchase_order_line_id=line.id, item_id=line.item_id, dispatched_qty=quantities[int(line.id)],
                created_at=now, updated_at=now)
            db.session.add(value); created.append(value)
        db.session.flush()
        batch_groups = [{'dispatch_line': row, 'batches': batches_by_line[int(row.purchase_order_line_id)]}
            for row in created if batches_by_line[int(row.purchase_order_line_id)]]
        if batch_groups:
            persist_dispatch_batch_groups(batch_groups)
        db.session.add(FactoryDispatchSubmission(purchase_order_id=po.id, dispatch_id=dispatch.id,
            actor_id=actor.id, request_key=key, payload_sha256=digest, remarks=note or None, created_at=now))
        po.updated_by = actor.id; po.updated_at = now
        from SIERRA_LIFE.app.modules.procurement.services import refresh_po_status
        refresh_po_status(po)
        add_audit_event(module="factory", action="factory_local_dispatch_created",
            summary=f"{dispatch.dispatch_ref}: {dispatch.dispatched_qty:,} units dispatched for {po.po_ref}.",
            entity_type="purchase_order_dispatch", entity_id=dispatch.id, reference=dispatch.dispatch_ref, actor_id=actor.id,
            metadata={"purchase_order_id": po.id, "document_version": int(po.document_version),
                "dispatch_date": day.isoformat(), "remarks": note, "request_key": key,
                "lines": [{"dispatch_line_id": row.id, "purchase_order_line_id": row.purchase_order_line_id,
                           "item_id": row.item_id, "dispatched_qty": int(row.dispatched_qty),
                           "batches": batches_by_line[int(row.purchase_order_line_id)]} for row in created],
                "inventory_received": False})
        from SIERRA_LIFE.app.independent.database import target
        if target() != 'life':
            from SIERRA_LIFE.app.modules.notifications.services import emit_permission_event
            emit_permission_event(event_code="FACTORY_LOCAL_DISPATCHED", permission_key="warehouse_receipt",
                capability="edit", message=f"Local Factory dispatch {dispatch.dispatch_ref} for {po.po_ref} is awaiting actual Warehouse receipt.",
                source_type="PURCHASE_ORDER", source_id=po.id, target_action="LOCAL_FACTORY_RECEIPT",
                event_key=f"factory-local-dispatched:{dispatch.id}", reference=dispatch.dispatch_ref, actor_user_id=actor.id)
        # In Life this is outbound customer supply. The delivered intercompany
        # event creates the receiving notification in Healthcare, not here.
        if _commit: db.session.commit()
        return FactoryDispatchResult(dispatch)
    except IntegrityError:
        db.session.rollback()
        raise FactoryDispatchConflictError("Dispatch failed a database integrity check. No goods were dispatched; reopen the order.") from None
    except Exception:
        db.session.rollback()
        raise
