"""Healthcare Auto Allocation. Callers own commit/rollback.

Proposals and drafts do NOT invoke stock writers. Only confirm() calls the
existing create_bookings_bulk()/allocate_booking_stock() transaction service.
"""
from __future__ import annotations


def invalidate_removed_stock_drafts(*, item_ids, removal_run):
    """Keep unrelated lines while making stale source choices non-submittable."""
    from sqlalchemy import select
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
    from SIERRA_HEALTHCARE.app.core.timezone import utcnow
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
    from .models import AutoAllocationDraft, AutoAllocationDraftLine, AutoAllocationDraftBatch
    rows = list(db.session.execute(select(AutoAllocationDraftLine, AutoAllocationDraft)
        .join(AutoAllocationDraft, AutoAllocationDraft.id == AutoAllocationDraftLine.draft_id)
        .join(AutoAllocationDraftBatch, AutoAllocationDraftBatch.draft_line_id == AutoAllocationDraftLine.id)
        .join(InventoryReceipt, InventoryReceipt.id == AutoAllocationDraftBatch.inventory_receipt_id)
        .where(AutoAllocationDraft.status == "DRAFT", InventoryReceipt.item_id.in_(item_ids))))
    seen, drafts = set(), {}
    for line, draft in rows:
        if line.id in seen:
            continue
        seen.add(line.id)
        line.validation_state = "Stock removed — reselect stock"
        line.snapshot = {**(line.snapshot or {}), "inventory_removal_run_id": str(removal_run.id),
            "inventory_removal_ref": removal_run.removal_ref,
            "validation": "Stock removed — reselect stock", "requires_stock_reselection": True}
        drafts[draft.id] = draft
    for draft in drafts.values():
        draft.version += 1
        draft.updated_at = utcnow()
        add_audit_event(module="auto_allocation", action="draft_stock_invalidated", actor_id=removal_run.actor_id,
            entity_type="auto_allocation_draft", entity_id=draft.id, reference=draft.draft_ref,
            summary=f"{draft.draft_ref}: selected stock was removed; affected lines require fresh stock selection.",
            metadata={"removal_run_id": removal_run.id, "item_ids": list(item_ids), "draft_line_ids": sorted(seen)})
from datetime import date
from hashlib import sha256
from uuid import uuid4
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from flask import current_app
from sqlalchemy import exists, func, select, text
from sqlalchemy.orm import joinedload, selectinload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import is_delivery_cost_operations_line
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine, OperationsBookingHeader, OperationsBooking
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.operations.booking_services import create_bookings_bulk
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
from .models import AutoAllocationDraft, AutoAllocationDraftLine, AutoAllocationDraftBatch
from . import presentation, rules, queries, lifecycle, planning, exclusions


STALE_REVIEW = "The allocation changed. Recalculate and review the updated allocation before downloading or booking."


class ProposalChanged(rules.AllocationError):
    pass


def _signer():
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"], salt="apex-healthcare-auto-allocation-0159")


def session_token(user, key=None):
    return _signer().dumps({"actor": str(user.id), "workspace": "healthcare", "key": key or str(uuid4()), "purpose": "selection"})


def _token(value, user, purpose, max_age):
    try:
        data = _signer().loads(str(value), max_age=max_age)
    except (BadSignature, SignatureExpired):
        message = (STALE_REVIEW if purpose in {"allocation_page", "review"} else
                   "This allocation selection expired. Reopen its saved draft, or use Start New Allocation for an unsaved selection.")
        raise rules.AllocationError(message) from None
    if not isinstance(data, dict) or data.get("workspace") != "healthcare" or data.get("actor") != str(user.id) or data.get("purpose") != purpose:
        raise rules.AllocationError("This allocation review does not belong to your current account/workspace.")
    return data


def selection_key(token, user):
    return _token(token, user, "selection", 12 * 3600)["key"]


def _iso(value):
    return value.isoformat() if value is not None else None


def line_payload(line, *, remaining, available):
    item = line.item
    if remaining is None or available is None:
        raise rules.AllocationError("Stock quantities could not be calculated. Recheck; missing data is not zero stock.")
    remaining, available = int(remaining), int(available)
    reason = None
    if not line.is_active:
        reason = "Line Inactive"
    elif line.is_cancelled:
        reason = "Line Cancelled"
    elif getattr(line.order, "po_status", "Active") != "Active":
        reason = "PO Inactive"
    elif line.order.is_closed:
        reason = "PO Closed"
    elif not item or not item.is_active:
        reason = "Item identity mismatch requiring administrative correction" if not item else "Item Inactive"
    elif line.line_type != "NORMAL" or is_delivery_cost_operations_line(line):
        reason = "Not Stock-Bookable"
    elif not str(line.area or "").strip() or not str(line.type or "").strip():
        reason = "Missing Area / Type"
    return {"id": str(line.id), "order_id": str(line.operations_order_id),
            "po_number": line.order.external_po_number, "po_date": _iso(line.order.po_date),
            "line_number": line.line_number, "item_id": str(line.item_id) if line.item_id else None,
            "item_name": item.item_name if item else "Item unavailable", "item_code": item.item_code if item else "",
            "nupco": item.nupco_code if item else "", "schedule_date": _iso(line.schedule_date),
            "remaining": str(remaining), "available": str(available),
            "area": line.area or "", "hospital": line.hospital or "",
            "assigned_user": line.med_rep or line.supervisor or "—",
            "overdue": bool(line.schedule_date and line.schedule_date < business_today()),
            "invalid_reason": reason}


def _calculation_data(user, ids, *, lines=None, raw_sources=None):
    lines = queries.authorized_lines(user, ids) if lines is None else lines
    quantities = tracking_quantity_snapshots_by_line_ids([line.id for line in lines]) if lines else {}
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import additional_note_delivery_commitments_by_line_ids
    note_commitments = additional_note_delivery_commitments_by_line_ids(quantities)
    # The established ordinary-PO predicate also excludes mixed POs containing
    # ANY active Celiac line. Never bypass dedicated Celiac handling.
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac import ordinary_po_predicate
    ordinary_ids = set(db.session.scalars(select(OperationsOrderLine.id).where(
        OperationsOrderLine.id.in_([line.id for line in lines]), ordinary_po_predicate()))) if lines else set()
    assigned_ids = {line.salesman_user_id or line.supervisor_user_id for line in lines} - {None}
    assigned_names = dict(db.session.execute(select(User.id, User.username).where(User.id.in_(assigned_ids))).all()) if assigned_ids else {}
    raw_sources = queries.source_rows([line.item_id for line in lines if line.item_id is not None]) if raw_sources is None else raw_sources
    totals = {}
    for source in raw_sources:
        for target in source.get("eligible_item_ids", [source["item_id"]]):
            item_id = int(target)
            totals[item_id] = totals.get(item_id, 0) + int(source["available_qty"])
    payloads = []
    for line in lines:
        q = quantities.get(int(line.id))
        row = line_payload(line, remaining=q.bookable_qty-note_commitments.get(int(line.id),0) if q else None,
                           available=totals.get(line.item_id, 0))
        row["assigned_user"] = assigned_names.get(line.salesman_user_id or line.supervisor_user_id) or row["assigned_user"]
        if line.id not in ordinary_ids:
            row["invalid_reason"] = "Dedicated Celiac Workflow Required"
        payloads.append(row)
    available_ids = {int(row["id"]) for row in payloads}
    for missing in sorted(set(ids) - available_ids):
        payloads.append({"id": str(missing), "line_number": "", "po_number": "Unavailable",
                         "remaining": "0", "invalid_reason": "Unavailable / No Longer Authorized"})
    return payloads, source_payloads(raw_sources)


def source_payloads(raw_sources):
    """Shared immutable presentation of canonical eligible source identities."""
    sources = []
    for row in raw_sources:
        sources.append({"stock_pool_id":str(row.get("stock_pool_id") or row["item_id"]),
                        "eligible_item_ids":row.get("eligible_item_ids",[str(row["item_id"])]),
                        "item_code":row.get("item_code"), "source_unit":row.get("source_unit"),
                        "flavour":row.get("flavour"), "allocation_id": str(row["allocation_id"]), "inventory_id": str(row["inventory_id"]),
                        "item_id": str(row["item_id"]), "location_id": str(row["location_id"]),
                        "warehouse_id": str(row["warehouse_id"]) if row.get("warehouse_id") is not None else None,
                        "warehouse": row.get("warehouse_code") or "", "location": " / ".join(str(row.get(k) or "") for k in ("main_location", "rack", "level")).strip(" /"),
                        "inventory_reference": row.get("inventory_ref") or "", "batch": row["batch"], "mfg_date": _iso(row["mfg_date"]), "exp_date": _iso(row["exp_date"]),
                        "available_qty": str(int(row["available_qty"]))})
    return sources


def calculate(user, ids, *, minimum_coverage=rules.DEFAULT_MIN_COVERAGE, global_distribution=None):
    payloads, sources = _calculation_data(user, ids)
    return rules.proposal(payloads, sources, minimum_coverage, global_distribution=global_distribution)


def global_plan(user, context, ids=(), *, strict_manual=False):
    """Read-only global scope plus retained selections; one canonical stock read.

    Retained selected lines outside a newly applied filter still compete for the
    SAME budget, so filtering cannot double-count their provisional positions.
    Only the requested funded result page is sent, never the candidate set.
    """
    context = planning.context(context)
    ids = rules.selected_ids(list(ids))
    if context.get("mode") == "excel_booking":
        if not set(ids).issubset(context["excel_line_ids"]):
            raise rules.AllocationError("A selected PO line is outside this Excel allocation. Recalculate the selection.")
        scope_ids = context["excel_line_ids"]
        lines = queries.authorized_lines(user, scope_ids)
        item_ids = sorted({line.item_id for line in lines if line.item_id is not None})
        raw_sources = queries.source_rows(item_ids, maximum=planning.MAX_SOURCES)
        payloads, sources = _calculation_data(user, scope_ids, lines=lines, raw_sources=raw_sources)
        excluded = exclusions.blocked_line_ids(lines)
        for row in payloads:
            if int(row["id"]) in excluded:
                row["invalid_reason"] = "Excluded from Auto Allocation"
        result = planning.exact_excel_plan(payloads, sources, context["manual_quantities"], context["excel_open_qty"], threshold=context["minimum_coverage"], distribution=context["distribution_percent"])
        result["rows"] = [presentation.present(row) for row in result["rows"]]
        result["funded"] = [row for row in result["rows"] if row["eligible"]]
        result["context"] = context
        return result
    # Editing a funded quantity does not implicitly select it for Booking.
    # Retained manual targets are resolved through the SAME authorization query.
    retained_ids = set(ids) | {int(value) for value in context["manual_quantities"]}
    records = queries.selection_candidates(user, context, limit=planning.MAX_CANDIDATES)
    found = {record["line"].id for record in records}
    missing = sorted(retained_ids - found)
    extra = queries.authorized_lines(user, missing) if missing else []
    item_ids = {record["line"].item_id for record in records} | {line.item_id for line in extra if line.item_id}
    raw_sources = queries.source_rows(sorted(item_ids - {None}), maximum=planning.MAX_SOURCES) if item_ids else []
    if len(raw_sources) > planning.MAX_SOURCES:
        raise rules.AllocationError("Too many eligible stock positions for this scope. Narrow the filters; no partial allocation was used.")
    # The ordinary candidate query already returns canonical Remaining, not
    # mutable query_expression attributes. Read retained exceptions in one batch.
    extra_rows, sources = _calculation_data(user, missing, lines=extra, raw_sources=raw_sources)
    excluded_ids = exclusions.blocked_line_ids(extra)
    payloads = [line_payload(record["line"], remaining=record["remaining"], available=record["available"])
                for record in records]
    assigned_ids = {record["line"].salesman_user_id or record["line"].supervisor_user_id for record in records} - {None}
    names = dict(db.session.execute(select(User.id, User.username).where(User.id.in_(assigned_ids))).all()) if assigned_ids else {}
    for row, record in zip(payloads, records):
        line = record["line"]
        row["assigned_user"] = names.get(line.salesman_user_id or line.supervisor_user_id) or row["assigned_user"]
        row["in_applied_scope"] = True
    for row in extra_rows:
        if int(row["id"]) in excluded_ids:
            row["invalid_reason"] = "Excluded from Auto Allocation"
        row["in_applied_scope"] = False
    result = planning.plan(payloads + extra_rows, sources, context["minimum_coverage"],
                           context["distribution_percent"], context["manual_quantities"],
                           tolerate_invalid_manual=not strict_manual)
    # Retained out-of-filter selections consume the global budget but live only
    # in selected review, not in a search results page where they do not match.
    result["funded"] = [row for row in result["funded"] if row.get("in_applied_scope")]
    result["context"] = context
    return result


def selected_plan_rows(result, ids):
    allowed = {str(value) for value in ids}
    return [presentation.present(row) for row in result["rows"] if row["id"] in allowed]


def validate_review_context(review, context=None, entries=None, ids=None):
    """Bind both eligibility and full planning scope, including manual caps."""
    state = planning.context(context)
    if review.get("planner_version") != planning.VERSION:
        raise ProposalChanged(STALE_REVIEW)
    if review.get("context_digest") != rules.digest(state):
        raise ProposalChanged(STALE_REVIEW)
    if ids is not None and review.get("selection_ids") != sorted(str(value) for value in ids):
        raise ProposalChanged(STALE_REVIEW)
    return state


def preview(user, ids, token, *, previous=None, context=None, entries=None, global_result=None):
    context = planning.context(context)
    key = selection_key(token, user)
    result = global_result if global_result is not None else global_plan(user, context, ids)
    rows = selected_plan_rows(result, ids)
    previous = previous or {}
    for row in rows:
        row["changes"] = rules.changed_labels(previous.get(str(row["id"])), row)
    fingerprint = rules.proposal_digest(rows)
    review = _signer().dumps({"actor": str(user.id), "workspace": "healthcare", "purpose": "review", "key": key,
        "digest": fingerprint, "minimum_coverage": context["minimum_coverage"],
        "global_distribution": context["distribution_percent"], "planner_version": planning.VERSION,
        "context_digest": rules.digest(context), "selection_ids": sorted(str(value) for value in ids)})
    skipped = [presentation.present(row) for row in result["rows"]
               if not row["eligible"] and row["id"] not in {str(i) for i in ids}] if context.get("mode") == "excel_booking" else []
    return {"rows": rows, "skipped_rows": skipped, "review_token": review, "digest": fingerprint, "minimum_coverage": context["minimum_coverage"],
            "global_distribution": context["distribution_percent"], "plan_digest": result["digest"],
            "manual_quantities": context["manual_quantities"], "planner_version": planning.VERSION,
            "summary": {"selected": len(rows), "full": sum(r["eligible"] and r["qty"] == r["remaining"] for r in rows),
                        "partial": sum(r["eligible"] and r["qty"] != r["remaining"] for r in rows),
                        "invalid": sum(not r["eligible"] for r in rows), "eligible": sum(r["eligible"] for r in rows),
                        "skipped": sum(not r["eligible"] for r in rows) + len(skipped)}, "provisional": True}


def workspace_result(user, ids, entries, context, token, *, page=1, per_page=10, initialize=False, strict_manual=False):
    context = planning.context(context)
    selection_key(token, user)  # Fail before database work for another user/tab.
    result = global_plan(user, context, ids, strict_manual=strict_manual)
    rows, pagination = planning.page(result, page, per_page=per_page)
    rows = [presentation.present(row) for row in rows]
    # Funded planning is independent of explicit Review & Book selection.
    # Even a fresh first-due plan starts with no automatically selected row.
    proposal = preview(user, ids, token, context=context, entries=entries, global_result=result)
    # Bounded per-item display; never add incompatible units into a single total.
    visible_items = {row.get("stock_pool_id",row.get("item_id")) for row in rows + proposal["rows"]}
    # Include a bounded list of all planned item pools, including completely
    # unallocated pools that have no funded row on this page.
    labels = {row.get("item_id"): row for row in result["rows"]}
    pools = [{**pool, "item_name": labels.get(pool["item_id"], {}).get("item_name", ""),
              "item_code": labels.get(pool["item_id"], {}).get("item_code", "")}
             for pool in result["pools"]]
    pools.sort(key=lambda pool: (pool["item_id"] not in visible_items, int(pool["item_id"])))
    page_token = _signer().dumps({"actor": str(user.id), "workspace": "healthcare",
        "purpose": "allocation_page", "key": selection_key(token, user),
        "planner_version": planning.VERSION, "context_digest": rules.digest(context),
        "retained_ids": sorted(ids), "page": pagination["page"], "per_page": pagination["per_page"],
        "page_ids": [row["id"] for row in rows], "page_digest": rules.digest(rows)})
    return {"rows": rows, "pagination": pagination, "filters": context,
            "unfiltered": rules.no_filters(context), "proposal": proposal,
            "selected_ids": [str(value) for value in ids], "entries": entries,
            "pools": pools[:50], "pool_count": len(pools), "plan_digest": result["digest"],
            "manual_quantities": context["manual_quantities"], "page_token": page_token,
            "plan_summary": {"funded_lines": len(result["funded"]),
                "funded_items": len({row.get("stock_pool_id",row["item_id"]) for row in result["funded"]}),
                "candidate_lines": sum(bool(row.get("in_applied_scope")) for row in result["rows"]),
                "stock_pools": len(result["pools"]), "status": "PROPOSED / NOT YET BOOKED"}}


def page_export_rows(user, context, token, page_token):
    """Rebuild and authorize the exact displayed page; selection is irrelevant.

    No row data, stock numbers or page membership are trusted from the browser.
    Changed stock, quantities, metadata, scope or permissions require a recheck.
    Never silently export a different page or create any reservation/write.
    """
    context = planning.context(context)
    key = selection_key(token, user)
    signed = _token(page_token, user, "allocation_page", 3600)
    if (signed.get("key") != key or signed.get("planner_version") != planning.VERSION
            or signed.get("context_digest") != rules.digest(context)):
        raise ProposalChanged(STALE_REVIEW)
    result = global_plan(user, context, rules.selected_ids(signed.get("retained_ids", [])))
    # Already-open pre-0281 reviews used fixed 50-row pages. New tokens bind
    # their explicit display size; it never changes the global stock budget.
    rows, pagination = planning.page(result, signed["page"], per_page=signed.get("per_page", rules.PAGE_SIZE))
    rows = [presentation.present(row) for row in rows]
    if (pagination["page"] != signed["page"]
            or [row["id"] for row in rows] != signed.get("page_ids")
            or rules.digest(rows) != signed.get("page_digest")):
        raise ProposalChanged(STALE_REVIEW)
    if not rows:
        raise rules.AllocationError("This page has no funded eligible allocation to export.")
    return rows, pagination


def get_draft(user, draft_id, *, lock=False):
    stmt = select(AutoAllocationDraft).where(AutoAllocationDraft.id == rules.identity(draft_id, "Draft"),
                                            AutoAllocationDraft.created_by == user.id,
                                            AutoAllocationDraft.status != "DELETED")
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    draft = db.session.scalar(stmt)
    if draft is None:
        raise rules.AllocationError("Draft not found or not available to your account.")
    if (draft.filter_context or {}).get('workspace_version') == 298:
        raise rules.AllocationError('Open this allocation through the current Saved Allocations workspace.')
    return draft


def _lock_key(key):
    # Transaction-scoped, deterministic, never process-local. Same browser retry
    # and two worker processes serialize on the same key; rollback releases it.
    number = int.from_bytes(sha256(("apex:auto-allocation:" + key).encode()).digest()[:8], "big", signed=True)
    db.session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": number})


def _find_or_new(user, key, version=None):
    draft = db.session.scalar(select(AutoAllocationDraft).where(AutoAllocationDraft.submission_key == key)
                              .with_for_update().execution_options(populate_existing=True))
    if draft:
        if (draft.filter_context or {}).get('workspace_version') == 298:
            raise rules.AllocationError('This allocation uses pending per-line confirmation. Open it through Saved Allocations.')
        if draft.created_by != user.id or draft.status == "DELETED":
            raise rules.AllocationError("This draft is no longer available.")
        if draft.status != "BOOKED" and str(draft.version) != str(version):
            raise ProposalChanged("This draft was changed in another tab. Reopen it before continuing.")
        return draft
    if version is not None:
        raise ProposalChanged("The saved draft could not be matched. Reopen the draft.")
    draft = AutoAllocationDraft(draft_ref=next_reference("AAD"), submission_key=key, created_by=user.id,
                                status="DRAFT", version=1, filter_context={})
    db.session.add(draft)
    db.session.flush()
    return draft


def _replace_snapshot(draft, rows, entries, context, bookings=None, scope_rows=None):
    if any(row.get("invalid_reason") == "Unavailable / No Longer Authorized" for row in rows):
        raise rules.AllocationError("Remove unavailable or unauthorized lines before saving.")
    draft.lines.clear()
    db.session.flush()  # Release old draft uniqueness before inserting replacement snapshots.
    for row in rows:
        entry = entries[str(row["id"])]
        line = AutoAllocationDraftLine(
            operations_entry_id=int(row["id"]), proposed_qty=int(row["qty"]),
            booking_reference=entry["reference"] or None,
            delivery_date=date.fromisoformat(entry["delivery_date"]) if entry["delivery_date"] else None,
            validation_state=row["validation"], snapshot=dict(row),
            booking_id=bookings.get(int(row["id"])) if bookings else None)
        for batch in row["batches"]:
            line.batches.append(AutoAllocationDraftBatch(inventory_allocation_id=int(batch["allocation_id"]),
                inventory_receipt_id=int(batch["inventory_id"]), proposed_qty=int(batch["qty"])))
        draft.lines.append(line)
    stored = planning.context(context)
    if context.get("mode") == "excel_booking" and scope_rows is not None:
        stored["_excel_scope_snapshot"] = [dict(row) for row in scope_rows]
    draft.filter_context = stored
    draft.updated_at = utcnow()
    draft.version += 1
    db.session.flush()


def save(user, ids, entries, context, token, version=None):
    context = planning.context(context or {})
    if not ids:
        raise rules.AllocationError("Select at least one PO line before saving a draft.")
    key = selection_key(token, user)
    _lock_key(key)
    draft = _find_or_new(user, key, version)
    if draft.status != "DRAFT":
        raise rules.AllocationError("A committed allocation cannot be edited as a draft.")
    if any(line.booking_id is not None for line in draft.lines):
        raise rules.AllocationError("This draft has canonical booking links. Recheck its completion; linked history cannot be overwritten.")
    before = lifecycle.saved_snapshot(draft)
    result = global_plan(user, context, ids)
    rows = selected_plan_rows(result, ids)
    _replace_snapshot(draft, rows, entries, context, scope_rows=result["rows"])
    add_audit_event(module="operations", action="auto_allocation_draft_saved", entity_type="auto_allocation_draft",
                    entity_id=draft.id, reference=draft.draft_ref, actor_id=user.id,
                    summary=f"{draft.draft_ref}: saved {len(rows)} provisional lines; no stock reserved.",
                    metadata={"version": draft.version, "selected_lines": len(rows), "stock_reserved": False,
                              "source": "Excel Booking Upload" if context.get("mode") == "excel_booking" else "Auto Allocation",
                              "previous_saved_proposal": before})
    return draft


def draft_context(user, draft):
    ids = [line.operations_entry_id for line in draft.lines]
    visible = {line.id for line in queries.authorized_lines(user, ids)}
    entries = {str(line.operations_entry_id): {"reference": (line.booking_reference or "") if line.operations_entry_id in visible else "",
               "delivery_date": _iso(line.delivery_date) if line.operations_entry_id in visible else None} for line in draft.lines}
    # Older 0164 drafts stored per-line values. Preserve their snapshots for
    # audit, but promote ONLY a uniform old value to today's global field.
    # Mixed historical values are not silently flattened; users must review
    # the new single value before booking the recalculated proposal.
    stored_filters = dict(draft.filter_context or {})
    # Before editable coverage existed, omitted coverage meant 25%. Preserve
    # that historical meaning only for old persisted drafts, never new sessions.
    excel_mode = stored_filters.get("mode") == "excel_booking"
    if not excel_mode and "minimum_coverage" not in stored_filters:
        stored_filters["minimum_coverage"] = rules.LEGACY_MIN_COVERAGE
    legacy_warning = None
    if not excel_mode and "distribution_percent" not in stored_filters:
        legacy = {rules.distribution_percent((line.snapshot or {}).get("distribution_percent")) for line in draft.lines}
        if len(legacy) == 1:
            stored_filters["distribution_percent"] = next(iter(legacy))
        elif len(legacy) > 1:
            legacy_warning = ("This older draft used different per-line Distribution % values. "
                              "Choose one global Distribution (%) and recalculate before booking. "
                              "Its original snapshots remain in history.")
    missing_excel_strategy = excel_mode and stored_filters.get("minimum_coverage") in (None, "") and stored_filters.get("distribution_percent") in (None, "")
    correction_required = missing_excel_strategy and draft.status == "DRAFT"
    if missing_excel_strategy:
        legacy_warning = ("Choose Minimum PO Coverage (%) or Distribution (%) for this saved Excel draft. Its targets and reference are preserved."
                          if correction_required else "Historical Excel booking: no percentage strategy was recorded. Original committed quantities are preserved.")
    try:
        draft_filters = planning.context(stored_filters, allow_missing_strategy=missing_excel_strategy)
    except rules.AllocationError as error:
        if str(error) != rules.PERCENTAGE_ORDER_WARNING:
            raise
        # Historical snapshots using a formerly permitted combination must
        # remain visible and intact. No unsafe combination is passed through
        # the planner, saved, signed for review, or submitted to Booking.
        draft_filters = dict(stored_filters)
        draft_filters["minimum_coverage"] = rules.coverage_text(stored_filters.get("minimum_coverage"))
        draft_filters["distribution_percent"] = rules.distribution_percent(stored_filters.get("distribution_percent"))
        draft_filters["manual_quantities"] = planning.manual_quantities(stored_filters.get("manual_quantities"))
        draft_filters["planner_version"] = planning.VERSION
        correction_required = draft.status == "DRAFT"
        legacy_warning = (rules.PERCENTAGE_ORDER_WARNING +
                          (" Correct the percentages on Create Auto Allocation and recalculate before continuing."
                           if correction_required else " This is an immutable historical booking."))
    result = {"id": str(draft.id), "draft_ref": draft.draft_ref, "status": draft.status,
              "version": draft.version, "ids": [str(i) for i in ids], "entries": entries,
              "filters": draft_filters, "manual_quantities": draft_filters["manual_quantities"], "legacy_distribution_warning": legacy_warning,
              "requires_percentage_correction": correction_required,
              "requires_excel_strategy": missing_excel_strategy and draft.status == "DRAFT",
              "has_booking_links": any(line.booking_id is not None for line in draft.lines), "session_token": session_token(user, draft.submission_key)}
    if draft.status == "BOOKED":
        if len(visible) != len(ids):
            raise rules.AllocationError("One or more committed PO lines are no longer within your access.")
        result["rows"] = [presentation.present(line.snapshot) for line in draft.lines]
        # Old snapshots may predate the display reference; resolve only that
        # stable identity, never quantities, batches, dates or a new stock plan.
        missing_refs = {int(b["inventory_id"]) for row in result["rows"] for b in row["batches"] if not b.get("inventory_reference")}
        refs = dict(db.session.execute(select(InventoryReceipt.id, InventoryReceipt.display_reference).where(InventoryReceipt.id.in_(missing_refs))).all()) if missing_refs else {}
        for row in result["rows"]:
            row["batches"] = [{**b, "inventory_reference": b.get("inventory_reference") or refs.get(int(b["inventory_id"]), "")} for b in row["batches"]]
        scope = [row for row in stored_filters.get("_excel_scope_snapshot", []) if int(row["id"]) not in ids]
        permitted_scope = {str(line.id) for line in queries.authorized_lines(user, [int(row["id"]) for row in scope])} if scope else set()
        result["skipped_rows"] = [presentation.present(row) for row in scope if row["id"] in permitted_scope]
        result["booked_at"] = _iso(draft.booked_at)
        result["booking_ids"] = [str(line.booking_id) for line in draft.lines if line.booking_id is not None]
        result["provisional"] = False
    return result


def confirm(user, ids, entries, context, token, review_token, version=None):
    if not ids:
        raise rules.AllocationError("Select at least one PO line before booking.")
    key = selection_key(token, user)
    signed_review = _token(review_token, user, "review", 3600)
    context = validate_review_context(signed_review, context, entries, ids)
    if signed_review["key"] != key:
        raise rules.AllocationError("The review does not match this allocation selection.")
    submitted_digest = rules.digest({"review": signed_review["digest"], "ids": sorted(ids), "entries": entries})
    _lock_key(key)
    draft = _find_or_new(user, key, version)
    if draft.status == "BOOKED":
        if draft.submission_digest != submitted_digest:
            raise ProposalChanged("This allocation is already booked. A changed submission cannot reuse its confirmation key.")
        # Recheck live access even for a harmless retry.
        draft_context(user, draft)
        return draft, True
    if any(line.booking_id is not None for line in draft.lines):
        raise rules.AllocationError("This draft already has canonical booking links. Refresh Drafts to verify its completion; it cannot be booked again.")
    before = lifecycle.saved_snapshot(draft)
    visible = {int(line.id) for line in queries.authorized_lines(user, ids)}
    if visible != set(ids):
        raise rules.AllocationError("One or more selected PO lines are unavailable or outside your current access.")
    # Both the exclusion writer and Confirm & Book lock canonical Sales PO
    # headers in ID order BEFORE line/stock locks. A concurrent exclusion thus
    # either wins (booking fails) or waits for the committed booking; no stale
    # reviewed allocation can silently book a newly excluded PO.
    selected_order_lines = list(db.session.scalars(select(OperationsOrderLine)
        .where(OperationsOrderLine.id.in_(ids)).order_by(OperationsOrderLine.id)))
    if len(selected_order_lines) != len(ids):
        raise ProposalChanged("A selected PO line no longer exists. Recheck the allocation.")
    exclusions.lock_and_recheck_for_booking(user, selected_order_lines)
    # Bound locks to this selection. Use the canonical manual Booking source
    # row lock, not an independent reservation table.
    locked = list(db.session.scalars(select(OperationsOrderLine).where(OperationsOrderLine.id.in_(ids))
                                    .order_by(OperationsOrderLine.id).with_for_update()
                                    .execution_options(populate_existing=True)))
    if len(locked) != len(ids):
        raise ProposalChanged("A selected PO line is no longer available. Recheck the allocation.")
    item_ids = sorted({line.item_id for line in locked if line.item_id is not None})
    eligible_sources = queries.source_rows(item_ids,lock=True,user=user)
    candidate_source_ids = sorted({int(row["allocation_id"]) for row in eligible_sources})
    receipt_ids = sorted({int(row["inventory_id"]) for row in eligible_sources})
    # Match the receipt-root then ordered-position lock sequence used by
    # Warehouse, ASN and transfer posting. Re-read the full plan after waiting.
    if receipt_ids:
        from ..inventory.internal_movements import lock_inventory_receipts
        lock_inventory_receipts(receipt_ids)
    if candidate_source_ids:
        list(db.session.scalars(select(InventoryReceiptLocation.id)
            .where(InventoryReceiptLocation.id.in_(candidate_source_ids)).order_by(InventoryReceiptLocation.id)
            .with_for_update()))
    final_plan = global_plan(user, context, ids)
    rows = selected_plan_rows(final_plan, ids)
    if rules.proposal_digest(rows) != signed_review["digest"]:
        raise ProposalChanged(STALE_REVIEW)
    presentation.validate_sources(rows)
    excel_mode = context.get("mode") == "excel_booking"
    if excel_mode:
        by_order = {}
        for row in rows:
            if (not row["eligible"] or int(row["qty"]) > int(context["manual_quantities"][row["id"]])
                    or int(row["qty"]) > int(row["remaining"])
                    or not rules.sufficient(int(row["qty"]), int(row["remaining"]), context["minimum_coverage"])):
                raise rules.AllocationError("Select only eligible lines that meet Minimum Coverage. Skipped lines cannot be booked.")
            by_order.setdefault(str(row["order_id"]), []).append(row)
        groups = {}
        for order_id, group in by_order.items():
            requested_refs = {entries[row["id"]]["reference"] for row in group}
            if len(requested_refs) != 1:
                raise rules.AllocationError("Lines of the same PO must use one Booking Reference, or all leave it blank for automatic BK numbering.")
            reference = next(iter(requested_refs))  # Blank -> canonical BK generator in create_bookings_bulk.
            groups[order_id] = (reference, group)
        explicit_refs = [reference for reference, _ in groups.values() if reference]
        if len(set(ref.casefold() for ref in explicit_refs)) != len(explicit_refs):
            raise rules.AllocationError("Booking Reference must be unique for each separate Sales PO.")
    else:
        groups = {reference: (reference, group) for reference, group in rules.booking_groups(rows, entries).items()}
        explicit_refs = list(groups)
    # Serialize explicit reference checks. Auto-numbered Excel bookings use the
    # existing concurrency-safe reference counter in create_bookings_bulk.
    for reference in sorted(explicit_refs):
        _lock_key("reference:" + reference.casefold())
    if explicit_refs:
        existing = db.session.scalar(select(OperationsBookingHeader.id).where(
            func.lower(OperationsBookingHeader.booking_ref).in_([r.lower() for r in explicit_refs])).limit(1))
        if existing:
            raise rules.AllocationError("One of these Booking References already exists. Use a new reference; existing bookings are never appended silently.")
    created = {}
    committed_refs = []
    for _group_key, (reference, group) in sorted(groups.items()):
        bookings = create_bookings_bulk(po_number=group[0]["po_number"],
            remarks="Healthcare Auto Allocation · Excel Booking Upload" if excel_mode else "Healthcare Auto Allocation",
            booking_ref=reference or None, actor_id=user.id,
            lines=[{"operations_entry_id": int(row["id"]), "booked_qty": int(row["qty"]),
                    "remarks": reference or "Excel Booking Upload", "delivery_date": entries[row["id"]]["delivery_date"],
                    "fulfillment_mode": "NORMAL",
                    "allocation_lines": [{"allocation_id": int(b["allocation_id"]), "quantity": int(b["qty"])} for b in row["batches"]]}
                   for row in group])
        committed_ref = bookings[0].booking_ref
        committed_refs.append(committed_ref)
        if excel_mode:
            for row in group:
                entries[row["id"]] = {**entries[row["id"]], "reference": committed_ref}
        created.update({int(b.operations_entry_id): int(b.id) for b in bookings})
    if set(created) != set(ids) or len(set(created.values())) != len(ids):
        raise rules.AllocationError("The Booking service did not return every selected line. No allocation will be marked complete.")
    _replace_snapshot(draft, rows, entries, context, created, scope_rows=final_plan["rows"])
    draft.status = "BOOKED"
    draft.booked_at = utcnow()
    draft.submission_digest = submitted_digest
    add_audit_event(module="operations", action="auto_allocation_booked", entity_type="auto_allocation_draft",
        entity_id=draft.id, reference=draft.draft_ref, actor_id=user.id,
        summary=f"{draft.draft_ref}: committed {len(created)} lines into {len(groups)} canonical Booking header(s).",
        metadata={"booking_ids": list(created.values()), "references": sorted(committed_refs), "source": "Excel Booking Upload" if excel_mode else "Auto Allocation", "version": draft.version,
                  "requested_targets": context.get("manual_quantities") if excel_mode else None,
                  "booked_quantities": {row["id"]: row["qty"] for row in rows},
                  "skipped_ids": [row["id"] for row in final_plan["rows"] if int(row["id"]) not in ids] if excel_mode else [],
                  "previous_saved_proposal": before, "booked_by": str(user.id), "booked_at": _iso(draft.booked_at)})
    db.session.flush()
    return draft, False


def delete_draft(user, draft_id, version):
    draft = get_draft(user, draft_id, lock=True)
    if draft.status != "DRAFT":
        raise rules.AllocationError("Only an unbooked draft can be deleted.")
    if str(draft.version) != str(version):
        raise ProposalChanged("The draft changed in another tab. Refresh before deleting it.")
    if any(line.booking_id is not None for line in draft.lines):
        raise rules.AllocationError("A draft with canonical booking links cannot be deleted. Recheck its completion history.")
    # Keep an audit tombstone; no Inventory/Booking/Movement writes.
    draft.status = "DELETED"
    draft.updated_at = utcnow()
    draft.version += 1
    add_audit_event(module="operations", action="auto_allocation_draft_deleted", entity_type="auto_allocation_draft",
        entity_id=draft.id, reference=draft.draft_ref, actor_id=user.id,
        summary=f"{draft.draft_ref}: draft deleted; stock and bookings unchanged.", metadata={"stock_changed": False})
    return draft


def diagnostics(user, context, page=1, *, ids=(), diagnostic_query=None):
    """Keep diagnostic search separate from the applied global funding scope."""
    context = planning.context(context)
    query_context = dict(context)
    if diagnostic_query is not None:
        query_context["q"] = str(diagnostic_query).strip()[:200]
    lines, pagination = queries.diagnostic_lines(user, query_context, page)
    result = global_plan(user, context, ids)
    by_id = {row["id"]: row for row in result["rows"]}
    payloads, sources = _calculation_data(user, [line.id for line in lines], lines=lines)
    blocked_lines = exclusions.blocked_line_ids(lines)
    for payload in payloads:
        if int(payload["id"]) in blocked_lines:
            payload["invalid_reason"] = "Excluded from Auto Allocation"
    details = queries.stock_explanations([line.item_id for line in lines if line.item_id])
    labels = {"expired": "Expired stock is excluded", "missing_expiry": "Stock without a valid expiry is excluded",
              "sfda_pending": "SFDA-pending stock is excluded", "stock_issue": "Stock with an active issue is excluded",
              "inactive_location": "Inactive warehouse/location stock is excluded",
              "unplaced_receipt": "Some receipts have no physical stock position"}
    rows = []
    for payload in payloads:
        row = dict(payload)
        funded = by_id.get(row["id"])
        remaining, available = int(row["remaining"]), int(row["available"])
        if row.get("invalid_reason"):
            reason = row["invalid_reason"]
        elif remaining <= 0:
            reason = "No remaining PO requirement"
        elif available <= 0:
            reason = "No eligible available stock"
        elif funded is not None:
            reason = ("Funded in the current global plan" if funded["eligible"] else
                      funded["validation"] + ": stock may already be provisionally assigned to earlier-due or protected lines")
        elif not rules.sufficient(min(available, remaining), remaining, context["minimum_coverage"]):
            reason = "Available stock below selected Minimum PO Coverage"
        else:
            reason = "Outside the currently applied plan scope. Apply the desired filters before reviewing its allocation."
        detail = details.get(int(row["item_id"])) if row.get("item_id") else None
        row.update(diagnostic_reason=reason, eligible=False, bookable=False,
                   planned_qty=funded["qty"] if funded else "0", batches=[])
        row["stock_notes"] = [label for key, label in labels.items() if detail and detail.get(key)]
        row["stock_comparison"] = ({key: str(int(detail[key] or 0)) for key in
            ("physical_qty", "canonical_available_qty", "booked_qty", "on_hold_qty", "warehouse_held_qty")} if detail else None)
        rows.append(row)
    return {"rows": rows, "pagination": pagination, "read_only": True}


def reconcile_linked_drafts(user, *, after_id=0):
    """Bounded, authenticated maintenance; caller commits once after audit.

    Only drafts carrying explicit canonical booking FKs are candidates. No
    booking is created, altered or cancelled, and no stock calculation is changed.
    Pure GET/list/export routes NEVER invoke this writer.
    """
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBatchAllocation
    candidate = exists(select(AutoAllocationDraftLine.id).where(
        AutoAllocationDraftLine.draft_id == AutoAllocationDraft.id,
        AutoAllocationDraftLine.booking_id.is_not(None)))
    statement = (select(AutoAllocationDraft).where(AutoAllocationDraft.created_by == user.id,
        AutoAllocationDraft.filter_context['workspace_version'].astext.is_(None),
        AutoAllocationDraft.status == "DRAFT", AutoAllocationDraft.id > after_id, candidate)
        .order_by(AutoAllocationDraft.id).limit(rules.PAGE_SIZE)
        .with_for_update(of=AutoAllocationDraft, skip_locked=True)
        .execution_options(populate_existing=True))
    drafts = list(db.session.scalars(statement))
    booking_ids = {line.booking_id for draft in drafts for line in draft.lines if line.booking_id is not None}
    bookings = {b.id: b for b in db.session.scalars(select(OperationsBooking)
        .where(OperationsBooking.id.in_(sorted(booking_ids)))
        .options(joinedload(OperationsBooking.booking_header),
                 selectinload(OperationsBooking.batch_allocations).selectinload(OperationsBatchAllocation.lines))
        .with_for_update(of=OperationsBooking).execution_options(populate_existing=True))} if booking_ids else {}
    line_ids = {line.operations_entry_id for draft in drafts for line in draft.lines}
    authorized = {line.id for line in queries.authorized_lines(user, sorted(line_ids))}
    completed, unresolved = [], []
    for draft in drafts:
        if any(line.operations_entry_id not in authorized for line in draft.lines):
            unresolved.append(str(draft.id)); continue
        evidence = lifecycle.linked_completion(draft, bookings)
        if evidence is None:
            unresolved.append(str(draft.id)); continue
        draft.status = "BOOKED"
        draft.booked_at = evidence["booked_at"]
        draft.submission_digest = draft.submission_digest or evidence["submission_digest"]
        draft.version += 1
        draft.updated_at = utcnow()
        add_audit_event(module="operations", action="auto_allocation_completion_reconciled",
            entity_type="auto_allocation_draft", entity_id=draft.id, reference=draft.draft_ref,
            actor_id=user.id, summary=f"{draft.draft_ref}: completion verified from canonical booking and batch links; no stock changed.",
            metadata={"booking_ids": evidence["booking_ids"], "references": evidence["references"],
                      "stock_changed": False, "verified_booking_time": _iso(evidence["booked_at"])})
        completed.append(str(draft.id))
    db.session.flush()
    return {"completed_ids": completed, "unresolved_ids": unresolved,
            "next_after_id": str(drafts[-1].id) if len(drafts) == rules.PAGE_SIZE else None}
