"""Sales proposals and Staff decisions inside the existing PO line workflow."""
from datetime import date
from hashlib import sha256
import json
import re
from sqlalchemy import select, or_
from sqlalchemy.orm import selectinload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from .approval_models import SalesOrderLineChange
from .models import OperationsOrderLine
from .sales_scope import scope_for_user, can_access_operations_line
from .services import OperationsValidationError, update_operations_line

FIELDS = {'hospital': 300, 'delivery_location': 300, 'schedule_date': None,
          'delivery_mode': 32, 'facility_name': 200, 'facility_type_id': None,
          'hospital_internal_po': 180, 'tender': 180, 'moh_code': 160,
          'hospital_code': 160, 'remarks': 2000, 'quantity': None, 'po_closed': None, 'line_cancelled': None}


class ChangeConflict(OperationsValidationError):
    pass


def can_propose(actor):
    scope = scope_for_user(actor)
    from SIERRA_HEALTHCARE.app.federation import WORKSPACE
    from apex_runtime.submodule_access import endpoint_access
    return bool(actor.is_active and actor.access_status == 'ACTIVE'
        and endpoint_access(actor, WORKSPACE, 'operations.propose_line_change', method='POST')
        and module_permissions(actor, 'operations_order_tracking').view
        and scope.restricted and scope.sales_role in {'SALESMAN', 'SUPERVISOR'})


def can_review(actor):
    return bool(actor.is_active and actor.access_status == 'ACTIVE'
        and not scope_for_user(actor).restricted
        and module_permissions(actor, 'operations_order_tracking').edit)


def _line(actor, line_id, *, lock=False):
    if lock:
        from .closure import lock_order_for_line
        lock_order_for_line(line_id)
    stmt = select(OperationsOrderLine).where(OperationsOrderLine.id == line_id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    line = db.session.scalar(stmt)
    if line is None or not line.is_active or not can_access_operations_line(actor, line):
        raise PermissionError('This Sales Order line is not available to your account.')
    return line


def _text(value, label, limit=1000):
    text = str(value or '').strip()
    if not text or len(text) > limit:
        raise OperationsValidationError(f'{label} is required and must be at most {limit} characters.')
    return text


def _value(key, value):
    if key in {'po_closed', 'line_cancelled'}:
        if not isinstance(value, bool):
            raise OperationsValidationError('PO Closed / Line Cancelled must be checked or unchecked.')
        return value
    if key == 'delivery_mode':
        from .services import _classification_values
        return _classification_values({'delivery_mode': value})['delivery_mode']
    if key == 'facility_type_id':
        from .services import _classification_values
        return _classification_values({'facility_type_id': value})['facility_type_id']
    if key == 'quantity':
        raw = str(value).strip()
        if not raw.isdigit() or not 0 <= int(raw) <= 9223372036854775807:
            raise OperationsValidationError('Quantity must be a non-negative whole number.')
        return int(raw)
    if key == 'schedule_date':
        if value in (None, ''):
            return None
        try:
            return date.fromisoformat(str(value)).isoformat()
        except ValueError:
            raise OperationsValidationError('Enter a valid Schedule Date.') from None
    text = str(value or '').strip()
    if len(text) > FIELDS[key] or any(ord(c) < 32 and c not in '\n\r\t' for c in text):
        raise OperationsValidationError(f'Invalid {key.replace("_", " ")}.')
    return text or None


def _plain(value):
    return value.isoformat() if isinstance(value, date) else value


def _audit(proposal, actor, action):
    add_audit_event(module='operations', action='sales_line_change_' + action,
        summary=f'Sales PO line {proposal.operations_order_line_id}: proposed changes {action}.',
        entity_type='sales_order_line_change', entity_id=proposal.id, actor_id=actor.id,
        metadata={'operations_order_line_id': proposal.operations_order_line_id,
            'requester_id': proposal.requester_id, 'reviewer_id': proposal.reviewed_by_user_id,
            'changes': proposal.changes, 'reason': proposal.reason, 'decision': proposal.status,
            'review_remarks': proposal.review_remarks, 'version': proposal.version})


def _notify(proposal, actor, *, submitted=False):
    from SIERRA_HEALTHCARE.app.modules.notifications.services import emit_event, eligible_user_ids_for_permission
    from SIERRA_HEALTHCARE.app.core.security import administrator_user_condition
    if submitted:
        candidates = eligible_user_ids_for_permission('operations_order_tracking', capability='edit', exclude_user_ids=(actor.id,))
        recipients = tuple(db.session.scalars(select(User.id).where(User.id.in_(candidates),
            or_(User.staff_access.is_(True), administrator_user_condition()))))
    else:
        recipients = (proposal.requester_id,)
    emit_event(event_code='SALES_ORDER_SUBMITTED' if submitted else 'SALES_ORDER_APPROVED' if proposal.status == 'APPROVED' else 'SALES_ORDER_REJECTED',
        user_ids=recipients, message=f'Sales PO line {proposal.operations_order_line_id}: changes {"awaiting Staff approval" if submitted else proposal.status.lower()}.',
        source_type='OPERATIONS', source_id=proposal.operations_order_line_id, target_action='SALES_LINE_CHANGE',
        event_key=f'sales-line-change:{proposal.id}:{proposal.status}', actor_user_id=actor.id)


def submit_change(actor, line_id, payload):
    if not can_propose(actor):
        raise PermissionError('Only authorized Sales accounts may propose changes here.')
    if not isinstance(payload, dict):
        raise OperationsValidationError('Invalid change request.')
    extra = set(payload) - set(FIELDS) - {'updated_at', 'reason', 'submission_token', 'closed_version'}
    if extra:
        raise PermissionError('The proposal contains fields outside your Sales editing permission.')
    token = str(payload.get('submission_token') or '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{16,64}', token):
        raise OperationsValidationError('Reopen this PO line before submitting changes.')
    digest = sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    # Serialize a requester's tokens even when two tabs submit different lines.
    # Canonical line locks below independently serialize review and mutations.
    db.session.execute(select(User.id).where(User.id == actor.id).with_for_update()).scalar_one()
    line = _line(actor, line_id, lock=True)
    prior = db.session.scalar(select(SalesOrderLineChange).where(
        SalesOrderLineChange.requester_id == actor.id, SalesOrderLineChange.submission_token == token))
    if prior is not None:
        if prior.payload_digest != digest or prior.operations_order_line_id != line.id:
            raise ChangeConflict('This submission token was used with different values.')
        return prior
    if line.line_type != 'NORMAL':
        raise PermissionError('This administrative line cannot be edited through a Sales proposal.')
    source_version = line.updated_at.isoformat()
    if payload.get('updated_at') != source_version:
        raise ChangeConflict('This PO line changed. Reopen it and review the current values.')
    reason = str(payload.get('reason') or '').strip()
    if len(reason) > 1000:
        raise OperationsValidationError('Remarks must be at most 1,000 characters.')
    changes = {}
    for key in FIELDS.keys() & payload.keys():
        new = _value(key, payload[key]); old = _plain(line.order.is_closed if key == 'po_closed' else line.is_cancelled if key == 'line_cancelled' else getattr(line, key))
        if new != old:
            changes[key] = {'old': old, 'new': new}
    if 'po_closed' in changes:
        from .closure import validate_closure_scope
        validate_closure_scope(actor, line.order)
        if str(payload.get('closed_version')) != str(line.order.closed_version):
            raise ChangeConflict('PO Closed changed. Reload the PO before proposing changes.')
        changes['po_closed']['source_version'] = str(line.order.closed_version)
        if db.session.scalar(select(SalesOrderLineChange.id).join(OperationsOrderLine, OperationsOrderLine.id == SalesOrderLineChange.operations_order_line_id).where(
                OperationsOrderLine.operations_order_id == line.operations_order_id, SalesOrderLineChange.status == 'PENDING', SalesOrderLineChange.changes.has_key('po_closed'))):
            raise ChangeConflict('This PO already has a closure/reopening proposal awaiting Staff review.')
    if not changes:
        raise OperationsValidationError('No changed Sales fields were submitted.')
    if db.session.scalar(select(SalesOrderLineChange.id).where(
        SalesOrderLineChange.operations_order_line_id == line.id, SalesOrderLineChange.status == 'PENDING')):
        raise ChangeConflict('This line already has changes awaiting Staff review.')
    proposal = SalesOrderLineChange(operations_order_line_id=line.id, requester_id=actor.id,
        submission_token=token, payload_digest=digest, source_version=source_version,
        changes=changes, reason=reason)
    db.session.add(proposal); db.session.flush()
    _audit(proposal, actor, 'submitted'); _notify(proposal, actor, submitted=True)
    return proposal


def review_change(actor, line_id, proposal_id, payload):
    if not can_review(actor):
        raise PermissionError('Sales Orders Edit permission on an authorized Staff account is required.')
    line = _line(actor, line_id, lock=True)
    proposal = db.session.scalar(select(SalesOrderLineChange).where(
        SalesOrderLineChange.id == proposal_id, SalesOrderLineChange.operations_order_line_id == line.id)
        .with_for_update().execution_options(populate_existing=True))
    if proposal is None:
        raise OperationsValidationError('Change request not found.')
    if proposal.requester_id == actor.id:
        raise PermissionError('You cannot approve or review your own proposed changes.')
    if str(payload.get('version')) != str(proposal.version) or proposal.status != 'PENDING':
        raise ChangeConflict('This proposal has already changed. Reopen the PO line.')
    action = str(payload.get('action') or '').upper()
    if action not in {'APPROVE', 'REJECT', 'RETURN'}:
        raise OperationsValidationError('Choose Approve, Reject or Return for Edit.')
    remarks = str(payload.get('remarks') or '').strip()
    if action != 'APPROVE':
        remarks = _text(remarks, 'Review remarks')
    elif len(remarks) > 1000:
        raise OperationsValidationError('Review remarks must be at most 1,000 characters.')
    if action == 'APPROVE':
        requester = db.session.get(User, proposal.requester_id)
        if not can_propose(requester) or not can_access_operations_line(requester, line):
            raise ChangeConflict('The Sales requester no longer has access to this line. Return the proposal for review.')
        if line.updated_at.isoformat() != proposal.source_version or any(
                _plain(line.order.is_closed if key == 'po_closed' else line.is_cancelled if key == 'line_cancelled' else getattr(line, key)) != change['old'] for key, change in proposal.changes.items()):
            raise ChangeConflict('Approved PO values changed after this proposal. Return it for correction.')
        ordinary = {key: row['new'] for key, row in proposal.changes.items() if key != 'po_closed'}
        if ordinary:
            update_operations_line(line, {**ordinary, 'updated_at': proposal.source_version}, actor_id=actor.id, reason=remarks or proposal.reason)
        if 'po_closed' in proposal.changes:
            from .closure import validate_closure_scope, set_po_closed
            validate_closure_scope(requester, line.order)
            change = proposal.changes['po_closed']
            set_po_closed(line.order, change['new'], actor=actor, expected_version=change['source_version'],
                reason=remarks or proposal.reason, proposer_id=proposal.requester_id)
    proposal.status = {'APPROVE': 'APPROVED', 'REJECT': 'REJECTED', 'RETURN': 'RETURNED'}[action]
    proposal.reviewed_by_user_id = actor.id; proposal.reviewed_at = utcnow()
    proposal.review_remarks = remarks or None; proposal.version += 1
    _audit(proposal, actor, proposal.status.lower()); _notify(proposal, actor)
    db.session.flush()
    return proposal


def change_history(actor, line_id):
    rows = db.session.scalars(select(SalesOrderLineChange).where(SalesOrderLineChange.operations_order_line_id == line_id)
        .options(selectinload(SalesOrderLineChange.requester), selectinload(SalesOrderLineChange.reviewer))
        .order_by(SalesOrderLineChange.created_at.desc(), SalesOrderLineChange.id.desc()).limit(10))
    return [{'id': str(row.id), 'version': row.version, 'status': row.status, 'changes': row.changes,
        'requester': row.requester.username, 'reason': row.reason, 'review_remarks': row.review_remarks,
        'reviewer': row.reviewer.username if row.reviewer else None,
        'can_review': can_review(actor) and actor.id != row.requester_id and row.status == 'PENDING'} for row in rows]
