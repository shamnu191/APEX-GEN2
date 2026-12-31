"""Actual Sierra receipts through the established Warehouse/Inventory lineage.

A Factory confirmation creates no stock. This explicit Warehouse action creates
canonical WarehouseReceipt, InboundReceipt and InventoryReceipt rows atomically,
without making a fake Dispatch or Shipment.
"""
from __future__ import annotations

from . import flavours as receipt_flavours
from dataclasses import dataclass
from hashlib import sha256
import json

from sqlalchemy import and_, case, exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.damage_reports.models import WarehouseDamageReport
from SIERRA_HEALTHCARE.app.modules.factory.models import LocalFactoryReceiptSubmission
from SIERRA_HEALTHCARE.app.modules.factory.lifecycle_models import FactoryOrderRequest
from SIERRA_HEALTHCARE.app.modules.factory.dispatch import (local_dispatch_receipt_values, local_dispatch_totals_by_po_line,
    factory_dispatch_authority, factory_dispatch_authority_value)
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.inventory.models import (INBOUND_ALLOCATED, INBOUND_AWAITING_ALLOCATION, INBOUND_SOURCE_PURCHASE,
    InboundReceipt, InboundReceiptBatch, InboundReceiptLine)
from SIERRA_HEALTHCARE.app.modules.inventory.services import (InventoryValidationError, create_receipt_in_transaction,
    normalize_receipt_values, record_stock_activity, _place_purchase_batches_from_unallocated, _refresh_inbound_allocation_status)
from SIERRA_HEALTHCARE.app.modules.inventory.sfda import normalize_sfda_status
from SIERRA_HEALTHCARE.app.modules.locations.services import ensure_unallocated_location
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_rules import idempotency_key, exact_qty
from SIERRA_HEALTHCARE.app.modules.procurement.models import (PurchaseOrder, PurchaseOrderLine, PurchaseOrderDispatch,
    PurchaseOrderDispatchLine, SupplierResponse, SupplierResponseLine)
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_queries import confirmation_lines_statement
from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import sierra_supplier_condition
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.procurement.services import refresh_po_status
from SIERRA_HEALTHCARE.app.modules.procurement.supplier_order import current_po_line_quantities
from SIERRA_HEALTHCARE.app.modules.procurement.receiving_balance import (ReceiptBalanceError,
    receipt_totals_by_po_line, require_resolved_receipt_lineage)
from SIERRA_HEALTHCARE.app.modules.shipments.models import WarehouseReceipt
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.warehouse_receipts.services import WarehouseReceiptValidationError, current_unallocated_by_inventory


@dataclass(frozen=True)
class LocalReceiptResult:
    inbound_receipt: InboundReceipt
    receipt_ids: tuple[int, ...]
    replayed: bool = False


def require_receiving_actor(actor, *, edit=False):
    if (not actor or not actor.is_active or getattr(actor, "access_status", "ACTIVE") != "ACTIVE"
            or not getattr(module_permissions(actor, "warehouse_receipt"), "edit" if edit else "view")):
        raise PermissionError("Warehouse Receiving access is not authorized.")


def local_receiving_po(actor, po_id, *, edit=False, lock=False):
    require_receiving_actor(actor, edit=edit)
    try:
        po_id = exact_qty(po_id, "Purchase Order", positive=True)
    except ValueError as exc:
        raise PermissionError("This PO is not available for local receiving.") from exc
    eligible = local_receiving_lines_statement(po_ids=(int(po_id),)).with_only_columns(PurchaseOrderLine.purchase_order_id)
    statement = select(PurchaseOrder).where(PurchaseOrder.id == int(po_id), PurchaseOrder.id.in_(eligible))
    if lock: statement = statement.with_for_update().execution_options(populate_existing=True)
    po = db.session.execute(statement).scalar_one_or_none()
    if po is None: raise PermissionError("This PO is not an issued local Factory order available for receiving.")
    return po


def local_receiving_quantities(line_ids=None):
    return receipt_totals_by_po_line(line_ids)


def local_receiving_lines_statement(*, po_ids=None):
    """Current local lines plus real historical LOCAL deliveries still to receive."""
    dispatched = exists(select(PurchaseOrderDispatchLine.id).join(PurchaseOrderDispatch).where(
        PurchaseOrderDispatchLine.purchase_order_line_id == PurchaseOrderLine.id,
        PurchaseOrderDispatchLine.purchase_order_id == PurchaseOrder.id,
        PurchaseOrderDispatch.transport_mode == "LOCAL", PurchaseOrderDispatch.is_active.is_(True)))
    statement = (select(PurchaseOrderLine).join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
        .join(Item, Item.id == PurchaseOrderLine.item_id).join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .where(PurchaseOrder.issued_version > 0, PurchaseOrderLine.added_version <= PurchaseOrder.issued_version,
               or_(and_(sierra_supplier_condition(), Supplier.is_active.is_(True)), dispatched)))
    if po_ids is not None:
        statement = statement.where(PurchaseOrder.id.in_(tuple(po_ids)))
    return statement


def local_receiving_capacity_statement(*, line_ids=None, po_ids=None):
    """SQL-side physical receipt capacity; new orders require a real Dispatch."""
    receipts = receipt_totals_by_po_line(line_ids, po_ids)
    dispatch = local_dispatch_totals_by_po_line(line_ids=line_ids, po_ids=po_ids)
    active = confirmation_lines_statement(po_ids).subquery("local_receiving_confirmation")
    received = func.coalesce(receipts.c.received, 0)
    dispatched = func.coalesce(dispatch.c.dispatched, 0)
    requires_dispatch = or_(func.coalesce(FactoryOrderRequest.requires_dispatch, False), dispatched > 0)
    authority = case((requires_dispatch, factory_dispatch_authority(active.c.ordered, active.c.confirmed,
        SupplierResponseLine.ordered_qty, active.c.responded)), else_=func.least(active.c.confirmed, active.c.ordered))
    outstanding = func.greatest(authority - received, 0)
    capacity = case((requires_dispatch, func.least(func.coalesce(dispatch.c.remaining, 0), outstanding)), else_=outstanding)
    statement = (local_receiving_lines_statement(po_ids=po_ids).with_only_columns(
        PurchaseOrderLine.purchase_order_id.label("po_id"), PurchaseOrderLine.id.label("line_id"),
        active.c.confirmed.label("confirmed"), received.label("received"),
        case((active.c.responded & (active.c.ordered > 0), capacity), else_=0).label("remaining"),
        SupplierResponseLine.eta.label("eta"), requires_dispatch.label("requires_dispatch"),
        dispatched.label("dispatched"))
        .join(active, active.c.line_id == PurchaseOrderLine.id)
        .outerjoin(SupplierResponse, SupplierResponse.purchase_order_id == PurchaseOrder.id)
        .outerjoin(SupplierResponseLine, and_(SupplierResponseLine.supplier_response_id == SupplierResponse.id,
                   SupplierResponseLine.purchase_order_line_id == PurchaseOrderLine.id))
        .outerjoin(FactoryOrderRequest, FactoryOrderRequest.purchase_order_id == PurchaseOrder.id)
        .outerjoin(receipts, receipts.c.line_id == PurchaseOrderLine.id)
        .outerjoin(dispatch, dispatch.c.line_id == PurchaseOrderLine.id)
        .where(active.c.responded.is_(True), active.c.confirmed > 0))
    if line_ids is not None:
        statement = statement.where(PurchaseOrderLine.id.in_(tuple(line_ids)))
    return statement


def _normalize_rows(rows, *, production=False):
    if not isinstance(rows, list) or not rows or len(rows) > 200:
        raise WarehouseReceiptValidationError("Enter between 1 and 200 received Batch rows.")
    normalized = []; seen = set()
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict): raise WarehouseReceiptValidationError("Invalid received Batch row.")
        try:
            line_id = exact_qty(row.get("purchase_order_line_id"), "PO Line ID", positive=True)
            dispatch_line_id = (None if row.get("dispatch_line_id") in (None, "") else
                exact_qty(row.get("dispatch_line_id"), "Dispatch Line ID", positive=True))
            good_raw = row.get("good_qty")
            damage_raw = row.get("damage_qty")
            good = exact_qty("0" if good_raw in (None, "") and not isinstance(good_raw, bool) else good_raw, "Good Quantity")
            damage = exact_qty("0" if damage_raw in (None, "") and not isinstance(damage_raw, bool) else damage_raw, "Damaged Quantity")
        except ValueError as exc: raise WarehouseReceiptValidationError(str(exc)) from exc
        if not good + damage: raise WarehouseReceiptValidationError("Each Batch must contain a positive Good or Damaged Quantity.")
        if good + damage > 9223372036854775807: raise WarehouseReceiptValidationError("Received Quantity exceeds the supported range.")
        reason = str(row.get("damage_remarks") or "").strip()
        if damage and not reason: raise WarehouseReceiptValidationError("A damage reason is required for Damaged Quantity.")
        if len(reason) > 2000: raise WarehouseReceiptValidationError("Damage reason must be at most 2,000 characters.")
        try:
            lot = normalize_receipt_values(batch=row.get("batch"), received_qty=good + damage,
                mfg_date=row.get("mfg_date"), exp_date=row.get("exp_date"), _released_production=production)
        except InventoryValidationError as exc: raise WarehouseReceiptValidationError(str(exc)) from exc
        flavour = receipt_flavours.selected(row, good, WarehouseReceiptValidationError)
        lot_key = (line_id, dispatch_line_id, flavour.get("flavour_id"), lot["batch"], lot["mfg_date"], lot["exp_date"])
        if lot_key in seen: raise WarehouseReceiptValidationError("Combine duplicate Batch rows for the same PO line before receiving.")
        seen.add(lot_key)
        allocations = row.get("allocations") or []
        if not isinstance(allocations, list): raise WarehouseReceiptValidationError("Invalid Location allocation rows.")
        clean = []; destinations = set(); total = 0
        for value in allocations:
            if not isinstance(value, dict): raise WarehouseReceiptValidationError("Invalid Location allocation.")
            try:
                location_id = exact_qty(value.get("location_id"), "Location ID", positive=True)
                qty = exact_qty(value.get("quantity"), "Allocation Quantity", positive=True)
            except ValueError as exc: raise WarehouseReceiptValidationError(str(exc)) from exc
            if location_id in destinations: raise WarehouseReceiptValidationError("Each Batch destination Location must be unique.")
            destinations.add(location_id); total += qty
            clean.append({"location_id": location_id, "quantity": qty})
        if total > good: raise WarehouseReceiptValidationError("Allocated Quantity cannot exceed Good Quantity.")
        normalized.append({**flavour, "purchase_order_line_id": line_id, "dispatch_line_id": dispatch_line_id,
            "good_qty": good, "damage_qty": damage,
            "batch": lot["batch"], "mfg_date": lot["mfg_date"], "exp_date": lot["exp_date"],
            "damage_remarks": reason or None, "allocations": sorted(clean, key=lambda value: value["location_id"])})
    return normalized


def released_batch_balances(sources):
    """Quantities by actual identity, across all receipts including earlier pages."""
    from ..factory.dispatch_models import FactoryDispatchLineBatch as Lot
    ids = tuple(sources)
    columns = (Lot.dispatch_line_id, Lot.batch_number, Lot.mfg_date, Lot.exp_date)
    balances = {(d,b,m,e): int(q) for d,b,m,e,q in db.session.execute(
        select(*columns, func.sum(Lot.qty)).where(Lot.dispatch_line_id.in_(ids)).group_by(*columns))}
    columns = (WarehouseReceipt.dispatch_line_id, WarehouseReceipt.batch,
               WarehouseReceipt.mfg_date, WarehouseReceipt.exp_date)
    physical = WarehouseReceipt.received_qty - func.coalesce(WarehouseReceipt.missing_qty, 0)
    for d,b,m,e,q in db.session.execute(select(*columns, func.sum(physical))
            .where(WarehouseReceipt.dispatch_line_id.in_(ids)).group_by(*columns)):
        balances[d,b,m,e] = balances.get((d,b,m,e),0) - int(q)
    return balances


def outstanding_dispatch_lots(dispatch_line_ids):
    """A lot may be split over several Ready allocations. Offer the physical balance once."""
    from ..procurement.dispatch_batches import local_batch_payloads
    from datetime import date
    ids = tuple(dispatch_line_ids)
    if not ids:
        return {}
    balances = released_batch_balances(ids)
    grouped = {}
    for source_id, lots in local_batch_payloads(ids).items():
        for lot in lots:
            key = (source_id, lot["batch_number"], date.fromisoformat(lot["mfg_date"]), date.fromisoformat(lot["exp_date"]))
            remaining = balances.pop(key, 0)
            if remaining > 0:
                grouped.setdefault(source_id, []).append({**lot, "qty": str(remaining), "remaining_qty": str(remaining)})
    return grouped


def _validate_released_batches(rows, sources):
    """The PO and dispatch lines are locked by the caller before this check."""
    balances = released_batch_balances(sources)
    for r in rows:
        key = (r["dispatch_line_id"],r["batch"],r["mfg_date"],r["exp_date"])
        if r["good_qty"] + r["damage_qty"] > balances.get(key,0):
            raise WarehouseReceiptValidationError("Check the original released batch, dates and remaining quantity for this dispatch.")
        balances[key] -= r["good_qty"] + r["damage_qty"]


def receive_local_factory_lines(*, po_id, actor_id, warehouse_id, sfda_status, lines, request_key, evidence_id=None):
    from ..procurement.factory_progress import managed
    normalized = _normalize_rows(lines, production=managed(po_id))
    try:
        key = idempotency_key(request_key)
        warehouse_pk = exact_qty(warehouse_id, "Receiving Warehouse", positive=True)
        sfda = normalize_sfda_status(sfda_status)
    except ValueError as exc: raise WarehouseReceiptValidationError(str(exc)) from exc
    digest_value = {"po_id": str(po_id), "actor_id": str(actor_id), "warehouse_id": str(warehouse_pk),
        "sfda_status": sfda, "lines": normalized}
    digest = sha256(json.dumps(digest_value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    legacy_digest = None
    if all(row["dispatch_line_id"] is None for row in normalized):
        legacy_value = {**digest_value, "lines": [{key: value for key,value in row.items() if key != "dispatch_line_id"} for row in normalized]}
        legacy_digest = sha256(json.dumps(legacy_value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    try:
        actor = db.session.get(User, int(actor_id))
        po = local_receiving_po(actor, po_id, edit=True, lock=True)
        from ..procurement.factory_delivery import Destination
        sent_ids={r['dispatch_line_id'] for r in normalized if r['dispatch_line_id']}
        destinations=list(db.session.scalars(select(Destination.warehouse_id).join(PurchaseOrderDispatchLine,PurchaseOrderDispatchLine.dispatch_id==Destination.dispatch_id).where(PurchaseOrderDispatchLine.id.in_(sent_ids))))
        if not managed(po.id) and any(w!=warehouse_pk for w in destinations):
            raise WarehouseReceiptValidationError('Receive this delivery at its authorized Healthcare destination warehouse.')
        replay = db.session.execute(select(LocalFactoryReceiptSubmission).where(
            LocalFactoryReceiptSubmission.purchase_order_id == po.id,
            LocalFactoryReceiptSubmission.request_key == key)).scalar_one_or_none()
        if replay is not None:
            if replay.actor_id != actor_id or replay.payload_sha256 not in {digest, legacy_digest}:
                raise WarehouseReceiptValidationError("This receipt was already saved with different values. Check the PO receiving history.")
            receipt_ids = tuple(db.session.execute(select(InboundReceiptLine.warehouse_receipt_id).where(
                InboundReceiptLine.inbound_receipt_id == replay.inbound_receipt_id).order_by(InboundReceiptLine.id)).scalars())
            inbound = db.session.get(InboundReceipt, replay.inbound_receipt_id)
            db.session.commit(); return LocalReceiptResult(inbound, receipt_ids, True)
        from . import evidence
        proof = evidence.claim('local',po_id,actor_id,evidence_id,
            dict(lines=lines,warehouse_id=warehouse_id,sfda_status=sfda_status,request_key=request_key),
            any(r['damage_qty']>0 for r in normalized))
        if po.status == "CANCELLED": raise WarehouseReceiptValidationError("A cancelled PO cannot receive goods.")
        ids = tuple(sorted({row["purchase_order_line_id"] for row in normalized}))
        po_lines = list(db.session.execute(local_receiving_lines_statement(po_ids=(po.id,)).where(PurchaseOrderLine.id.in_(ids)).options(selectinload(PurchaseOrderLine.item))
            .order_by(PurchaseOrderLine.id).with_for_update(of=PurchaseOrderLine)
            .execution_options(populate_existing=True)).scalars())
        if {int(row.id) for row in po_lines} != set(ids):
            raise WarehouseReceiptValidationError("A submitted PO line is not an issued Sierra local line for this PO.")
        by_id = {int(row.id): row for row in po_lines}
        active_qty = {int(row.purchase_order_line_id): int(row.remaining_qty)
                      for row in current_po_line_quantities(po.id, purchase_order_lines=po_lines)}
        responses = {int(row.purchase_order_line_id): row for row in db.session.execute(select(SupplierResponseLine)
            .join(SupplierResponse).where(SupplierResponse.purchase_order_id == po.id,
                SupplierResponseLine.purchase_order_line_id.in_(ids))
            .with_for_update(of=SupplierResponseLine).execution_options(populate_existing=True)).scalars()}
        require_resolved_receipt_lineage((po.id,))
        receipt_totals=receipt_totals_by_po_line(ids,(po.id,))
        received = {int(row.line_id):int(row.received or 0) for row in db.session.execute(select(receipt_totals))}
        requested = {}; dispatch_requested = {}
        for row in normalized:
            requested[row["purchase_order_line_id"]] = requested.get(row["purchase_order_line_id"], 0) + row["good_qty"] + row["damage_qty"]
            if row["dispatch_line_id"] is not None:
                dispatch_requested[row["dispatch_line_id"]] = dispatch_requested.get(row["dispatch_line_id"], 0) + row["good_qty"] + row["damage_qty"]
        dispatch_values = {int(row.dispatch_line_id): row for row in db.session.execute(
            local_dispatch_receipt_values(line_ids=ids, po_ids=(po.id,)))}
        selected_dispatches = {int(row.id): row for row in db.session.scalars(select(PurchaseOrderDispatchLine)
            .where(PurchaseOrderDispatchLine.id.in_(tuple(dispatch_requested)))
            .order_by(PurchaseOrderDispatchLine.id).with_for_update())} if dispatch_requested else {}
        request_state = db.session.scalar(select(FactoryOrderRequest).where(FactoryOrderRequest.purchase_order_id == po.id))
        production = managed(po.id)
        strict_dispatch = production or bool(request_state and request_state.requires_dispatch)
        if production:
            _validate_released_batches(normalized, selected_dispatches)
        dispatched_line_ids = {int(row.line_id) for row in dispatch_values.values()}
        for row in normalized:
            source_id = row["dispatch_line_id"]
            if source_id is None:
                if strict_dispatch or row["purchase_order_line_id"] in dispatched_line_ids:
                    raise WarehouseReceiptValidationError("Select the actual Factory Dispatch before receiving these goods.")
                continue
            source = dispatch_values.get(source_id)
            if (source is None or source_id not in selected_dispatches
                    or int(source.line_id) != row["purchase_order_line_id"]
                    or int(source.item_id) != int(by_id[row["purchase_order_line_id"]].item_id)):
                raise WarehouseReceiptValidationError("Selected Factory Dispatch does not belong to this PO, line and Item.")
        for source_id, quantity in dispatch_requested.items():
            source = dispatch_values.get(source_id)
            if source is None or quantity > int(source.remaining):
                raise WarehouseReceiptValidationError("Received Quantity exceeds the actual outstanding Factory Dispatch quantity.")
        for line_id, qty in requested.items():
            answer = responses.get(line_id)
            if answer is None or not answer.response_recorded or answer.approved_qty <= 0:
                raise WarehouseReceiptValidationError("Receive only PO lines with a positive submitted Factory confirmation.")
            authority = (factory_dispatch_authority_value(active_qty[line_id], answer.approved_qty,
                answer.ordered_qty, answer.response_recorded) if strict_dispatch or line_id in dispatched_line_ids
                else min(int(answer.approved_qty), active_qty[line_id]))
            remaining = authority - received.get(line_id, 0) if active_qty[line_id] > 0 else 0
            if qty > remaining:
                raise WarehouseReceiptValidationError("The receiving limit has changed. Refresh this dispatch before receiving.")
        warehouse = db.session.execute(select(Warehouse).where(Warehouse.id == warehouse_pk, Warehouse.is_active.is_(True))
            .with_for_update()).scalar_one_or_none()
        if warehouse is None: raise WarehouseReceiptValidationError("Select an active receiving Warehouse.")
        unallocated = ensure_unallocated_location(warehouse_id=warehouse.id, actor_id=actor_id, lock=True)
        now = utcnow()
        header_ids = {int(dispatch_values[source].dispatch_id) for source in dispatch_requested}
        if len(header_ids) > 1:
            raise WarehouseReceiptValidationError("Receive one dispatch at a time.")
        inbound_dispatch = next(iter(header_ids)) if len(header_ids) == 1 and all(row["dispatch_line_id"] is not None for row in normalized) else None
        inbound = InboundReceipt(receipt_ref=next_serial_reference("INB", pad=6), source_type=INBOUND_SOURCE_PURCHASE,
            purchase_order_id=po.id, shipment_id=None, dispatch_id=inbound_dispatch,
            status=INBOUND_AWAITING_ALLOCATION if any(row["good_qty"] for row in normalized) else INBOUND_ALLOCATED,
            created_by=actor_id, created_at=now, updated_at=now)
        db.session.add(inbound); db.session.flush()
        choices = receipt_flavours.locked_choices(line.item_id for line in po_lines)
        created = []; pending = []; placements = []; audit_rows = []
        for value in normalized:
            line = by_id[value["purchase_order_line_id"]]; good = value["good_qty"]; damage = value["damage_qty"]
            source = dispatch_values.get(value["dispatch_line_id"])
            dispatch_id = int(source.dispatch_id) if source else None
            receipt = WarehouseReceipt(receipt_ref=next_serial_reference("RCV", pad=6), purchase_order_id=po.id,
                purchase_order_line_id=line.id, shipment_id=None, shipment_line_id=None, dispatch_id=dispatch_id,
                dispatch_line_id=value["dispatch_line_id"],
                received_qty=good + damage, accepted_qty=good, missing_qty=0,
                batch=value["batch"], mfg_date=value["mfg_date"], exp_date=value["exp_date"],
                sfda_status=sfda, created_by=actor_id, created_at=now)
            db.session.add(receipt); db.session.flush(); created.append(receipt)
            inbound_line = InboundReceiptLine(inbound_receipt_id=inbound.id, item_id=line.item_id,
                purchase_order_line_id=line.id, warehouse_receipt_id=receipt.id, shipment_line_id=None,
                received_qty=good+damage, good_qty=good, damage_qty=damage, missing_qty=0,
                damage_remarks=value["damage_remarks"], created_at=now, updated_at=now)
            db.session.add(inbound_line); db.session.flush(); pending.append(inbound_line)
            if good:
                batch = InboundReceiptBatch(inbound_receipt_line_id=inbound_line.id, batch=value["batch"], quantity=good,
                    mfg_date=value["mfg_date"], exp_date=value["exp_date"], warehouse_receipt_id=receipt.id,
                    created_at=now, updated_at=now)
                db.session.add(batch); db.session.flush()
                inventory, _ = create_receipt_in_transaction(actor_id=actor_id, item_id=line.item_id,
                    flavour_id=value.get("flavour_id"), _flavour_choices=choices,
                    allocations=[{"location_id": unallocated.id, "quantity": good}], batch=value["batch"], received_qty=good,
                    mfg_date=value["mfg_date"], exp_date=value["exp_date"], purchase_order_id=po.id,
                    purchase_order_line_id=line.id, shipment_id=None, dispatch_id=dispatch_id, sfda_status=sfda, _released_production=production)
                inventory.warehouse_receipt_id=receipt.id; receipt.inventory_receipt_id=inventory.id; batch.inventory_receipt_id=inventory.id
                db.session.flush()
                record_stock_activity(receipt=inventory, activity_type="WAREHOUSE_RECEIPT",
                    reason=f"Local Warehouse Receipt {receipt.receipt_ref} → {warehouse.warehouse_code} - Unallocated",
                    actor_id=actor_id, old_quantity=0, new_quantity=good, quantity_in=good, to_location_id=unallocated.id,
                    metadata={"purchase_order_id": po.id, "purchase_order_line_id": line.id,
                        "warehouse_receipt_id": receipt.id, "inbound_receipt_id": inbound.id,
                        "dispatch_id": dispatch_id, "dispatch_line_id": value["dispatch_line_id"],
                        "inbound_receipt_line_id": inbound_line.id, "inbound_batch_id": batch.id,
                        "warehouse_id": warehouse.id, "batch": value["batch"], "flavour_id":inventory.flavour_id, "local_factory": True})
                if value["allocations"]: placements.append((inbound_line, batch, value["allocations"]))
            if damage:
                report = WarehouseDamageReport(damage_ref=next_serial_reference("DMG", pad=6), purchase_order_id=po.id,
                    shipment_id=None, dispatch_id=dispatch_id, warehouse_receipt_id=receipt.id,
                    inbound_receipt_line_id=inbound_line.id, item_id=line.item_id, damage_qty=damage,
                    remarks=value["damage_remarks"], reported_by=actor_id, reported_at=now, created_at=now)
                db.session.add(report); db.session.flush()
                add_audit_event(module="damage_reports", action="warehouse_damage_report_created",
                    summary=f"Damage Report {report.damage_ref}: {damage:,} damaged units received for local PO {po.po_ref}.",
                    entity_type="warehouse_damage_report", entity_id=report.id, reference=report.damage_ref, actor_id=actor_id,
                    metadata={"purchase_order_id": po.id, "purchase_order_line_id": line.id,
                        "warehouse_receipt_id": receipt.id, "damage_qty": damage, "remarks": value["damage_remarks"]})
            audit_rows.append({"purchase_order_line_id": line.id, "warehouse_receipt_id": receipt.id,
                "dispatch_id": dispatch_id, "dispatch_line_id": value["dispatch_line_id"],
                "inbound_receipt_line_id": inbound_line.id, "batch": value["batch"], "flavour_id":value.get("flavour_id"),
                "mfg_date": str(value["mfg_date"]), "exp_date": str(value["exp_date"]),
                "good_qty": good, "damage_qty": damage, "allocations": value["allocations"]})
        db.session.flush()
        for line, batch, allocations in placements:
            _place_purchase_batches_from_unallocated(inbound=inbound, line=line, actor_id=actor_id,
                raw_rows=[{"batch_id": batch.id, "allocations": allocations}], commit=False)
        _refresh_inbound_allocation_status(inbound)
        db.session.add(LocalFactoryReceiptSubmission(purchase_order_id=po.id, inbound_receipt_id=inbound.id,
            actor_id=actor_id, request_key=key, payload_sha256=digest, created_at=now))
        po.updated_by=actor_id; refresh_po_status(po)
        add_audit_event(module="warehouse_receipt", action="local_factory_receipt_confirmed",
            summary=f"Local PO {po.po_ref} received across {len(created)} Batch row(s).",
            entity_type="inbound_receipt", entity_id=inbound.id, reference=inbound.receipt_ref, actor_id=actor_id,
            metadata={"purchase_order_id": po.id, "warehouse_id": warehouse.id, "request_key": key,
                "rows": audit_rows, "good_enters_inventory_immediately": True})
        from SIERRA_HEALTHCARE.app.modules.notifications.services import emit_permission_event
        live = current_unallocated_by_inventory(created)
        for pending_line in pending:
            receipt = next(row for row in created if row.id == pending_line.warehouse_receipt_id)
            remaining = live.get(int(receipt.inventory_receipt_id), 0) if receipt.inventory_receipt_id else 0
            if remaining:
                emit_permission_event(event_code="STOCK_PENDING_ALLOCATION", permission_key="pending_allocation", capability="edit",
                    message=f"{remaining:,} pcs from local PO {po.po_ref} are pending placement at {warehouse.warehouse_code} - Unallocated.",
                    source_type="INVENTORY", source_id=pending_line.id, target_action="PENDING_ALLOCATION",
                    event_key=f"warehouse-pending-allocation:{pending_line.id}", reference=inbound.receipt_ref)
        evidence.link(proof,inbound=inbound.id)
        result = LocalReceiptResult(inbound, tuple(int(row.id) for row in created))
        db.session.commit()
        return result
    except (WarehouseReceiptValidationError, PermissionError):
        db.session.rollback(); raise
    except InventoryValidationError as exc:
        db.session.rollback(); raise WarehouseReceiptValidationError(str(exc)) from exc
    except ReceiptBalanceError as exc:
        db.session.rollback(); raise WarehouseReceiptValidationError(str(exc)) from exc
    except IntegrityError:
        db.session.rollback(); raise WarehouseReceiptValidationError("Local receipt failed a database integrity check; no stock was saved.") from None
    except Exception:
        db.session.rollback(); raise


def incoming_dispatch_statement(q=''):
    """One actionable row per real, active LOCAL Dispatch line; no copy rows."""
    from ..procurement.factory_delivery import Destination
    values = local_dispatch_receipt_values().subquery('incoming_factory_dispatch')
    stmt = (select(values,Warehouse.warehouse_name.label('destination_name'),Warehouse.warehouse_code.label('destination_code'), PurchaseOrder.po_ref, SupplierResponse.supplier_reference, PurchaseOrderLine.line_number,
                   Supplier.name.label('supplier_name'), Item.item_code, Item.item_name)
        .select_from(values)
        .join(PurchaseOrder, PurchaseOrder.id == values.c.po_id)
        .join(PurchaseOrderLine, PurchaseOrderLine.id == values.c.line_id)
        .outerjoin(SupplierResponse, SupplierResponse.purchase_order_id == PurchaseOrder.id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .join(Item, Item.id == values.c.item_id)
        .outerjoin(Destination,Destination.dispatch_id==values.c.dispatch_id)
        .outerjoin(Warehouse,Warehouse.id==Destination.warehouse_id)
        .where(values.c.remaining > 0, PurchaseOrder.status != 'CANCELLED'))
    if q:
        pattern = '%' + str(q).strip()[:300].replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
        from ..procurement.factory_progress import life_line_search
        stmt = stmt.where(or_(PurchaseOrderLine.id.in_(life_line_search(q)), *(col.ilike(pattern, escape='\\') for col in
            (PurchaseOrder.po_ref, SupplierResponse.supplier_reference, values.c.dispatch_ref, Item.item_code, Item.item_name, Supplier.name))))
    return stmt.order_by(values.c.dispatch_date.desc(), values.c.dispatch_line_id.desc())
