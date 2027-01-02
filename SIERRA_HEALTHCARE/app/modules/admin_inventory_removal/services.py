"""Atomic, item-scoped Healthcare inventory removal.

The Admin page chooses Items, never batches. Current quantities are read from
the existing canonical inventory position reader. Commitments are released in
their owning services, then each receipt is retired by InventoryStockRemoval
and its exact source adjustments are appended to StockActivity. Historical
receipt/PO/shipment rows and Item Master are not deleted or rewritten.
"""
from __future__ import annotations

from collections import defaultdict
import hashlib
import hmac
import json
import re
from uuid import UUID

from sqlalchemy import exists, func, or_, select, text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.inventory.models import (
    InboundReceipt, InboundReceiptLine, InventoryReceipt, InventoryStockRemoval, StockActivity,
)
from SIERRA_HEALTHCARE.app.modules.inventory_reset.access import require_inventory_reset_admin, ResetAccessError
from SIERRA_HEALTHCARE.app.modules.inventory_reset.constants import RESET_LOCK_KEY
from SIERRA_HEALTHCARE.app.modules.inventory_reset.diagnostics import (
    INVENTORY_TABLES, InventoryResetError, _physical_positions, _target_identity,
)
from .models import AdminInventoryRemovalRun


class InventoryRemovalError(ValueError):
    def __init__(self, message, status_code=400, details=None):
        super().__init__(message)
        self.status_code = self.status = status_code
        self.details = details or {}


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _admin(actor_id, *, lock=False):
    try:
        return require_inventory_reset_admin(actor_id=actor_id, lock=lock)
    except ResetAccessError as exc:
        raise InventoryRemovalError(str(exc), exc.status_code) from None


def _identity():
    try:
        return _target_identity(db.session)
    except InventoryResetError as exc:
        raise InventoryRemovalError("The Healthcare database identity could not be verified. No stock was changed.", exc.status_code) from None


def _selection(item_ids):
    if not isinstance(item_ids, (list, tuple)) or not item_ids or len(item_ids) > 5000:
        raise InventoryRemovalError("Select between 1 and 5,000 Items.")
    selected = set()
    for value in item_ids:
        raw = str(value) if not isinstance(value, bool) else ""
        if not re.fullmatch(r"[1-9][0-9]{0,18}", raw) or int(raw) > 9223372036854775807:
            raise InventoryRemovalError("The selection contains an invalid Item identity.")
        selected.add(int(raw))
    return tuple(sorted(selected))


def _remarks(value):
    if not isinstance(value, str) or not value.strip():
        raise InventoryRemovalError("Enter remarks explaining why the selected Items are being removed.")
    value = value.strip()
    if len(value) > 4000 or "\x00" in value:
        raise InventoryRemovalError("Remarks must contain no more than 4,000 characters.")
    return value


def _item_rows(item_ids, positions):
    items = list(db.session.scalars(select(Item).where(Item.id.in_(item_ids)).order_by(Item.item_name, Item.id)))
    if len(items) != len(item_ids):
        raise InventoryRemovalError("A selected Item no longer exists. Refresh the selection.", 404)
    quantities = defaultdict(lambda: {"current_qty": 0, "available_qty": 0, "booked_qty": 0, "on_hold_qty": 0})
    for position in positions:
        values = quantities[int(position["item_id"])]
        for key in ("current_qty", "available_qty", "booked_qty"):
            values[key] += int(position[key])
        values["on_hold_qty"] += int(position["held_qty"])
    return [{"id": str(item.id), "item_name": item.item_name, "item_code": item.item_code,
             **quantities[int(item.id)]} for item in items]


def _stock(item_ids):
    positions, problems = _physical_positions(db.session, item_ids=item_ids)
    # Active stock commitments are explicitly released below. They are impact,
    # not a reason to force the user to cancel the entire Booking or request.
    blockers = [row for row in problems if row["kind"] != "physical_stock_commitment"]
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.direct_models import active_positions_statement, DirectAllocationLine
    from SIERRA_HEALTHCARE.app.modules.inventory_reset.diagnostics import _block
    direct = db.session.scalars(active_positions_statement().where(DirectAllocationLine.item_id.in_(item_ids))).first()
    if direct is not None:
        blockers.append(_block('direct_stock_commitment', 'Direct Excel Allocation',
            'Release the Direct Entry allocation before removing this Item stock.', source_id=direct.id))
    return positions, blockers


def _commitments(item_ids):
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBatchAllocation
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import (
        ACTIVE_STATUSES, WarehouseStockHolding, WarehouseStockHoldingLine, WarehouseStockHoldingPosition,
    )
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
        DeliveryRequest, DeliveryRequestOffer, DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine,
        active_offer_stock_predicate,
    )
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.models import AutoAllocationDraft, AutoAllocationDraftLine, AutoAllocationDraftBatch
    result = []
    from ..operations.models import OperationsBatchAllocationLine as Split
    physical=select(Split.allocation_id,InventoryReceipt.item_id,func.sum(Split.allocated_qty-Split.issued_qty).label('qty'))\
        .join(InventoryReceipt,InventoryReceipt.id==Split.inventory_receipt_id)\
        .where(InventoryReceipt.item_id.in_(item_ids),Split.allocated_qty>Split.issued_qty)\
        .group_by(Split.allocation_id,InventoryReceipt.item_id).subquery()
    for allocation, booking, item, qty in db.session.execute(select(OperationsBatchAllocation, OperationsBooking, Item,physical.c.qty)
            .select_from(OperationsBatchAllocation)
            .join(OperationsBooking, OperationsBooking.id == OperationsBatchAllocation.operations_booking_id)
            .join(physical,physical.c.allocation_id==OperationsBatchAllocation.id)
            .join(Item, Item.id == physical.c.item_id)
            .where(OperationsBatchAllocation.status == "ACTIVE")
            .order_by(OperationsBatchAllocation.id,Item.id)):
        result.append({"type": "Booking allocation", "reference": booking.booking_ref,
            "item_id": str(item.id), "item_name": item.item_name, "quantity": int(qty),
            "status": allocation.status, "source_id": str(allocation.id), "booking_id": str(booking.id),
            "action": "Release this Item's physical allocation; retain the Booking and other Items for reallocation."})
    for position, line, holding, item in db.session.execute(select(WarehouseStockHoldingPosition, WarehouseStockHoldingLine, WarehouseStockHolding, Item)
            .join(WarehouseStockHoldingLine, WarehouseStockHoldingLine.id == WarehouseStockHoldingPosition.holding_line_id)
            .join(WarehouseStockHolding, WarehouseStockHolding.id == WarehouseStockHoldingLine.holding_id)
            .join(Item, Item.id == WarehouseStockHoldingLine.item_id)
            .where(WarehouseStockHolding.status.in_(ACTIVE_STATUSES), WarehouseStockHoldingPosition.allocated_qty > 0,
                   WarehouseStockHoldingLine.item_id.in_(item_ids)).order_by(WarehouseStockHoldingPosition.id)):
        result.append({"type": "Warehouse hold", "reference": holding.holding_ref, "item_id": str(item.id),
            "item_name": item.item_name, "quantity": int(position.allocated_qty), "status": holding.status,
            "source_id": str(position.id), "holding_id": str(holding.id),
            "action": "Release this Item's held quantity and remove it from its actual location; retain other Items."})
    for allocation, offer, request_row, item in db.session.execute(select(DeliveryRequestOfferAllocationLine, DeliveryRequestOffer, DeliveryRequest, Item)
            .join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.id == DeliveryRequestOfferAllocationLine.offer_line_id)
            .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
            .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id)
            .join(InventoryReceipt, InventoryReceipt.id == DeliveryRequestOfferAllocationLine.inventory_receipt_id)
            .join(Item, Item.id == InventoryReceipt.item_id)
            .where(active_offer_stock_predicate(), InventoryReceipt.item_id.in_(item_ids))
            .order_by(DeliveryRequestOfferAllocationLine.id)):
        result.append({"type": "Prepared Warehouse response", "reference": request_row.request_ref,
            "item_id": str(item.id), "item_name": item.item_name, "quantity": int(allocation.allocated_qty),
            "status": offer.status, "source_id": str(allocation.id), "offer_id": str(offer.id), "version": offer.version,
            "action": "Release this Item's prepared stock; require a fresh Warehouse revision while retaining other Items."})
    for batch, line, draft, item in db.session.execute(select(AutoAllocationDraftBatch, AutoAllocationDraftLine, AutoAllocationDraft, Item)
            .join(AutoAllocationDraftLine, AutoAllocationDraftLine.id == AutoAllocationDraftBatch.draft_line_id)
            .join(AutoAllocationDraft, AutoAllocationDraft.id == AutoAllocationDraftLine.draft_id)
            .join(InventoryReceipt, InventoryReceipt.id == AutoAllocationDraftBatch.inventory_receipt_id)
            .join(Item, Item.id == InventoryReceipt.item_id)
            .where(AutoAllocationDraft.status == "DRAFT", InventoryReceipt.item_id.in_(item_ids))
            .order_by(AutoAllocationDraftBatch.id)):
        result.append({"type": "Allocation draft", "reference": draft.draft_ref, "item_id": str(item.id),
            "item_name": item.item_name, "quantity": int(batch.proposed_qty), "status": line.validation_state,
            "source_id": str(batch.id), "draft_line_id": str(line.id), "draft_id": str(draft.id), "version": draft.version,
            "action": "Invalidate this Item's saved stock choice; keep unrelated draft lines."})
    return result


def _preview(item_ids, remarks, identity):
    positions, blockers = _stock(item_ids)
    items = _item_rows(item_ids, positions)
    commitments = _commitments(item_ids)
    snapshot = {"scope": "HEALTHCARE_SELECTED_ITEMS_V1", "identity": identity,
        "item_ids": list(item_ids), "remarks": remarks, "items": items,
        "positions": positions, "commitments": commitments, "blockers": blockers}
    summary = {"selected_item_count": len(items), "affected_item_count": sum(row["current_qty"] > 0 for row in items),
        "position_count": len(positions), "batch_count": len({row["inventory_receipt_id"] for row in positions if row["inventory_receipt_id"] is not None}),
        "commitment_count": len(commitments), "pending_position_count": sum(row["pending_qty"] > 0 for row in positions)}
    return {"eligible": not blockers and any(row["current_qty"] > 0 for row in items),
        "snapshot_digest": _digest(snapshot), "items": items, "commitments": commitments,
        "summary": summary, "remarks": remarks, "blockers": blockers, "snapshot": snapshot}


def list_items(actor_id, q="", page=1, per_page=10):
    _admin(actor_id)
    _identity()
    try:
        page, per_page = max(1, int(page)), max(1, min(100, int(per_page)))
    except (ValueError, TypeError):
        raise InventoryRemovalError("Invalid Item page.") from None
    search = str(q or "").strip()[:200]
    statement = select(Item.id)
    if search:
        pattern = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        statement = statement.where(or_(Item.item_name.ilike(pattern, escape="\\"), Item.item_code.ilike(pattern, escape="\\")))
    total = int(db.session.scalar(select(func.count()).select_from(statement.subquery())) or 0)
    pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, pages)
    ids = tuple(db.session.scalars(statement.order_by(Item.item_name, Item.id).offset((page - 1) * per_page).limit(per_page)))
    positions, _ = _stock(ids)
    return {"items": _item_rows(ids, positions), "pagination": {"page": page, "pages": pages, "total": total, "per_page": per_page}}


def preview_removal(actor_id, item_ids, remarks):
    _admin(actor_id)
    preview = _preview(_selection(item_ids), _remarks(remarks), _identity())
    # Full per-location evidence belongs in the permanent server-side run;
    # the selection/confirmation remains deliberately item-level.
    return {key: value for key, value in preview.items() if key != "snapshot"}


def _lock_inventory():
    if not db.session.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": RESET_LOCK_KEY}):
        raise InventoryRemovalError("Another inventory maintenance operation is running. Retry after it finishes.", 409)
    # Every canonical writer touches at least one authority below. NOWAIT avoids
    # waiting indefinitely behind a busy receipt/booking/transfer transaction.
    tables = set(INVENTORY_TABLES) | {"admin_inventory_removal_runs", "items", "locations", "warehouses", "apex_database_identity"}
    quote = db.session.connection().dialect.identifier_preparer.quote
    names = ", ".join("public." + quote(name) for name in sorted(tables))
    db.session.execute(text("LOCK TABLE " + names + " IN SHARE ROW EXCLUSIVE MODE NOWAIT"))


def _release_commitments(item_ids, run, commitments):
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
    from SIERRA_HEALTHCARE.app.modules.operations.booking_services import release_active_booking_allocation
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.services import release_items_for_inventory_removal
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.offer_services import invalidate_stock_for_inventory_removal
    reason = f"{run.removal_ref}: {run.remarks}"
    for booking_id in sorted({int(row["booking_id"]) for row in commitments if row.get("booking_id")}):
        booking = db.session.get(OperationsBooking, booking_id)
        release_active_booking_allocation(booking=booking, reason=reason, actor_id=run.actor_id, item_ids=item_ids)
    for holding_id in sorted({int(row["holding_id"]) for row in commitments if row.get("holding_id")}):
        release_items_for_inventory_removal(holding_id=holding_id, item_ids=item_ids, actor_id=run.actor_id, removal_run=run)
    invalidate_stock_for_inventory_removal(item_ids=item_ids, removal_run=run)
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.services import invalidate_removed_stock_drafts
    invalidate_removed_stock_drafts(item_ids=item_ids, removal_run=run)
    db.session.flush()


def _remove_positions(item_ids, run):
    from SIERRA_HEALTHCARE.app.modules.inventory.services import remove_stock
    positions, blockers = _stock(item_ids)
    if blockers:
        raise InventoryRemovalError("Inventory source balances need reconciliation before removal.", 409, {"blockers": blockers})
    if any(row["booked_qty"] or row["held_qty"] for row in positions):
        raise InventoryRemovalError("A stock commitment could not be safely released. No stock was removed.", 409)
    refs = []
    for receipt_id in sorted({row["inventory_receipt_id"] for row in positions if row["inventory_receipt_id"] is not None}):
        removal = remove_stock(receipt_id=receipt_id, actor_id=run.actor_id,
            removal_reason=f"{run.removal_ref}: {run.remarks}", commit=False, admin_removal_run_id=run.id)
        refs.append({"id": str(removal.id), "removal_ref": removal.removal_ref,
                     "inventory_receipt_id": str(receipt_id), "quantity_removed": int(removal.quantity_removed)})
    pending = [row for row in positions if row["inbound_line_id"] is not None]
    for position in pending:
        db.session.add(StockActivity(activity_ref=next_serial_reference("STA", pad=6),
            inventory_receipt_id=None, item_id=position["item_id"], activity_type="ADMIN_ITEM_REMOVAL",
            admin_removal_run_id=run.id, removed_inbound_line_id=position["inbound_line_id"],
            source_reference=run.removal_ref, old_quantity=position["current_qty"], new_quantity=0,
            quantity_out=position["current_qty"], reason=run.remarks, performed_by=run.actor_id,
            activity_metadata={"removal_ref": run.removal_ref, **position}))
    # The immutable movement must be checked while its original pending source
    # is still open; closing the source is the next write in this transaction.
    db.session.flush()
    # Retire every selected source line, including its already-posted receipts.
    # Original receipt quantities/history stay intact; stale allocation/import
    # requests cannot use the remaining historical Good Quantity a second time.
    source_lines = list(db.session.scalars(select(InboundReceiptLine).where(InboundReceiptLine.item_id.in_(item_ids),
        InboundReceiptLine.inventory_reset_run_id.is_(None), InboundReceiptLine.admin_removal_run_id.is_(None))))
    for line in source_lines:
        line.admin_removal_run_id = run.id
    db.session.flush()
    # Pending Allocation reads the retirement marker. Do not relabel a
    # historical receipt as physically "Allocated" merely because its remaining
    # stock was removed by this separate administration action.
    return refs, positions


def execute_removal(actor_id, item_ids, remarks, snapshot_digest, request_key):
    """One transaction owns all selected Items, stock releases, audit and result.

No SMTP/provider operation occurs here. A JSON-safe result is prepared before
commit, then returned only after PostgreSQL acknowledges the commit. Retries
return the same committed operation without another release or deduction.
"""
    try:
        actor = _admin(actor_id, lock=True)
        ids, remarks = _selection(item_ids), _remarks(remarks)
        try:
            key = str(UUID(str(request_key)))
        except (ValueError, TypeError, AttributeError):
            raise InventoryRemovalError("A valid removal submission identity is required.") from None
        if not re.fullmatch(r"[0-9a-f]{64}", str(snapshot_digest or "")):
            raise InventoryRemovalError("Review the selected stock before confirming removal.")
        identity = _identity()
        request_hash = _digest({"actor_id": int(actor.id), "item_ids": ids, "remarks": remarks, "snapshot_digest": snapshot_digest})
        _lock_inventory()
        previous = db.session.scalar(select(AdminInventoryRemovalRun).where(AdminInventoryRemovalRun.request_key == key))
        if previous is not None:
            if previous.actor_id != actor.id or not hmac.compare_digest(previous.request_hash, request_hash):
                raise InventoryRemovalError("This submission identity was used for a different removal. Review the current selection.", 409)
            if previous.status != "COMPLETED":
                raise InventoryRemovalError("This removal is still being processed. Refresh its result before retrying.", 409)
            result = dict(previous.result)
            result["idempotent_replay"] = True
            db.session.rollback()  # release read/maintenance locks, without another mutation
            return result
        reviewed = _preview(ids, remarks, identity)
        if not hmac.compare_digest(reviewed["snapshot_digest"], str(snapshot_digest)):
            raise InventoryRemovalError("Stock or commitments changed after review. Review the updated quantities and confirm again.", 409,
                {"preview": {key: value for key, value in reviewed.items() if key != "snapshot"}})
        if not reviewed["eligible"]:
            message = "The selected Items have no current inventory to remove." if not reviewed["blockers"] else "Inventory sources require reconciliation before removal."
            raise InventoryRemovalError(message, 409, {"blockers": reviewed["blockers"]})
        run = AdminInventoryRemovalRun(removal_ref=next_serial_reference("IRM", pad=6), request_key=key,
            request_hash=request_hash, workspace="healthcare", database_name=identity["database"],
            database_instance_id=identity["instance_id"], actor_id=actor.id, actor_username=actor.username,
            remarks=remarks, snapshot_digest=snapshot_digest, before_snapshot=reviewed["snapshot"], result={}, status="RUNNING")
        db.session.add(run)
        db.session.flush()
        db.session.execute(text("SELECT set_config('apex.item_removal_run_id', :run_id, true)"), {"run_id": str(run.id)})
        _release_commitments(ids, run, reviewed["commitments"])
        refs, removed_positions = _remove_positions(ids, run)
        remaining, blockers = _stock(ids)
        if remaining or blockers:
            raise InventoryRemovalError("Post-removal verification failed. The complete removal was rolled back.", 409,
                {"blockers": blockers})
        # Remaining active physical commitments for selected Items would be
        # inconsistent even if a legacy removed-receipt display masks them.
        unresolved = [row for row in _commitments(ids) if row["type"] != "Allocation draft"]
        if unresolved:
            raise InventoryRemovalError("Some selected stock commitments were not released. No changes were committed.", 409)
        completed = utcnow()
        result = {"committed": True, "run_id": str(run.id), "removal_ref": run.removal_ref,
            "message": "Selected items removed from inventory successfully", "idempotent_replay": False,
            "items": [{**row, "quantity_removed": row["current_qty"], "current_qty": 0,
                       "available_qty": 0, "booked_qty": 0, "on_hold_qty": 0} for row in reviewed["items"]],
            "summary": {**reviewed["summary"], "adjustment_count": len(removed_positions), "verified_zero": True},
            "adjustments": refs, "remarks": remarks, "completed_at": completed.isoformat()}
        run.status, run.completed_at, run.result = "COMPLETED", completed, result
        add_audit_event(module="admin_inventory_removal", action="selected_items_removed", actor_id=actor.id,
            entity_type="admin_inventory_removal_run", entity_id=run.id, reference=run.removal_ref,
            summary=f"{run.removal_ref}: current stock removed for {len(ids)} selected Items.",
            metadata={"item_ids": list(ids), "items": result["items"], "remarks": remarks,
                      "adjustments": refs, "released_commitments": reviewed["commitments"], "verification": "ZERO"})
        db.session.flush()
        db.session.commit()
        return result
    except InventoryRemovalError:
        db.session.rollback()
        raise
    except DBAPIError as exc:
        db.session.rollback()
        code = getattr(getattr(exc, "orig", None), "sqlstate", None) or getattr(getattr(exc, "orig", None), "pgcode", None)
        if code in {"55P03", "40P01", "40001"}:
            raise InventoryRemovalError("Inventory is being updated by another operation. Review current stock and retry.", 409) from None
        raise
    except Exception:
        db.session.rollback()
        raise
