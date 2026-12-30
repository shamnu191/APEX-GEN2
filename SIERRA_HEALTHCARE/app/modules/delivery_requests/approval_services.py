"""Original-request approval; stock response approval remains a separate service.

All mutations operate on the same locked Delivery Request. Callers own commit.
No approval operation creates Inventory, holds, bookings, invoices or transfers.
"""
from hashlib import sha256
import json
import unicodedata

from sqlalchemy import and_, exists, false, or_, select, literal, union_all
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed, delivery_cost_item_predicate, delivery_cost_operations_line_predicate, item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.models import User, SalesProfile
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.delivery_requests.approval_models import DeliveryRequestApproval, DeliveryRequestApprovalEvent, ACTION_LABELS
from SIERRA_HEALTHCARE.app.modules.delivery_requests.group_rules import positive_int64
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DeliveryRequest, DeliveryRequestLine, DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_RETURNED,
    DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_REJECTED,
    REQUEST_TYPE_PO_DELIVERY, REQUEST_TYPE_PRIVATE, REQUEST_TYPE_CELIAC,
    REQUEST_MODE_ORIGINAL_ONLY, REQUEST_MODE_REPLACEMENT_ALLOWED,
    current_cycle_offer,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.services import DeliveryRequestValidationError, _normalize_requested_lines
from SIERRA_HEALTHCARE.app.modules.delivery_requests.workflow_notifications import emit_event, emit_permission_event
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine, SalesArea
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import SalesScope, scope_for_user, operations_line_scope_predicate
from SIERRA_HEALTHCARE.app.modules.operations.sales_assignment_policy import assignment_ids_for_scope, scope_allows_operations_line
from .quantity_eligibility import preparation_quantity_snapshots_by_line_ids


class ApprovalPermissionError(DeliveryRequestValidationError):
    pass


class ApprovalConflict(DeliveryRequestValidationError):
    pass


class ApprovalNotFound(DeliveryRequestValidationError):
    pass


def approval_permissions(user):
    view = module_permissions(user, 'delivery_request_approval').view
    return {'view': view,
            'approve': view and module_permissions(user, 'delivery_request_approval_approve').edit,
            'reject': view and module_permissions(user, 'delivery_request_approval_reject').edit,
            'return_for_edit': view and module_permissions(user, 'delivery_request_approval_return').edit,
            'edit': view and module_permissions(user, 'delivery_request_approval_edit').edit,
            'history': view and module_permissions(user, 'delivery_request_approval_history').view}


def request_cost_visibility_predicate(user):
    if delivery_cost_allowed(user):
        from sqlalchemy import true
        return true()
    # Deny the whole request when protected data occurs anywhere in its current
    # or append-only proposal history. A visible normal original must not expose
    # a previously proposed Delivery Cost replacement through PDF/history.
    from .models import DeliveryRequestOffer, DeliveryRequestOfferLine, DeliveryRequestOfferAllocationLine
    from .revision_models import (DeliveryOfferRevision, DeliveryOfferRevisionLine,
        DeliveryOfferRevisionAllocation, DeliveryReplacementGroup, DeliveryReplacementItem)
    from .suggestion_models import DeliveryOfferSuggestion
    from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
    protected_ids = select(Item.id).where(delivery_cost_item_predicate())
    original = select(DeliveryRequestLine.id).outerjoin(OperationsOrderLine,
        OperationsOrderLine.id == DeliveryRequestLine.operations_entry_id).where(
        DeliveryRequestLine.delivery_request_id == DeliveryRequest.id,
        or_(DeliveryRequestLine.item_id.in_(protected_ids), delivery_cost_operations_line_predicate()))
    offered = select(DeliveryRequestOfferLine.id).join(DeliveryRequestOffer,
        DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id).where(
        DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id,
        DeliveryRequestOfferLine.actual_item_id.in_(protected_ids))
    allocated = select(DeliveryRequestOfferAllocationLine.id).join(DeliveryRequestOfferLine,
        DeliveryRequestOfferLine.id == DeliveryRequestOfferAllocationLine.offer_line_id).join(
        DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id).join(
        InventoryReceipt, InventoryReceipt.id == DeliveryRequestOfferAllocationLine.inventory_receipt_id).where(
        DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id, InventoryReceipt.item_id.in_(protected_ids))
    historical = select(DeliveryOfferRevisionAllocation.id).join(DeliveryOfferRevisionLine,
        DeliveryOfferRevisionLine.id == DeliveryOfferRevisionAllocation.revision_line_id).join(
        DeliveryOfferRevision, DeliveryOfferRevision.id == DeliveryOfferRevisionLine.revision_id).join(
        DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryOfferRevision.offer_id).join(
        InventoryReceipt, InventoryReceipt.id == DeliveryOfferRevisionAllocation.inventory_receipt_id).where(
        DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id,
        or_(DeliveryOfferRevisionAllocation.item_id.in_(protected_ids), InventoryReceipt.item_id.in_(protected_ids)))
    grouped = select(DeliveryReplacementItem.id).join(DeliveryReplacementGroup,
        DeliveryReplacementGroup.id == DeliveryReplacementItem.group_id).join(
        DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryReplacementGroup.offer_id).where(
        DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id, DeliveryReplacementItem.item_id.in_(protected_ids))
    suggested = select(DeliveryOfferSuggestion.id).join(DeliveryRequestOffer,
        DeliveryRequestOffer.id == DeliveryOfferSuggestion.offer_id).where(
        DeliveryRequestOffer.delivery_request_id == DeliveryRequest.id,
        or_(DeliveryOfferSuggestion.original_item_id.in_(protected_ids), DeliveryOfferSuggestion.replacement_item_id.in_(protected_ids)))
    return and_(*(~exists(stmt.correlate(DeliveryRequest)) for stmt in
                  (original, offered, allocated, historical, grouped, suggested)))


def full_request_scope_predicate(user):
    """Whole-record approval scope, never an authorized subset of a mixed DRQ."""
    return _full_request_scope_for_identity(user, scope_for_user(user))


def _full_request_scope_for_identity(user, scope):
    """Resolve the same canonical Sales identity once per scoped operation."""
    if not scope.restricted:
        return request_cost_visibility_predicate(user)
    if scope.account_type == 'SALES_DISABLED':
        return false()
    from .celiac import celiac_line_predicate
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import operations_cost_visibility_predicate
    owner_ids = assignment_ids_for_scope(scope)
    predicate = OperationsOrderLine.salesman_user_id == scope.user_id if scope.sales_role == 'SALESMAN' else or_(
        OperationsOrderLine.salesman_user_id.in_(owner_ids), and_(OperationsOrderLine.salesman_user_id.is_(None),
            OperationsOrderLine.supervisor_user_id == scope.user_id))
    predicate = and_(predicate, operations_cost_visibility_predicate(user))
    forbidden = select(DeliveryRequestLine.id).outerjoin(
        OperationsOrderLine, OperationsOrderLine.id == DeliveryRequestLine.operations_entry_id
    ).where(DeliveryRequestLine.delivery_request_id == DeliveryRequest.id,
            or_(OperationsOrderLine.id.is_(None), predicate.is_not(True)))
    ordinary = and_(DeliveryRequest.request_type == REQUEST_TYPE_PO_DELIVERY,
                    DeliveryRequest.lines.any(), ~exists(forbidden.correlate(DeliveryRequest)))
    private = and_(DeliveryRequest.request_type == REQUEST_TYPE_PRIVATE, DeliveryRequest.requested_by_user_id.in_(owner_ids))
    celiac_area = select(OperationsOrderLine.id).where(OperationsOrderLine.area_id == DeliveryRequest.celiac_area_id,
        OperationsOrderLine.is_active.is_(True), celiac_line_predicate(), predicate).correlate(DeliveryRequest)
    celiac_forbidden = select(DeliveryRequestLine.id).outerjoin(OperationsOrderLine,
        OperationsOrderLine.id == DeliveryRequestLine.operations_entry_id).where(
        DeliveryRequestLine.delivery_request_id == DeliveryRequest.id,
        or_(OperationsOrderLine.id.is_(None), predicate.is_not(True), OperationsOrderLine.is_active.is_(False)))
    celiac = and_(DeliveryRequest.request_type == REQUEST_TYPE_CELIAC, DeliveryRequest.requested_by_user_id.in_(owner_ids),
        exists(celiac_area), ~exists(celiac_forbidden.correlate(DeliveryRequest)))
    return and_(request_cost_visibility_predicate(user), or_(ordinary, private, celiac))


def _scoped_recipient_ids(candidate_ids, row, *, ready_only=False):
    """Batch recipient scope; no per-recipient request/profile/report lookup."""
    candidate_ids = sorted({int(value) for value in candidate_ids})
    if not candidate_ids:
        return []
    stmt = select(User).where(User.id.in_(candidate_ids), User.is_active.is_(True),
        User.access_status == 'ACTIVE').options(selectinload(User.sales_profile)).order_by(User.id)
    if ready_only:
        stmt = stmt.where(User.must_change_password.is_(False))
    users = list(db.session.scalars(stmt))
    recipients = [user.id for user in users if delivery_cost_allowed(user)]
    sales = [user for user in users if not delivery_cost_allowed(user) and user.sales_profile is not None
             and user.sales_profile.active and user.sales_profile.enabled]
    supervisor_ids = [user.id for user in sales if user.sales_profile.sales_role == 'SUPERVISOR']
    reports = {}
    if supervisor_ids:
        for user_id, supervisor_id in db.session.execute(select(SalesProfile.user_id, SalesProfile.supervisor_user_id).where(
                SalesProfile.sales_role == 'SALESMAN', SalesProfile.supervisor_user_id.in_(supervisor_ids))):
            reports.setdefault(supervisor_id, []).append(user_id)
    for start in range(0, len(sales), 100):
        checks = []
        for user in sales[start:start + 100]:
            scope = SalesScope('SALES', user.sales_profile.sales_role, user.id, tuple(reports.get(user.id, ())))
            checks.append(select(literal(user.id)).where(exists(select(DeliveryRequest.id).where(
                DeliveryRequest.id == row.id, _full_request_scope_for_identity(user, scope)))))
        if checks:
            recipients.extend(db.session.scalars(union_all(*checks)))
    return sorted(recipients)


def has_full_request_scope(user, request_row):
    return db.session.scalar(select(DeliveryRequest.id).where(
        DeliveryRequest.id == request_row.id, full_request_scope_predicate(user))) is not None


def warehouse_approved_predicate():
    return and_(DeliveryRequest.status.notin_((DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_RETURNED)),
        or_(DeliveryRequest.approval_required.is_(False), exists(select(DeliveryRequestApproval.id).where(
            DeliveryRequestApproval.delivery_request_id == DeliveryRequest.id,
            DeliveryRequestApproval.status == 'APPROVED')).correlate(DeliveryRequest)))


def assert_warehouse_approved(request_row):
    """Require approval unless historically exempt or routed through original ASN intake."""
    if request_row.status in (DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_RETURNED):
        raise DeliveryRequestValidationError('This Delivery Request must be approved before Warehouse processing.')
    if request_row.approval_required is False:
        return
    approved = db.session.scalar(select(DeliveryRequestApproval.id).where(
        DeliveryRequestApproval.delivery_request_id == request_row.id, DeliveryRequestApproval.status == 'APPROVED'))
    if approved is None:
        raise DeliveryRequestValidationError('Original Delivery Request approval is required before Warehouse processing.')


def _positive(value, label):
    try:
        return positive_int64(value, label)
    except ValueError as exc:
        raise DeliveryRequestValidationError(str(exc)) from exc


def _remarks(value, *, required=False, label='Remarks'):
    text = str(value or '').strip()
    if required and not text:
        raise DeliveryRequestValidationError(label + ' are required.')
    if len(text) > 2000:
        raise DeliveryRequestValidationError(label + ' must be 2,000 characters or fewer.')
    return text or None


def request_snapshot(row):
    """Exact canonical request values for freshness and existing central audit."""
    snapshot = {'request_id': str(row.id), 'request_ref': row.request_ref,
            'requester_id': str(row.requested_by_user_id), 'request_type': row.request_type,
            'request_mode': row.request_mode, 'operations_order_id': str(row.operations_order_id) if row.operations_order_id else None,
            'source_order_id': str(row.source_order_id) if row.source_order_id else None,
            'area_id': str(row.celiac_area_id) if row.celiac_area_id else None,
            'hospital_name': row.hospital_name, 'number_of_meals': str(row.number_of_meals) if row.number_of_meals is not None else None,
            'replacement_allowed': row.replacement_allowed, 'remarks': row.remarks,
            'lines': [{'id': str(line.id), 'operations_entry_id': str(line.operations_entry_id) if line.operations_entry_id else None,
                       'source_order_line_id': str(line.source_order_line_id) if line.source_order_line_id else None,
                       'item_id': str(line.item_id), 'requested_qty': str(line.requested_qty)}
                      for line in sorted(row.lines, key=lambda line: line.id)]}
    # Preserve historical fingerprints for unrelated requests and unresolved
    # legacy Celiac rows. Every new explicit box choice becomes audit evidence.
    if getattr(row, 'delivery_location', None):
        snapshot['delivery_location'] = row.delivery_location
    if row.is_celiac and getattr(row, 'number_of_breads', None) is not None:
        snapshot['number_of_breads'] = str(row.number_of_breads)
    if row.is_celiac and getattr(row, 'celiac_calculation_snapshot', None) is not None:
        from copy import deepcopy
        snapshot['celiac_calculation_snapshot'] = deepcopy(row.celiac_calculation_snapshot)
    if row.is_celiac and getattr(row, 'box_size', None):
        snapshot['box_size'] = row.box_size
        for item, line in zip(snapshot['lines'], sorted(row.lines, key=lambda line: line.id)):
            if getattr(line, 'celiac_denomination_id', None) is not None:
                item.update(celiac_denomination_id=str(line.celiac_denomination_id),
                    celiac_denomination=format(line.celiac_denomination, ".6f"),
                    celiac_denomination_version=line.celiac_denomination_version,
                    celiac_uom=line.celiac_uom)
            if getattr(line, 'celiac_item_category', None) is not None:
                item.update(celiac_item_category=line.celiac_item_category,
                    celiac_number_of_breads=str(line.celiac_number_of_breads),
                    celiac_number_of_meals=str(line.celiac_number_of_meals))
    if getattr(row, 'requested_delivery_mode', None) is not None:
        snapshot['requested_delivery'] = {
            'mode': row.requested_delivery_mode,
            'from': row.requested_delivery_from.isoformat(),
            'to': row.requested_delivery_to.isoformat(),
        }
    if int(getattr(row, 'workflow_cycle', 1) or 1) > 1:
        snapshot['workflow_cycle'] = int(row.workflow_cycle)
    return snapshot


def request_fingerprint(row):
    return sha256(json.dumps(request_snapshot(row), sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')).hexdigest()


def _event(row, approval, *, action, actor, remarks=None, previous_status=None, before=None):
    summary = f'{row.request_ref}: {ACTION_LABELS[action]}.'
    audit = add_audit_event(module='delivery_request_approval', action='drq_approval_' + action.lower(),
        summary=summary, entity_type='delivery_request', entity_id=row.id, reference=row.request_ref, actor_id=actor.id,
        metadata={'approval_id': str(approval.id), 'approval_version': str(approval.version),
                  'from_status': previous_status, 'to_status': approval.status, 'remarks': remarks,
                  'before': before, 'after': request_snapshot(row), 'stock_committed': False})
    db.session.flush()
    db.session.add(DeliveryRequestApprovalEvent(approval_id=approval.id, version=approval.version, action=action,
        from_status=previous_status, to_status=approval.status, actor_id=actor.id, audit_event_id=audit.id,
        remarks=remarks, summary=summary))
    db.session.flush()


def _notify_approvers(row, approval):
    # The central recipient resolver retains active-account/page permissions;
    # whole-request scope is checked before any request reference is disclosed.
    from SIERRA_HEALTHCARE.app.modules.notifications.services import eligible_user_ids_for_permission
    viewers = set(eligible_user_ids_for_permission('delivery_request_approval', capability='view'))
    actors = set()
    for key in ('approve', 'reject', 'return', 'edit'):
        actors.update(eligible_user_ids_for_permission('delivery_request_approval_' + key, capability='edit'))
    recipients = _scoped_recipient_ids(viewers & actors, row)
    emit_event(event_code='DELIVERY_REQUEST_FIRST_APPROVAL', user_ids=recipients,
        permission_key='delivery_request_approval', capability='view', actor_user_id=row.requested_by_user_id,
        message=f'{row.request_ref} requires original Delivery Request approval.',
        source_type='DELIVERY_REQUEST', source_id=row.id, target_action='DELIVERY_FIRST_APPROVAL',
        event_key=f'drq-first-approval:{row.id}:{approval.version}', reference=row.request_ref)


def submit_new_request_for_approval(row, *, actor_user):
    """Creation hook; all three intake services call this before their commit."""
    if row.approval is not None:
        raise ApprovalConflict('This Delivery Request already has an approval submission.')
    row.approval_required = True
    row.status = DELIVERY_REQUEST_PENDING_APPROVAL
    for line in row.lines:
        line.status = DELIVERY_REQUEST_PENDING_APPROVAL
    db.session.flush()
    approval = DeliveryRequestApproval(delivery_request=row, status='PENDING', version=1,
        request_fingerprint=request_fingerprint(row), submitted_by_user_id=actor_user.id)
    db.session.add(approval)
    db.session.flush()
    _event(row, approval, action='SUBMITTED', actor=actor_user)
    _notify_approvers(row, approval)
    return approval


def approval_load_options():
    return (joinedload(DeliveryRequest.asn_task),
            selectinload(DeliveryRequest.approval).joinedload(DeliveryRequestApproval.reviewed_by),
            selectinload(DeliveryRequest.approval).joinedload(DeliveryRequestApproval.submitted_by),
            selectinload(DeliveryRequest.requested_by), selectinload(DeliveryRequest.celiac_area),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.item),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.order),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.po_type),
            selectinload(DeliveryRequest.lines).joinedload(DeliveryRequestLine.operations_entry).joinedload(OperationsOrderLine.sales_area),
            selectinload(DeliveryRequest.offer), selectinload(DeliveryRequest.booking_header))


def get_approval_request(request_id, *, user, lock=False):
    stmt = select(DeliveryRequest).where(DeliveryRequest.id == _positive(request_id, 'Delivery Request'),
        DeliveryRequest.approval_required.is_(True), full_request_scope_predicate(user)).options(*approval_load_options())
    if lock:
        from .schedule_lifecycle import lock_schedule_sources
        lock_schedule_sources(_positive(request_id, 'Delivery Request'))
        from .locking import lock_request_po_scope
        lock_request_po_scope(_positive(request_id, 'Delivery Request'))
        stmt = stmt.with_for_update(of=DeliveryRequest).execution_options(populate_existing=True)
    row = db.session.scalar(stmt)
    if row is None or row.approval is None:
        raise ApprovalNotFound('Delivery Request approval was not found within your authorized scope.')
    if lock:
        approval = db.session.scalar(select(DeliveryRequestApproval).where(DeliveryRequestApproval.delivery_request_id == row.id)
            .with_for_update().execution_options(populate_existing=True))
        row.approval = approval
    return row


def approval_information(row):
    """Saved, scoped decision data without invoice/stock reconciliation.

    The approval loader has already authorized the complete request and loaded
    its selected lines and their PO headers. First approval does not need a
    Warehouse stock comparison or unrelated lines from those POs.
    """
    from .delivery_timing import requested_delivery_payload
    from .presentation import canonical_po_references, destination_context, recorded_replacement_choice
    references = canonical_po_references(row)
    types = list(dict.fromkeys(str(line.operations_entry.po_type.name if line.operations_entry.po_type
        else line.operations_entry.type or '').strip() for line in row.lines if line.operations_entry is not None))
    replacement = recorded_replacement_choice(row)
    return {'id': str(row.id), 'request_ref': row.request_ref, 'request_type_label': row.request_type_label,
        'po_number': ' · '.join(value['number'] + (' - ' + row.celiac_internal_po if row.celiac_internal_po else '')
                                for value in references) or
            ('Pending Warehouse selection' if row.is_celiac else 'Not Recorded'),
        'po_type': ' · '.join(value for value in types if value) or 'Not Recorded',
        **destination_context(row), 'requested_delivery': requested_delivery_payload(row),
        'replacement_label': 'Yes' if replacement is True else 'No' if replacement is False else 'Not Recorded',
        'replacement_state': 'yes' if replacement is True else 'no' if replacement is False else 'unknown'}


def _fresh(row, version):
    expected = _positive(version, 'Approval Version')
    if row.approval.version != expected:
        raise ApprovalConflict('This request or decision changed after you opened it. Reload and review the latest version.')
    if row.approval.request_fingerprint != request_fingerprint(row):
        raise ApprovalConflict('The original request changed outside this approval version. Reload and have an authorized editor review it before approval.')
    return expected


def _require_uncommitted(row):
    from .schedule_lifecycle import current_bookings
    if current_cycle_offer(row) is not None or (row.booking_header is not None and current_bookings(row)):
        raise ApprovalConflict('The request already has Warehouse response or fulfillment history and cannot be edited in first approval.')


def requester_edit_allowed(user, row):
    if int(row.requested_by_user_id) != int(user.id) or row.approval is None:
        return False
    permitted = module_permissions(user, 'operations_order_tracking').view and (
        module_permissions(user, 'operations_delivery_request').edit or module_permissions(user, 'operations_order_tracking').edit)
    from .schedule_lifecycle import current_bookings
    return bool(permitted and row.status == DELIVERY_REQUEST_RETURNED and row.approval.status == 'RETURNED'
                and current_cycle_offer(row) is None and not current_bookings(row) and has_full_request_scope(user, row))


def _native_asn(row):
    task = row.asn_task
    return task is not None and task.cycle == row.workflow_cycle and task.source == 'REQUEST'


def _validate_po_values(row, actor, *, selected_po, requested, mode):
    asn = _native_asn(row)
    if asn and mode != REQUEST_MODE_ORIGINAL_ONLY:
        raise DeliveryRequestValidationError('ASN requests only allow original items.')
    if not selected_po or mode not in (REQUEST_MODE_ORIGINAL_ONLY, REQUEST_MODE_REPLACEMENT_ALLOWED):
        raise DeliveryRequestValidationError('Select a valid PO Number and Original Only or Replacement Allowed mode.')
    if len(requested) > 300:
        raise DeliveryRequestValidationError('A request may contain at most 300 PO lines.')
    lines = list(db.session.scalars(select(OperationsOrderLine).where(OperationsOrderLine.id.in_(sorted(requested)),
        OperationsOrderLine.is_active.is_(True)).order_by(OperationsOrderLine.id).options(
        selectinload(OperationsOrderLine.item), selectinload(OperationsOrderLine.order), selectinload(OperationsOrderLine.po_type))
        .with_for_update(of=OperationsOrderLine).execution_options(populate_existing=True)))
    if {line.id for line in lines} != set(requested):
        raise DeliveryRequestValidationError('One or more selected Sales PO lines are missing or inactive.')
    from .services import require_no_active_requests
    from SIERRA_HEALTHCARE.app.modules.operations.closure import require_open_lines
    require_open_lines(lines, DeliveryRequestValidationError)
    require_no_active_requests(lines, exclude_request_id=row.id)
    from .celiac import celiac_line_predicate
    if db.session.scalar(select(OperationsOrderLine.id).where(
        OperationsOrderLine.operations_order_id.in_({line.operations_order_id for line in lines}),
        OperationsOrderLine.is_active.is_(True), celiac_line_predicate()).limit(1)) is not None:
        raise DeliveryRequestValidationError('Celiac POs must use the Celiac request workflow.')
    quantities = preparation_quantity_snapshots_by_line_ids(sorted(requested))
    from .reopening_connections import reopening_invoice_credit
    restored_invoice_credit = reopening_invoice_credit(row)
    credit_by_entry = {line.operations_entry_id: restored_invoice_credit.get(int(line.id), 0) for line in row.lines}
    owner_scope, actor_scope = scope_for_user(row.requested_by), scope_for_user(actor)
    original_items = {line.operations_entry_id: line.item_id for line in row.lines} if asn else {}
    for line in lines:
        if not scope_allows_operations_line(owner_scope, line) or not scope_allows_operations_line(actor_scope, line):
            raise ApprovalPermissionError('A selected PO line is outside the requester or approver scope.')
        expected_po = selected_po.get(line.id) if asn else selected_po
        if asn and line.item_id != original_items.get(line.id):
            raise ApprovalConflict('An original item has changed. Submit a new ASN request for the corrected PO.')
        if asn and line.line_type != 'NORMAL':
            raise DeliveryRequestValidationError('Choose a regular Sales PO line.')
        if line.order is None or not expected_po or str(line.order.external_po_number or '').strip() != expected_po:
            raise DeliveryRequestValidationError('Every requested line must belong to the selected PO Number.')
        if line.item is None or not line.item.is_active:
            raise DeliveryRequestValidationError('Every requested line requires an active canonical Item.')
        remaining = max(0, int(quantities[line.id].bookable_qty)) if line.id in quantities else 0
        remaining += credit_by_entry.get(line.id, 0)
        if requested[line.id] > remaining:
            raise DeliveryRequestValidationError(f'PO Line {line.line_number}: Required Quantity exceeds current Remaining Quantity ({remaining:,}).')
    return lines


def _validate_private_values(row, actor, items):
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        raise DeliveryRequestValidationError('Select between 1 and 100 active Items.')
    wanted = {}
    for item in items:
        if not isinstance(item, dict) or set(item) - {'item_id', 'requested_qty'}:
            raise DeliveryRequestValidationError('Use only Item and Requested Quantity for Private / Cash lines.')
        item_id = _positive(item.get('item_id'), 'Item')
        if item_id in wanted:
            raise DeliveryRequestValidationError('Select each Item only once.')
        wanted[item_id] = _positive(item.get('requested_qty'), 'Requested Quantity')
    selected = list(db.session.scalars(select(Item).where(Item.id.in_(sorted(wanted)), Item.is_active.is_(True),
        item_cost_visibility_predicate(row.requested_by), item_cost_visibility_predicate(actor))
        .order_by(Item.id).with_for_update(of=Item)))
    if {item.id for item in selected} != set(wanted):
        raise ApprovalPermissionError('One or more Items are inactive or outside the authorized Item scope.')
    return wanted, selected


def _validate_celiac_values(row, actor, values, *, validate_lines=True):
    from .celiac import authorized_area_statement
    from SIERRA_HEALTHCARE.app.modules.celiac_denominations.rules import box_type
    try:
        selected_box = values.get('box_size')
        if not (selected_box in (None, '') and row.box_size is None and row.celiac_calculation_snapshot is None):
            selected_box = box_type(selected_box)
        else:
            selected_box = None
    except ValueError as exc:
        raise DeliveryRequestValidationError(str(exc)) from exc
    area_id = _positive(values.get('area_id'), 'Area')
    from .celiac_snapshots import request_counts, snapshot_errors
    breads, meals = request_counts(values.get('number_of_breads'), values.get('number_of_meals'),
        legacy=row.number_of_breads is None and row.celiac_calculation_snapshot is None)
    hospital = unicodedata.normalize('NFC', str(values.get('hospital_name') or '').strip())
    if not hospital or len(hospital) > 300 or any(unicodedata.category(c) in {'Cc', 'Cs'} for c in hospital):
        raise DeliveryRequestValidationError('Hospital Name is required, up to 300 characters without control characters.')
    if row.celiac_hospital_id and (hospital != row.hospital_name or area_id != row.celiac_area_id):
        raise DeliveryRequestValidationError('The submitted hospital and area belong to the selected Sales PO and cannot be changed here.')
    allowed = values.get('replacement_allowed')
    if allowed not in ('yes', 'no'):
        raise DeliveryRequestValidationError('Choose Yes or No for Replacement Allowed.')
    for user in (row.requested_by, actor):
        if db.session.scalar(authorized_area_statement(user).where(SalesArea.id == area_id)) is None:
            raise ApprovalPermissionError('This Celiac Area is outside the requester or approver scope.')
    if validate_lines:
        problems = snapshot_errors(row)
        if row.lines or row.operations_order_id:
            from .celiac import celiac_request_validation
            validation = celiac_request_validation(row, actor_user=actor, lock=True)
            problems.extend(value['error'] for value in validation.values() if value['error'])
            from .request_quantities import response_requested_quantity
            from .reopening_connections import reopening_invoice_credit
            credits = reopening_invoice_credit(row)
            for line in row.lines:
                remaining = int(validation[str(line.id)]['remaining_eligible_qty']) + credits.get(line.id, 0)
                wanted = response_requested_quantity(line)
                if wanted > remaining:
                    problems.append(f"{line.item.item_name}: {remaining:,} available, {wanted:,} requested.")
        if problems:
            raise DeliveryRequestValidationError(' '.join(dict.fromkeys(problems)))
    return area_id, breads, meals, hospital, allowed == 'yes', selected_box



def validate_original_request(row, actor):
    if not row.requested_by or not row.requested_by.is_active or row.requested_by.access_status != 'ACTIVE':
        raise DeliveryRequestValidationError('The original requester no longer has active ERP access.')
    if row.celiac_note_id:
        from ..celiac_notes.intake import validate
        validate(row,lock=True,strict=True)
    elif row.is_celiac:
        _validate_celiac_values(row, actor, {'area_id': row.celiac_area_id, 'number_of_breads': row.number_of_breads, 'number_of_meals': row.number_of_meals,
            'hospital_name': row.hospital_name, 'replacement_allowed': 'yes' if row.replacement_allowed else 'no', 'box_size': row.box_size})
    elif row.is_private:
        _validate_private_values(row, actor, [{'item_id': line.item_id, 'requested_qty': line.requested_qty} for line in row.lines])
    else:
        numbers = row.po_references
        if _native_asn(row):
            from .asn_intake import require_future
            require_future(dict(from_date=row.requested_delivery_from, to_date=row.requested_delivery_to))
            numbers = [{line.operations_entry_id: str(line.operations_entry.order.external_po_number or '').strip()
                        for line in row.lines if line.operations_entry and line.operations_entry.order}]
        if len(numbers) != 1:
            raise DeliveryRequestValidationError('The original request must identify one actual Sales PO.')
        from .request_quantities import response_requested_quantity
        requested = {line.operations_entry_id: response_requested_quantity(line) for line in row.lines if line.operations_entry_id}
        if not requested or len(requested) != len(row.lines):
            raise DeliveryRequestValidationError('Every request line requires its canonical Sales PO lineage.')
        entries = _validate_po_values(row, actor, selected_po=numbers[0], requested=requested, mode=row.request_mode)
        identities = {line.id: line.item_id for line in entries}
        if any(line.item_id != identities[line.operations_entry_id] for line in row.lines):
            raise ApprovalConflict('An Item/PO-line identity changed; edit and review the original request before approval.')


def decide_request_approval(*, request_id, actor_user, expected_version, action, remarks=None):
    action = str(action or '').upper()
    permission = {'APPROVE': 'approve', 'REJECT': 'reject', 'RETURN': 'return_for_edit'}.get(action)
    if permission is None:
        raise DeliveryRequestValidationError('Choose Approve, Reject or Send Back for Edit.')
    if not approval_permissions(actor_user)[permission]:
        raise ApprovalPermissionError('Your account is not authorized for this approval action.')
    reason = _remarks(remarks, required=action in ('REJECT', 'RETURN'))
    row = get_approval_request(request_id, user=actor_user, lock=True)
    target = {'APPROVE': 'APPROVED', 'REJECT': 'REJECTED', 'RETURN': 'RETURNED'}[action]
    expected = _positive(expected_version, 'Approval Version')
    approval = row.approval
    # A retry of the same committed decision is read-only, without another event.
    if (approval.version == expected + 1 and approval.status == target and approval.reviewed_by_user_id == actor_user.id
            and approval.remarks == reason and approval.request_fingerprint == request_fingerprint(row)):
        return row
    _fresh(row, expected)
    _require_uncommitted(row)
    if approval.status != 'PENDING' or row.status != DELIVERY_REQUEST_PENDING_APPROVAL:
        raise ApprovalConflict('Only a currently pending original request can receive this decision.')
    if action == 'APPROVE':
        validate_original_request(row, actor_user)
    before = request_snapshot(row)
    approval.status = target
    approval.version += 1
    approval.reviewed_by_user_id = actor_user.id
    approval.reviewed_at = utcnow()
    approval.remarks = reason
    routed = False
    if action == 'APPROVE' and _native_asn(row):
        from .coordinator import route_approved
        routed = route_approved(row, actor_user)
        if not routed:
            raise ApprovalConflict('ASN routing failed. Review the current request before approving.')
    else:
        row.status = {'APPROVE': DELIVERY_REQUEST_PENDING_WAREHOUSE, 'REJECT': DELIVERY_REQUEST_REJECTED,
                      'RETURN': DELIVERY_REQUEST_RETURNED}[action]
    for line in row.lines:
        line.status = row.status
    _event(row, approval, action=target, actor=actor_user, remarks=reason, previous_status='PENDING', before=before)
    if routed:
        return row
    if action == 'APPROVE':
        from SIERRA_HEALTHCARE.app.modules.notifications.services import eligible_user_ids_for_permission
        # Notifications can render canonical request details; apply the same
        # backend visibility as the Warehouse query before resolving recipients.
        recipients = _scoped_recipient_ids(eligible_user_ids_for_permission('warehouse_delivery_requests', capability='edit'), row)
        emit_event(event_code='DELIVERY_REQUEST_FIRST_APPROVED', user_ids=recipients, permission_key='warehouse_delivery_requests', capability='edit',
            message=(f'{row.request_ref} was approved for Warehouse review. Celiac Holding stock remains in its original locations until the original requester accepts the Warehouse response.' if row.is_celiac else f'{row.request_ref} was approved for Warehouse review. An exact original-item response is accepted automatically; any deviation requires the original requester’s decision.'),
            source_type='DELIVERY_REQUEST', source_id=row.id, target_action='DELIVERY_WAREHOUSE_REVIEW',
            event_key=f'drq-first-approved:{row.id}:{approval.version}', reference=row.request_ref, actor_user_id=actor_user.id)
    else:
        emit_event(event_code='DELIVERY_REQUEST_FIRST_' + target, user_ids=(row.requested_by_user_id,),
            message=f'{row.request_ref}: {ACTION_LABELS[target]}. {reason}', source_type='DELIVERY_REQUEST', source_id=row.id,
            target_action='DELIVERY_REQUESTER_EDIT' if action == 'RETURN' else 'DELIVERY_REQUESTER_REVIEW',
            event_key=f'drq-first-{target.lower()}:{row.id}:{approval.version}', reference=row.request_ref, actor_user_id=actor_user.id)
    return row


def edit_original_request(*, request_id, actor_user, expected_version, payload, requester=False, asn_only=False):
    if not isinstance(payload, dict):
        raise DeliveryRequestValidationError('Submit valid request fields.')
    if not requester and not approval_permissions(actor_user)['edit']:
        raise ApprovalPermissionError('Edit Request permission is required.')
    from .schedule_lifecycle import lock_schedule_sources
    lock_schedule_sources(_positive(request_id, 'Delivery Request'))
    if isinstance(payload.get('lines'), dict):
        from .locking import lock_request_po_scope
        lock_request_po_scope(request_id, extra_line_ids=_normalize_requested_lines(payload['lines']))
    row = get_approval_request(request_id, user=actor_user, lock=True)
    if requester and not requester_edit_allowed(actor_user, row):
        raise ApprovalPermissionError('Only the original requester may edit this returned request.')
    if asn_only and not (row.is_po_delivery and _native_asn(row)):
        raise ApprovalConflict('Only an original ASN request can be corrected during resubmission.')
    _fresh(row, expected_version)
    _require_uncommitted(row)
    if row.approval.status not in ('PENDING', 'RETURNED') or row.status not in (DELIVERY_REQUEST_PENDING_APPROVAL, DELIVERY_REQUEST_RETURNED):
        raise ApprovalConflict('Only a pending or returned original request can be edited.')
    allowed = {'version', 'edit_reason', 'remarks', 'requested_delivery', 'delivery_location'} | ({'po_number', 'request_mode', 'lines'} if row.is_po_delivery
        else {'items', 'replacement_allowed'} if row.is_private else {'area_id', 'hospital_name', 'number_of_breads', 'number_of_meals', 'replacement_allowed', 'box_size', 'celiac_calculation_confirmation'})
    if row.celiac_note_id:
        allowed={'version','edit_reason','remarks','requested_delivery','delivery_location','replacement_allowed','lines'}
    if row.is_po_delivery and _native_asn(row):
        allowed = {'version', 'edit_reason', 'remarks', 'requested_delivery', 'lines'}
    if set(payload) - allowed:
        raise DeliveryRequestValidationError('Only permitted original-request fields may be edited.')
    reason = _remarks(payload.get('edit_reason'), required=not requester, label='Edit remarks')
    clean_remarks = _remarks(payload.get('remarks'))
    before = request_snapshot(row)
    from .models import DeliveryRequestOffer
    has_response_history = bool(row.workflow_cycle > 1 and db.session.scalar(select(DeliveryRequestOffer.id)
        .where(DeliveryRequestOffer.delivery_request_id == row.id).limit(1)) is not None)
    if 'delivery_location' in payload:
        from .presentation import clean_delivery_location
        try:
            row.delivery_location = clean_delivery_location(payload['delivery_location'])
        except ValueError as exc:
            raise DeliveryRequestValidationError(str(exc)) from exc
    if 'requested_delivery' in payload:
        from .delivery_timing import parse_delivery_window, apply_requested_delivery
        try:
            timing = parse_delivery_window(payload['requested_delivery'])
        except ValueError as exc:
            raise DeliveryRequestValidationError(str(exc)) from exc
        apply_requested_delivery(row, timing)
    if row.is_po_delivery:
        wanted = _normalize_requested_lines(payload.get('lines'))
        if has_response_history and set(wanted) != {line.operations_entry_id for line in row.lines}:
            raise DeliveryRequestValidationError('Earlier response history requires retaining the same request-line identities. Existing line quantities and permitted request fields can still be corrected.')
        mode = str(payload.get('request_mode') or '').upper()
        selected_po = str(payload.get('po_number') or '').strip()
        if _native_asn(row):
            from .asn_intake import require_future
            require_future(dict(from_date=row.requested_delivery_from, to_date=row.requested_delivery_to))
            mode = REQUEST_MODE_ORIGINAL_ONLY
            selected_po = {line.operations_entry_id: str(line.operations_entry.order.external_po_number or '').strip()
                           for line in row.lines if line.operations_entry and line.operations_entry.order}
            if not set(wanted).issubset(selected_po):
                raise DeliveryRequestValidationError('Only the original ASN request lines can be corrected.')
        from .request_quantities import prior_delivered_quantities
        delivered = prior_delivered_quantities(row)
        delivered_by_entry = {line.operations_entry_id: delivered.get(int(line.id), 0) for line in row.lines}
        if any(quantity < delivered_by_entry.get(identity, 0) for identity, quantity in wanted.items()):
            raise DeliveryRequestValidationError('Requested Quantity cannot be reduced below its completed original delivery coverage.')
        eligible_wanted = {identity: quantity - delivered_by_entry.get(identity, 0) for identity, quantity in wanted.items()}
        entries = _validate_po_values(row, actor_user, selected_po=selected_po, requested=eligible_wanted, mode=mode)
        existing = {line.operations_entry_id: line for line in row.lines}
        selected = []
        for entry in entries:
            line = existing.get(entry.id) or DeliveryRequestLine(operations_entry_id=entry.id, item_id=entry.item_id)
            line.item_id = entry.item_id
            line.requested_qty = wanted[entry.id]
            line.status = row.status
            selected.append(line)
        row.lines[:] = selected
        row.request_mode = mode
        row.replacement_allowed = mode == REQUEST_MODE_REPLACEMENT_ALLOWED
    elif row.is_private:
        if 'replacement_allowed' in payload:
            from .services import explicit_replacement_choice
            row.replacement_allowed = explicit_replacement_choice(payload.get('replacement_allowed'))
        wanted, items = _validate_private_values(row, actor_user, payload.get('items'))
        if has_response_history and set(wanted) != {line.item_id for line in row.lines}:
            raise DeliveryRequestValidationError('Earlier response history requires retaining the same requested Items. Correct their quantities without removing historical request lines.')
        existing = {line.item_id: line for line in row.lines}
        from .request_quantities import prior_delivered_quantities
        delivered = prior_delivered_quantities(row)
        if any(wanted[identity] < delivered.get(int(line.id), 0) for identity, line in existing.items() if identity in wanted):
            raise DeliveryRequestValidationError('Requested Quantity cannot be reduced below its completed original delivery coverage.')
        selected = []
        for item in items:
            line = existing.get(item.id) or DeliveryRequestLine(item_id=item.id)
            line.requested_qty = wanted[item.id]
            line.status = row.status
            selected.append(line)
        row.lines[:] = selected
    elif row.celiac_note_id:
        from ..celiac_notes.intake import validate
        if 'lines' in payload:
            from .request_quantities import prior_delivered_quantities
            prior=prior_delivered_quantities(row)
            revised=_normalize_requested_lines(payload['lines'])
            if set(revised)!={line.operations_entry_id for line in row.lines}:
                raise DeliveryRequestValidationError('Keep the invoice lines selected on this request.')
            for line in row.lines:
                if revised[line.operations_entry_id]<prior.get(line.id,0):
                    raise DeliveryRequestValidationError('Requested quantity cannot be less than the delivered quantity.')
                line.requested_qty=revised[line.operations_entry_id]
        validate(row,lock=True,strict=True)
        if 'replacement_allowed' in payload and payload['replacement_allowed'] not in ('yes','no'):
            raise DeliveryRequestValidationError('Choose Yes or No for Replacement Allowed.')
        if has_response_history and 'replacement_allowed' in payload and (payload['replacement_allowed']=='yes')!=row.replacement_allowed:
            raise DeliveryRequestValidationError('Earlier responses fix the original replacement decision.')
        if 'replacement_allowed' in payload and not has_response_history:
            row.replacement_allowed=payload['replacement_allowed']=='yes'
            row.request_mode='REPLACEMENT_ALLOWED' if row.replacement_allowed else 'ORIGINAL_ONLY'
    else:
        area, breads, meals, hospital, replacement, selected_box = _validate_celiac_values(row, actor_user, payload, validate_lines=False)
        from .celiac_snapshots import correction_calculation, verify_correction_confirmation
        calculation, changed_calculation = correction_calculation(row, area_id=area,
            number_of_breads=breads, number_of_meals=meals, selected_box=selected_box)
        if changed_calculation:
            verify_correction_confirmation(row, actor_user, payload.get('celiac_calculation_confirmation'), calculation, before_snapshot=before)
        if has_response_history and (area != row.celiac_area_id or breads != row.number_of_breads or meals != row.number_of_meals or selected_box != row.box_size):
            raise DeliveryRequestValidationError('Earlier Celiac response history fixes the original Area, Bread and Meals counts and box choice. Historical response lines cannot be reassigned by an original-request edit.')
        if row.operations_order_id and area != row.celiac_area_id:
            row.lines[:] = []
            row.operations_order_id = None
        row.celiac_area_id, row.number_of_breads, row.number_of_meals = area, breads, meals
        row.hospital_name, row.replacement_allowed = hospital, replacement
        row.box_size = selected_box
        row.request_mode = REQUEST_MODE_REPLACEMENT_ALLOWED if replacement else REQUEST_MODE_ORIGINAL_ONLY
        legacy_review = bool(changed_calculation and calculation.get('legacy_meals_review'))
        if legacy_review:
            reviewed_lines = {int(value['id']): value for value in calculation['items']}
            for line in row.lines:
                line.requested_qty = int(reviewed_lines[line.id]['requested_qty'])
                line.celiac_number_of_meals = meals
        elif changed_calculation:
            row.celiac_calculation_snapshot = calculation
        if row.operations_order_id:
            from .celiac import celiac_po_plan, apply_celiac_plan
            if changed_calculation and not legacy_review:
                plan = celiac_po_plan(row, row.operations_order_id, actor_user, lock=True, include_stock=False)
                apply_celiac_plan(row, plan)
            else:
                # Editing remarks or reopening must never recalculate historical
                # lines or substitute a new denomination master version.
                validate_original_request(row, actor_user)

    row.remarks = clean_remarks
    db.session.flush()
    if request_snapshot(row) == before:
        return row
    approval = row.approval
    approval.version += 1
    approval.request_fingerprint = request_fingerprint(row)
    _event(row, approval, action='EDITED', actor=actor_user, remarks=reason, previous_status=approval.status, before=before)
    if int(actor_user.id) != int(row.requested_by_user_id):
        emit_event(event_code='DELIVERY_REQUEST_FIRST_EDITED', user_ids=(row.requested_by_user_id,),
            message=f'{row.request_ref} original request was edited by an authorized approver. {reason or ""}',
            source_type='DELIVERY_REQUEST', source_id=row.id, target_action='DELIVERY_REQUESTER_REVIEW',
            event_key=f'drq-first-edited:{row.id}:{approval.version}', reference=row.request_ref, actor_user_id=actor_user.id)
    return row


def resubmit_original_request(*, request_id, actor_user, expected_version, remarks=None, corrections=None):
    expected = _positive(expected_version, 'Approval Version')
    if corrections is not None:
        # New ASN clients submit the correction and handoff together. The
        # original edit path locks and validates before recording any change.
        if (not isinstance(corrections, dict) or 'requested_delivery' not in corrections
                or _positive(corrections.get('version'), 'Approval Version') != expected):
            raise DeliveryRequestValidationError('Use the current ASN request and requested delivery date.')
        row = edit_original_request(request_id=request_id, actor_user=actor_user, expected_version=expected,
            payload=corrections, requester=True, asn_only=True)
        from .coordinator import submit_requester_asn
        submit_requester_asn(row, actor_user, remarks=_remarks(remarks))
        return row
    row = get_approval_request(request_id, user=actor_user, lock=True)
    approval = row.approval
    if int(row.requested_by_user_id) != int(actor_user.id):
        raise ApprovalPermissionError('Only the original requester can resubmit this request.')
    if approval.version == expected + 1 and approval.status == 'PENDING' and row.status == DELIVERY_REQUEST_PENDING_APPROVAL:
        event = db.session.scalar(select(DeliveryRequestApprovalEvent).where(
            DeliveryRequestApprovalEvent.approval_id == approval.id, DeliveryRequestApprovalEvent.version == approval.version))
        if event and event.action == 'RESUBMITTED' and event.actor_id == actor_user.id:
            return row
    if not requester_edit_allowed(actor_user, row):
        raise ApprovalPermissionError('Only an authorized returned request may be resubmitted.')
    _fresh(row, expected)
    validate_original_request(row, actor_user)
    if _native_asn(row):
        # The 0391 return and its edit events remain historical. Dropping the
        # live approval requirement also excludes stale approver links/actions.
        from .coordinator import submit_requester_asn
        submit_requester_asn(row, actor_user, remarks=_remarks(remarks))
        return row
    before = request_snapshot(row)
    row.status = DELIVERY_REQUEST_PENDING_APPROVAL
    for line in row.lines:
        line.status = row.status
    approval.status = 'PENDING'
    approval.version += 1
    approval.submitted_by_user_id, approval.submitted_at = actor_user.id, utcnow()
    approval.reviewed_by_user_id, approval.reviewed_at, approval.remarks = None, None, None
    _event(row, approval, action='RESUBMITTED', actor=actor_user, remarks=_remarks(remarks), previous_status='RETURNED', before=before)
    _notify_approvers(row, approval)
    return row


def approval_history_for_user(user, row):
    own = int(user.id) == int(row.requested_by_user_id)
    if row.approval is None or not has_full_request_scope(user, row) or not (own or approval_permissions(user)['history']):
        return []
    events = list(db.session.scalars(select(DeliveryRequestApprovalEvent).where(
        DeliveryRequestApprovalEvent.approval_id == row.approval.id).options(
            joinedload(DeliveryRequestApprovalEvent.actor), joinedload(DeliveryRequestApprovalEvent.audit_event))
        .order_by(DeliveryRequestApprovalEvent.version.desc()).limit(100)))
    snapshots = [(event.audit_event.event_metadata or {}) for event in events]
    item_ids, entry_ids, area_ids = set(), set(), set()
    for metadata in snapshots:
        for snapshot in (metadata.get('before') or {}, metadata.get('after') or {}):
            if snapshot.get('area_id'):
                area_ids.add(int(snapshot['area_id']))
            for line in snapshot.get('lines', []):
                item_ids.add(int(line['item_id']))
                if line.get('operations_entry_id'):
                    entry_ids.add(int(line['operations_entry_id']))
    items = {str(item.id): item for item in db.session.scalars(select(Item).where(
        Item.id.in_(sorted(item_ids)), item_cost_visibility_predicate(user)))} if item_ids else {}
    stmt = select(OperationsOrderLine).where(OperationsOrderLine.id.in_(sorted(entry_ids))).options(joinedload(OperationsOrderLine.order))
    predicate = operations_line_scope_predicate(user)
    if predicate is not None:
        stmt = stmt.where(predicate)
    entries = {str(entry.id): entry for entry in db.session.scalars(stmt)} if entry_ids else {}
    areas = {str(area.id): area.name for area in db.session.scalars(select(SalesArea).where(SalesArea.id.in_(sorted(area_ids))))} if area_ids else {}
    visible = []
    for event, metadata in zip(events, snapshots):
        before, after = metadata.get('before') or {}, metadata.get('after') or {}
        # A historical removed line may now be outside the viewer's scope.
        # Omit that whole event, including its free-text notes, rather than leak
        # old protected Item/PO contents through an otherwise visible request.
        old_new_lines = before.get('lines', []) + after.get('lines', [])
        if any(str(line['item_id']) not in items or (line.get('operations_entry_id') and
               str(line['operations_entry_id']) not in entries) for line in old_new_lines):
            continue
        changes = []
        if before:
            for key, label in (('remarks', 'Request Remarks'), ('request_mode', 'Request Mode'),
                    ('area_id', 'Area'), ('hospital_name', 'Hospital'), ('delivery_location', 'Delivery Location'), ('number_of_breads', 'Number of Breads'), ('number_of_meals', 'Number of Meals'),
                    ('replacement_allowed', 'Replacement Allowed'), ('box_size', 'Box Size')):
                old, new = before.get(key), after.get(key)
                if old != new:
                    def display(value):
                        if key == 'area_id':
                            return areas.get(str(value), '—')
                        if key == 'box_size':
                            return {'BIG_BOX': 'Big Box', 'SMALL_BOX': 'Small Box'}.get(value, 'Not selected')
                        if isinstance(value, bool):
                            return 'Yes' if value else 'No'
                        return str(value) if value is not None and value != '' else '—'
                    changes.append({'field': label, 'old_value': display(old), 'new_value': display(new)})
            def line_key(line):
                return ('po', str(line['operations_entry_id'])) if line.get('operations_entry_id') else ('item', str(line['item_id']))
            old_lines = {line_key(line): line for line in before.get('lines', [])}
            new_lines = {line_key(line): line for line in after.get('lines', [])}
            for key in sorted(set(old_lines) | set(new_lines)):
                old, new = old_lines.get(key), new_lines.get(key)
                chosen = new or old
                item = items[str(chosen['item_id'])]
                entry = entries.get(str(chosen.get('operations_entry_id')))
                identity = f'{entry.order.external_po_number} / {entry.line_number} · ' if entry else ''
                identity += f'{item.item_code} · {item.item_name}'
                old_qty, new_qty = old.get('requested_qty') if old else None, new.get('requested_qty') if new else None
                if old_qty != new_qty:
                    changes.append({'field': identity + ' — Requested Quantity', 'old_value': old_qty or '—', 'new_value': new_qty or '—'})
                if old and new and old['item_id'] != new['item_id']:
                    changes.append({'field': identity + ' — Item', 'old_value': items[str(old['item_id'])].item_name,
                        'new_value': items[str(new['item_id'])].item_name})
        event.changes = changes
        visible.append(event)
    return visible
