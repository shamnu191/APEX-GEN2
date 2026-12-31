from __future__ import annotations

from collections import defaultdict
from .validation_errors import line_validation_error, source_request_lines
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_reference, reserve_references
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.delivery_requests.workflow_notifications import emit_event, emit_permission_event
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DELIVERY_REQUEST_REVISION, OFFER_STATUS_CHANGES_REQUESTED,
    DELIVERY_REQUEST_ACCEPTED,
    DELIVERY_REQUEST_CANCELLED,
    DELIVERY_REQUEST_AWAITING_RESPONSE,
    DELIVERY_REQUEST_EXPIRED,
    DELIVERY_REQUEST_PENDING,
    DELIVERY_REQUEST_PENDING_WAREHOUSE,
    DELIVERY_REQUEST_REJECTED,
    DELIVERY_REQUEST_UNABLE_TO_SUPPLY,
    OFFER_STATUS_ACCEPTED,
    OFFER_STATUS_CANCELLED,
    OFFER_STATUS_CONVERTED,
    OFFER_STATUS_AWAITING_RESPONSE,
    OFFER_STATUS_EXPIRED,
    OFFER_STATUS_REJECTED,
    OFFER_STATUS_UNABLE_TO_SUPPLY,
    OFFER_LINE_STOCK_PROPOSED,
    OFFER_LINE_UNABLE_TO_SUPPLY,
    REQUEST_MODE_ORIGINAL_ONLY,
    REQUEST_MODE_REPLACEMENT_ALLOWED,
    REQUEST_TYPE_PRIVATE,
    DeliveryRequest,
    DeliveryRequestLine,
    DeliveryRequestOffer,
    DeliveryRequestOfferAllocationLine,
    DeliveryRequestOfferLine,
)
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, STOCK_ISSUE_ACTIVE, STOCK_ISSUE_CLEAR
from SIERRA_HEALTHCARE.app.modules.delivery_requests.revision_models import DeliveryReplacementGroup, DeliveryReplacementItem, DeliveryReplacementMapping
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.operations.booking_quantities import OperationsQuantityError, canonical_quantities, sync_operations_quantities
from .quantity_eligibility import preparation_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsBatchAllocation, OperationsBatchAllocationLine, OperationsBooking, OperationsBookingHeader, OperationsOrder, OperationsOrderLine,
)


class DeliveryRequestOfferError(ValueError):
    def __init__(self, message, *, status_code=400):
        super().__init__(message)
        self.status_code = status_code


def _positive_int(value, label: str) -> int:
    try:
        parsed = int(str(value or "").strip())
    except (TypeError, ValueError):
        raise DeliveryRequestOfferError(f"{label} must be a positive whole number.") from None
    if parsed <= 0 or parsed > 9223372036854775807:
        raise DeliveryRequestOfferError(f"{label} must be a positive whole number.")
    return parsed


def _first_present(*values):
    """Return the first explicitly supplied value, preserving numeric zero for validation."""
    for value in values:
        if value is not None and str(value).strip() != "":
            return value
    return None


def _parse_allocation_lines(values) -> list[tuple[int, int]]:
    if not isinstance(values, list) or not values:
        raise DeliveryRequestOfferError("Select at least one Batch / Location source for every proposed Line.")
    parsed: dict[int, int] = {}
    for row in values:
        if not isinstance(row, dict):
            raise DeliveryRequestOfferError("Stock selection is invalid. Refresh and select the stock again.")
        source_id = _positive_int(row.get("allocation_id"), "Inventory source")
        qty = _positive_int(row.get("quantity"), "Stock Quantity")
        if source_id in parsed:
            raise DeliveryRequestOfferError("Select each exact Batch / Location source only once per request Line.")
        parsed[source_id] = qty
    return sorted(parsed.items())


def _normalize_offer_payload(payload: dict, valid_request_line_ids: set[int], *, is_private: bool = False, collective_owners: dict[int, int] | None = None) -> list[dict]:
    """Normalize one explicit Warehouse decision for every requested Line.

    A STOCK_PROPOSED row owns one original/business PO quantity and one or more
    physical fulfillment groups. Each group has one Item, its own physical Quantity,
    and exact Batch/Location allocations. Existing allocation child rows remain
    the persisted physical truth; no duplicate replacement table is introduced.
    """
    raw_lines = payload.get("lines") if isinstance(payload, dict) else None
    if not isinstance(raw_lines, list) or not raw_lines:
        raise DeliveryRequestOfferError("Every requested Line must have a Warehouse response decision.")

    collective_owners = collective_owners or {}
    normalized: list[dict] = []
    seen: set[int] = set()
    for index, row in enumerate(raw_lines, start=1):
        if not isinstance(row, dict):
            raise DeliveryRequestOfferError(f"Response Line {index} is invalid.")
        request_line_id = _positive_int(row.get("request_line_id"), f"Response Line {index}")
        if request_line_id in seen:
            raise DeliveryRequestOfferError("Each Delivery Request Line may appear only once in the Warehouse response.")
        seen.add(request_line_id)
        if request_line_id not in valid_request_line_ids:
            raise DeliveryRequestOfferError("One or more response Lines do not belong to this Delivery Request.")

        disposition = str(row.get("disposition") or OFFER_LINE_STOCK_PROPOSED).strip().upper()
        if disposition == OFFER_LINE_UNABLE_TO_SUPPLY:
            remark = str(row.get("unable_remark") or "").strip()
            if not remark:
                raise DeliveryRequestOfferError(f"Response Line {index}: Unable to Supply Remark is required.")
            if len(remark) > 2000:
                raise DeliveryRequestOfferError(f"Response Line {index}: Unable to Supply Remark must be 2,000 characters or fewer.")
            normalized.append({
                "request_line_id": request_line_id,
                "disposition": OFFER_LINE_UNABLE_TO_SUPPLY,
                "actual_item_id": None,
                "original_qty_consumed": 0,
                "actual_fulfillment_qty": 0,
                "proposed_qty": 0,
                "fulfillments": [],
                "allocations": [],
                "unable_remark": remark,
            })
            continue
        if disposition == 'SUGGESTED':
            if is_private or not any(int(s.get('request_line_id',0)) == request_line_id for s in payload.get('suggestions', [])):
                raise DeliveryRequestOfferError('Suggestion-only decisions require a validated alternative on this request line.')
            normalized.append({'request_line_id':request_line_id,'disposition':'SUGGESTED',
                'actual_item_id':None,'original_qty_consumed':0,'actual_fulfillment_qty':0,
                'proposed_qty':0,'fulfillments':[],'allocations':[],'unable_remark':None})
            continue
        if disposition != OFFER_LINE_STOCK_PROPOSED:
            raise DeliveryRequestOfferError(f"Response Line {index}: Warehouse response decision is invalid.")

        preparation_method = row.get("preparation_method")
        if preparation_method not in (None, "ORIGINAL", "REPLACEMENT"):
            raise DeliveryRequestOfferError("Select Original Item or Replacement.")
        explicit_replacement = preparation_method == "REPLACEMENT"
        original_qty_consumed = None if is_private and not explicit_replacement else _positive_int(
            _first_present(row.get("original_qty_consumed"), row.get("proposed_qty")),
            f"Response Line {index} Original PO Quantity to Consume",
        )

        owner_rid = collective_owners.get(request_line_id)
        if owner_rid is not None and owner_rid != request_line_id:
            if is_private or row.get('fulfillments') or row.get('allocations'):
                raise DeliveryRequestOfferError('Collective coverage lines cannot carry a second physical allocation.')
            normalized.append({
                'request_line_id': request_line_id, 'disposition': OFFER_LINE_STOCK_PROPOSED,
                'actual_item_id': None, 'original_qty_consumed': original_qty_consumed,
                'actual_fulfillment_qty': 0, 'proposed_qty': original_qty_consumed,
                'fulfillments': [], 'allocations': [], 'unable_remark': None,
                'fulfillment_owner_request_line_id': owner_rid, 'collective': True,
                'preparation_method': preparation_method,
            })
            continue

        raw_fulfillments = row.get("fulfillments")
        fulfillments: list[dict] = []
        if isinstance(raw_fulfillments, list) and raw_fulfillments:
            seen_items: set[int] = set()
            seen_sources: set[int] = set()
            for child_index, child in enumerate(raw_fulfillments, start=1):
                if not isinstance(child, dict):
                    raise DeliveryRequestOfferError(f"Response Line {index}, Fulfillment {child_index} is invalid.")
                item_id = _positive_int(
                    _first_present(child.get("item_id"), child.get("actual_item_id")),
                    f"Response Line {index}, Fulfillment {child_index} Item",
                )
                if item_id in seen_items:
                    raise DeliveryRequestOfferError(
                        f"Response Line {index}: the same Actual Item cannot be added twice. Combine its quantity into one fulfillment child."
                    )
                seen_items.add(item_id)
                physical_qty = _positive_int(
                    _first_present(child.get("physical_qty"), child.get("actual_fulfillment_qty"), child.get("replacement_qty")),
                    f"Response Line {index}, Fulfillment {child_index} Quantity",
                )
                allocations = _parse_allocation_lines(child.get("allocations"))
                for source_id, _qty in allocations:
                    if source_id in seen_sources:
                        raise DeliveryRequestOfferError(
                            f"Response Line {index}: the same Batch / Location source cannot be used by two fulfillment children."
                        )
                    seen_sources.add(source_id)
                allocated_qty = sum(qty for _source_id, qty in allocations)
                if allocated_qty != physical_qty:
                    raise DeliveryRequestOfferError(
                        f"Response Line {index}, Fulfillment {child_index}: selected Batch / Location Quantity must total exactly {physical_qty:,}."
                    )
                fulfillments.append({
                    "item_id": item_id,
                    "physical_qty": physical_qty,
                    "allocations": allocations,
                })
        else:
            # Backward-compatible single-item payload used by older browsers/tests.
            actual_item_id = _positive_int(row.get("actual_item_id"), f"Response Line {index} Actual Delivery Item")
            physical_raw = row.get("actual_fulfillment_qty")
            if physical_raw in (None, ""):
                legacy_physical = row.get("replacement_delivery_qty")
                physical_raw = legacy_physical if legacy_physical not in (None, "") else original_qty_consumed
            actual_fulfillment_qty = _positive_int(physical_raw, f"Response Line {index} Actual Delivery Quantity")
            allocations = _parse_allocation_lines(row.get("allocations"))
            allocated_qty = sum(qty for _source_id, qty in allocations)
            if allocated_qty != actual_fulfillment_qty:
                raise DeliveryRequestOfferError(
                    f"Response Line {index}: selected Batch / Location Quantity must total Actual Delivery Quantity {actual_fulfillment_qty:,}."
                )
            fulfillments.append({
                "item_id": actual_item_id,
                "physical_qty": actual_fulfillment_qty,
                "allocations": allocations,
            })

        actual_fulfillment_qty = sum(int(child["physical_qty"]) for child in fulfillments)
        if is_private and not explicit_replacement:
            # Preserve legacy Private/Cash records; new explicit Replacement has declared coverage.
            # The covered request quantity is the exact physical quantity proposed by Warehouse.
            original_qty_consumed = actual_fulfillment_qty
        flat_allocations = [allocation for child in fulfillments for allocation in child["allocations"]]
        shortcut_item_id = int(fulfillments[0]["item_id"]) if len(fulfillments) == 1 else None
        normalized.append({
            "request_line_id": request_line_id,
            "disposition": OFFER_LINE_STOCK_PROPOSED,
            "actual_item_id": shortcut_item_id,
            "original_qty_consumed": original_qty_consumed,
            "actual_fulfillment_qty": actual_fulfillment_qty,
            "proposed_qty": original_qty_consumed,
            "fulfillments": fulfillments,
            "allocations": flat_allocations,
            "unable_remark": None,
            "fulfillment_owner_request_line_id": None,
            "collective": request_line_id in collective_owners,
            "preparation_method": preparation_method,
        })

    missing = valid_request_line_ids - seen
    if missing:
        raise DeliveryRequestOfferError("Every requested Line must be either Stock Proposed or Unable to Supply.")
    return normalized


def _load_request_lines_locked(request_id: int, *, actor_user) -> tuple[DeliveryRequest, list[DeliveryRequestLine]]:
    from .schedule_lifecycle import lock_schedule_sources
    lock_schedule_sources(request_id)
    from .locking import lock_request_po_scope
    lock_request_po_scope(request_id)
    request_row = db.session.execute(
        select(DeliveryRequest).where(DeliveryRequest.id == int(request_id)).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if request_row is None:
        raise DeliveryRequestOfferError("Delivery Request not found.", status_code=404)
    # Authorization precedes detailed item/denomination validation. An invalid
    # request must not reveal its item names or quantities outside its scope.
    from .approval_services import has_full_request_scope
    if not has_full_request_scope(actor_user, request_row):
        raise DeliveryRequestOfferError("This Delivery Request is outside your authorized Warehouse scope.", status_code=403)
    from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
    try:lifecycle.guard_request(request_row)
    except ValueError as exc:raise DeliveryRequestOfferError(str(exc)) from exc
    if request_row.is_celiac and request_row.operations_order_id is not None:
        # Match PO editing/closure's header -> source-line order. The complete
        # Celiac calculation also takes this header lock, preventing its source
        # population from changing between validation and response persistence.
        db.session.execute(select(OperationsOrder).where(
            OperationsOrder.id == request_row.operations_order_id
        ).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    lines = list(db.session.execute(
        select(DeliveryRequestLine)
        .where(DeliveryRequestLine.delivery_request_id == request_row.id)
        .order_by(DeliveryRequestLine.id.asc())
        .with_for_update().execution_options(populate_existing=True)
    ).scalars())
    if not lines:
        raise DeliveryRequestOfferError("Delivery Request has no request Lines.")
    if request_row.request_type == REQUEST_TYPE_PRIVATE:
        item_ids = sorted({int(row.item_id) for row in lines})
        active_items = {int(row.id): row for row in db.session.execute(
            select(Item).where(Item.id.in_(item_ids), Item.is_active.is_(True)).order_by(Item.id.asc()).with_for_update(of=Item)
        ).scalars()}
        if set(active_items) != set(item_ids):
            raise DeliveryRequestOfferError("One or more requested Private Items are missing or inactive.")
        for line in lines:
            if line.operations_entry_id is not None or line.source_order_line_id is not None:
                raise DeliveryRequestOfferError("Private Delivery Request lineage is invalid; PO/Operations links must be empty.")
            line.item = active_items[int(line.item_id)]
        return request_row, lines
    entry_ids = sorted({int(row.operations_entry_id) for row in lines if row.operations_entry_id})
    entries = {
        int(row.id): row
        for row in db.session.execute(
            select(OperationsOrderLine)
            .where(OperationsOrderLine.id.in_(entry_ids), OperationsOrderLine.is_active.is_(True))
            .options(joinedload(OperationsOrderLine.item), joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.po_type))
            .order_by(OperationsOrderLine.id.asc())
            .with_for_update(of=OperationsOrderLine).execution_options(populate_existing=True)
        ).scalars().unique()
    }
    for line in lines:
        if line.operations_entry_id is None or int(line.operations_entry_id) not in entries:
            raise DeliveryRequestOfferError("One or more source Operations Lines are missing or inactive.")
        line.operations_entry = entries[int(line.operations_entry_id)]
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac import validate_celiac_response_lineage
    try:
        # A committed Send retry must not be rejected merely because its own
        # saved hold/booking consumed remaining quantity. New decisions perform
        # the full current-quantity check after idempotent replay resolution.
        validate_celiac_response_lineage(request_row, lines, validate_quantities=False, actor_user=actor_user)
    except ValueError as exc:
        error = DeliveryRequestOfferError(str(exc))
        error.line_errors = getattr(exc, "line_errors", [])
        raise error from exc
    return request_row, lines


def _is_exact_match_offer(*, request_lines: list[DeliveryRequestLine], offer: DeliveryRequestOffer) -> bool:
    """True only when every persisted Warehouse line is exact normal fulfillment."""
    return bool({int(line.id) for line in request_lines} ==
                {int(line.id) for line in offer.delivery_request.lines}
                and offer.is_exact_match_response)


def create_warehouse_offer(*, request_id: int, payload: dict, actor_id: int, _celiac_preparation=None) -> DeliveryRequestOffer:
    """Atomically save Warehouse fulfillment and create business-quantity holds."""
    if not isinstance(payload,dict):raise DeliveryRequestOfferError("Invalid Warehouse response.")
    if any(field in payload for field in ('request_type', 'request_mode', 'replacement_allowed', 'allowed', 'type')):
        raise DeliveryRequestOfferError('Request type and Replacement Allowed are fixed by the original Sales request.', status_code=403)
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target() != "healthcare":
        raise DeliveryRequestOfferError("Warehouse stock responses belong to Sierra Healthcare.", status_code=403)
    from SIERRA_HEALTHCARE.app.core.models import User, AuditEvent
    from SIERRA_HEALTHCARE.app.core.security import module_permissions
    warehouse_actor = db.session.get(User, int(actor_id))
    if (warehouse_actor is None or not warehouse_actor.is_active or warehouse_actor.access_status != "ACTIVE"
            or not module_permissions(warehouse_actor, "warehouse_delivery_requests").view
            or not module_permissions(warehouse_actor, "warehouse_delivery_requests").edit):
        raise DeliveryRequestOfferError("Your account is not authorized to submit Warehouse responses.", status_code=403)
    request_row, request_lines = _load_request_lines_locked(request_id, actor_user=warehouse_actor)
    from .celiac_preparation import uses_holding_workflow
    if uses_holding_workflow(request_row) and _celiac_preparation is None:
        raise DeliveryRequestOfferError("Use the Celiac Holding Stock Response preparation for this request.", status_code=409)
    if _celiac_preparation is not None and not request_row.is_celiac:
        raise DeliveryRequestOfferError("Celiac Holding allocations belong only to Celiac Delivery Requests.", status_code=403)
    from .stock_response_contract import validate_editor_input, validate_source_identity_hints, submission_identity, response_version
    from .stock_response_rules import clear_unable_draft_selections
    try:
        submission_key, submission_fingerprint = submission_identity(payload)
        payload, draft_cleanup = clear_unable_draft_selections(payload, request_lines)
        raw_payload = payload
        validate_editor_input(payload, request_row)
    except ValueError as exc:
        error = DeliveryRequestOfferError(str(exc), status_code=getattr(exc, "status_code", 400))
        error.line_errors = getattr(exc, "line_errors", [])
        raise error from exc
    # Optional response-stage UI metadata cannot choose another approver or
    # override the server's exact/non-exact/inability classification below.
    from .response_policy import validate_response_approval_selection
    try:
        validate_response_approval_selection(payload, request_row)
    except ValueError as exc:
        raise DeliveryRequestOfferError(str(exc)) from exc
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import (
        delivery_cost_allowed, is_delivery_cost_item, is_delivery_cost_operations_line,
        item_cost_visibility_predicate,
    )
    requester = db.session.get(User, int(request_row.requested_by_user_id))
    # A proposal shown to Sales cannot introduce a hidden financial Item as a
    # substitute for an ordinary requested product. Both participants retain
    # their own established Staff identity requirement for that internal Item.
    proposed_item_visibility = item_cost_visibility_predicate(warehouse_actor) & item_cost_visibility_predicate(requester)
    if not delivery_cost_allowed(warehouse_actor) and any(
        is_delivery_cost_item(line.item) or (line.operations_entry is not None and is_delivery_cost_operations_line(line.operations_entry))
        for line in request_lines
    ):
        raise DeliveryRequestOfferError("This request requires authorized Staff access.")
    from .approval_services import assert_warehouse_approved
    try:
        assert_warehouse_approved(request_row)
    except ValueError as exc:
        raise DeliveryRequestOfferError(str(exc)) from exc
    revising = request_row.status == DELIVERY_REQUEST_REVISION
    existing = db.session.execute(
        select(DeliveryRequestOffer).where(DeliveryRequestOffer.delivery_request_id == request_row.id, DeliveryRequestOffer.workflow_cycle == request_row.workflow_cycle).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    # The header lock serializes first Send and all retries. The existing audit
    # row is committed atomically with the response; no parallel response table,
    # notification or inventory write is needed to replay a lost HTTP response.
    if existing is not None and submission_key:
        prior = db.session.scalar(select(AuditEvent).where(
            AuditEvent.module == "delivery_requests", AuditEvent.action == "warehouse_stock_response_prepared",
            AuditEvent.entity_type == "delivery_request_offer", AuditEvent.entity_id == existing.id,
            AuditEvent.actor_id == int(actor_id),
            AuditEvent.event_metadata["submission_key"].astext == submission_key).order_by(AuditEvent.id.desc()).limit(1))
        if prior is not None:
            if (prior.event_metadata or {}).get("submission_fingerprint") != submission_fingerprint:
                raise DeliveryRequestOfferError("This submission identity was already used for a different response. Reload the saved request.", status_code=409)
            replay = _offer_with_relations(existing.id, lock=False)
            replay._submission_replayed = True
            return replay
    if request_row.status not in {DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_REVISION}:
        raise DeliveryRequestOfferError("Only a Delivery Request pending Warehouse review can receive a Warehouse response.", status_code=409)
    if existing is not None and not revising:
        raise DeliveryRequestOfferError("This Delivery Request already has Warehouse response history.", status_code=409)
    if existing is None and response_version(payload) != 0:
        raise DeliveryRequestOfferError("The Warehouse response version changed. Reload the current request.", status_code=409)
    if revising and (existing is None or existing.status != OFFER_STATUS_CHANGES_REQUESTED):
        raise DeliveryRequestOfferError("This response is not awaiting Warehouse revision.")
    if revising:
        require_offer_version(existing, (payload or {}).get('version'))
        existing = _offer_with_relations(existing.id,lock=False)
        if existing.inventory_removal_run_id is not None:
            # Unaffected stock remained reserved while Warehouse prepared this
            # revision. Release this proposal's own retained holds inside the
            # same transaction before validating its replacement selection.
            # Any failed review/send rolls this release back with the response.
            _release_offer_holds(existing, terminal_status=OFFER_STATUS_CHANGES_REQUESTED,
                request_status=DELIVERY_REQUEST_REVISION, actor_id=actor_id,
                reason="Retained stock is being revalidated in the Warehouse revision after Admin Item Removal.")
            existing.inventory_removal_run_id = None
            db.session.flush()
    from .delivery_timing import validate_delivery_confirmation, apply_delivery_confirmation, offer_timing_snapshot
    try:
        confirmed_timing = validate_delivery_confirmation(request_row, payload)
    except ValueError as exc:
        raise DeliveryRequestOfferError(str(exc), status_code=getattr(exc, 'status_code', 400)) from exc
    if not request_row.is_private:
        from SIERRA_HEALTHCARE.app.modules.operations.closure import require_open_lines
        try:
            require_open_lines([line.operations_entry for line in request_lines], DeliveryRequestOfferError)
        except DeliveryRequestOfferError as exc:
            error = line_validation_error(str(exc), [line.id for line in request_lines],
                                          error_type=DeliveryRequestOfferError, kind="purchase_order")
            error.status_code = 409
            raise error from exc
        for line in request_lines:
            if int(line.item_id) != int(line.operations_entry.item_id):
                error = line_validation_error("The original Sales PO line changed Item. Reopen the request before preparing stock.",
                    [line.id], error_type=DeliveryRequestOfferError, kind="item")
                error.status_code = 409
                raise error
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.groups import expand_group_payload, persist_groups
    try:
        if request_row.is_celiac:
            from .celiac import validate_celiac_response_lineage
            validate_celiac_response_lineage(request_row, request_lines, actor_user=warehouse_actor)
        from .request_quantities import response_requested_quantity
        request_lines = [line for line in request_lines if response_requested_quantity(line) > 0]
        if not request_lines:
            raise DeliveryRequestOfferError('This Delivery Request has no outstanding original quantity to prepare.')
        payload, replacement_groups = expand_group_payload(payload, request_lines)
    except ValueError as exc:
        error = DeliveryRequestOfferError(str(exc), status_code=getattr(exc, "status_code", 400))
        error.line_errors = getattr(exc, "line_errors", [])
        raise error from exc


    collective_owners = {rid: plan['owner_request_line_id'] for plan in replacement_groups
                         if plan.get('mapping_mode') == 'COLLECTIVE' for rid in plan['originals']}
    # Permission belongs to the original Sales request. New Warehouse
    # responses cannot opt into the former Original Only shortage exception.
    # Historical groups remain unchanged and readable by their existing IDs.
    if replacement_groups and not request_row.effective_replacement_allowed:
        raise DeliveryRequestOfferError('Replacement groups are not authorized by the original Sales request.', status_code=403)
    if collective_owners and request_row.request_type == REQUEST_TYPE_PRIVATE:
        raise DeliveryRequestOfferError('Replacement groups are not allowed for Private / Cash requests.')
    by_id = {int(row.id): row for row in request_lines}
    normalized = _normalize_offer_payload(payload, set(by_id), is_private=request_row.request_type == REQUEST_TYPE_PRIVATE, collective_owners=collective_owners)
    celiac_stock_credit, celiac_line_choices = {}, {}
    if _celiac_preparation is not None:
        from .celiac_preparation import validate_for_offer
        celiac_stock_credit, celiac_line_choices = validate_for_offer(
            request_row, _celiac_preparation, warehouse_actor, normalized)
    from .stock_response_rules import normalize_suggestions
    try:
        suggestions = normalize_suggestions(payload,request_lines,normalized)
    except ValueError as exc:
        raise DeliveryRequestOfferError(str(exc)) from exc
    if suggestions and (request_row.request_type == REQUEST_TYPE_PRIVATE or request_row.request_mode not in {REQUEST_MODE_ORIGINAL_ONLY, REQUEST_MODE_REPLACEMENT_ALLOWED}):
        raise DeliveryRequestOfferError('This request does not authorize replacement suggestions.')
    if suggestions and request_row.request_mode == REQUEST_MODE_ORIGINAL_ONLY:
        raise DeliveryRequestOfferError(
            'Replacement is not authorized by the original Sales request.')
    suggestion_ids = {row['item_id'] for row in suggestions}
    # New Celiac proposals use the canonical Celiac Tender Item population.
    # Historical offers and acceptance/replay paths retain their recorded IDs.
    celiac_proposal_scope = []
    if request_row.is_celiac and _celiac_preparation is None:
        from .celiac import celiac_tender_item_predicate
        celiac_proposal_scope.append(celiac_tender_item_predicate())
    if suggestion_ids:
        active_ids = set(db.session.scalars(select(Item.id).where(Item.id.in_(suggestion_ids),Item.is_active.is_(True),
            proposed_item_visibility, *celiac_proposal_scope)))
        if active_ids != suggestion_ids:
            raise DeliveryRequestOfferError('A suggested Item is inactive or outside the authorized Celiac Tender Item scope.' if request_row.is_celiac else 'A suggested Item is inactive or outside the authorized Item scope.')
    warehouse_reply_remarks = str((payload or {}).get("warehouse_reply_remarks") or "").strip() or None
    if warehouse_reply_remarks and len(warehouse_reply_remarks) > 4000:
        raise DeliveryRequestOfferError("Warehouse Reply Remarks must be 4,000 characters or fewer.")
    stock_rows = [row for row in normalized if row["disposition"] == OFFER_LINE_STOCK_PROPOSED]
    unable_rows = [row for row in normalized if row["disposition"] == OFFER_LINE_UNABLE_TO_SUPPLY]
    suggested_line_ids = {int(row['request_line_id']) for row in suggestions}
    recorded_unable_rows = [row for row in unable_rows if int(row['request_line_id']) not in suggested_line_ids]
    recorded_unable_ids = {int(row['request_line_id']) for row in recorded_unable_rows}

    item_ids = {
        int(child["item_id"])
        for row in stock_rows
        for child in row["fulfillments"]
    }
    items = {
        int(item.id): item
        for item in db.session.execute(
            select(Item).where(Item.id.in_(sorted(item_ids)), Item.is_active.is_(True), proposed_item_visibility, *celiac_proposal_scope)
        ).scalars()
    } if item_ids else {}
    if set(items) != item_ids:
        raise DeliveryRequestOfferError("One or more proposed actual Items are inactive or outside the authorized Celiac Tender Item scope." if request_row.is_celiac else "One or more proposed actual Items are inactive or outside the authorized Item scope.")

    requested_sources = sorted({
        source_id
        for row in stock_rows
        for child in row["fulfillments"]
        for source_id, _qty in child["allocations"]
    })
    if requested_sources:
        from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import lock_inventory_receipts
        receipt_ids = db.session.scalars(select(InventoryReceiptLocation.receipt_id)
            .where(InventoryReceiptLocation.id.in_(requested_sources)).distinct()).all()
        try:
            lock_inventory_receipts(receipt_ids)
        except ValueError as exc:
            raise DeliveryRequestOfferError(str(exc)) from exc
    locked_source_ids = list(db.session.execute(
        select(InventoryReceiptLocation.id)
        .where(InventoryReceiptLocation.id.in_(requested_sources))
        .order_by(InventoryReceiptLocation.id.asc())
        .with_for_update().execution_options(populate_existing=True)
    ).scalars()) if requested_sources else []
    if set(locked_source_ids) != set(requested_sources):
        raise line_validation_error("One or more selected Inventory sources no longer exist. Reopen the affected stock selections.", source_request_lines(set(requested_sources) - set(locked_source_ids), normalized, collective_owners), error_type=DeliveryRequestOfferError)
    sources = {
        int(row.id): row
        for row in db.session.execute(
            select(InventoryReceiptLocation)
            .where(InventoryReceiptLocation.id.in_(requested_sources))
            .options(
                joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.item),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.stock_removal),
            )
        ).scalars().unique()
    } if requested_sources else {}
    try:
        validate_source_identity_hints(raw_payload, sources)
    except ValueError as exc:
        error = DeliveryRequestOfferError(str(exc), status_code=getattr(exc, "status_code", 400))
        error.line_errors = getattr(exc, "line_errors", [])
        raise error from exc
    balances = inventory_location_balance_subquery("dr_offer_current_balances")
    available = {
        int(row.allocation_id): int(row.available_qty or 0)
        for row in db.session.execute(
            select(balances.c.allocation_id, balances.c.available_qty)
            .where(balances.c.allocation_id.in_(requested_sources))
        )
    } if requested_sources else {}

    if _celiac_preparation is not None:
        # Exact pool claims are already reserved by canonical IN_PLACE holdings.
        # The trusted preparation proof above authorizes only these quantities.
        available = dict(celiac_stock_credit)

    source_use_totals: dict[int, int] = defaultdict(int)
    audit_lines: list[dict] = []
    hold_by_entry: dict[int, int] = defaultdict(int)
    offer_entry_ids = [int(row.operations_entry.id) for row in request_lines if row.operations_entry is not None]
    tracking_map = preparation_quantity_snapshots_by_line_ids(offer_entry_ids,
        celiac_request_id=request_row.id if request_row.is_celiac else None)
    from .reopening_connections import reopening_invoice_credit
    reopened_credit = reopening_invoice_credit(request_row, lock=True)
    for suggestion in suggestions:
        op = by_id[suggestion['request_line_id']].operations_entry
        snapshot = tracking_map.get(int(op.id)) if op is not None else None
        if snapshot is not None and int(snapshot.bookable_qty) <= 0:
            raise DeliveryRequestOfferError('The suggested alternative has no remaining original requirement.')
    for row in normalized:
        request_line = by_id[row["request_line_id"]]
        op_line = request_line.operations_entry
        line_label = (f"Line {op_line.line_number}" if op_line is not None else f"Private Item {request_line.item.item_code}")
        if row["disposition"] == OFFER_LINE_UNABLE_TO_SUPPLY:
            audit_lines.append({
                "delivery_request_line_id": int(request_line.id),
                "operations_entry_id": int(op_line.id) if op_line is not None else None,
                "ordered_item_id": int(request_line.item_id),
                "disposition": OFFER_LINE_UNABLE_TO_SUPPLY,
                "unable_remark": row["unable_remark"],
            })
            continue

        if row['disposition'] == 'SUGGESTED':
            audit_lines.append({'delivery_request_line_id':int(request_line.id),'disposition':'SUGGESTED',
                'original_qty_consumed':0,'actual_fulfillment_qty':0})
            continue
        business_qty = int(row["original_qty_consumed"])
        fulfillments = list(row["fulfillments"])
        is_private = request_row.request_type == REQUEST_TYPE_PRIVATE
        if not is_private and request_row.request_mode not in {REQUEST_MODE_ORIGINAL_ONLY, REQUEST_MODE_REPLACEMENT_ALLOWED}:
            raise DeliveryRequestOfferError("Delivery Request Mode is invalid. Refresh and try again.")
        from .request_quantities import response_requested_quantity
        required_qty = response_requested_quantity(request_line)
        if business_qty <= 0 or business_qty > required_qty:
            label = "Requested Quantity Fulfilled" if is_private else "Original PO Quantity to Consume"
            raise DeliveryRequestOfferError(
                f"{line_label}: {label} must be greater than zero and cannot exceed outstanding Requested Quantity {required_qty:,}."
            )
        if not is_private:
            tracking = tracking_map.get(int(op_line.id))
            remaining = int(tracking.bookable_qty if tracking is not None else int(op_line.quantity or 0)) + reopened_credit.get(int(request_line.id), 0)
            if request_row.celiac_note_id:
                # The current response can use its reserved requirement. Final
                # invoice-line distribution is locked and checked in carry_to_offer.
                remaining=required_qty
            if business_qty > remaining:
                error = line_validation_error(
                    f"{request_line.item.item_name} · {line_label}: current Remaining Eligible Quantity {max(0, remaining):,} no longer covers proposed quantity {business_qty:,}.",
                    [request_line.id], error_type=DeliveryRequestOfferError)
                error.status_code = 409
                raise error

        explicit_replacement = row.get("preparation_method") == "REPLACEMENT"
        if explicit_replacement and not request_row.effective_replacement_allowed:
            raise DeliveryRequestOfferError(f"{line_label}: Replacement is not authorized by the original request.")
        if explicit_replacement and not is_private and not row.get("collective"):
            raise DeliveryRequestOfferError(f"{line_label}: prepare Replacement through the shared stock preparation workflow.")
        original_item_id = int(request_line.item_id)
        fulfillment_item_ids = {int(child["item_id"]) for child in fulfillments}
        has_replacement = any(item_id != original_item_id for item_id in fulfillment_item_ids)
        has_original = original_item_id in fulfillment_item_ids
        if is_private and has_replacement and not request_row.effective_replacement_allowed:
            raise DeliveryRequestOfferError(f"{line_label}: Replacement Allowed is No for this Private / Cash request.")
        if not is_private and request_row.request_mode == REQUEST_MODE_ORIGINAL_ONLY:
            if len(fulfillments) != 1 or fulfillment_item_ids != {original_item_id}:
                raise DeliveryRequestOfferError(
                    f"{line_label}: Replacement is not authorized by the original Sales request."
                )
        elif has_replacement and has_original and not row.get("collective") and not is_private:
            raise DeliveryRequestOfferError(
                f"{line_label}: choose either the Original Item or Replacement Item(s), not a mixture of both."
            )

        if not has_replacement and not row.get("collective") and not explicit_replacement:
            if len(fulfillments) != 1 or int(fulfillments[0]["item_id"]) != original_item_id:
                raise DeliveryRequestOfferError(f"{line_label}: Original fulfillment must use the requested Item only.")
            if int(fulfillments[0]["physical_qty"]) != business_qty:
                raise DeliveryRequestOfferError(
                    f"{line_label}: Original Item response quantity must equal Requested Quantity covered {business_qty:,}."
                )
        elif has_replacement and not is_private and request_row.request_mode != REQUEST_MODE_REPLACEMENT_ALLOWED:
            raise DeliveryRequestOfferError(f"{line_label}: Replacement Item is not authorized for this request.")
        if is_private and not explicit_replacement and sum(int(child["physical_qty"]) for child in fulfillments) != business_qty:
            raise DeliveryRequestOfferError(f"{line_label}: Private / Cash physical stock Quantity must equal the fulfilled request Quantity.")

        fulfillment_audit: list[dict] = []
        for child in fulfillments:
            item_id = int(child["item_id"])
            physical_qty = int(child["physical_qty"])
            allocation_total = sum(int(qty) for _source_id, qty in child["allocations"])
            if allocation_total != physical_qty:
                raise DeliveryRequestOfferError(
                    f"{line_label}: selected stock for {items[item_id].item_code} must total exactly {physical_qty:,}."
                )
            child_allocations = []
            for source_id, qty in child["allocations"]:
                source = sources[source_id]
                receipt = source.receipt
                if int(receipt.item_id) != item_id:
                    raise DeliveryRequestOfferError(
                        f"{line_label}: every selected Batch must belong to its selected Actual Item."
                    )
                if receipt.stock_removal is not None or not receipt.item.is_active or not source.location.is_active:
                    raise line_validation_error("One or more selected Inventory Item/Location records are no longer active.", source_request_lines([source_id], normalized, collective_owners), error_type=DeliveryRequestOfferError)
                if getattr(receipt, "stock_issue_status", STOCK_ISSUE_CLEAR) == STOCK_ISSUE_ACTIVE:
                    raise line_validation_error(f"Batch {receipt.batch} has an active stock issue.", source_request_lines([source_id], normalized, collective_owners), error_type=DeliveryRequestOfferError)
                from SIERRA_HEALTHCARE.app.modules.inventory.eligibility import ensure_receipt_eligible
                try:
                    ensure_receipt_eligible(receipt, source.location, error_type=DeliveryRequestOfferError)
                except DeliveryRequestOfferError as exc:
                    raise line_validation_error(str(exc), source_request_lines([source_id], normalized, collective_owners), error_type=DeliveryRequestOfferError) from exc
                if receipt.exp_date < business_today():
                    raise line_validation_error(f"Batch {receipt.batch} is expired and cannot be proposed.", source_request_lines([source_id], normalized, collective_owners), error_type=DeliveryRequestOfferError)
                source_use_totals[source_id] += int(qty)
                if source_use_totals[source_id] > max(0, int(available.get(source_id, 0))):
                    error = line_validation_error(
                        f"{items[item_id].item_name} · Batch {receipt.batch} · {source.location.display_name}: "
                        f"selected {source_use_totals[source_id]:,}; current Available Quantity {max(0, int(available.get(source_id, 0))):,}.",
                        source_request_lines([source_id], normalized, collective_owners), error_type=DeliveryRequestOfferError)
                    error.status_code = 409
                    raise error
                child_allocations.append({"inventory_allocation_id": int(source_id), "qty": int(qty)})
            fulfillment_audit.append({
                "actual_item_id": item_id,
                "actual_item_code": items[item_id].item_code,
                "actual_item_name": items[item_id].item_name,
                "physical_qty": physical_qty,
                "replacement": item_id != original_item_id,
                "allocations": child_allocations,
            })

        # Only PO Delivery participates in Operations On Hold. PRIVATE reserves
        # physical Inventory through the existing Offer allocation rows only.
        if op_line is not None:
            hold_by_entry[int(op_line.id)] += business_qty
        audit_lines.append({
            "delivery_request_line_id": int(request_line.id),
            "operations_entry_id": int(op_line.id) if op_line is not None else None,
            "ordered_item_id": original_item_id,
            "disposition": OFFER_LINE_STOCK_PROPOSED,
            "requested_qty": int(request_line.requested_qty),
            "original_qty_consumed": business_qty,
            "actual_fulfillment_qty": int(row["actual_fulfillment_qty"]),
            "replacement": explicit_replacement or has_replacement or bool(row.get("collective")),
            "preparation_method": row.get("preparation_method"),
            "collective_owner_request_line_id": collective_owners.get(int(request_line.id)),
            "fulfillments": fulfillment_audit,
        })

    now = utcnow()
    has_stock = bool(stock_rows)
    has_response = has_stock or bool(suggestions)
    offer = existing if revising else DeliveryRequestOffer(
        offer_ref=next_reference("DRO"), delivery_request_id=int(request_row.id),
        created_by_user_id=int(actor_id), created_at=now, version=1,
    )
    offer._submission_replayed = False
    offer.celiac_holding_response = _celiac_preparation is not None
    offer.inventory_removal_run_id = None
    if revising:
        offer.version += 1
    offer.workflow_cycle = request_row.workflow_cycle
    # Inability without any proposed supply is a terminal Warehouse outcome,
    # never an approval of stock and never a pending requester decision.
    unable_only = bool(unable_rows) and len(unable_rows) == len(normalized) and not has_response
    offer.status = OFFER_STATUS_UNABLE_TO_SUPPLY if unable_only else OFFER_STATUS_AWAITING_RESPONSE
    offer.requires_delivery_confirmation = request_row.request_type == REQUEST_TYPE_PRIVATE and has_stock
    offer.response_at = now
    offer.expires_at = now + timedelta(days=3) if has_response else None
    offer.warehouse_reply_remarks = warehouse_reply_remarks
    offer.responded_by_user_id = None
    offer.responded_at = None
    offer.rejection_reason = None
    offer.updated_at = now
    apply_delivery_confirmation(offer, confirmed_timing, actor_id=actor_id, now=now)
    db.session.add(offer)
    db.session.flush()
    db.session.expire(request_row, ["offer"])
    group_by_request = persist_groups(offer, replacement_groups, int(actor_id))
    old_lines = {int(row.delivery_request_line_id):row for row in offer.lines} if revising else {}
    # Assemble all values and owner links before flushing. In a revision the
    # physical owner may change; no intermediate zero-stock standalone row is
    # written and historical revision/group records remain immutable.
    offer_line_by_request = dict(old_lines)
    with db.session.no_autoflush:
        for row in normalized:
            request_line = by_id[row['request_line_id']]
            line = offer_line_by_request.get(int(request_line.id))
            if line is None:
                line = DeliveryRequestOfferLine(offer_id=int(offer.id), delivery_request_line_id=int(request_line.id),created_at=now)
                offer_line_by_request[int(request_line.id)] = line
                db.session.add(line)
            line.disposition = row['disposition']
            line.preparation_method = row.get('preparation_method')
            if _celiac_preparation is not None:
                line.celiac_replacement_allowed = bool(celiac_line_choices.get(int(request_line.id), {}).get('replacement_allowed', False))
            line.actual_item_id = row['actual_item_id']
            line.proposed_qty = int(row['original_qty_consumed'])
            line.original_qty_consumed = int(row['original_qty_consumed'])
            line.actual_fulfillment_qty = int(row['actual_fulfillment_qty'])
            line.unable_remark = row['unable_remark']
            line.replacement_group = group_by_request.get(int(request_line.id))
            line.fulfillment_owner_line = None
            line.actual_item = items.get(row['actual_item_id'])
            from SIERRA_HEALTHCARE.app.modules.delivery_requests.allocation_updates import reconcile_offer_allocations
            reconcile_offer_allocations(line,
                [(source_id, qty) for child in row['fulfillments'] for source_id, qty in child['allocations']],
                sources, now, DeliveryRequestOfferAllocationLine)
            request_line.status = (DELIVERY_REQUEST_UNABLE_TO_SUPPLY
                if int(row['request_line_id']) in recorded_unable_ids else DELIVERY_REQUEST_AWAITING_RESPONSE)
            request_line.updated_at = now
        for row in normalized:
            owner_rid = row.get('fulfillment_owner_request_line_id')
            if owner_rid is not None:
                offer_line_by_request[row['request_line_id']].fulfillment_owner_line = offer_line_by_request[owner_rid]
    db.session.flush()

    from .reopening_connections import carry_to_offer
    carry_to_offer(request_row, offer, int(actor_id))
    operations_by_id = {int(row.operations_entry_id): row.operations_entry for row in request_lines if row.operations_entry_id is not None}
    for entry_id, qty in hold_by_entry.items():
        op_line = operations_by_id[entry_id]
        snap = canonical_quantities(op_line)
        op_line.on_hold = int(snap.on_hold) + int(qty)
        sync_operations_quantities(op_line)
        op_line.updated_at = now

    request_row.status = DELIVERY_REQUEST_UNABLE_TO_SUPPLY if unable_only else DELIVERY_REQUEST_AWAITING_RESPONSE
    request_row.updated_at = now
    db.session.flush()

    persisted_offer = _offer_with_relations(int(offer.id), lock=False)
    if persisted_offer is None:
        raise DeliveryRequestOfferError("Warehouse response could not be reloaded after validation.")
    exact_match = bool(
        has_stock
        and not suggestions
        and _is_exact_match_offer(request_lines=request_lines, offer=persisted_offer)
    )
    add_audit_event(
        module="delivery_requests",
        action="warehouse_stock_response_prepared",
        summary=f"Warehouse response {offer.offer_ref} was validated for {request_row.request_ref}.",
        entity_type="delivery_request_offer",
        entity_id=int(offer.id),
        reference=offer.offer_ref,
        actor_id=int(actor_id),
        metadata={
            "delivery_request_id": int(request_row.id),
            "submission_key": submission_key,
            "submission_fingerprint": submission_fingerprint,
            "delivery_timing": offer_timing_snapshot(offer),
            "request_mode": request_row.request_mode,
            "requester_remarks": request_row.remarks,
            "warehouse_reply_remarks": warehouse_reply_remarks,
            "exact_match": exact_match,
            "unsent_selection_cleanup": draft_cleanup,
            "lines": audit_lines,
        },
    )
    if has_stock:
        add_audit_event(
            module="delivery_requests",
            action="temporary_stock_hold_created",
            summary=f"Temporary stock hold created for Warehouse proposal {offer.offer_ref} until requester response or expiry.",
            entity_type="delivery_request_offer",
            entity_id=int(offer.id),
            reference=offer.offer_ref,
            actor_id=int(actor_id),
            metadata={
                "delivery_request_id": int(request_row.id),
                "request_type": request_row.request_type,
                "held_qty": int(sum(hold_by_entry.values())) if request_row.request_type != REQUEST_TYPE_PRIVATE else int(sum(int(row["actual_fulfillment_qty"]) for row in stock_rows)),
                "expires_at": persisted_offer.expires_at.isoformat(),
            },
        )
    add_audit_event(
        module="delivery_requests",
        action="warehouse_stock_response_sent",
        summary=f"Warehouse response {offer.offer_ref} submitted for {request_row.request_ref}.",
        entity_type="delivery_request_offer",
        entity_id=int(offer.id),
        reference=offer.offer_ref,
        actor_id=int(actor_id),
        metadata={
            "delivery_request_id": int(request_row.id),
            "request_ref": request_row.request_ref,
            "request_mode": request_row.request_mode,
            "expires_at": persisted_offer.expires_at.isoformat() if persisted_offer.expires_at else None,
            "has_stock_proposal": has_stock,
            "exact_match_auto_approved": exact_match,
            "explicit_requester_approval_required": not exact_match and not unable_only,
            "response_approver_user_id": int(request_row.requested_by_user_id) if not exact_match and not unable_only else None,
            "response_approval_policy": "UNABLE_ONLY" if unable_only else "EXACT_ORIGINAL" if exact_match else "REQUESTER",
            "delivery_timing": offer_timing_snapshot(offer),
            "booking_ref": None,
            "requester_remarks": request_row.remarks,
            "warehouse_reply_remarks": warehouse_reply_remarks,
            "lines": audit_lines,
            "unavailable_request_line_ids": [int(row["request_line_id"]) for row in unable_rows],
        },
    )
    db.session.flush()
    db.session.expire(persisted_offer, ['lines'])
    persisted_offer = _offer_with_relations(persisted_offer.id,lock=False)
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.revisions import record_revision
    original_sources = {rid: selected for plan in replacement_groups for rid, selected in plan.get('original_stock_sources', {}).items()}
    revision = record_revision(persisted_offer, 'WAREHOUSE_REVISED' if revising else 'WAREHOUSE_REPLIED',int(actor_id),warehouse_reply_remarks,
        original_sources=original_sources)
    from .suggestions import persist_suggestions
    persist_suggestions(persisted_offer,revision,suggestions,by_id,actor_id)
    db.session.flush()
    if recorded_unable_rows:
        # Include the line IDs and unsupplied quantities even in a mixed response.
        # Stock proposals on other lines retain their existing decision rules.
        add_audit_event(module='delivery_requests', action='warehouse_inability_recorded',
            summary=f'{request_row.request_ref}: Warehouse recorded Unable to Supply for {len(recorded_unable_rows)} item(s).',
            entity_type='delivery_request_offer', entity_id=int(offer.id), reference=offer.offer_ref,
            actor_id=int(actor_id), metadata={'automatic': True, 'delivery_request_id': int(request_row.id),
                'terminal_request': unable_only, 'stock_committed_for_unable_qty': False,
                'lines': [{'request_line_id': int(row['request_line_id']),
                    'unable_qty': int(by_id[row['request_line_id']].requested_qty),
                    'remarks': row['unable_remark'], 'status': DELIVERY_REQUEST_UNABLE_TO_SUPPLY}
                    for row in recorded_unable_rows]})
    if unable_only:
        persisted_offer.responded_at = now
        persisted_offer.version += 1
        record_revision(persisted_offer, 'UNABLE_RECORDED', int(actor_id),
            'Unable to Supply recorded automatically; no stock or alternative proposed.')
        emit_event(event_code='DELIVERY_REQUEST_UNABLE', user_ids=(request_row.requested_by_user_id,),
            permission_key='operations_delivery_request',
            message=f'{request_row.request_ref}: Warehouse is unable to supply the requested items. Review the recorded remarks; no acceptance is required.',
            source_type='DELIVERY_REQUEST', source_id=request_row.id, target_action='DELIVERY_REQUESTER_REVIEW',
            event_key=f'delivery-request-unable:{persisted_offer.id}:{persisted_offer.version}', reference=request_row.request_ref)
        db.session.flush()
    if exact_match and not persisted_offer.celiac_holding_response:
        # The same locked and validated fulfillment path as manual acceptance.
        # This is a system decision triggered by Warehouse submission, not an
        # impersonated decision by the original requester.
        # Automatic fulfillment must not bypass the requester's current access
        # and hidden-item restrictions enforced by the manual acceptance path.
        _require_full_request_scope(requester, request_row)
        if persisted_offer.status != OFFER_STATUS_AWAITING_RESPONSE or request_row.status != DELIVERY_REQUEST_AWAITING_RESPONSE:
            raise DeliveryRequestOfferError('The submitted response is no longer eligible for automatic approval.')
        if persisted_offer.expires_at is None or persisted_offer.expires_at <= now:
            raise DeliveryRequestOfferError('The submitted response has expired.')
        if request_row.request_type == REQUEST_TYPE_PRIVATE:
            fulfillment = _fulfill_private_offer(request_row=request_row, offer=persisted_offer, actor_id=int(actor_id), now=now)
            target = ({'transfer_out_id': int(fulfillment.id), 'transfer_ref': fulfillment.transfer_ref}
                if fulfillment is not None else {'pending_delivery': True, 'physical_stock_moved': False})
        else:
            fulfillment = _convert_offer_to_booking(request_row=request_row, offer=persisted_offer, actor_id=int(actor_id), now=now)
            target = {'booking_header_id': int(fulfillment.id), 'booking_ref': fulfillment.booking_ref}
        persisted_offer.expires_at = None
        persisted_offer.responded_by_user_id = None
        persisted_offer.version += 1
        add_audit_event(module='delivery_requests', action='warehouse_response_auto_approved',
            summary=f'{request_row.request_ref}: automatically approved exact original items and quantities.',
            entity_type='delivery_request_offer', entity_id=int(persisted_offer.id), reference=persisted_offer.offer_ref,
            actor_id=int(actor_id), metadata={'automatic': True, 'delivery_request_id': int(request_row.id),
                'original_requester_id': int(request_row.requested_by_user_id), 'lines': audit_lines, **target})
        record_revision(persisted_offer, 'AUTO_APPROVED', int(actor_id), 'Automatically approved: exact original items and quantities.')
        emit_event(event_code='DELIVERY_REQUEST_AUTO_APPROVED', user_ids=(request_row.requested_by_user_id,),
            permission_key='operations_delivery_request',
            message=f'{request_row.request_ref}: Warehouse supplied the exact original items and quantities. Automatically approved; no further decision is required.',
            source_type='DELIVERY_REQUEST', source_id=request_row.id, target_action='DELIVERY_REQUESTER_REVIEW',
            event_key=f'delivery-request-auto-approved:{persisted_offer.id}:{persisted_offer.version}', reference=request_row.request_ref)
        db.session.flush()
    return persisted_offer


def _offer_with_relations(offer_id: int, *, lock: bool = False) -> DeliveryRequestOffer | None:
    stmt = select(DeliveryRequestOffer).where(DeliveryRequestOffer.id == int(offer_id))
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    offer = db.session.execute(stmt).scalar_one_or_none()
    if offer is None:
        return None
    # Load relations separately so FOR UPDATE is never combined with nullable eager joins.
    return db.session.execute(
        select(DeliveryRequestOffer)
        .where(DeliveryRequestOffer.id == int(offer.id))
        .options(
            joinedload(DeliveryRequestOffer.delivery_request).joinedload(DeliveryRequest.requested_by),
            selectinload(DeliveryRequestOffer.lines).options(
                joinedload(DeliveryRequestOfferLine.actual_item),
                joinedload(DeliveryRequestOfferLine.replacement_group).selectinload(DeliveryReplacementGroup.items).selectinload(DeliveryReplacementItem.mappings).joinedload(DeliveryReplacementMapping.original),
                joinedload(DeliveryRequestOfferLine.request_line).joinedload(DeliveryRequestLine.item),
                joinedload(DeliveryRequestOfferLine.request_line).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.order),
                selectinload(DeliveryRequestOfferLine.allocation_lines).options(
                    joinedload(DeliveryRequestOfferAllocationLine.inventory_receipt).joinedload(InventoryReceipt.item),
                    joinedload(DeliveryRequestOfferAllocationLine.location),
                ),
            ),
        )
    ).unique().scalar_one()


def _lock_offer_graph(offer_id: int) -> DeliveryRequestOffer | None:
    """Lock the current persisted Warehouse-response graph before requester action.

    Acceptance never trusts browser-side relationship snapshots.  The Offer header,
    normalized Offer Lines, and exact Inventory allocation children are locked and
    then reloaded from PostgreSQL so multi-replacement children inserted during the
    Warehouse response are treated as the authoritative current graph.
    """
    locked_offer_id = db.session.execute(
        select(DeliveryRequestOffer.id)
        .where(DeliveryRequestOffer.id == int(offer_id))
        .with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if locked_offer_id is None:
        return None
    line_ids = list(db.session.execute(
        select(DeliveryRequestOfferLine.id)
        .where(DeliveryRequestOfferLine.offer_id == int(locked_offer_id))
        .order_by(DeliveryRequestOfferLine.id.asc())
        .with_for_update().execution_options(populate_existing=True)
    ).scalars())
    if line_ids:
        list(db.session.execute(
            select(DeliveryRequestOfferAllocationLine.id)
            .where(DeliveryRequestOfferAllocationLine.offer_line_id.in_(line_ids))
            .order_by(DeliveryRequestOfferAllocationLine.id.asc())
            .with_for_update().execution_options(populate_existing=True)
        ).scalars())
    return _offer_with_relations(int(locked_offer_id), lock=False)


def _release_offer_holds(offer: DeliveryRequestOffer, *, terminal_status: str, request_status: str, actor_id: int | None, reason: str | None = None) -> None:
    # An unanswered Private response cancelled here never became an accepted
    # delivery commitment. Keep that distinct from Warehouse cancellation after
    # acceptance, which retains its finalized timing/history.
    if terminal_status == OFFER_STATUS_CANCELLED:
        offer.requires_delivery_confirmation = False
    hold_by_entry: dict[int, int] = defaultdict(int)
    for offer_line in offer.lines:
        if offer_line.disposition != OFFER_LINE_STOCK_PROPOSED:
            continue
        request_line = offer_line.request_line
        if request_line.operations_entry_id is not None:
            hold_by_entry[int(request_line.operations_entry_id)] += int(offer_line.original_qty_consumed or offer_line.proposed_qty or 0)
    entry_ids = sorted(hold_by_entry)
    entries = {
        int(row.id): row
        for row in db.session.execute(
            select(OperationsOrderLine)
            .where(OperationsOrderLine.id.in_(entry_ids))
            .order_by(OperationsOrderLine.id.asc())
            .with_for_update().execution_options(populate_existing=True)
        ).scalars()
    } if entry_ids else {}
    now = utcnow()
    for entry_id, qty in hold_by_entry.items():
        line = entries.get(entry_id)
        if line is None:
            raise DeliveryRequestOfferError("Operations Line linked to Warehouse proposal no longer exists.")
        snap = canonical_quantities(line)
        if int(qty) > int(snap.on_hold):
            raise DeliveryRequestOfferError("Operations On Hold is inconsistent with the Warehouse proposal; nothing was released.")
        line.on_hold = int(snap.on_hold) - int(qty)
        sync_operations_quantities(line)
        line.updated_at = now

    offer.status = terminal_status
    offer.responded_by_user_id = int(actor_id) if actor_id else None
    offer.responded_at = now
    offer.updated_at = now
    if reason is not None:
        offer.rejection_reason = reason
    request_row = offer.delivery_request
    request_row.status = request_status
    request_row.updated_at = now
    unable_ids = {
        int(row.delivery_request_line_id)
        for row in offer.lines
        if row.disposition == OFFER_LINE_UNABLE_TO_SUPPLY
    }
    for request_line in request_row.lines:
        # Preserve the exact Warehouse inability history line-by-line for Reject /
        # Expiry. Request cancellation is itself the terminal decision for all lines.
        if int(request_line.id) in unable_ids and request_status != DELIVERY_REQUEST_CANCELLED:
            request_line.status = DELIVERY_REQUEST_UNABLE_TO_SUPPLY
        else:
            request_line.status = request_status
        request_line.updated_at = now
    if offer.celiac_holding_response and terminal_status != OFFER_STATUS_CHANGES_REQUESTED:
        from .celiac_preparation import release_preparation
        release_preparation(request_row, actor_id=actor_id, reason=reason or terminal_status)
    add_audit_event(
        module="delivery_requests",
        action="stock_allocation_released",
        summary=f"Stock allocation for Warehouse proposal {offer.offer_ref} was released.",
        entity_type="delivery_request_offer",
        entity_id=int(offer.id),
        reference=offer.offer_ref,
        actor_id=actor_id,
        metadata={"delivery_request_id": int(request_row.id), "released_qty": int(offer.total_proposed_qty), "terminal_status": terminal_status, "reason": reason},
    )

def invalidate_stock_for_inventory_removal(*, item_ids, removal_run):
    """Retire selected physical holds without deleting response history.

Unrelated allocations remain active under the shared canonical hold predicate.
The existing Warehouse revision/version mechanism invalidates requester Accept
and saved browser drafts until Warehouse supplies a valid current proposal.
"""
    from .models import active_offer_stock_predicate
    from .revisions import record_revision
    from SIERRA_HEALTHCARE.app.modules.inventory_reset.access import require_inventory_reset_admin
    actor = require_inventory_reset_admin(actor_id=removal_run.actor_id)
    if removal_run.status != "RUNNING" or removal_run.workspace != "healthcare":
        raise DeliveryRequestOfferError("An active Healthcare inventory removal is required.", status_code=403)
    selected = tuple(sorted({int(value) for value in item_ids}))
    allocations = list(db.session.scalars(select(DeliveryRequestOfferAllocationLine)
        .join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.id == DeliveryRequestOfferAllocationLine.offer_line_id)
        .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .join(InventoryReceipt, InventoryReceipt.id == DeliveryRequestOfferAllocationLine.inventory_receipt_id)
        .where(active_offer_stock_predicate(), InventoryReceipt.item_id.in_(selected))
        .order_by(DeliveryRequestOfferAllocationLine.id).with_for_update(of=DeliveryRequestOfferAllocationLine)))
    by_offer = {}
    for allocation in allocations:
        by_offer.setdefault(allocation.offer_line.offer_id, []).append(allocation)
    reason = f"{removal_run.removal_ref}: {removal_run.remarks}. Fresh stock selection is required for the removed Items."
    for offer_id, affected in sorted(by_offer.items()):
        offer = _offer_with_relations(offer_id, lock=False)
        request_row = offer.delivery_request
        record_revision(offer, "WAREHOUSE_REPLIED", actor.id, offer.warehouse_reply_remarks)
        owner_ids = {row.offer_line_id for row in affected}
        for allocation in affected:
            allocation.inventory_removal_run_id = removal_run.id
        offer.status = OFFER_STATUS_CHANGES_REQUESTED
        offer.inventory_removal_run_id = removal_run.id
        offer.change_request_remarks = reason
        offer.version = int(offer.version) + 1
        offer.updated_at = utcnow()
        request_row.status = DELIVERY_REQUEST_REVISION
        request_row.updated_at = utcnow()
        affected_lines = []
        for line in offer.lines:
            if line.id in owner_ids or line.fulfillment_owner_line_id in owner_ids:
                line.request_line.status = DELIVERY_REQUEST_REVISION
                line.request_line.updated_at = utcnow()
                affected_lines.append(int(line.delivery_request_line_id))
        db.session.flush()
        record_revision(offer, "ADMIN_STOCK_REMOVED", actor.id, reason)
        add_audit_event(module="delivery_requests", action="stock_invalidated_by_item_removal",
            entity_type="delivery_request_offer", entity_id=offer.id, reference=offer.offer_ref,
            actor_id=actor.id, summary=f"{offer.offer_ref}: selected stock removed; Warehouse revision required.",
            metadata={"removal_run_id": removal_run.id, "removal_ref": removal_run.removal_ref,
                "item_ids": list(selected), "affected_request_line_ids": affected_lines,
                "retired_allocation_ids": [row.id for row in affected], "reason": reason})


def expire_delivery_request_offers(*, now=None, request_id: int | None = None, limit: int = 100, actor_id: int | None = None) -> int:
    """Idempotently release unanswered proposals using Request -> Offer lock order.

    Candidate discovery is intentionally unlocked. Each candidate is then rechecked
    after locking the parent Delivery Request first and the Offer second. This matches
    requester Accept/Reject lock order and prevents Accept+Expire dual terminal states.
    """
    from .models import active_offer_header_predicate
    cutoff = now or utcnow()
    stmt = (
        select(DeliveryRequestOffer.id, DeliveryRequestOffer.delivery_request_id)
        .where(
            active_offer_header_predicate(include_expired=True),
            DeliveryRequestOffer.expires_at <= cutoff,
        )
        .order_by(DeliveryRequestOffer.expires_at.asc(), DeliveryRequestOffer.id.asc())
        .limit(max(1, min(int(limit), 500)))
    )
    if request_id is not None:
        stmt = stmt.where(DeliveryRequestOffer.delivery_request_id == int(request_id))
    candidates = [(int(oid), int(rid)) for oid, rid in db.session.execute(stmt).all()]
    from .locking import lock_request_po_scope
    lock_request_po_scope([rid for _oid, rid in candidates])
    expired = 0
    for offer_id, parent_request_id in candidates:
        parent = db.session.execute(
            select(DeliveryRequest).where(DeliveryRequest.id == parent_request_id).with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if parent is None:
            continue
        locked_offer_id = db.session.execute(
            select(DeliveryRequestOffer.id).where(
                DeliveryRequestOffer.id == offer_id,
                DeliveryRequestOffer.delivery_request_id == parent_request_id,
                DeliveryRequestOffer.workflow_cycle == parent.workflow_cycle,
                active_offer_header_predicate(include_expired=True),
                DeliveryRequestOffer.expires_at <= cutoff,
            ).with_for_update(skip_locked=True)
        ).scalar_one_or_none()
        if locked_offer_id is None:
            continue
        offer = _offer_with_relations(int(locked_offer_id), lock=False)
        if (offer is None or offer.status not in {OFFER_STATUS_AWAITING_RESPONSE, OFFER_STATUS_CHANGES_REQUESTED}
                or (offer.status == OFFER_STATUS_CHANGES_REQUESTED and offer.inventory_removal_run_id is None)
                or offer.expires_at is None or offer.expires_at > cutoff):
            continue
        _release_offer_holds(
            offer,
            terminal_status=OFFER_STATUS_EXPIRED,
            request_status=DELIVERY_REQUEST_EXPIRED,
            actor_id=actor_id,
        )
        add_audit_event(
            module="delivery_requests",
            action="warehouse_response_expired",
            summary=f"Warehouse proposal {offer.offer_ref} expired and its stock hold was released.",
            entity_type="delivery_request_offer",
            entity_id=int(offer.id),
            reference=offer.offer_ref,
            actor_id=actor_id,
            metadata={"delivery_request_id": int(offer.delivery_request_id), "released_qty": int(offer.total_proposed_qty)},
        )
        request_row = offer.delivery_request
        expired_message = (f"{request_row.request_ref} expired because the warehouse proposal was not accepted "
                           "within the allowed response period.")
        emit_event(
            event_code="DELIVERY_REQUEST_EXPIRED", user_ids=(request_row.requested_by_user_id,),
            permission_key="operations_delivery_request", message=expired_message, source_type="DELIVERY_REQUEST",
            source_id=request_row.id, target_action="DELIVERY_REQUESTER_REVIEW",
            event_key=f"delivery-request-expired:{offer.id}", reference=request_row.request_ref,
        )
        emit_permission_event(
            event_code="DELIVERY_REQUEST_EXPIRED", permission_key="warehouse_delivery_requests", capability="view",
            message=expired_message, source_type="DELIVERY_REQUEST", source_id=request_row.id,
            target_action="DELIVERY_WAREHOUSE_REVIEW", event_key=f"delivery-request-expired:{offer.id}",
            reference=request_row.request_ref,
        )
        expired += 1
    if expired:
        db.session.flush()
    return expired



def _system_booking_remark(request_row: DeliveryRequest) -> str:
    base = f"Created from Delivery Request {request_row.request_ref}"
    extra = " ".join(str(request_row.remarks or "").strip().split())
    return f"{base} · {extra}" if extra else base


def _convert_offer_to_booking(*, request_row: DeliveryRequest, offer: DeliveryRequestOffer, actor_id: int, now) -> OperationsBookingHeader:
    """Atomically convert Warehouse holds into canonical Operations Bookings.

    ``original_qty_consumed`` is the one business quantity moved On Hold -> Booked
    for the original PO Line. Physical fulfillment is represented by one or more
    existing ``OperationsBatchAllocation`` child rows, each owning one actual Item
    and its exact Batch/Location allocations. Replacement totals intentionally do
    not need to equal the original business quantity.
    """
    from .suggestions import current_suggestions
    if current_suggestions(offer):
        raise DeliveryRequestOfferError('Suggested alternatives have no committed stock. Request verified batches from Warehouse before approval or booking.')

    existing_header = db.session.execute(
        select(OperationsBookingHeader)
        .where(OperationsBookingHeader.source_delivery_request_id == int(request_row.id))
        .with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if existing_header is not None:
        from .schedule_lifecycle import current_bookings
        if int(request_row.workflow_cycle) <= 1 or current_bookings(request_row):
            raise DeliveryRequestOfferError(
                f"{request_row.request_ref} has already created Booking {existing_header.booking_ref} for this workflow cycle.")
        if any(value.status == 'AWAITING_DELIVERY' for value in existing_header.lines):
            raise DeliveryRequestOfferError('A previous delivery cycle still has an active booking. Complete its release before accepting fresh stock.')

    request_lines = list(db.session.execute(
        select(DeliveryRequestLine)
        .where(DeliveryRequestLine.delivery_request_id == int(request_row.id))
        .order_by(DeliveryRequestLine.id.asc())
        .with_for_update().execution_options(populate_existing=True)
    ).scalars())
    request_by_id = {int(row.id): row for row in request_lines}
    celiac_preparation, celiac_claims = None, []
    if offer.celiac_holding_response:
        from SIERRA_HEALTHCARE.app.core.models import User
        from .celiac_preparation import acceptance_claims
        celiac_preparation, celiac_claims = acceptance_claims(request_row, offer, db.session.get(User, int(actor_id)))
    stock_offer_lines = [row for row in offer.lines if row.disposition == OFFER_LINE_STOCK_PROPOSED]
    if not stock_offer_lines:
        raise DeliveryRequestOfferError("This Warehouse response contains no stock proposal to Accept.")

    offer_line_by_id = {int(row.id): row for row in stock_offer_lines}
    for row in stock_offer_lines:
        if row.fulfillment_owner_line_id is not None:
            owner = offer_line_by_id.get(int(row.fulfillment_owner_line_id))
            if (owner is None or owner.fulfillment_owner_line_id is not None
                    or owner.replacement_group_id != row.replacement_group_id
                    or row.replacement_group is None or row.replacement_group.mapping_mode != 'COLLECTIVE'
                    or int(owner.offer_id) != int(row.offer_id)):
                raise DeliveryRequestOfferError('Collective proposal lineage is invalid; request a corrected Warehouse reply.')
    stock_offer_lines.sort(key=lambda row: (row.fulfillment_owner_line_id is not None, int(row.id)))
    offered_request_line_ids = [int(row.delivery_request_line_id) for row in stock_offer_lines]
    if any(line_id not in request_by_id for line_id in offered_request_line_ids):
        raise DeliveryRequestOfferError("Warehouse proposal no longer matches the Delivery Request Lines.")

    entry_ids = sorted({
        int(request_by_id[int(offer_line.delivery_request_line_id)].operations_entry_id)
        for offer_line in stock_offer_lines
        if request_by_id[int(offer_line.delivery_request_line_id)].operations_entry_id is not None
    })
    if request_row.is_celiac:
        entry_ids = sorted({int(line.operations_entry_id) for line in request_lines if line.operations_entry_id is not None})
    entries = {
        int(row.id): row
        for row in db.session.execute(
            select(OperationsOrderLine)
            .where(OperationsOrderLine.id.in_(entry_ids), OperationsOrderLine.is_active.is_(True))
            .options(joinedload(OperationsOrderLine.po_type))
            .order_by(OperationsOrderLine.id.asc())
            .with_for_update(of=OperationsOrderLine).execution_options(populate_existing=True)
        ).scalars()
    }
    if set(entries) != set(entry_ids):
        raise DeliveryRequestOfferError("One or more Operations Lines are no longer active.")
    if request_row.is_celiac:
        from .celiac import validate_celiac_response_lineage
        for line in request_lines:
            line.operations_entry = entries.get(int(line.operations_entry_id or 0))
        try:
            validate_celiac_response_lineage(request_row, request_lines, validate_quantities=False)
        except ValueError as exc:
            raise DeliveryRequestOfferError(str(exc)) from exc

    source_ids = sorted({
        int(allocation.inventory_allocation_id)
        for offer_line in stock_offer_lines
        for allocation in offer_line.allocation_lines
    })
    if source_ids:
        from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import lock_inventory_receipts
        receipt_ids = db.session.scalars(select(InventoryReceiptLocation.receipt_id)
            .where(InventoryReceiptLocation.id.in_(source_ids)).distinct()).all()
        try:
            lock_inventory_receipts(receipt_ids)
        except ValueError as exc:
            raise DeliveryRequestOfferError(str(exc)) from exc
    locked_source_ids = list(db.session.execute(
        select(InventoryReceiptLocation.id)
        .where(InventoryReceiptLocation.id.in_(source_ids))
        .order_by(InventoryReceiptLocation.id.asc())
        .with_for_update().execution_options(populate_existing=True)
    ).scalars()) if source_ids else []
    if set(locked_source_ids) != set(source_ids):
        raise DeliveryRequestOfferError("One or more Warehouse-held Inventory sources no longer exist.")
    source_rows = {
        int(row.id): row
        for row in db.session.execute(
            select(InventoryReceiptLocation)
            .where(InventoryReceiptLocation.id.in_(source_ids))
            .options(
                joinedload(InventoryReceiptLocation.location).joinedload(Location.warehouse),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.item),
                joinedload(InventoryReceiptLocation.receipt).joinedload(InventoryReceipt.stock_removal),
            )
        ).scalars().unique()
    } if source_ids else {}

    held_balance = inventory_location_balance_subquery("dr_accept_locked_balances")
    for balance in db.session.execute(select(held_balance).where(held_balance.c.allocation_id.in_(source_ids))):
        if int(balance.raw_remaining_qty) < int(balance.allocated_qty) + int(balance.warehouse_held_qty) + int(balance.unavailable_shelf_qty):
            raise DeliveryRequestOfferError("An exact stock source is overcommitted. Request a Warehouse revision; no booking was created.")

    order_ids = {int(entries[entry_id].operations_order_id) for entry_id in entry_ids}
    if len(order_ids) != 1:
        raise DeliveryRequestOfferError("One Delivery Request must resolve to one Operations PO before Booking creation.")
    tracking_map = preparation_quantity_snapshots_by_line_ids(entry_ids,
        celiac_request_id=request_row.id if request_row.is_celiac else None)
    from .reopening_connections import offer_invoice_credit
    converted_invoice_credit = offer_invoice_credit(offer)
    from ..celiac_notes import fulfillment
    value_note=fulfillment.by_value(request_row)
    if value_note:
        from ..celiac_notes.intake import validate as validate_assignment
        validate_assignment(request_row,lock=True,strict=True)
        converted_invoice_credit={part.id:int(part.original_qty_consumed) for part in stock_offer_lines}

    validated_groups: dict[int, list[dict]] = {}
    audit_rows: list[dict] = []
    for offer_line in stock_offer_lines:
        request_line = request_by_id[int(offer_line.delivery_request_line_id)]
        if request_line.operations_entry_id is None:
            raise DeliveryRequestOfferError("Delivery Request Line is missing exact Operations lineage.")
        op_line = entries[int(request_line.operations_entry_id)]
        business_qty = int(offer_line.original_qty_consumed or offer_line.proposed_qty or 0)
        collective = bool(offer_line.replacement_group and offer_line.replacement_group.mapping_mode == "COLLECTIVE")
        follower = offer_line.fulfillment_owner_line_id is not None
        groups = list(offer_line.fulfillment_groups)
        physical_qty = sum(int(group["quantity"] or 0) for group in groups)
        original_item_id = int(request_line.item_id)

        from .request_quantities import response_requested_quantity
        if business_qty <= 0 or business_qty > response_requested_quantity(request_line):
            raise DeliveryRequestOfferError(f"Line {op_line.line_number}: Warehouse Original PO Quantity to Consume is invalid.")
        if (not follower and (not groups or physical_qty <= 0)) or (follower and (groups or physical_qty != 0)):
            raise DeliveryRequestOfferError(f"Line {op_line.line_number}: Warehouse physical fulfillment is missing.")
        if int(offer_line.actual_fulfillment_qty or 0) != physical_qty:
            raise DeliveryRequestOfferError(
                f"Line {op_line.line_number}: Warehouse physical total no longer matches its persisted fulfillment total."
            )

        group_item_ids = {int(group["item_id"]) for group in groups}
        if request_row.request_mode == REQUEST_MODE_ORIGINAL_ONLY:
            # A persisted collective group represents a Warehouse-selected,
            # requester-reviewed stock-backed alternative. Its exact Inventory
            # allocations and source BIGINT relationships are validated below;
            # approval is explicit, never an auto-approved Original Only bypass.
            if not collective and (group_item_ids != {original_item_id} or len(groups) != 1):
                raise DeliveryRequestOfferError(f"Line {op_line.line_number}: Original Item Only request cannot be silently replaced.")
            if collective and (not offer_line.replacement_group or not group_item_ids or group_item_ids == {original_item_id}):
                raise DeliveryRequestOfferError('Original Only alternative has no validated substitute stock.')
        elif not collective:
            # Replacement Allowed means either the original Item OR one/many replacements.
            # Do not allow mixing original and replacement Items inside one business Line.
            if original_item_id in group_item_ids and group_item_ids != {original_item_id}:
                raise DeliveryRequestOfferError(
                    f"Line {op_line.line_number}: choose either the Original Item or Replacement Item(s), not both."
                )
        if group_item_ids == {original_item_id} and not collective:
            if len(groups) != 1 or physical_qty != business_qty:
                raise DeliveryRequestOfferError(
                    f"Line {op_line.line_number}: Original Item fulfillment must physically equal the Original PO Quantity to Consume."
                )

        seen_source_ids: set[int] = set()
        normalized_groups: list[dict] = []
        for group in groups:
            item_id = int(group["item_id"])
            group_qty = int(group["quantity"] or 0)
            group_allocations = list(group["allocations"] or [])
            if group_qty <= 0 or not group_allocations:
                raise DeliveryRequestOfferError(f"Line {op_line.line_number}: every fulfillment Item needs positive Quantity and stock allocation.")
            if sum(int(a.allocated_qty or 0) for a in group_allocations) != group_qty:
                raise DeliveryRequestOfferError(
                    f"Line {op_line.line_number}: each fulfillment Item's Batch allocation must exactly equal that Item Quantity."
                )
            for allocation in group_allocations:
                source_id = int(allocation.inventory_allocation_id)
                if source_id in seen_source_ids:
                    raise DeliveryRequestOfferError("One exact Batch / Location source cannot be reused twice in the same response Line.")
                seen_source_ids.add(source_id)
                source = source_rows.get(source_id)
                if source is None or int(source.receipt_id) != int(allocation.inventory_receipt_id):
                    raise DeliveryRequestOfferError("Warehouse allocation lineage changed. Refresh and try again.")
                if int(source.location_id) != int(allocation.location_id):
                    raise DeliveryRequestOfferError("Warehouse Location lineage changed. Refresh and try again.")
                if int(source.receipt.item_id) != item_id:
                    raise DeliveryRequestOfferError("Warehouse-held Batch no longer belongs to its physical fulfillment Item.")
                if source.receipt.stock_removal is not None or not source.receipt.item.is_active or not source.location.is_active:
                    raise DeliveryRequestOfferError("Warehouse-held stock is no longer active Inventory.")
                # Legacy receipts created before the stock-issue phase are treated as CLEAR.
                # The current schema backfills CLEAR, but getattr keeps acceptance robust for
                # already-loaded legacy ORM identities during a rolling application restart.
                if getattr(source.receipt, "stock_issue_status", STOCK_ISSUE_CLEAR) == STOCK_ISSUE_ACTIVE:
                    raise DeliveryRequestOfferError(f"Batch {source.receipt.batch} is flagged with an active stock issue and cannot be accepted.")
                from SIERRA_HEALTHCARE.app.modules.inventory.eligibility import ensure_receipt_eligible
                ensure_receipt_eligible(source.receipt, source.location, error_type=DeliveryRequestOfferError)
                if source.receipt.exp_date < business_today():
                    raise DeliveryRequestOfferError(f"Batch {source.receipt.batch} expired before acceptance.")
            normalized_groups.append({
                "item_id": item_id,
                "quantity": group_qty,
                "allocations": group_allocations,
            })

        tracking = tracking_map.get(int(op_line.id))
        if tracking is None:
            raise DeliveryRequestOfferError(f"Line {op_line.line_number}: current Operations quantities could not be resolved.")
        # The offer's own ACTIVE hold has already reduced Remaining. Acceptance is
        # a conversion of that same business Quantity from Hold -> Booking, so the Quantity
        # must be covered by current Hold, not by Remaining a second time.
        if not value_note and int(tracking.bookable_qty) < 0:
            raise DeliveryRequestOfferError(
                f"Line {op_line.line_number}: Current invoices, bookings, pending Celiac quantities, response holds and unbilled Delivery Note commitments exceed Order Quantity; acceptance cannot continue."
            )
        if business_qty > int(tracking.on_hold_qty) + converted_invoice_credit.get(int(offer_line.id), 0):
            raise DeliveryRequestOfferError(
                f"Line {op_line.line_number}: active Warehouse On Hold no longer covers Original PO Quantity {business_qty:,}."
            )
        snap = canonical_quantities(op_line)
        if business_qty > int(snap.on_hold):
            raise DeliveryRequestOfferError(
                f"Line {op_line.line_number}: synchronized Operations On Hold is inconsistent with the active Warehouse proposal."
            )

        validated_groups[int(offer_line.id)] = normalized_groups
        audit_rows.append({
            "delivery_request_line_id": int(request_line.id),
            "operations_entry_id": int(op_line.id),
            "ordered_item_id": original_item_id,
            "original_qty_consumed": business_qty,
            "actual_fulfillment_qty": physical_qty,
            "fulfillments": [
                {"item_id": row["item_id"], "physical_qty": row["quantity"]}
                for row in normalized_groups
            ],
        })

    if existing_header is not None:
        from ..asn_booking.models import ASNBooking
        if db.session.get(ASNBooking, existing_header.id) is not None:
            # A later Direct cycle must never be appended to a closed ASN.
            # Its original lines retain the request and workflow-cycle links.
            existing_header.source_delivery_request_id = None
            db.session.flush()
            existing_header = None
    booking_ref = existing_header.booking_ref if existing_header is not None else next_reference("BK", date_format="%y%m%d")
    booking_remark = _system_booking_remark(request_row)
    header = existing_header or OperationsBookingHeader(
        booking_ref=booking_ref,
        operations_order_id=next(iter(order_ids)),
        source_delivery_request_id=int(request_row.id),
        remarks=booking_remark,
        created_by=int(actor_id),
        created_at=now,
        updated_at=now,
    )
    db.session.add(header)
    header.updated_at = now
    db.session.flush()

    created_bookings: list[OperationsBooking] = []
    bookings_by_offer_line: dict[int, OperationsBooking] = {}
    booking_allocation_by_offer_allocation = {}
    for offer_line in stock_offer_lines:
        request_line = request_by_id[int(offer_line.delivery_request_line_id)]
        op_line = entries[int(request_line.operations_entry_id)]
        business_qty = int(offer_line.original_qty_consumed or offer_line.proposed_qty)
        groups = validated_groups[int(offer_line.id)]
        physical_qty = sum(int(row["quantity"]) for row in groups)
        original_item_id = int(request_line.item_id)
        collective = bool(offer_line.replacement_group and offer_line.replacement_group.mapping_mode == "COLLECTIVE")
        all_original = len(groups) == 1 and int(groups[0]["item_id"]) == original_item_id and not collective
        fulfillment_mode = "NORMAL" if all_original else "REPLACEMENT"
        replacement_item_id = (
            int(groups[0]["item_id"])
            if fulfillment_mode == "REPLACEMENT" and len(groups) == 1
            else None
        )

        before = canonical_quantities(op_line)
        op_line.on_hold = int(before.on_hold) - business_qty
        op_line.booked = int(before.booked) + business_qty
        try:
            after = sync_operations_quantities(op_line)
        except OperationsQuantityError as exc:
            raise DeliveryRequestOfferError(
                f"Line {op_line.line_number}: {exc}"
            ) from exc
        if int(after.remaining) != int(before.remaining):
            raise DeliveryRequestOfferError(
                f"Line {op_line.line_number}: On Hold to Booked conversion changed Remaining unexpectedly."
            )
        op_line.updated_at = now

        booking = OperationsBooking(
            booking_ref=booking_ref,
            booking_header_id=int(header.id),
            operations_entry_id=int(op_line.id),
            source_delivery_request_line_id=int(request_line.id),
            source_workflow_cycle=int(request_row.workflow_cycle),
            item_id=original_item_id,
            fulfillment_mode=fulfillment_mode,
            replacement_item_id=replacement_item_id,
            booked_qty=business_qty,
            actual_fulfillment_qty=physical_qty,
            replacement_group_id=offer_line.replacement_group_id,
            fulfillment_owner_booking_id=(bookings_by_offer_line[int(offer_line.fulfillment_owner_line_id)].id if offer_line.fulfillment_owner_line_id is not None else None),
            delivery_date=offer.confirmed_delivery_from if offer.confirmed_delivery_mode == "SINGLE" else None,
            remarks=booking_remark,
            status="AWAITING_DELIVERY",
            created_by=int(actor_id),
            created_at=now,
            updated_at=now,
        )
        db.session.add(booking)
        db.session.flush()

        # Reserve all physical-group references first and flush the normalized
        # allocation headers together. This keeps one multi-replacement Accept
        # as one deterministic ORM unit-of-work instead of interleaving a new
        # reference-counter statement with partially-created allocation children.
        # The Warehouse hold rows are not released/reallocated; the exact source
        # BIGINT lineage is copied atomically into the canonical Booking children
        # and the Offer becomes ACCEPTED in this same transaction. The exact
        # Booking Header linkage distinguishes converted Accepts from preserved
        # historical ACCEPTED offers that pre-date Booking conversion.
        allocation_refs = reserve_references("OBA", len(groups))
        allocation_headers: list[tuple[OperationsBatchAllocation, dict]] = []
        for allocation_ref, group in zip(allocation_refs, groups, strict=True):
            batch_allocation = OperationsBatchAllocation(
                allocation_ref=allocation_ref,
                operations_booking_id=int(booking.id),
                operations_entry_id=int(op_line.id),
                item_id=int(group["item_id"]),
                allocated_qty=int(group["quantity"]),
                status="ACTIVE",
                created_by=int(actor_id),
                created_at=now,
            )
            db.session.add(batch_allocation)
            allocation_headers.append((batch_allocation, group))

        db.session.flush()
        batch_allocation_ids: list[int] = [int(row.id) for row, _group in allocation_headers]
        for batch_allocation, group in allocation_headers:
            for warehouse_allocation in group["allocations"]:
                booking_allocation = OperationsBatchAllocationLine(
                    allocation_id=int(batch_allocation.id),
                    inventory_receipt_id=int(warehouse_allocation.inventory_receipt_id),
                    inventory_allocation_id=int(warehouse_allocation.inventory_allocation_id),
                    location_id=int(warehouse_allocation.location_id),
                    allocated_qty=int(warehouse_allocation.allocated_qty),
                    created_at=now,
                )
                db.session.add(booking_allocation)
                booking_allocation_by_offer_allocation[int(warehouse_allocation.id)] = booking_allocation

        created_bookings.append(booking)
        bookings_by_offer_line[int(offer_line.id)] = booking
        add_audit_event(
            module="operations",
            action="operations_qty_booked_from_delivery_request",
            summary=f"{booking_ref} booked {business_qty:,} original PO qty from accepted Delivery Request {request_row.request_ref}.",
            entity_type="operations_booking",
            entity_id=int(booking.id),
            reference=booking_ref,
            actor_id=int(actor_id),
            metadata={
                "delivery_request_id": int(request_row.id),
                "delivery_request_line_id": int(request_line.id),
                "operations_entry_id": int(op_line.id),
                "booked_qty": business_qty,
                "actual_fulfillment_qty": physical_qty,
                "fulfillment_mode": fulfillment_mode,
                "replacement_item_id": replacement_item_id,
                "batch_allocation_ids": batch_allocation_ids,
                "fulfillments": [
                    {"item_id": int(row["item_id"]), "physical_qty": int(row["quantity"])}
                    for row in groups
                ],
                "remaining_after": int(tracking.canonical_bookable_qty),
                "delivery_note_committed_qty": int(tracking.delivery_note_committed_qty),
            },
        )

    from .reopening_connections import convert_offer_connections
    if value_note:
        fulfillment.issue(request_row,header,created_bookings,int(actor_id))
    else:
        convert_offer_connections(request_row, offer, bookings_by_offer_line, int(actor_id))
    # ACCEPTED is the stable persisted business state for a requester decision.
    # The source_delivery_request_id BIGINT link on the new Booking Header proves
    # that this accepted Offer has been converted, avoiding dependency on an older
    # schema-specific CONVERTED_TO_BOOKING check value while preserving history.
    offer.status = OFFER_STATUS_ACCEPTED
    offer.responded_by_user_id = int(actor_id)
    offer.responded_at = now
    offer.updated_at = now
    request_row.status = DELIVERY_REQUEST_ACCEPTED
    request_row.updated_at = now
    stock_ids = set(offered_request_line_ids)
    for request_line in request_lines:
        from .request_quantities import response_requested_quantity
        request_line.status = (DELIVERY_REQUEST_ACCEPTED if int(request_line.id) in stock_ids else
            'COMPLETED' if response_requested_quantity(request_line) == 0 else DELIVERY_REQUEST_UNABLE_TO_SUPPLY)
        request_line.updated_at = now

    if celiac_preparation is not None:
        # Only the authorized accepted transaction performs physical staging.
        # New booking owners and old pool reservations coexist transiently here;
        # the helper credits those exact owners while conserving physical stock.
        db.session.flush()
        from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.celiac import consume_for_acceptance
        consume_for_acceptance(celiac_claims, request_row=request_row, offer=offer,
            actor_id=int(actor_id), booking_allocation_map=booking_allocation_by_offer_allocation)
        celiac_preparation.status = 'ACCEPTED'
        celiac_preparation.updated_at = now
        celiac_preparation.updated_by_user_id = int(actor_id)
        celiac_preparation.version = int(celiac_preparation.version) + 1

    add_audit_event(
        module="delivery_requests",
        action="warehouse_hold_converted_to_booking",
        summary=f"{request_row.request_ref} accepted; Warehouse holds converted atomically to Booking {booking_ref}.",
        entity_type="delivery_request",
        entity_id=int(request_row.id),
        reference=request_row.request_ref,
        actor_id=int(actor_id),
        metadata={
            "warehouse_offer_id": int(offer.id),
            "warehouse_offer_ref": offer.offer_ref,
            "booking_header_id": int(header.id),
            "booking_ref": booking_ref,
            "booking_line_ids": [int(row.id) for row in created_bookings],
            "lines": audit_rows,
        },
    )
    db.session.flush()
    if created_bookings:
        first_booking = created_bookings[0]
        booking_message = f"Booking {booking_ref} has been created from Delivery Request {request_row.request_ref}."
        emit_event(
            event_code="BOOKING_CREATED", user_ids=(request_row.requested_by_user_id,),
            permission_key="operations_booked_qty", message=booking_message, source_type="BOOKING",
            source_id=int(first_booking.id), target_action="BOOKING_DETAIL",
            event_key=f"booking-created:{header.id}", reference=booking_ref,
        )
        emit_permission_event(
            event_code="BOOKING_CREATED", permission_key="operations_booked_qty", capability="view",
            exclude_user_ids=(request_row.requested_by_user_id,), message=booking_message, source_type="BOOKING",
            source_id=int(first_booking.id), target_action="BOOKING_DETAIL",
            event_key=f"booking-created:{header.id}", reference=booking_ref,
        )
    return header

def cancel_delivery_request(*, request_id: int, actor_user, cancellation_reason: str, expected_cycle=1) -> DeliveryRequest:
    """Requester cancellation before acceptance/Booking only."""
    reason = " ".join(str(cancellation_reason or "").strip().split())
    if not reason:
        raise DeliveryRequestOfferError("Cancellation Reason is required.")
    if len(reason) > 2000:
        raise DeliveryRequestOfferError("Cancellation Reason must be 2,000 characters or fewer.")

    from .schedule_lifecycle import current_bookings, lock_schedule_sources
    lock_schedule_sources(request_id)
    from .locking import lock_request_po_scope
    lock_request_po_scope(request_id)
    request_row = db.session.execute(
        select(DeliveryRequest).where(DeliveryRequest.id == int(request_id)).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if request_row is None:
        raise DeliveryRequestOfferError("Delivery Request not found.")
    if int(actor_user.id) != int(request_row.requested_by_user_id) and not bool(getattr(actor_user, "is_admin", False)):
        raise DeliveryRequestOfferError("Only the actual requester may cancel this Delivery Request.")
    _require_full_request_scope(actor_user, request_row)
    require_request_cycle(request_row, expected_cycle)
    if request_row.status not in {"PENDING_ASN_BOOKING", DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_AWAITING_RESPONSE,
                                  "PENDING_DELIVERY_APPROVAL", "RETURNED_FOR_EDIT"}:
        raise DeliveryRequestOfferError("This Delivery Request can no longer be cancelled here. Use the current downstream workflow.")
    existing_header = db.session.execute(
        select(OperationsBookingHeader)
        .where(OperationsBookingHeader.source_delivery_request_id == int(request_row.id))
        .with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if existing_header is not None and current_bookings(request_row):
        raise DeliveryRequestOfferError(
            f"This request already created Booking {existing_header.booking_ref}. Use Delivery Schedule cancellation instead."
        )

    now = utcnow()
    offer_id = db.session.execute(
        select(DeliveryRequestOffer.id)
        .where(DeliveryRequestOffer.delivery_request_id == int(request_row.id), DeliveryRequestOffer.workflow_cycle == request_row.workflow_cycle)
        .with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if request_row.status == DELIVERY_REQUEST_AWAITING_RESPONSE:
        if offer_id is None:
            raise DeliveryRequestOfferError("Warehouse proposal is missing for this awaiting-response request.")
        offer = _offer_with_relations(int(offer_id), lock=False)
        if offer is None or offer.status != OFFER_STATUS_AWAITING_RESPONSE:
            raise DeliveryRequestOfferError("Warehouse proposal is no longer cancellable. Refresh Request Details.")
        _release_offer_holds(
            offer,
            terminal_status=OFFER_STATUS_CANCELLED,
            request_status=DELIVERY_REQUEST_CANCELLED,
            actor_id=int(actor_user.id),
        )
    else:
        # Pending Warehouse Review: there is no stock hold to release.
        request_row.status = DELIVERY_REQUEST_CANCELLED
        request_row.updated_at = now
        for request_line in request_row.lines:
            request_line.status = DELIVERY_REQUEST_CANCELLED
            request_line.updated_at = now

    if request_row.is_celiac:
        from .celiac_preparation import release_preparation
        release_preparation(request_row, actor_id=int(actor_user.id), reason=reason)
    request_row.cancelled_by_user_id = int(actor_user.id)
    request_row.cancelled_at = now
    request_row.cancellation_reason = reason
    request_row.updated_at = now
    add_audit_event(
        module="delivery_requests",
        action="delivery_request_cancelled",
        summary=f"{request_row.request_ref} was cancelled before Booking creation.",
        entity_type="delivery_request",
        entity_id=int(request_row.id),
        reference=request_row.request_ref,
        actor_id=int(actor_user.id),
        metadata={
            "cancellation_reason": reason,
            "warehouse_offer_id": int(offer_id) if offer_id else None,
            "stock_released": bool(offer_id),
            "booking_created": False,
        },
    )
    db.session.flush()
    return request_row


def _fulfill_private_offer(*, request_row: DeliveryRequest, offer: DeliveryRequestOffer, actor_id: int, now):
    """Retain accepted Private stock until source-connected physical delivery.

    Pending responses created by earlier builds enter this same two-step flow
    when accepted now. Already completed historical deliveries are not changed.
    """
    stock_offer_lines = [row for row in offer.lines if row.disposition == OFFER_LINE_STOCK_PROPOSED]
    if not stock_offer_lines:
        raise DeliveryRequestOfferError("This Warehouse response contains no stock proposal to Accept.")
    source_totals: dict[int, int] = defaultdict(int)
    for offer_line in stock_offer_lines:
        for allocation in offer_line.allocation_lines:
            source_totals[int(allocation.inventory_allocation_id)] += int(allocation.allocated_qty or 0)
    if not source_totals:
        raise DeliveryRequestOfferError("Private Warehouse response has no valid Inventory allocation to fulfil.")

    from .private_delivery import private_stock_context
    offer.requires_delivery_confirmation = True
    private_stock_context(request_row, transfer_date=offer.confirmed_delivery_to,
        lock=True, error_type=DeliveryRequestOfferError)
    offer.status = OFFER_STATUS_ACCEPTED
    offer.responded_by_user_id = int(actor_id)
    offer.responded_at = offer.updated_at = now
    request_row.status = DELIVERY_REQUEST_ACCEPTED
    request_row.updated_at = now
    accepted_ids = {int(line.delivery_request_line_id) for line in stock_offer_lines}
    for request_line in request_row.lines:
        request_line.status = DELIVERY_REQUEST_ACCEPTED if int(request_line.id) in accepted_ids else DELIVERY_REQUEST_UNABLE_TO_SUPPLY
        request_line.updated_at = now
    add_audit_event(module='delivery_requests', action='private_delivery_stock_accepted',
        summary=f'{request_row.request_ref} accepted; selected stock retained for source-connected delivery confirmation.',
        entity_type='delivery_request_offer', entity_id=int(offer.id), reference=offer.offer_ref,
        actor_id=int(actor_id), metadata={'delivery_request_id': int(request_row.id),
            'source_allocation_ids': sorted(source_totals), 'physical_qty': sum(source_totals.values()),
            'physical_stock_moved': False, 'pending_delivery': True})
    db.session.flush()
    return None


def can_respond_to_warehouse_request(actor_user, request_row) -> bool:
    """Only the original authenticated requester owns a Warehouse decision.

    First-stage request approval and independent read access are separate.
    Administrator, Supervisor and Staff privileges never substitute ownership.
    """
    from SIERRA_HEALTHCARE.app.core.security import module_permissions
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.access import visible_operations_request_lines
    if (not getattr(actor_user, "is_active", False) or getattr(actor_user, "access_status", None) != "ACTIVE"
            or not module_permissions(actor_user, "operations_delivery_request").edit):
        return False
    actor_id = int(actor_user.id)
    owner_id = int(request_row.requested_by_user_id)
    if actor_id != owner_id:
        return False
    if getattr(request_row, "is_celiac", False):
        from .celiac import can_access_celiac_request
        if not can_access_celiac_request(actor_user, request_row):
            return False
    return len(visible_operations_request_lines(actor_user, request_row)) == len(request_row.lines)


def _require_full_request_scope(actor_user, request_row):
    from SIERRA_HEALTHCARE.app.core.security import module_permissions
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.access import visible_operations_request_lines
    if (not getattr(actor_user, "is_active", False) or getattr(actor_user, "access_status", None) != "ACTIVE"
            or not module_permissions(actor_user, "operations_delivery_request").edit):
        raise DeliveryRequestOfferError("Your account is not authorized to respond to this request.")
    if getattr(request_row, "is_celiac", False):
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.celiac import can_access_celiac_request
        if not can_access_celiac_request(actor_user, request_row):
            raise DeliveryRequestOfferError("Your current Celiac Area scope does not cover this request.")
    if len(visible_operations_request_lines(actor_user, request_row)) != len(request_row.lines):
        raise DeliveryRequestOfferError("Your Sales scope no longer covers the entire proposal. Ask an authorized Admin to review it.")
    from .approval_services import request_cost_visibility_predicate
    if db.session.scalar(select(DeliveryRequest.id).where(
        DeliveryRequest.id == request_row.id, request_cost_visibility_predicate(actor_user)
    )) is None:
        raise DeliveryRequestOfferError("This request requires authorized Staff access.")

    from SIERRA_HEALTHCARE.app.modules.operations.stock_lifecycle import lifecycle
    try:lifecycle.guard_request(request_row)
    except ValueError as exc:raise DeliveryRequestOfferError(str(exc)) from exc


def respond_to_warehouse_offer(*, request_id: int, actor_user, action: str, rejection_reason: str | None = None, expected_version=None, expected_cycle=1) -> DeliveryRequestOffer:
    from .schedule_lifecycle import lock_schedule_sources
    lock_schedule_sources(request_id)
    from .locking import lock_request_po_scope
    lock_request_po_scope(request_id)
    request_row = db.session.execute(
        select(DeliveryRequest).where(DeliveryRequest.id == int(request_id)).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if request_row is None:
        raise DeliveryRequestOfferError("Delivery Request not found.")
    if not can_respond_to_warehouse_request(actor_user, request_row):
        raise PermissionError("Only the original Delivery Request requester may Accept or Reject the Warehouse response.")
    require_request_cycle(request_row, expected_cycle)
    offer_id = db.session.execute(
        select(DeliveryRequestOffer.id).where(DeliveryRequestOffer.delivery_request_id == request_row.id, DeliveryRequestOffer.workflow_cycle == request_row.workflow_cycle).with_for_update().execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if offer_id is None:
        raise DeliveryRequestOfferError("Warehouse has not sent a stock proposal for this request.")
    offer = _lock_offer_graph(int(offer_id))
    if offer is None:
        raise DeliveryRequestOfferError("Warehouse response no longer exists for this Delivery Request.")
    offer._decision_replayed = False
    _require_full_request_scope(actor_user, request_row)
    from .approval_services import assert_warehouse_approved
    try:
        assert_warehouse_approved(request_row)
    except ValueError as exc:
        raise DeliveryRequestOfferError(str(exc)) from exc
    normalized_action = str(action or "").strip().upper()
    if normalized_action not in {"ACCEPT", "REJECT"}:
        raise DeliveryRequestOfferError("Response must be Accept or Reject.")

    def committed_decision():
        # The submitted version precedes the committed decision by exactly one.
        # An older proposal revision must still conflict, even if another later
        # proposal has since reached the same terminal state.
        if expected_version is not None:
            try:
                version = int(str(expected_version))
            except (TypeError, ValueError):
                raise DeliveryRequestOfferError("Response version is required. Reload the latest response.") from None
            if version not in {int(offer.version), int(offer.version) - 1}:
                raise DeliveryRequestOfferError("This response changed in another session. Reload before continuing.", status_code=409)
        offer._decision_replayed = True
        return offer

    # Idempotent Accept: the request row lock serializes double-click/concurrent
    # responses.  Once the first Accept has committed its one canonical Booking
    # Header, a repeated Accept returns the current accepted state instead of
    # attempting a second Booking or surfacing an HTTP 500/duplicate-key error.
    if normalized_action == "ACCEPT" and (
        (offer.status == OFFER_STATUS_CONVERTED or offer.status == OFFER_STATUS_ACCEPTED)
        and request_row.status in {DELIVERY_REQUEST_ACCEPTED, DELIVERY_REQUEST_UNABLE_TO_SUPPLY, "COMPLETED"}
    ):
        if request_row.status == DELIVERY_REQUEST_UNABLE_TO_SUPPLY:
            return committed_decision()
        if request_row.request_type == REQUEST_TYPE_PRIVATE:
            return committed_decision()
        existing_header = db.session.execute(
            select(OperationsBookingHeader)
            .where(OperationsBookingHeader.source_delivery_request_id == int(request_row.id))
            .with_for_update().execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if existing_header is not None:
            return committed_decision()

    if (normalized_action == "REJECT" and offer.status == OFFER_STATUS_REJECTED
            and request_row.status == DELIVERY_REQUEST_REJECTED):
        reason = str(rejection_reason or "").strip()
        if (not reason or reason != offer.rejection_reason
                or offer.responded_by_user_id != int(actor_user.id)):
            raise DeliveryRequestOfferError("This response was already rejected with a different decision. Reload the recorded rejection.", status_code=409)
        return committed_decision()

    if expected_version is not None:
        require_offer_version(offer, expected_version)

    if offer.status != OFFER_STATUS_AWAITING_RESPONSE or request_row.status != DELIVERY_REQUEST_AWAITING_RESPONSE:
        raise DeliveryRequestOfferError("This Warehouse proposal is no longer awaiting a response.", status_code=409)
    now = utcnow()
    from .suggestions import current_suggestions
    suggestions = current_suggestions(offer)
    stock_lines = [line for line in offer.lines if line.disposition == OFFER_LINE_STOCK_PROPOSED]
    unable_only = bool(offer.lines) and not stock_lines and not suggestions and all(
        line.disposition == OFFER_LINE_UNABLE_TO_SUPPLY for line in offer.lines)
    if offer.expires_at is None and not unable_only:
        raise DeliveryRequestOfferError("This Warehouse response has no valid response deadline. Request a corrected Warehouse reply.")
    if offer.expires_at is not None and offer.expires_at <= now:
        raise DeliveryRequestOfferError("The 3-day response window has expired. Refresh Request Details.")

    if normalized_action == "ACCEPT":
        if suggestions:
            raise DeliveryRequestOfferError('Suggested alternatives have no committed stock. Request verified Warehouse stock before approval; no Booking was created.')
        if unable_only:
            # This decision acknowledges the actual inability to supply. There
            # are no Inventory sources, holds or Bookings to create or release.
            offer.status = OFFER_STATUS_ACCEPTED
            offer.responded_by_user_id = int(actor_user.id)
            offer.responded_at = now
            offer.updated_at = now
            request_row.status = DELIVERY_REQUEST_UNABLE_TO_SUPPLY
            request_row.updated_at = now
            for line in request_row.lines:
                line.status = DELIVERY_REQUEST_UNABLE_TO_SUPPLY
                line.updated_at = now
            add_audit_event(module="delivery_requests", action="requester_approved_unable_response",
                summary=f"{request_row.request_ref}: requester approved the Warehouse Unable to Supply response; no stock commitment was created.",
                entity_type="delivery_request_offer", entity_id=int(offer.id), reference=offer.offer_ref,
                actor_id=int(actor_user.id), metadata={"delivery_request_id": int(request_row.id),
                    "accepted_qty": 0, "booking_created": False, "inventory_changed": False})
        elif request_row.request_type == REQUEST_TYPE_PRIVATE:
            transfer = _fulfill_private_offer(
                request_row=request_row, offer=offer, actor_id=int(actor_user.id), now=now
            )
            add_audit_event(
                module="delivery_requests",
                action="requester_accepted_private_warehouse_response",
                summary=(f"{request_row.request_ref} accepted Warehouse proposal {offer.offer_ref}; Transfer Out {transfer.transfer_ref} fulfilled the Private request."
                    if transfer is not None else f"{request_row.request_ref} accepted Warehouse proposal {offer.offer_ref}; selected stock awaits delivery confirmation."),
                entity_type="delivery_request_offer",
                entity_id=int(offer.id),
                reference=offer.offer_ref,
                actor_id=int(actor_user.id),
                metadata={
                    "delivery_request_id": int(request_row.id),
                    "accepted_qty": int(offer.total_proposed_qty),
                    "transfer_out_id": int(transfer.id) if transfer is not None else None,
                    "transfer_ref": transfer.transfer_ref if transfer is not None else None,
                    "pending_delivery": transfer is None,
                    "booking_header_id": None,
                },
            )
        else:
            header = _convert_offer_to_booking(
                request_row=request_row, offer=offer, actor_id=int(actor_user.id), now=now
            )
            add_audit_event(
                module="delivery_requests",
                action="requester_accepted_warehouse_response",
                summary=f"{request_row.request_ref} accepted Warehouse proposal {offer.offer_ref}; Booking {header.booking_ref} was created automatically.",
                entity_type="delivery_request_offer",
                entity_id=int(offer.id),
                reference=offer.offer_ref,
                actor_id=int(actor_user.id),
                metadata={
                    "delivery_request_id": int(request_row.id),
                    "accepted_qty": int(offer.total_proposed_qty),
                    "booking_header_id": int(header.id),
                    "booking_ref": header.booking_ref,
                },
            )
    elif normalized_action == "REJECT":
        reason = str(rejection_reason or "").strip()
        if not reason:
            raise DeliveryRequestOfferError("Rejection Reason is required.")
        if len(reason) > 2000:
            raise DeliveryRequestOfferError("Rejection Reason must be 2,000 characters or fewer.")
        _release_offer_holds(
            offer,
            terminal_status=OFFER_STATUS_REJECTED,
            request_status=DELIVERY_REQUEST_REJECTED,
            actor_id=int(actor_user.id),
            reason=reason,
        )
        add_audit_event(
            module="delivery_requests",
            action="requester_rejected_warehouse_response",
            summary=f"{request_row.request_ref} rejected Warehouse proposal {offer.offer_ref}; stock hold was released.",
            entity_type="delivery_request_offer",
            entity_id=int(offer.id),
            reference=offer.offer_ref,
            actor_id=int(actor_user.id),
            metadata={"delivery_request_id": int(request_row.id), "released_qty": int(offer.total_proposed_qty), "reason": reason},
        )
    else:
        raise DeliveryRequestOfferError("Response must be Accept or Reject.")
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.revisions import record_revision
    offer.version += 1
    record_revision(offer, 'REQUESTER_APPROVED' if normalized_action == 'ACCEPT' else 'REQUESTER_REJECTED',int(actor_user.id),rejection_reason)
    db.session.flush()
    return offer


def require_request_cycle(request_row, expected_cycle):
    """An old tab cannot act on a newer response that happens to share a version."""
    if type(expected_cycle) is not int or expected_cycle != request_row.workflow_cycle:
        raise DeliveryRequestOfferError("This Delivery Request was reopened. Reload its current cycle before taking action.", status_code=409)


def require_offer_version(offer, expected_version):
    try:
        version = int(str(expected_version))
    except (TypeError, ValueError):
        raise DeliveryRequestOfferError("Response version is required. Reload the latest response.") from None
    if version != int(offer.version):
        raise DeliveryRequestOfferError("This response changed in another session. Reload before continuing.")


def request_warehouse_changes(*, request_id, actor_user, remarks, expected_version, expected_cycle=1):
    reason = str(remarks or '').strip()
    if not reason or len(reason) > 2000:
        raise DeliveryRequestOfferError("Explain the changes required (up to 2,000 characters).")
    from .schedule_lifecycle import current_bookings, lock_schedule_sources
    lock_schedule_sources(request_id)
    from .locking import lock_request_po_scope
    lock_request_po_scope(request_id)
    # Returning a persisted response releases its own holds. Recalculating a
    # new response here would wrongly compare the request with remaining stock
    # already reduced by those holds, or with a later denomination master.
    request_row = db.session.execute(select(DeliveryRequest).where(
        DeliveryRequest.id == int(request_id)
    ).with_for_update().execution_options(populate_existing=True)).scalar_one_or_none()
    if request_row is None:
        raise DeliveryRequestOfferError("Delivery Request not found.")
    _require_full_request_scope(actor_user, request_row)
    if not can_respond_to_warehouse_request(actor_user, request_row):
        raise DeliveryRequestOfferError("Only the original authenticated requester may request changes.")
    require_request_cycle(request_row, expected_cycle)
    from .approval_services import assert_warehouse_approved
    try:
        assert_warehouse_approved(request_row)
    except ValueError as exc:
        raise DeliveryRequestOfferError(str(exc)) from exc
    offer_id = db.session.execute(select(DeliveryRequestOffer.id).where(DeliveryRequestOffer.delivery_request_id==request_id, DeliveryRequestOffer.workflow_cycle==request_row.workflow_cycle)).scalar_one_or_none()
    offer = _lock_offer_graph(offer_id) if offer_id else None
    if offer is None:
        raise DeliveryRequestOfferError("Warehouse has not replied yet.")
    require_offer_version(offer, expected_version)
    if current_bookings(request_row) or offer.status not in {OFFER_STATUS_AWAITING_RESPONSE,OFFER_STATUS_UNABLE_TO_SUPPLY}:
        raise DeliveryRequestOfferError("Only an uncommitted Warehouse response can be returned for correction.")
    if offer.expires_at and offer.expires_at <= utcnow():
        raise DeliveryRequestOfferError("The 3-day response window has expired. Refresh Request Details.")
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.revisions import record_revision
    record_revision(offer,'WAREHOUSE_REPLIED',offer.created_by_user_id or actor_user.id,offer.warehouse_reply_remarks)
    _release_offer_holds(offer,terminal_status=OFFER_STATUS_CHANGES_REQUESTED,request_status=DELIVERY_REQUEST_REVISION,actor_id=actor_user.id)
    offer.expires_at = None
    offer.change_request_remarks = reason
    offer.version += 1
    record_revision(offer,'CHANGES_REQUESTED',actor_user.id,reason)
    add_audit_event(module='delivery_requests',action='warehouse_revision_requested',summary=f'Changes requested for {request_row.request_ref}.',
        entity_type='delivery_request_offer',entity_id=offer.id,actor_id=actor_user.id,reference=offer.offer_ref,
        metadata={'delivery_request_id':request_row.id,'version':offer.version,'remarks':reason})
    db.session.flush()
    return offer
