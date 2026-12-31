"""Read-only Healthcare stock authority and reset dependency diagnostics.

Inventory quantities are read from the existing canonical allocation balance
query. Direct receiving before batch placement is the only additional physical
pool: the unposted Good quantity on its original InboundReceiptLine. Purchase
Pending Allocation already exists in Unallocated and is never counted twice.
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict

from sqlalchemy import exists, func, inspect, select, text
from sqlalchemy.orm import Session

from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.independent.database import database_identity, target
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceipt, InboundReceiptBatch, InboundReceiptLine, InventoryReceipt, InventoryReceiptLocation, InventoryStockRemoval
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .constants import COMPLETE_OPERATIONS, INVENTORY_ONLY, RESET_MODES, SCOPE_VERSION


class InventoryResetError(ValueError):
    def __init__(self, message, status=409, code="inventory_reset_blocked"):
        super().__init__(message)
        self.status = self.status_code = status
        self.code = code


# Actual current tables inspected in build 0197. Every stock writer modifies at
# least one of these authorities, which the executor locks in one transaction.
INVENTORY_TABLES = (
    "inventory_receipts", "inventory_receipt_locations", "inventory_stock_removals", "stock_activities",
    "inbound_receipts", "inbound_receipt_lines", "inbound_receipt_batches", "warehouse_receipts",
    "warehouse_damage_reports", "warehouse_shortage_reports",
    "transfer_outs", "transfer_out_lines", "transfer_out_returns", "transfer_out_return_lines", "transfer_out_return_locations",
    "operations_orders", "operations_order_lines", "operations_booking_headers", "operations_bookings", "operations_batch_allocations", "operations_batch_allocation_lines",
    "warehouse_stock_holdings", "warehouse_stock_holding_lines", "warehouse_stock_holding_positions",
    "warehouse_stock_holding_transfers", "warehouse_holding_actions", "warehouse_holding_action_lines",
    "delivery_requests", "delivery_request_lines", "delivery_request_offers", "delivery_request_offer_lines",
    "delivery_request_offer_allocation_lines", "auto_allocation_drafts", "auto_allocation_draft_lines", "auto_allocation_draft_batches",
)
READ_TABLES = INVENTORY_TABLES + ("items", "locations", "warehouses", "inventory_reset_retired_sources")
RESET_COLUMNS = {
    "inventory_receipts": {"inventory_reset_run_id"},
    "inbound_receipt_lines": {"inventory_reset_run_id"},
    "stock_activities": {"reset_run_id", "reset_inventory_allocation_id", "reset_inbound_line_id"},
}


def _json(value):
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json(v) for v in value]
    return value


def _digest(value):
    return hashlib.sha256(json.dumps(_json(value), sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _target_identity(session):
    if target() != "healthcare" or session.get_bind().dialect.name != "postgresql":
        raise InventoryResetError("A verified Sierra Healthcare PostgreSQL database is required.", 503, "database_identity_unavailable")
    try:
        instance = database_identity(session.connection(), "healthcare")
        database = session.scalar(text("SELECT current_database()"))
        configured = db.engine.url.database
        if not configured or database != configured:
            raise ValueError("Configured target differs")
    except Exception:
        raise InventoryResetError("The Healthcare database identity is missing or does not match its configured target. No reset is allowed.", 503, "database_identity_unavailable") from None
    return {"workspace": "healthcare", "database": database, "instance_id": str(instance)}


def _schema(session):
    inspector = inspect(session.connection())
    tables = set(inspector.get_table_names(schema="public"))
    required = set(READ_TABLES) | {"inventory_reset_runs", "inventory_reset_backups", "apex_database_identity"}
    problems = ["Missing required Healthcare table: " + name for name in sorted(required - tables)]
    details = {}
    for name in sorted(required & tables):
        columns = inspector.get_columns(name, schema="public")
        details[name] = {c["name"]: str(c["type"]) for c in columns}
        problems.extend(f"Missing migration column: {name}.{column}" for column in sorted(RESET_COLUMNS.get(name, set()) - set(details[name])))
    if not problems:
        from .schema_guards import verify_inventory_guards
        problems.extend(verify_inventory_guards(session.connection()))
    return {"scope_version": SCOPE_VERSION, "tables_checked": sorted(required & tables), "fingerprint": _digest(details), "problems": problems}


def _table_fingerprints(session, tables):
    """Digest exact source rows without exposing or retaining credentials/SQL."""
    result = {}
    allowed = set(READ_TABLES)
    settings = {"TimeZone": "UTC", "DateStyle": "ISO, YMD", "extra_float_digits": "3", "bytea_output": "hex"}
    previous = {name: session.scalar(text("SELECT current_setting(:setting)"), {"setting": name}) for name in settings}
    try:
        for name, value in settings.items():
            session.execute(text("SELECT set_config(:setting,:value,true)"), {"setting": name, "value": value})
        for table in sorted(set(tables)):
            if table not in allowed:
                raise InventoryResetError("Unreviewed reset fingerprint target.", 503)
            sha = hashlib.sha256()
            count = 0
            # Identifiers originate exclusively in the reviewed constant above.
            for value in session.scalars(text(f'SELECT row_to_json(t)::text FROM public."{table}" t ORDER BY t.id').execution_options(yield_per=1000)):
                encoded = value.encode("utf-8")
                sha.update(len(encoded).to_bytes(8, "big"))
                sha.update(encoded)
                count += 1
            result[table] = {"count": count, "sha256": sha.hexdigest()}
    finally:
        for name, value in previous.items():
            session.execute(text("SELECT set_config(:setting,:value,true)"), {"setting": name, "value": value})
    return result


def _block(kind, reference, reason, *, item=None, batch=None, quantity=None, status=None, endpoint=None, params=None, source_id=None):
    return {"kind": kind, "reference": str(reference), "item": item or "", "batch": batch or "", "quantity": quantity,
            "status": status or "", "reason": reason, "resolution": reason, "workflow_endpoint": endpoint, "workflow_params": params or {}, "source_id": source_id}


def _physical_positions(session, *, item_ids=None):
    """Read current canonical positions; optional item scope has no reset policy.

    Item removal reuses this stock reader, never the full-reset dependency or
    email/history-deletion diagnostics.
    """
    scoped_ids = tuple(sorted({int(value) for value in item_ids})) if item_ids is not None else None
    balances = inventory_location_balance_subquery("reset_preflight_positions",item_ids=scoped_ids)
    statement = (select(InventoryReceipt, InventoryReceiptLocation, Item, Location, Warehouse, *balances.c)
        .join(InventoryReceiptLocation, InventoryReceiptLocation.receipt_id == InventoryReceipt.id)
        .join(balances, balances.c.allocation_id == InventoryReceiptLocation.id)
        .join(Item, Item.id == InventoryReceipt.item_id)
        .join(Location, Location.id == InventoryReceiptLocation.location_id)
        .outerjoin(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(~exists(select(1).where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id)))
        .order_by(InventoryReceiptLocation.id))
    if scoped_ids is not None:
        statement = statement.where(InventoryReceipt.item_id.in_(scoped_ids))
    positions, blockers = [], []
    for row in session.execute(statement):
        receipt, allocation, item, location, warehouse = row[:5]
        values = row._mapping
        raw = int(values["raw_remaining_qty"] or 0)
        commitment = int(values["allocated_qty"] or 0) + int(values["warehouse_held_qty"] or 0) + int(values["set_aside_qty"] or 0)
        if commitment > 0:
            blockers.append(_block("physical_stock_commitment", receipt.inventory_ref,
                "This exact physical source still backs an active Booking, Warehouse response, Holding, damage or samples. Resolve its owning workflow before inventory-only reset.",
                item=item.item_code, batch=receipt.batch, quantity=commitment, status="ACTIVE", source_id=allocation.id))
        if raw < 0:
            blockers.append(_block("ledger_inconsistency", receipt.inventory_ref, "The canonical physical balance is negative; reconcile this source before reset.", item=item.item_code, batch=receipt.batch, quantity=raw, source_id=allocation.id))
        if receipt.inventory_reset_run_id is not None and raw != 0:
            blockers.append(_block("closed_source_inconsistency", receipt.inventory_ref, "A previously retired source has a nonzero physical ledger balance. Administrative reconciliation is required.", item=item.item_code, batch=receipt.batch, quantity=raw, source_id=allocation.id))
        if raw <= 0:
            continue
        held = int(values["on_hold_qty"] or 0) + int(values["warehouse_held_qty"] or 0) + int(values["set_aside_qty"] or 0)
        positions.append({
            "source_kind": "ALLOCATION", "inventory_receipt_id": int(receipt.id), "inventory_ref": receipt.inventory_ref,
            "allocation_id": int(allocation.id), "inbound_line_id": None, "item_id": int(item.id), "item_code": item.item_code,
            "nupco_code": item.nupco_code, "item_name": item.item_name, "uom": "item units",
            "warehouse_id": int(warehouse.id) if warehouse else None, "warehouse": warehouse.warehouse_code if warehouse else location.main_location,
            "location_id": int(location.id), "location": location.display_name, "batch": receipt.batch,
            "mfg": _json(receipt.mfg_date), "exp": _json(receipt.exp_date), "current_qty": raw,
            "available_qty": int(values["available_qty"] or 0), "booked_qty": int(values["booking_allocated_qty"] or 0), "held_qty": held,
            "pending_qty": raw if location.location_kind == "UNALLOCATED" else 0,
            "adjustment_qty": -raw, "result_qty": 0, "state": location.location_kind,
            "sfda_status": receipt.sfda_status, "stock_issue_status": receipt.stock_issue_status,
        })
    no_positions = session.execute(select(InventoryReceipt.id, InventoryReceipt.inventory_ref)
        .where(InventoryReceipt.inventory_reset_run_id.is_(None),
               InventoryReceipt.item_id.in_(scoped_ids) if scoped_ids is not None else True,
               ~exists(select(1).where(InventoryReceiptLocation.receipt_id == InventoryReceipt.id)),
               ~exists(select(1).where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id))).order_by(InventoryReceipt.id))
    for row in no_positions:
        blockers.append(_block("missing_stock_source", row.inventory_ref, "This live Inventory receipt has no canonical location balance. Reconcile its stock lineage before reset.", source_id=row.id))
    baseline = (select(InventoryReceiptLocation.receipt_id.label("receipt_id"), func.sum(InventoryReceiptLocation.quantity).label("quantity"))
                .where(InventoryReceiptLocation.receipt_id.in_(select(InventoryReceipt.id).where(InventoryReceipt.item_id.in_(scoped_ids))) if scoped_ids is not None else True)
                .group_by(InventoryReceiptLocation.receipt_id).subquery("reset_original_location_baselines"))
    for row in session.execute(select(InventoryReceipt.id, InventoryReceipt.inventory_ref, InventoryReceipt.received_qty, baseline.c.quantity)
            .join(baseline, baseline.c.receipt_id == InventoryReceipt.id)
            .where(InventoryReceipt.inventory_reset_run_id.is_(None), baseline.c.quantity != InventoryReceipt.received_qty,
                   InventoryReceipt.item_id.in_(scoped_ids) if scoped_ids is not None else True,
                   ~exists(select(1).where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id))).order_by(InventoryReceipt.id)):
        blockers.append(_block("receipt_location_accounting", row.inventory_ref,
            "Historical receipt quantity and original allocation baselines differ. Reconcile the canonical source before reset.",
            quantity=int(row.quantity), source_id=row.id))

    # Never count Purchase Good Quantity twice: its physical source is already
    # in the located ledger (normally the protected Warehouse Unallocated).
    posted_qty = (select(func.coalesce(func.sum(InboundReceiptBatch.quantity), 0))
        .where(InboundReceiptBatch.inbound_receipt_line_id == InboundReceiptLine.id, InboundReceiptBatch.inventory_receipt_id.is_not(None))
        .correlate(InboundReceiptLine).scalar_subquery())
    total_batch_qty = (select(func.coalesce(func.sum(InboundReceiptBatch.quantity), 0))
        .where(InboundReceiptBatch.inbound_receipt_line_id == InboundReceiptLine.id).correlate(InboundReceiptLine).scalar_subquery())
    pending_rows = session.execute(select(InboundReceiptLine, InboundReceipt, Item, posted_qty.label("posted"), total_batch_qty.label("batched"))
        .join(InboundReceipt, InboundReceipt.id == InboundReceiptLine.inbound_receipt_id)
        .join(Item, Item.id == InboundReceiptLine.item_id)
        .where(InboundReceiptLine.inventory_reset_run_id.is_(None), InboundReceiptLine.admin_removal_run_id.is_(None),
               InboundReceiptLine.item_id.in_(scoped_ids) if scoped_ids is not None else True).order_by(InboundReceiptLine.id))
    for line, inbound, item, posted, batched in pending_rows:
        good, posted, batched = int(line.good_qty), int(posted), int(batched)
        if posted > good or batched > good:
            blockers.append(_block("receipt_accounting", inbound.receipt_ref, "Received Good quantity and its batch identities do not reconcile.", item=item.item_code, quantity=good, source_id=line.id))
            continue
        unposted = good - posted
        if inbound.source_type == "PURCHASE" and unposted > 0:
            blockers.append(_block("missing_purchase_stock", inbound.receipt_ref, "Accepted Purchase stock has no complete canonical Inventory anchor. Resolve Pending Allocation/receiving reconciliation before reset.", item=item.item_code, quantity=unposted, source_id=line.id))
            continue
        if inbound.source_type != "DIRECT" or unposted <= 0:
            continue
        batches = [{"batch_id": b.id, "batch": b.batch, "quantity": int(b.quantity), "mfg": _json(b.mfg_date), "exp": _json(b.exp_date)}
                   for b in session.scalars(select(InboundReceiptBatch).where(InboundReceiptBatch.inbound_receipt_line_id == line.id,
                       InboundReceiptBatch.inventory_receipt_id.is_(None)).order_by(InboundReceiptBatch.id))]
        positions.append({"source_kind": "DIRECT_PENDING", "inventory_receipt_id": None, "inventory_ref": inbound.receipt_ref,
            "allocation_id": None, "inbound_line_id": int(line.id), "inbound_receipt_ref": inbound.receipt_ref,
            "item_id": int(item.id), "item_code": item.item_code, "nupco_code": item.nupco_code, "item_name": item.item_name, "uom": "item units",
            "warehouse_id": None, "warehouse": "Pending assignment", "location_id": None, "location": "Direct Pending Allocation",
            "batch": " / ".join(b["batch"] for b in batches), "mfg": None, "exp": None, "pending_batches": batches,
            "current_qty": unposted, "available_qty": 0, "booked_qty": 0, "held_qty": 0, "pending_qty": unposted,
            "adjustment_qty": -unposted, "result_qty": 0, "state": "DIRECT_PENDING", "sfda_status": None, "stock_issue_status": None})
    return positions, blockers


def _inventory_blockers(session):
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBatchAllocation, OperationsBatchAllocationLine
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.models import WarehouseStockHolding, WarehouseStockHoldingLine, WarehouseStockHoldingPosition
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestOffer, DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.models import AutoAllocationDraft, AutoAllocationDraftLine, AutoAllocationDraftBatch
    from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.queries import line_balances_subquery
    result = []
    for booking, item in session.execute(select(OperationsBooking, Item).join(Item, Item.id == OperationsBooking.item_id)
            .where(OperationsBooking.status == "AWAITING_DELIVERY").order_by(OperationsBooking.id)):
        result.append(_block("active_booking", booking.booking_ref, "Resolve this stock commitment through its authorized Booking cancellation/delivery workflow.",
            item=item.item_code, quantity=int(booking.booked_qty), status=booking.status, endpoint="operations.booking_details", params={"booking_id": booking.id}, source_id=booking.id))
    for allocation, item, line, receipt in session.execute(select(OperationsBatchAllocation, Item, OperationsBatchAllocationLine, InventoryReceipt)
            .join(Item, Item.id == OperationsBatchAllocation.item_id)
            .outerjoin(OperationsBatchAllocationLine, OperationsBatchAllocationLine.allocation_id == OperationsBatchAllocation.id)
            .outerjoin(InventoryReceipt, InventoryReceipt.id == OperationsBatchAllocationLine.inventory_receipt_id)
            .where(OperationsBatchAllocation.status == "ACTIVE").order_by(OperationsBatchAllocation.id, OperationsBatchAllocationLine.id)):
        result.append(_block("booking_batch_allocation", allocation.allocation_ref, "Release the active allocation using the existing Booking workflow.",
            item=item.item_code, batch=receipt.batch if receipt else "", quantity=int(line.allocated_qty if line else allocation.allocated_qty), status=allocation.status,
            endpoint="operations.booking_details", params={"booking_id": allocation.operations_booking_id}, source_id=line.id if line else allocation.id))
    holding_balances = line_balances_subquery("reset_holding_line_balances")
    for holding, line, receipt, remaining in session.execute(select(WarehouseStockHolding, WarehouseStockHoldingLine, InventoryReceipt, holding_balances.c.remaining)
            .join(WarehouseStockHoldingLine, WarehouseStockHoldingLine.holding_id == WarehouseStockHolding.id)
            .join(InventoryReceipt, InventoryReceipt.id == WarehouseStockHoldingLine.inventory_receipt_id)
            .join(holding_balances, holding_balances.c.line_id == WarehouseStockHoldingLine.id)
            .where(holding_balances.c.remaining > 0)
            .order_by(WarehouseStockHolding.id, WarehouseStockHoldingLine.id)):
        result.append(_block("warehouse_holding", holding.holding_ref, "Release or cancel the remaining Holding through Move to Holding Area.",
            item=str(line.item_id), batch=receipt.batch, quantity=int(remaining), status=holding.status,
            endpoint="warehouse_stock_holdings.details", params={"holding_id": holding.id}, source_id=line.id))
    for row in session.execute(select(holding_balances).where(holding_balances.c.original !=
            holding_balances.c.released + holding_balances.c.transferred + holding_balances.c.cancelled + holding_balances.c.remaining)):
        result.append(_block("holding_accounting", "Holding line " + str(row.line_id),
            "Historical Holding actions and remaining physical ownership do not reconcile. Resolve the Holding ledger before reset.",
            item=str(row.item_id), quantity=int(row.remaining), source_id=row.line_id))
    # Detect corrupt/stale positive ownership even if its parent was cancelled.
    for position, holding in session.execute(select(WarehouseStockHoldingPosition, WarehouseStockHolding)
            .join(WarehouseStockHoldingLine, WarehouseStockHoldingLine.id == WarehouseStockHoldingPosition.holding_line_id)
            .join(WarehouseStockHolding, WarehouseStockHolding.id == WarehouseStockHoldingLine.holding_id)
            .where(WarehouseStockHoldingPosition.allocated_qty > 0, WarehouseStockHolding.status.not_in(("ACTIVE", "PARTIALLY TRANSFERRED")))
            .order_by(WarehouseStockHoldingPosition.id)):
        result.append(_block("holding_reconciliation", holding.holding_ref, "A closed Holding retains an active stock position; reconcile it through the Holding service.", quantity=int(position.allocated_qty), status=holding.status, source_id=position.id))
    for offer, drq, line, allocation, item, receipt in session.execute(select(DeliveryRequestOffer, DeliveryRequest, DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine, Item, InventoryReceipt)
            .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id)
            .join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.offer_id == DeliveryRequestOffer.id)
            .join(DeliveryRequestOfferAllocationLine, DeliveryRequestOfferAllocationLine.offer_line_id == DeliveryRequestOfferLine.id)
            .join(Item, Item.id == DeliveryRequestOfferLine.actual_item_id)
            .join(InventoryReceipt, InventoryReceipt.id == DeliveryRequestOfferAllocationLine.inventory_receipt_id)
            .where(DeliveryRequestOffer.status.in_(("AWAITING_RESPONSE", "CHANGES_REQUESTED", "ACCEPTED")))
            .order_by(DeliveryRequestOffer.id, DeliveryRequestOfferAllocationLine.id)):
        result.append(_block("delivery_request_stock_plan", drq.request_ref + " / " + offer.offer_ref,
            "Resolve the active Warehouse stock response/revision through the authorized Delivery Request workflow.", item=item.item_code, batch=receipt.batch,
            quantity=int(allocation.allocated_qty), status=offer.status, endpoint="delivery_requests.request_details", params={"request_id": drq.id}, source_id=allocation.id))
    for draft, batch, receipt in session.execute(select(AutoAllocationDraft, AutoAllocationDraftBatch, InventoryReceipt)
            .join(AutoAllocationDraftLine, AutoAllocationDraftLine.draft_id == AutoAllocationDraft.id)
            .join(AutoAllocationDraftBatch, AutoAllocationDraftBatch.draft_line_id == AutoAllocationDraftLine.id)
            .join(InventoryReceipt, InventoryReceipt.id == AutoAllocationDraftBatch.inventory_receipt_id)
            .where(AutoAllocationDraft.status == "DRAFT").order_by(AutoAllocationDraft.id, AutoAllocationDraftBatch.id)):
        result.append(_block("auto_allocation_draft", draft.draft_ref, "Discard or resolve this saved stock plan through Auto Allocation Drafts.",
            item=str(receipt.item_id), batch=receipt.batch, quantity=int(batch.proposed_qty), status=draft.status,
            endpoint="auto_allocation.draft_view", params={"draft_id": draft.id}, source_id=batch.id))
    # The inspected transfer schema permits only Confirmed transactions. If a
    # future migration introduces an in-flight status, fail closed on those rows.
    for table, ref in (("transfer_outs", "transfer_ref"), ("transfer_out_returns", "return_ref")):
        for row in session.execute(text(f'SELECT id, "{ref}" AS ref, status FROM public."{table}" WHERE status <> \'Confirmed\' ORDER BY id')):
            result.append(_block("in_progress_transfer", row.ref, "Complete or reconcile this stock transfer before reset.", status=row.status, source_id=row.id))
    return result


def _diagnose_inventory(session, *, mode, internal_zero_verification=False):
    """Internal read-only engine; callers authenticate through its public wrapper.

    Legacy inventory-only calculations may still be used to independently verify
    a completed full reset. They cannot be selected or executed by a requester.
    """
    if mode not in RESET_MODES and not (internal_zero_verification and mode == INVENTORY_ONLY):
        raise InventoryResetError("Please explicitly select a reset mode.", 400, "reset_mode_required")
    identity = _target_identity(session)
    schema = _schema(session)
    base = {"mode": mode, "scope_version": SCOPE_VERSION, "target": identity, "generated_at": utcnow().isoformat(), "schema": schema}
    if schema["problems"]:
        blockers = [_block("schema", "Healthcare migration", problem) for problem in schema["problems"]]
        return {**base, "summary": {}, "positions": [], "blockers": blockers, "eligible": False,
                "snapshot_digest": _digest({"mode": mode, "target": identity, "schema": schema}), "module_impact": [], "preserved": []}
    positions, invariants = _physical_positions(session)
    blockers = _inventory_blockers(session) + invariants if mode == INVENTORY_ONLY else []
    pending = {row.inbound_receipt_line_id for row in session.scalars(select(InboundReceiptBatch)
        .join(InboundReceiptLine, InboundReceiptLine.id == InboundReceiptBatch.inbound_receipt_line_id)
        .where(InboundReceiptLine.inventory_reset_run_id.is_(None), InboundReceiptLine.admin_removal_run_id.is_(None), InboundReceiptBatch.inventory_receipt_id.is_(None)))}
    from SIERRA_HEALTHCARE.app.modules.inventory.queries import pending_allocation_lines_statement
    pending.update(session.scalars(pending_allocation_lines_statement().with_only_columns(InboundReceiptLine.id).order_by(None)))
    quantities = defaultdict(lambda: {"current_qty": 0, "available_qty": 0, "booked_qty": 0, "held_qty": 0, "pending_qty": 0})
    for row in positions:
        row["position_id"] = ("ALLOCATION:" + str(row["allocation_id"])) if row["allocation_id"] is not None else ("DIRECT_PENDING:" + str(row["inbound_line_id"]))
        row["dependency_status"] = "BLOCKED" if blockers else "CLEAR"
        for key in quantities[row["item_id"]]:
            quantities[row["item_id"]][key] += row[key]
    per_item = [{"item_id": key, **values} for key, values in sorted(quantities.items())]
    summary = {"item_count": len(quantities), "batch_count": len({row["inventory_receipt_id"] for row in positions if row["inventory_receipt_id"] is not None}),
        "location_count": len({row["location_id"] for row in positions if row["location_id"] is not None}), "position_count": len(positions),
        "pending_count": len(pending), "unallocated_position_count": sum(row["state"] == "UNALLOCATED" for row in positions),
        "direct_pending_position_count": sum(row["state"] == "DIRECT_PENDING" for row in positions),
        "restricted_position_count": sum(row["sfda_status"] == "PENDING" or row["stock_issue_status"] == "ACTIVE" for row in positions),
        "booked_position_count": sum(row["booked_qty"] > 0 for row in positions), "held_position_count": sum(row["held_qty"] > 0 for row in positions),
        "item_quantities": per_item, "blocker_count": len(blockers)}
    preserved = []
    if mode == INVENTORY_ONLY:
        # Inventory Only deletes no historical row. The actual affected tables
        # retain their original source quantities; explicit ledger rows append.
        for name in sorted(inspect(session.connection()).get_table_names(schema="public")):
            quoted = session.connection().dialect.identifier_preparer.quote(name)
            count = int(session.scalar(text("SELECT count(*) FROM public." + quoted)) or 0)
            action = "Preserve existing records"
            if name in ("inventory_receipts", "inbound_receipt_lines"):
                action = "Preserve history; close current stock source"
            elif name == "stock_activities":
                action = "Preserve history; append reset adjustments"
            preserved.append({"entity_type": name, "module": "Preserved Healthcare data", "record_count": count,
                              "action": action, "dependency_status": "Preserved"})
    extra = {}
    if mode == COMPLETE_OPERATIONS:
        from .complete_operations import diagnose_complete
        extra = diagnose_complete(session)
        blockers = list(extra.get("blockers", []))
        summary["blocker_count"] = len(blockers)
    fingerprints = _table_fingerprints(session, READ_TABLES)
    payload = {"mode": mode, "scope_version": SCOPE_VERSION, "target": identity, "schema_fingerprint": schema["fingerprint"],
               "sources": fingerprints, "positions": positions, "blockers": blockers, "complete": extra.get("digest_payload")}
    return {**base, "summary": summary, "positions": positions, "blockers": blockers, "eligible": not blockers,
        "snapshot_digest": _digest(payload), "source_fingerprints": fingerprints,
        "module_impact": extra.get("module_impact", [{"module": "Inventory", "entity_type": "Current physical Inventory", "record_count": len(positions), "action": "RESET BALANCES"},
                         {"module": "Warehouse", "entity_type": "Pending Allocation", "record_count": len(pending), "action": "CLOSE CURRENT STOCK"}]),
        "records": extra.get("records", []), "attachments": extra.get("attachments", []), "preserved": extra.get("preserved", preserved),
        "complete": extra if mode == COMPLETE_OPERATIONS else None,
        "notes": ["Quantities use each Item's canonical integer stock unit; no incompatible grand total is calculated.",
                  "Warehouse damage reports are historical receiving evidence and do not independently hold available Inventory.",
                  "Unsaved browser drafts do not reserve stock. Their retired source IDs are rejected by server validation after reset."]}


def diagnose_inventory(actor_id, auth_version, *, mode, session=None):
    from .access import require_inventory_reset_admin
    require_inventory_reset_admin(actor_id, auth_version)
    if session is not None:
        with session.no_autoflush:
            return _diagnose_inventory(session, mode=mode)
    # One stable, database-enforced read-only snapshot. This is the same
    # Healthcare engine, never a second business database or write fallback.
    with db.engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            with Session(bind=connection, autoflush=False) as readonly:
                return _diagnose_inventory(readonly, mode=mode)
