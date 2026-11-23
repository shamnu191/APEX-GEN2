"""One transaction owner for the two explicit Healthcare maintenance modes."""
from __future__ import annotations

import hmac
from uuid import UUID

from flask import current_app
from sqlalchemy import inspect, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference, reserve_serial_references
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.models import InboundReceiptLine, InventoryReceipt, StockActivity
from .constants import COMPLETE_OPERATIONS, CONFIRMATIONS, INVENTORY_ONLY, RESET_ACTIVITY, RESET_LOCK_KEY, RESET_MODES, SCOPE_VERSION
from .diagnostics import INVENTORY_TABLES, READ_TABLES, InventoryResetError, _diagnose_inventory, _digest, _target_identity, diagnose_inventory
from .models import InventoryResetBackup, InventoryResetRetiredSource, InventoryResetRun


def public_run(run):
    """Permanent audit DTO with no private backup path, secrets or proof keys."""
    backup = db.session.get(InventoryResetBackup, run.backup_id) if run.backup_id is not None else None
    return {"id": int(run.id), "reset_ref": run.reset_ref, "request_key": run.request_key,
        "mode": run.mode, "scope": run.scope, "scope_version": run.scope_version, "workspace": run.workspace,
        "target": {"workspace": run.workspace, "database": run.database_name, "instance_id": run.database_instance_id},
        "actor_id": int(run.actor_id), "actor_username": run.actor_username, "administrator": run.actor_username,
        "created_at": run.created_at.isoformat(), "completed_at": run.completed_at.isoformat() if run.completed_at else None,
        "reason": run.reason, "status": run.status, "stage": run.stage,
        "backup_id": int(run.backup_id) if run.backup_id is not None else None,
        "backup_reference": backup.reference if backup else "Not provided",
        "backup_verification": "VERIFIED" if backup else "NOT_PROVIDED",
        "preflight_digest": run.preflight_digest, "summary": run.summary or {}, "verification": run.verification or {},
        "failure_reason": run.failure_reason}


def _lock_maintenance(session, mode):
    if not session.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": RESET_LOCK_KEY}):
        raise InventoryResetError("Inventory or reset maintenance is currently in progress. Retry after it finishes.", 409, "maintenance_busy")
    inspector = inspect(session.connection())
    actual = set(inspector.get_table_names(schema="public"))
    # Full reset protects the inspected outside-scope FK graph and semantic
    # Procurement/inbox/outbox dependencies as well as the included tables.
    # Inventory Only also protects Master labels/identity used in its snapshot.
    tables = sorted(actual if mode == COMPLETE_OPERATIONS else set(READ_TABLES) | {"inventory_reset_runs", "inventory_reset_backups", "apex_database_identity"})
    missing = set(tables) - actual
    if missing:
        raise InventoryResetError("The required Healthcare reset migration is incomplete.", 503, "reset_schema_unavailable")
    quote = session.connection().dialect.identifier_preparer.quote
    if mode == COMPLETE_OPERATIONS:
        # Outside-scope FKs may live in another schema (including CASCADE or
        # SET NULL relationships). Stabilize those protected rows as well.
        targets = session.execute(text("""SELECT n.nspname,c.relname FROM pg_class c
            JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind IN ('r','p')
            AND n.nspname <> 'information_schema' AND n.nspname NOT LIKE 'pg_%'
            ORDER BY n.nspname,c.relname""")).all()
        names = ", ".join(quote(schema) + "." + quote(name) for schema, name in targets)
    else:
        names = ", ".join("public." + quote(name) for name in tables)
    # Fail promptly instead of queueing behind an unbounded operational write.
    # Share Row Exclusive conflicts with every DML Row Exclusive lock. Ordinary
    # read-only lists stay usable and see either the old or committed new state.
    session.execute(text("LOCK TABLE " + names + " IN SHARE ROW EXCLUSIVE MODE NOWAIT"))


def _retire_sources(session, run):
    sources = (("inventory_receipts", "inventory_ref"), ("inbound_receipts", "receipt_ref"),
               ("inbound_receipt_lines", None), ("inbound_receipt_batches", None), ("warehouse_receipts", "receipt_ref"))
    for table, reference in sources:
        expression = f'"{reference}" AS reference' if reference else "NULL::text AS reference"
        # All table/column names are fixed reviewed identifiers, never input.
        for row in session.execute(text(f'SELECT id, {expression} FROM public."{table}" ORDER BY id')):
            session.execute(insert(InventoryResetRetiredSource).values(run_id=run.id, source_table=table, source_id=row.id,
                source_key=None, snapshot={"reference": row.reference, "mode": run.mode}).on_conflict_do_nothing())


def _execute_inventory_only(session, run, diagnostic):
    positions = diagnostic["positions"]
    references = reserve_serial_references("STA", len(positions), pad=6) if positions else []
    for position, reference in zip(positions, references):
        quantity = int(position["current_qty"])
        if quantity <= 0:
            raise InventoryResetError("A reviewed physical stock position is invalid.", 409, "invalid_stock_snapshot")
        activity = StockActivity(activity_ref=reference, inventory_receipt_id=position["inventory_receipt_id"],
            item_id=position["item_id"], activity_type=RESET_ACTIVITY, source_reference=run.reset_ref,
            old_quantity=quantity, new_quantity=0, reason=run.reason, performed_by=run.actor_id,
            from_location_id=position["location_id"], quantity_out=quantity,
            reset_run_id=run.id, reset_inventory_allocation_id=position["allocation_id"], reset_inbound_line_id=position["inbound_line_id"],
            activity_metadata={**position, "reset_reference": run.reset_ref, "reset_run_id": int(run.id), "mode": run.mode,
                "source_quantity_before": quantity, "reset_adjustment_quantity": -quantity, "source_quantity_after": 0})
        session.add(activity)
    session.flush()
    # Close every pre-reset source, including a previously spent/removed lot.
    # Otherwise an old Transfer Return or a delayed Direct allocation could
    # repopulate the zeroed baseline. Original quantities and dates are retained.
    closed_receipts = session.execute(update(InventoryReceipt).where(InventoryReceipt.inventory_reset_run_id.is_(None))
        .values(inventory_reset_run_id=run.id).execution_options(synchronize_session=False)).rowcount
    closed_pending = session.execute(update(InboundReceiptLine).where(InboundReceiptLine.inventory_reset_run_id.is_(None))
        .values(inventory_reset_run_id=run.id).execution_options(synchronize_session=False)).rowcount
    _retire_sources(session, run)
    session.flush()
    session.expire_all()
    after = _diagnose_inventory(session, mode=INVENTORY_ONLY)
    if after["positions"] or after["blockers"] or int(after["summary"].get("pending_count", -1)) != 0:
        raise InventoryResetError("Post-reset verification found remaining physical stock, Pending Allocation or an inconsistent ledger. The transaction was not completed.", 409, "reset_verification_failed")
    return {"mode": INVENTORY_ONLY, "verified_zero": True, "protected_history_preserved": True,
            "adjustment_records": len(positions), "closed_receipt_sources": int(closed_receipts), "closed_inbound_sources": int(closed_pending),
            "post_reset_summary": after["summary"], "post_reset_digest": after["snapshot_digest"],
            "remaining_physical_positions": 0, "remaining_pending_allocation": 0,
            "cache_result": "Canonical balances include the reset adjustments; closed sources are excluded from Pending Allocation.",
            "history_result": "Receipt quantities, batches, locations, transfers and historical movements retained."}


def _arguments(*, mode, snapshot_digest, backup_id, confirmation, reason, request_key):
    if mode not in RESET_MODES:
        raise InventoryResetError("Please explicitly select a reset mode.", 400, "reset_mode_required")
    if confirmation != CONFIRMATIONS[mode]:
        raise InventoryResetError("Enter the exact confirmation phrase for the selected reset mode.", 400, "confirmation_required")
    if not isinstance(reason, str) or not 10 <= len(reason.strip()) <= 1000:
        raise InventoryResetError("Enter a clear reset reason between 10 and 1,000 characters.", 400, "reason_required")
    if not isinstance(snapshot_digest, str) or len(snapshot_digest) != 64 or any(c not in "0123456789abcdef" for c in snapshot_digest):
        raise InventoryResetError("Run and review a current reset diagnostic first.", 400, "invalid_preflight")
    try:
        if not isinstance(request_key, str) or str(UUID(request_key)) != request_key:
            raise ValueError()
    except (TypeError, ValueError, AttributeError):
        raise InventoryResetError("A valid unique reset operation identity is required.", 400, "invalid_reset_identity") from None
    # Full Healthcare backup must be independently restore-verified and tied
    # to this exact reviewed snapshot; no browser checkbox can substitute.
    if backup_id is None:
        raise InventoryResetError("A verified recoverable full Healthcare backup is mandatory.", 409, "verified_backup_required")
    if isinstance(backup_id, bool) or not str(backup_id).isdigit() or not (0 < int(backup_id) < 2**63):
        raise InventoryResetError("The verified backup reference is invalid.", 400, "invalid_backup_identity")
    backup_id = int(backup_id)
    return reason.strip(), backup_id


def _existing_run(session, request_key, request_hash):
    existing = session.scalar(select(InventoryResetRun).where(InventoryResetRun.request_key == request_key))
    if existing is None:
        return None
    if not hmac.compare_digest(existing.request_hash, request_hash):
        raise InventoryResetError("This reset identity was already used for a different reviewed operation.", 409, "idempotency_conflict")
    if existing.status == "COMPLETED" and (existing.verification or {}).get("verified_zero") is True:
        return existing
    if existing.status == "FAILED":
        raise InventoryResetError("This reset attempt failed and was rolled back. Review its history, rerun diagnostics and use a new confirmation request.", 409, "previous_reset_failed")
    raise InventoryResetError("This reset is already in progress. Review its history before retrying.", 409, "reset_in_progress")


def _record_failed_run(values, stage, message):
    """After atomic rollback, retain failure evidence outside operational rows."""
    try:
        existing = db.session.scalar(select(InventoryResetRun).where(InventoryResetRun.request_key == values["request_key"]))
        if existing:
            return existing
        failed = InventoryResetRun(**{**values, "reset_ref": next_serial_reference("IRS", pad=6), "status": "FAILED", "stage": stage,
            "completed_at": db.session.scalar(text("SELECT clock_timestamp()")), "failure_reason": message,
            "verification": {"verified_zero": False, "transaction_rolled_back": True}})
        db.session.add(failed)
        db.session.flush()
        add_audit_event(module="inventory_reset", action="reset_failed", summary="Healthcare administrative reset failed; transaction rolled back.",
            entity_type="inventory_reset_run", entity_id=failed.id, reference=failed.reset_ref,
            metadata={"mode": failed.mode, "stage": stage, "failure_reason": message, "backup_id": failed.backup_id}, actor_id=failed.actor_id)
        db.session.commit()
        return failed
    except Exception:
        db.session.rollback()
        current_app.logger.exception("Healthcare reset failure evidence could not be persisted; request_key=%s", values["request_key"])
        return None


def execute_reset(*, actor_id, auth_version, mode, snapshot_digest, backup_id, confirmation, reason, request_key, authorization_grant):
    """Authorize, recheck, execute, verify and commit exactly one reviewed reset.

    There is no internal trusted-boolean authorization path. A real signed-in
    administrator session and fresh password-bound execution grant are checked
    here as well as at the HTTP boundary.
    """
    from .access import require_inventory_reset_admin, verify_execution_grant
    from .backup import validate_backup
    reason, backup_id = _arguments(mode=mode, snapshot_digest=snapshot_digest, backup_id=backup_id, confirmation=confirmation, reason=reason, request_key=request_key)
    verify_execution_grant(authorization_grant, actor_id=actor_id, auth_version=auth_version, snapshot_digest=snapshot_digest,
        backup_id=backup_id, request_key=request_key, mode=mode)
    actor = require_inventory_reset_admin(actor_id, auth_version, lock=True)
    actor_id, actor_name, auth_version = int(actor.id), str(actor.username), int(actor.auth_version)
    request_hash = _digest({"actor_id": actor_id, "auth_version": auth_version, "mode": mode, "scope_version": SCOPE_VERSION,
        "snapshot_digest": snapshot_digest, "backup_id": backup_id, "reason": reason, "request_key": request_key})
    previous = _existing_run(db.session, request_key, request_hash)
    if previous is not None:
        return previous
    values = None
    stage = "PRECHECK"
    try:
        _lock_maintenance(db.session, mode)
        previous = _existing_run(db.session, request_key, request_hash)
        if previous is not None:
            return previous
        identity = _target_identity(db.session)
        snapshot = _diagnose_inventory(db.session, mode=mode)
        if not snapshot.get("eligible") or snapshot.get("blockers"):
            raise InventoryResetError("Reset dependencies are unresolved. Rerun diagnostics and resolve every blocking reference.", 409, "blocking_dependencies")
        if not hmac.compare_digest(snapshot["snapshot_digest"], snapshot_digest):
            raise InventoryResetError("Stock or operational data changed after the reviewed preview. Run diagnostics again.", 409, "stale_preflight")
        validate_backup(db.session, backup_id, identity, snapshot_digest, mode=mode, scope_version=SCOPE_VERSION)
        # Recheck permission and proof while all reviewed sources are stable.
        verify_execution_grant(authorization_grant, actor_id=actor_id, auth_version=auth_version, snapshot_digest=snapshot_digest,
            backup_id=backup_id, request_key=request_key, mode=mode)
        values = {"request_key": request_key, "request_hash": request_hash, "workspace": "healthcare", "database_name": identity["database"],
            "database_instance_id": identity["instance_id"], "actor_id": actor_id, "actor_username": actor_name, "actor_auth_version": auth_version,
            "mode": mode, "scope_version": SCOPE_VERSION, "scope": "Complete Sierra Healthcare business transactions; Master/Admin/System preserved",
            "reason": reason, "backup_id": backup_id, "preflight_digest": snapshot_digest,
            "summary": dict(snapshot["summary"]), "before_snapshot": snapshot}
        run = InventoryResetRun(**values, reset_ref=next_serial_reference("IRS", pad=6), status="RUNNING", stage="EXECUTING", verification={})
        db.session.add(run)
        db.session.flush()
        db.session.execute(text("SELECT set_config('apex.reset_run_id', :run_id, true)"), {"run_id": str(run.id)})
        stage = "EXECUTING"
        if mode == INVENTORY_ONLY:
            result = _execute_inventory_only(db.session, run, snapshot)
        else:
            from .complete_operations import execute_complete
            result = execute_complete(db.session, run, snapshot["complete"])
            # Independent shared Inventory authority must also see zero.
            zero = _diagnose_inventory(db.session, mode=INVENTORY_ONLY, internal_zero_verification=True)
            if zero["positions"] or zero["blockers"] or zero["summary"].get("pending_count") != 0:
                raise InventoryResetError("Shared Inventory verification failed after operational cleanup. The transaction must roll back.", 409, "reset_verification_failed")
            result = {**result, "post_reset_summary": zero["summary"]}
        stage = "VERIFYING"
        if result.get("verified_zero") is not True:
            raise InventoryResetError("Post-reset verification did not confirm success.", 409, "reset_verification_failed")
        run.status, run.stage = "COMPLETED", "VERIFIED"
        run.completed_at = db.session.scalar(text("SELECT clock_timestamp()"))
        # Do not conflate post-reset stock checks with backup recovery proof.
        run.verification = {**result, "backup_verification": "VERIFIED"}
        run.summary = {**snapshot["summary"], "adjustment_records": result.get("adjustment_records", 0),
                       "deleted_records": result.get("deleted_records", 0), "deleted_by_entity": result.get("deleted_by_entity", {})}
        add_audit_event(module="inventory_reset", action="reset_completed", summary=f"Authorized Healthcare {mode} reset completed and verified.",
            entity_type="inventory_reset_run", entity_id=run.id, reference=run.reset_ref,
            metadata={"mode": mode, "backup_id": backup_id, "snapshot_digest": snapshot_digest, "summary": run.summary,
                      "verified_zero": True, "backup_verification": "VERIFIED",
                      "database_instance_id": identity["instance_id"]}, actor_id=actor_id)
        stage = "COMMITTING"
        db.session.commit()
        return run
    except Exception as exc:
        db.session.rollback()
        safe = str(exc) if isinstance(exc, InventoryResetError) or type(exc).__module__.startswith("SIERRA_HEALTHCARE.app.modules.inventory_reset") else "Database execution failed; all reset writes were rolled back. Review the server log and retry from fresh diagnostics."
        if stage == "COMMITTING" and isinstance(exc, SQLAlchemyError) and getattr(exc, "connection_invalidated", False):
            safe = "The database connection was interrupted while confirming the reset outcome. Review reset history before retrying this same operation identity; no completion has been confirmed."
        if values is not None:
            recorded = _record_failed_run(values, stage, safe)
            # A dropped connection may occur after the commit reached PostgreSQL.
            # Return that authoritative successful run, never append a false fail.
            if recorded and recorded.status == "COMPLETED" and recorded.verification.get("verified_zero"):
                return recorded
        if isinstance(exc, SQLAlchemyError):
            current_app.logger.exception("Healthcare reset database failure at %s; request_key=%s", stage, request_key)
            sqlstate = getattr(getattr(exc, "orig", None), "sqlstate", None)
            if sqlstate in ("55P03", "40P01", "40001"):
                raise InventoryResetError("A concurrent operation changed or locked the reviewed data. No reset was completed; retry from current diagnostics.", 409, "maintenance_conflict") from None
            raise InventoryResetError(safe, 503, "reset_transaction_failed") from None
        raise
