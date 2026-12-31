"""Explicit, idempotent legacy Holding reconciliation. Never run on app startup.

Dry run is the default. Each Holding is its own all-or-nothing transaction.
Only current remaining ownership is moved, never the historic original quantity.
Uncertain lineage is reported rather than guessed, merged, deleted or backdated.
"""
import json
from pathlib import Path
import click
from sqlalchemy import func, or_, select
from sqlalchemy.orm import joinedload
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import ensure_holding_location, post_internal_movement
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceiptLocation, StockActivity
from SIERRA_HEALTHCARE.app.modules.locations.models import LOCATION_KIND_HOLDING
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut, TransferOutLine
from .models import ACTIVE_STATUSES, WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line, WarehouseStockHoldingPosition as Position, WarehouseStockHoldingTransfer as TransferLink
from .services import _locked_holding, _validate_physical_positions, _move_metadata


def reconcile_holding(holding_id, *, actor_id=None, apply=False, reason="Legacy physical Holding reconciliation"):
    """Return a bounded report; no writes in dry run (locks are rolled back)."""
    report = {"holding_id": str(holding_id), "apply": bool(apply), "changes": []}
    try:
        if apply:
            actor = db.session.get(User, actor_id)
            if not actor or not actor.is_active or not actor.is_admin:
                raise ValueError("An active Admin actor is required to apply reconciliation.")
            if not str(reason).strip():
                raise ValueError("A reconciliation reason is required.")
        holding, lines, positions = _locked_holding(int(holding_id), allow_legacy=True)
        if holding.reservation_mode == 'IN_PLACE':
            report['status'] = 'IN_PLACE_NO_MOVEMENT'
            db.session.rollback()
            return report
        report["holding_ref"] = holding.holding_ref
        active = [p for p in positions if p.allocated_qty > 0]
        old = [p for p in active if p.physical_moved_at is None]
        moved = [p for p in active if p.physical_moved_at is not None]
        if moved:
            _validate_physical_positions(holding, moved)
        if not old:
            report["status"] = "ALREADY_PHYSICAL"
            db.session.rollback()
            return report
        # Validate cumulative consumed ownership against exact confirmed transfers.
        transfer_totals = {int(r.holding_line_id): int(r.quantity or 0) for r in db.session.execute(
            select(TransferLink.holding_line_id, func.sum(TransferLink.quantity).label("quantity"))
            .join(TransferOut, TransferOut.id == TransferLink.transfer_out_id)
            .join(TransferOutLine, TransferOutLine.id == TransferLink.transfer_out_line_id)
            .where(TransferLink.holding_line_id.in_(tuple(lines)), TransferOut.status == "Confirmed",
                   TransferOutLine.transfer_out_id == TransferLink.transfer_out_id,
                   TransferOutLine.inventory_receipt_location_id == TransferLink.inventory_allocation_id,
                   TransferOutLine.quantity >= TransferLink.quantity)
            .group_by(TransferLink.holding_line_id))}
        if any(int(line.transferred_qty) != transfer_totals.get(int(line.id), 0) for line in lines.values()):
            raise ValueError("Cumulative transferred quantity does not match exact confirmed Transfer Out lineage.")
        # Any prior stock event associated with an unmarked line needs human
        # inspection. Do not guess that an old/third-party posting needs replay.
        ambiguous = db.session.scalar(select(StockActivity.id).where(
            StockActivity.activity_type == "RELOCATION",
            or_(StockActivity.activity_metadata["holding_id"].astext == str(holding.id),
                StockActivity.activity_metadata["holding_ref"].astext == holding.holding_ref),
            or_(StockActivity.activity_metadata["holding_line_id"].astext.in_([str(p.holding_line_id) for p in old]),
                StockActivity.activity_metadata["holding_line_id"].astext.is_(None))
        ).limit(1))
        if ambiguous:
            raise ValueError("A prior Holding stock movement exists without complete position markers; inspect its exact lineage before any further deduction.")
        allocation_ids = {int(p.inventory_allocation_id) for p in old}
        allocations = {int(a.id): a for a in db.session.scalars(select(InventoryReceiptLocation)
            .where(InventoryReceiptLocation.id.in_(allocation_ids))
            .options(joinedload(InventoryReceiptLocation.location), joinedload(InventoryReceiptLocation.receipt)))}
        b = inventory_location_balance_subquery("legacy_holding_preflight")
        balances = {int(r.allocation_id): r for r in db.session.execute(select(b).where(b.c.allocation_id.in_(allocation_ids)))}
        for pos in old:
            source, line = allocations.get(int(pos.inventory_allocation_id)), lines[int(pos.holding_line_id)]
            if (source is None or source.receipt.stock_removed
                or int(source.receipt_id) != int(pos.inventory_receipt_id)
                or int(source.receipt_id) != int(line.inventory_receipt_id)
                or int(source.receipt.item_id) != int(line.item_id)
                or int(source.location_id) != int(pos.location_id)
                or int(source.location.warehouse_id or 0) != int(holding.warehouse_id)
                or source.location.location_kind not in {"PHYSICAL", "AISLE"}):
                raise ValueError("A source is missing, removed, already restricted, in another Warehouse, or has inconsistent Item/Batch/Location lineage.")
            balance = balances[int(source.id)]
            if int(balance.raw_remaining_qty or 0) < int(balance.allocated_qty or 0) + int(balance.warehouse_held_qty or 0) + int(balance.unavailable_shelf_qty):
                raise ValueError("Current source stock is insufficient for all existing commitments; no negative or forced correction is permitted.")
            report["changes"].append({"position_id": str(pos.id), "holding_line_id": str(line.id),
                "source_allocation_id": str(source.id), "source_location_id": str(source.location_id),
                "receipt_id": str(source.receipt_id), "item_id": str(line.item_id),
                "batch": source.receipt.batch, "quantity": int(pos.allocated_qty)})
        remaining_by_line = dict.fromkeys(lines, 0)
        for position in positions:
            remaining_by_line[int(position.holding_line_id)] += int(position.allocated_qty)
        partially_consumed = any(int(line.transferred_qty) or
            int(line.held_qty) > int(line.transferred_qty) + remaining_by_line[int(line.id)]
            for line in lines.values())
        report["status"] = "READY_PARTIAL_LIFECYCLE" if partially_consumed else "READY_LOGICAL_ONLY"
        if not apply:
            db.session.rollback()
            return report
        destination = ensure_holding_location(holding.warehouse_id, actor_id)
        for pos in old:
            source, line = allocations[int(pos.inventory_allocation_id)], lines[int(pos.holding_line_id)]
            target, activity = post_internal_movement(source=source, destination=destination,
                quantity=int(pos.allocated_qty), actor_id=actor_id, reason=str(reason).strip(),
                metadata=_move_metadata(holding, line, "RECONCILE", pos))
            pos.return_location_id = source.location_id
            pos.inventory_allocation_id, pos.location_id = target.id, destination.id
            pos.physical_moved_at, pos.movement_activity_id = utcnow(), activity.id
        db.session.flush()
        _validate_physical_positions(holding, positions)
        report["status"] = "RECONCILED"
        add_audit_event(module="warehouse_stock_holdings", action="physical_reconciled",
            entity_type="WarehouseStockHolding", entity_id=holding.id, reference=holding.holding_ref,
            actor_id=actor_id, summary=f"{holding.holding_ref}: current remaining stock physically reconciled.",
            metadata={"reason": reason, "changes": report["changes"], "historical_quantities_preserved": True})
        db.session.commit()
        return report
    except Exception as exc:
        db.session.rollback()
        report["status"] = "REVIEW_REQUIRED"
        # Never leak SQL text, credentials or driver connection details.
        report["message"] = str(exc) if isinstance(exc, (ValueError, PermissionError)) else f"{type(exc).__name__}: no changes applied; inspect server logs and migration compatibility."
        if apply and actor_id:
            actor = db.session.get(User, actor_id)
            if actor and actor.is_active and actor.is_admin:
                add_audit_event(module="warehouse_stock_holdings", action="physical_reconciliation_exception",
                    entity_type="WarehouseStockHolding", entity_id=int(holding_id), actor_id=actor_id,
                    reference=report.get("holding_ref"), summary="Legacy Holding requires Admin review; no physical correction applied.",
                    metadata=report)
                db.session.commit()
        return report


def register_reconciliation_cli(app):
    @app.cli.command("warehouse-holdings-reconcile")
    @click.option("--apply", "apply_changes", is_flag=True, help="Apply validated corrections. Omit for dry run.")
    @click.option("--actor-id", type=click.IntRange(1), help="Active canonical Admin User ID; required with --apply.")
    @click.option("--holding-id", type=click.IntRange(1), help="Limit to one Holding.")
    @click.option("--after-id", default=0, type=click.IntRange(0), show_default=True)
    @click.option("--limit", default=100, type=click.IntRange(1, 500), show_default=True)
    @click.option("--reason", default="Legacy physical Holding reconciliation", show_default=True)
    @click.option("--output", type=click.Path(dir_okay=False), help="Optional JSON report path (refuses overwrite).")
    def command(apply_changes, actor_id, holding_id, after_id, limit, reason, output):
        if apply_changes and not actor_id:
            raise click.ClickException("--actor-id is required with --apply.")
        if output and Path(output).exists():
            raise click.ClickException("Output exists; select a new report filename.")
        query = select(Holding.id).where(Holding.status.in_(ACTIVE_STATUSES), Holding.reservation_mode == 'PHYSICAL', Holding.id > after_id,
            select(Position.id).join(Line, Line.id == Position.holding_line_id)
                .where(Line.holding_id == Holding.id, Position.allocated_qty > 0).exists()).order_by(Holding.id).limit(limit)
        if holding_id:
            query = query.where(Holding.id == holding_id)
        ids = list(db.session.scalars(query))
        db.session.rollback()
        results = [reconcile_holding(i, actor_id=actor_id, apply=apply_changes, reason=reason) for i in ids]
        payload = {"mode": "APPLY" if apply_changes else "DRY_RUN", "records": results,
                   "last_id": str(ids[-1]) if ids else str(after_id),
                   "continuation": "Use --after-id last_id to continue; this bounded batch is not a whole-database completion claim."}
        text = json.dumps(payload, indent=2, default=str)
        if output:
            with open(output, "x", encoding="utf-8") as handle:
                handle.write(text + "\n")
        click.echo(text)
        if any(row["status"] == "REVIEW_REQUIRED" for row in results):
            raise click.ClickException("One or more Holdings require review. Their physical balances were left unchanged.")
