"""Validated dispatch lots linked to the existing canonical movement lines.

This module does not create Dispatch, Shipment, Receipt or Inventory records.
The calling transaction owns the approved Dispatch and exact Ready allocations.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import func, select

from SIERRA_HEALTHCARE.app.core.timezone import business_today
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_rules import exact_qty
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderDispatch, PurchaseOrderDispatchLine
from SIERRA_HEALTHCARE.app.modules.procurement.ready_models import ReadyDispatchAllocation, ReadyToShip, ReadyToShipLine
from SIERRA_HEALTHCARE.app.modules.shipments.models import ShipmentLine, ShipmentLineBatch
from SIERRA_HEALTHCARE.app.modules.factory.dispatch_models import FactoryDispatchLineBatch


class DispatchBatchValidationError(ValueError):
    pass


def normalize_dispatch_batches(rows, *, dispatch_qty, required=True):
    """Return a bounded JSON-safe, exact-integer lot breakdown for review/signing."""
    try:
        expected = exact_qty(dispatch_qty, "Dispatch Quantity", positive=True)
    except ValueError as exc:
        raise DispatchBatchValidationError(str(exc)) from exc
    if rows is None and not required:
        return []
    if not isinstance(rows, list) or len(rows) > 100 or (required and not rows):
        raise DispatchBatchValidationError("Enter between 1 and 100 batches for every selected Dispatch item.")
    clean = []
    seen = set()
    today = business_today()
    for index, raw in enumerate(rows, 1):
        if not isinstance(raw, dict):
            raise DispatchBatchValidationError(f"Batch {index}: invalid batch data.")
        number = str(raw.get("batch_number") or "").strip()
        if not number or len(number) > 128:
            raise DispatchBatchValidationError(f"Batch {index}: enter a Batch Number of at most 128 characters.")
        try:
            quantity = exact_qty(raw.get("qty") if "qty" in raw else raw.get("quantity"),
                f"Batch {index} Quantity", positive=True)
        except ValueError as exc:
            raise DispatchBatchValidationError(str(exc)) from exc
        days = {}
        for field, label in (("mfg_date", "MFG"), ("exp_date", "EXP")):
            value = raw.get(field)
            try:
                if not isinstance(value, str) or len(value) != 10:
                    raise ValueError()
                days[field] = date.fromisoformat(value)
            except ValueError:
                raise DispatchBatchValidationError(f"Batch {index}: enter a valid {label} Date.") from None
        from apex_runtime.business_dates import batch_dates
        try:batch_dates(days['mfg_date'],days['exp_date'])
        except ValueError as error:raise DispatchBatchValidationError(f"Batch {index}: {error}") from None
        if number in seen:
            raise DispatchBatchValidationError(f"Batch {index}: combine repeated Batch Number {number} within this Ready entry.")
        seen.add(number)
        clean.append({"batch_number": number, "mfg_date": days["mfg_date"].isoformat(),
            "exp_date": days["exp_date"].isoformat(), "qty": str(quantity)})
    if clean and sum(int(row["qty"]) for row in clean) != expected:
        total = sum(int(row["qty"]) for row in clean)
        raise DispatchBatchValidationError(
            f"Batch total is {total:,}; Quantity to Dispatch is {expected:,}. Difference: {total - expected:+,}. Batch quantities must match exactly.")
    return clean


def persist_dispatch_batch_groups(groups):
    """Persist all approved source lots with grouped parent/lineage lookups.

    Each group carries a saved Dispatch Line, normalized batch list and optional
    saved Ready allocation. The parent confirmation holds the canonical locks.
    No per-batch SQL queries or separate commits occur here.
    """
    if not isinstance(groups, list) or not groups or len(groups) > 5000:
        raise DispatchBatchValidationError("Choose a bounded set of Dispatch batch sources.")
    line_ids = set()
    dispatch_ids = set()
    ready_ids = set()
    for group in groups:
        line = group.get("dispatch_line") if isinstance(group, dict) else None
        if not isinstance(line, PurchaseOrderDispatchLine) or line.id is None:
            raise DispatchBatchValidationError("A saved canonical Dispatch Line is required for Batch Details.")
        line_ids.add(int(line.id)); dispatch_ids.add(int(line.dispatch_id))
        allocation = group.get("ready_allocation")
        if allocation is not None:
            if (not isinstance(allocation, ReadyDispatchAllocation) or allocation.id is None
                    or int(allocation.dispatch_line_id) != int(line.id)):
                raise DispatchBatchValidationError("Batch Details do not match their reviewed Ready allocation.")
            ready_ids.add(int(allocation.ready_line_id))
    dispatches = {int(row.id): row for row in db.session.scalars(select(PurchaseOrderDispatch)
        .where(PurchaseOrderDispatch.id.in_(tuple(dispatch_ids))))}
    source_rows = {int(row.ReadyToShipLine.id): row for row in db.session.execute(
        select(ReadyToShipLine, ReadyToShip.purchase_order_id)
        .join(ReadyToShip, ReadyToShip.id == ReadyToShipLine.ready_id)
        .where(ReadyToShipLine.id.in_(tuple(ready_ids))))} if ready_ids else {}
    shipment_lines = {int(row.dispatch_line_id): row for row in db.session.scalars(select(ShipmentLine)
        .where(ShipmentLine.dispatch_line_id.in_(tuple(line_ids))))}
    existing = list(db.session.scalars(select(FactoryDispatchLineBatch)
        .where(FactoryDispatchLineBatch.dispatch_line_id.in_(tuple(line_ids)))))
    shipment_ids = tuple(int(row.id) for row in shipment_lines.values())
    existing_ship = list(db.session.scalars(select(ShipmentLineBatch)
        .where(ShipmentLineBatch.shipment_line_id.in_(shipment_ids), ShipmentLineBatch.is_active.is_(True)))) if shipment_ids else []
    ship_to_dispatch = {int(row.id): int(row.dispatch_line_id) for row in shipment_lines.values()}
    used_sources = set()
    totals = {}
    for batch in existing:
        key = int(batch.dispatch_line_id)
        used_sources.add((key, batch.ready_dispatch_allocation_id))
        totals[key] = totals.get(key, 0) + int(batch.qty)
    for batch in existing_ship:
        key = ship_to_dispatch[int(batch.shipment_line_id)]
        used_sources.add((key, batch.ready_dispatch_allocation_id))
        totals[key] = totals.get(key, 0) + int(batch.qty)
    result = []
    for group in groups:
        line = group["dispatch_line"]
        dispatch = dispatches.get(int(line.dispatch_id))
        if dispatch is None or not dispatch.is_active:
            raise DispatchBatchValidationError("Batch Details require an active canonical Dispatch.")
        allocation = group.get("ready_allocation")
        expected = int(line.dispatched_qty)
        allocation_id = None
        if allocation is not None:
            source_row = source_rows.get(int(allocation.ready_line_id))
            source = source_row.ReadyToShipLine if source_row else None
            if (source is None or int(source.purchase_order_line_id) != int(line.purchase_order_line_id)
                    or int(source.item_id) != int(line.item_id)
                    or int(source_row.purchase_order_id) != int(line.purchase_order_id)):
                raise DispatchBatchValidationError("Ready, PO Line and Item lineage differ for these Batch Details.")
            allocation_id = int(allocation.id)
            expected = int(allocation.quantity)
        clean = normalize_dispatch_batches(group.get("batches"), dispatch_qty=expected)
        key = (int(line.id), allocation_id)
        if key in used_sources:
            raise DispatchBatchValidationError("Batch Details already exist for this Dispatch source.")
        used_sources.add(key)
        totals[int(line.id)] = totals.get(int(line.id), 0) + expected
        if totals[int(line.id)] > int(line.dispatched_qty):
            raise DispatchBatchValidationError("Batch Details exceed the canonical Dispatch Quantity.")
        if dispatch.transport_mode == "LOCAL":
            model = FactoryDispatchLineBatch
            parents = {"dispatch_line_id": line.id}
        else:
            shipment_line = shipment_lines.get(int(line.id))
            if shipment_line is None or int(shipment_line.shipped_qty) != int(line.dispatched_qty):
                raise DispatchBatchValidationError("Shipment batches require matching canonical Shipment and Dispatch lines.")
            model = ShipmentLineBatch
            parents = {"shipment_line_id": shipment_line.id}
        for values in clean:
            if model is ShipmentLineBatch:
                parents = dict(parents, batch_ref=next_reference("SBT"))
            batch = model(**parents, ready_dispatch_allocation_id=allocation_id,
                batch_number=values["batch_number"], mfg_date=date.fromisoformat(values["mfg_date"]),
                exp_date=date.fromisoformat(values["exp_date"]), qty=int(values["qty"]))
            db.session.add(batch); result.append(batch)
    for group in groups:
        line = group["dispatch_line"]
        if totals.get(int(line.id), 0) != int(line.dispatched_qty):
            raise DispatchBatchValidationError("Batch total must equal the complete canonical Dispatch Line Quantity.")
    db.session.flush()
    return result


def persist_dispatch_batches(dispatch_line, batches, *, ready_allocation=None):
    """Convenience for one complete Dispatch Line; bulk confirmation uses groups."""
    return persist_dispatch_batch_groups([{"dispatch_line": dispatch_line,
        "ready_allocation": ready_allocation, "batches": batches}])


def local_batch_payloads(dispatch_line_ids):
    """One bounded query for Factory history/details, including exact Ready ref."""
    ids = tuple(int(value) for value in dispatch_line_ids)
    if not ids:
        return {}
    stmt = (select(FactoryDispatchLineBatch, ReadyToShip.ready_ref, ReadyToShipLine.id.label("ready_line_id"))
        .outerjoin(ReadyDispatchAllocation, ReadyDispatchAllocation.id == FactoryDispatchLineBatch.ready_dispatch_allocation_id)
        .outerjoin(ReadyToShipLine, ReadyToShipLine.id == ReadyDispatchAllocation.ready_line_id)
        .outerjoin(ReadyToShip, ReadyToShip.id == ReadyToShipLine.ready_id)
        .where(FactoryDispatchLineBatch.dispatch_line_id.in_(ids))
        .order_by(FactoryDispatchLineBatch.dispatch_line_id, FactoryDispatchLineBatch.id))
    result = {}
    for batch, ready_ref, ready_line_id in db.session.execute(stmt):
        result.setdefault(int(batch.dispatch_line_id), []).append({"id": str(batch.id),
            "batch_number": batch.batch_number, "mfg_date": batch.mfg_date.isoformat(),
            "exp_date": batch.exp_date.isoformat(), "qty": str(batch.qty),
            "ready_ref": ready_ref, "ready_line_id": str(ready_line_id) if ready_line_id else None})
    return result
