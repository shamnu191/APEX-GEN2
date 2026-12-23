"""Confirmed Sales PO classification changes without reinterpreting issued history.

The caller owns the PO write and transaction. Preview and apply share the same
batched evidence reader. Apply locks the parent/source/invoice rows, validates the
signed actual-record snapshot, then changes only eligible invoice routing fields.
Multi-PO imports evaluate a shared invoice once, after all proposed lines combine.
"""
from collections import defaultdict
from types import SimpleNamespace

from sqlalchemy import func, select
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.references import reserve_serial_references
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from .models import (Invoice, InvoiceLine, InvoiceWorkflow, InvoiceHistory, InvoicePayment,
                     InvoiceMarketplaceLink, MarketplaceSubmission,
                     InvoiceFinalSubmissionLink, InvoiceFinalSubmission)
from .line_workflows import snapshot_values, SNAPSHOT_COLUMNS
from .services import InvoiceValidationError
from .reference_workflow import FAMILY_LABELS

PURPOSE = 'healthcare-po-routing-0288'


def _label(families):
    ordered = [FAMILY_LABELS[f] for f in FAMILY_LABELS if f in families]
    if 'review' in families:
        ordered.append('Review Required')
    return ordered[0] if len(ordered) == 1 else 'Combined (' + ' + '.join(ordered) + ')' if ordered else 'No product lines'


def _row_values(row):
    """Complete persistent evidence in the signature, never exposed to the UI."""
    return {column.key: str(getattr(row, column.key)) if getattr(row, column.key) is not None else None
            for column in row.__table__.columns}


def _line_snapshot(line):
    return dict(invoice_line_id=str(line.id), operations_line_id=str(line.operations_order_line_id),
                **{name: str(getattr(line, name)) if name == 'po_type_id_snapshot' and getattr(line, name) is not None
                   else getattr(line, name) for name in SNAPSHOT_COLUMNS})


def _processed_reason(invoice, workflow, payments, marketplace, finals):
    if invoice.status != 'ACTIVE' or invoice.is_deleted:
        return 'Cancelled or deleted issued history retains its established workflow.'
    if invoice.external_reconciliation_required:
        return 'The invoice already requires authorized external reconciliation.'
    if invoice.paid or invoice.payment_date or payments:
        return 'Recorded payment history retains the established invoice workflow.'
    if marketplace:
        return 'An existing Marketplace submission must be reconciled before changing this workflow.'
    if finals:
        return 'An existing final invoice submission must retain its current workflow.'
    if any(str(getattr(invoice, key) or '').strip() for key in ('asn_number', 'gr_number', 'sus_number')):
        return 'Existing ASN or downstream document references retain the established workflow.'
    if workflow is not None:
        references = ('asn_booking_id', 'asn_delivery_date', 'proforma_number', 'rgr_number',
            'marketplace_reference', 'nupco_gr_number', 'nupco_invoice_number',
            'hospital_portal_reference', 'hospital_approval_reference', 'payment_reference')
        decisions = ('asn_status', 'proforma_status', 'rgr_status', 'nupco_gr_status',
                     'nupco_invoice_status', 'marketplace_manual_status')
        if any(str(getattr(workflow, key) or '').strip() for key in references):
            return 'Existing processing references retain the established invoice workflow.'
        if any(getattr(workflow, key) in ('SUBMITTED', 'APPROVED', 'REJECTED') for key in decisions):
            return 'Recorded workflow decisions require authorized reconciliation before rerouting.'
        if workflow.payment_status in ('PARTIAL', 'PAID') or workflow.hospital_approval_status in ('APPROVED', 'REJECTED') or workflow.hospital_portal_status == 'UPLOADED':
            return 'Recorded approval or completion evidence retains the established workflow.'
        if workflow.classified_at or workflow.classification_reason:
            return 'An authorized invoice classification remains protected until explicitly reconciled.'
    return None


def _prepare(plans, actor, *, lock=False):
    from .operations_services import permissions
    from .register_queries import authorized_ids
    if not module_permissions(actor, 'operations_order_tracking').edit or scope_for_user(actor).restricted:
        raise PermissionError('Only authorized Staff may change saved Sales PO classifications.')
    normalized = {}
    for plan in plans:
        order = plan.get('order')
        if order is None or order.id is None:
            continue
        identity = int(order.id)
        if identity in normalized:
            raise InvoiceValidationError('Each Sales PO must appear once in a classification review.')
        raw = plan.get('proposed_types') or {}
        if not isinstance(raw, dict):
            raise InvoiceValidationError('Supply actual PO Line and PO Type identities for classification changes.')
        try:
            types = {int(key): int(value) if value is not None else None for key, value in raw.items()}
            new_types = [int(value) for value in (plan.get('new_type_ids') or ())]
        except (ValueError, TypeError):
            raise InvoiceValidationError('Invalid PO Line or PO Type identity.') from None
        normalized[identity] = dict(order=order, proposed_types=types, destinations=plan.get('destinations') or {},
            new_destinations=plan.get('new_destinations') or [],new_type_ids=new_types)
    ids = sorted(normalized)
    if lock and ids:
        list(db.session.scalars(select(OperationsOrder.id).where(OperationsOrder.id.in_(ids)).order_by(OperationsOrder.id).with_for_update()))
        list(db.session.scalars(select(OperationsOrderLine.id).where(OperationsOrderLine.operations_order_id.in_(ids)).order_by(OperationsOrderLine.id).with_for_update()))
    orders = {o.id: o for o in db.session.scalars(select(OperationsOrder).where(OperationsOrder.id.in_(ids)).execution_options(populate_existing=True))} if ids else {}
    if set(orders) != set(ids):
        raise InvoiceValidationError('A Sales PO no longer exists. Reopen its classification review.')
    sources = list(db.session.scalars(select(OperationsOrderLine).where(OperationsOrderLine.operations_order_id.in_(ids)).options(
        joinedload(OperationsOrderLine.po_type).joinedload(POType.canonical_type),
        joinedload(OperationsOrderLine.order)).order_by(OperationsOrderLine.id).execution_options(populate_existing=True)).unique()) if ids else []
    source_by_id = {line.id: line for line in sources}
    type_ids = {value for p in normalized.values() for value in p['proposed_types'].values() if value is not None}
    type_ids.update(value for p in normalized.values() for value in p['new_type_ids'])
    masters = {m.id: m for m in db.session.scalars(select(POType).where(POType.id.in_(type_ids)).options(joinedload(POType.canonical_type)))} if type_ids else {}
    changed, proposed, original, order_summaries = {}, {}, {}, []
    sources_by_order = defaultdict(list)
    for source in sources:sources_by_order[source.operations_order_id].append(source)
    for identity, plan in sorted(normalized.items()):
        order = orders[identity]
        own = sources_by_order[identity]
        for line_id in plan['proposed_types']:
            if line_id not in source_by_id or source_by_id[line_id].operations_order_id != identity:
                raise InvoiceValidationError('A proposed PO Line does not belong to the reviewed Sales PO.')
        old_families, new_families = set(), set()
        for source in own:
            if source.line_type != 'NORMAL':
                continue
            requested = plan['proposed_types'].get(source.id, source.po_type_id)
            if requested is None and source.po_type_id is not None:
                raise InvoiceValidationError(f'PO line {source.line_number}: the existing PO Type cannot be cleared.')
            master = masters.get(requested) if requested in type_ids else source.po_type
            if requested is not None and master is None:
                raise InvoiceValidationError(f'PO line {source.line_number}: choose an existing PO Type.')
            if requested != source.po_type_id and (master is None or not master.is_active):
                raise InvoiceValidationError(f'PO line {source.line_number}: choose an active PO Type for a new assignment.')
            before = snapshot_values(source)
            edits = plan['destinations'].get(source.id,{})
            target = SimpleNamespace(type=source.type, delivery_mode=edits.get('delivery_mode',source.delivery_mode),
                delivery_location=edits.get('delivery_location',source.delivery_location))
            after = snapshot_values(target, po_type=master)
            original[source.id], proposed[source.id] = before, after
            old_families.add(before['workflow_family_snapshot']); new_families.add(after['workflow_family_snapshot'])
            if requested != source.po_type_id and before != after:
                changed[source.id] = dict(id=str(source.id), operations_order_id=str(identity), po_number=order.external_po_number,
                    po_line=source.line_number, previous_po_type_id=str(before['po_type_id_snapshot']) if before['po_type_id_snapshot'] else None,
                    new_po_type_id=str(after['po_type_id_snapshot']) if after['po_type_id_snapshot'] else None,
                    previous_po_type=before['po_type_name_snapshot'], new_po_type=after['po_type_name_snapshot'],
                    previous_workflow=_label({before['workflow_family_snapshot']}), new_workflow=_label({after['workflow_family_snapshot']}))
        for index,type_id in enumerate(plan['new_type_ids']):
            master=masters.get(type_id)
            if master is None or not master.is_active:
                raise InvoiceValidationError('A proposed new product line must use an active real PO Type.')
            location = plan['new_destinations'][index] if index < len(plan['new_destinations']) else {}
            new_families.add(snapshot_values(SimpleNamespace(**location),po_type=master)['workflow_family_snapshot'])
        order_summaries.append(dict(id=str(identity), po_number=order.external_po_number,
            previous_workflow=_label(old_families), new_workflow=_label(new_families), new_invoice_workflow=_label(new_families)))
    invoice_ids = sorted(set(db.session.scalars(select(InvoiceLine.invoice_id).where(InvoiceLine.operations_order_line_id.in_(changed))))) if changed else []
    if invoice_ids:
        perms = permissions(actor)
        if not perms['view'] or not perms['workflow']:
            raise PermissionError('Changing a Sales PO that affects issued invoices requires invoice viewing and workflow-update permission.')
        allowed = set(db.session.scalars(authorized_ids(actor).where(Invoice.id.in_(invoice_ids))))
        if set(invoice_ids) != allowed:
            raise PermissionError('An affected invoice is outside your complete authorized scope; an authorized reviewer must perform this change.')
        if lock:
            list(db.session.scalars(select(Invoice.id).where(Invoice.id.in_(invoice_ids)).order_by(Invoice.id).with_for_update()))
    invoices = {i.id: i for i in db.session.scalars(select(Invoice).where(Invoice.id.in_(invoice_ids)).execution_options(populate_existing=True))} if invoice_ids else {}
    lines = defaultdict(list)
    if invoice_ids:
        for line in db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id.in_(invoice_ids)).order_by(InvoiceLine.id).execution_options(populate_existing=True)):
            lines[line.invoice_id].append(line)
    workflows = {w.invoice_id: w for w in db.session.scalars(select(InvoiceWorkflow).where(InvoiceWorkflow.invoice_id.in_(invoice_ids)).execution_options(populate_existing=True))} if invoice_ids else {}
    payments, marketplace, finals = defaultdict(list), defaultdict(list), defaultdict(list)
    if invoice_ids:
        for p in db.session.scalars(select(InvoicePayment).where(InvoicePayment.invoice_id.in_(invoice_ids)).order_by(InvoicePayment.id)):
            payments[p.invoice_id].append(_row_values(p))
        for link, submission in db.session.execute(select(InvoiceMarketplaceLink, MarketplaceSubmission).join(MarketplaceSubmission, MarketplaceSubmission.id == InvoiceMarketplaceLink.submission_id).where(InvoiceMarketplaceLink.invoice_id.in_(invoice_ids)).order_by(InvoiceMarketplaceLink.id)):
            marketplace[link.invoice_id].append({'link':_row_values(link), 'submission':_row_values(submission)})
        for link, submission in db.session.execute(select(InvoiceFinalSubmissionLink, InvoiceFinalSubmission).join(InvoiceFinalSubmission, InvoiceFinalSubmission.id == InvoiceFinalSubmissionLink.final_submission_id).where(InvoiceFinalSubmissionLink.invoice_id.in_(invoice_ids)).order_by(InvoiceFinalSubmissionLink.id)):
            finals[link.invoice_id].append({'link':_row_values(link), 'submission':_row_values(submission)})
    histories = dict(db.session.execute(select(InvoiceHistory.invoice_id, func.max(InvoiceHistory.id)).where(InvoiceHistory.invoice_id.in_(invoice_ids)).group_by(InvoiceHistory.invoice_id)).all()) if invoice_ids else {}
    eligible, retained, records, evidence = [], [], {}, []
    for identity in invoice_ids:
        invoice, issued, workflow = invoices[identity], lines[identity], workflows.get(identity)
        current = [line for line in issued if line.effective_qty > 0 or invoice.status == 'CANCELLED']
        before = [_line_snapshot(line) for line in current]
        after = []
        for line in current:
            entry = _line_snapshot(line)
            if line.operations_order_line_id in changed:
                entry.update(proposed[line.operations_order_line_id])
                if entry['po_type_id_snapshot'] is not None:entry['po_type_id_snapshot'] = str(entry['po_type_id_snapshot'])
            after.append(entry)
        if before == after:
            continue
        reason = _processed_reason(invoice, workflow, payments[identity], marketplace[identity], finals[identity])
        if not current:reason = 'An invoice with no effective lines retains its issued history.'
        row = dict(id=str(identity), invoice_number=invoice.invoice_number,
            previous_workflow=_label({entry['workflow_family_snapshot'] for entry in before}),
            new_workflow=_label({entry['workflow_family_snapshot'] for entry in after}),
            reason=reason or 'No conflicting processing evidence; GR/POD, invoice details and amounts are preserved.')
        (retained if reason else eligible).append(row)
        records[identity] = dict(invoice=invoice, lines=issued, workflow=workflow, before=before, after=after, retained=bool(reason), summary=row)
        evidence.append(dict(invoice=_row_values(invoice), lines=[_row_values(line) for line in issued],
            workflow=_row_values(workflow) if workflow else None, payments=payments[identity], marketplace=marketplace[identity],
            finals=finals[identity], latest_history=str(histories.get(identity))))
    changed_types = any(entry['previous_po_type_id'] != entry['new_po_type_id'] or entry['previous_po_type'] != entry['new_po_type'] for entry in changed.values())
    result = dict(orders=order_summaries, affected_lines=list(changed.values()), eligible_invoices=eligible, retained_invoices=retained,
        eligible_count=len(eligible), processed_count=len(retained), affected_invoice_count=len(eligible)+len(retained),
        confirmation_required=bool(eligible or retained or changed_types),
        previous_workflow=' / '.join(dict.fromkeys(o['previous_workflow'] for o in order_summaries)),
        new_workflow=' / '.join(dict.fromkeys(o['new_workflow'] for o in order_summaries)),
        new_invoice_workflow=' / '.join(dict.fromkeys(o['new_invoice_workflow'] for o in order_summaries)))
    document = dict(workspace='healthcare', summary=result,
        orders=[_row_values(orders[identity]) for identity in ids],
        source_lines=[_row_values(source) for source in sources],
        destinations={str(identity): [plan['destinations'],plan['new_destinations']] for identity,plan in sorted(normalized.items())},
        proposed_types={str(identity): {str(k): str(v) if v is not None else None for k,v in sorted(plan['proposed_types'].items())} for identity,plan in sorted(normalized.items())},
        new_type_ids={str(identity):[str(value) for value in plan['new_type_ids']] for identity,plan in sorted(normalized.items())},
        type_masters=[_row_values(masters[identity]) for identity in sorted(masters)], invoices=evidence)
    return result, document, records, proposed


def preview_po_routing_changes(plans, *, actor):
    from .manual import review_token
    with db.session.no_autoflush:
        summary, document, _, _ = _prepare(plans, actor)
    summary['confirmation_token'] = review_token(actor, PURPOSE, document) if summary['confirmation_required'] else None
    return summary


def apply_po_routing_changes(plans, *, actor, reason, confirmation_token=None):
    from .manual import validate_review_token
    from .operations_services import record_history
    with db.session.no_autoflush:
        summary, document, records, proposed = _prepare(plans, actor, lock=True)
        if summary['confirmation_required']:
            if not str(reason or '').strip():
                raise InvoiceValidationError('Enter the reason for changing existing PO classifications and invoice routing.')
        if summary['confirmation_required'] or confirmation_token:
            validate_review_token(actor, PURPOSE, document, confirmation_token)
        changed_source_ids = {int(line['id']) for line in summary['affected_lines']}
        references = iter(reserve_serial_references('IHT', len(records)))
        now = utcnow()
        for identity, record in records.items():
            invoice = record['invoice']; retained = record['retained']
            if not retained:
                for line in record['lines']:
                    if line.effective_qty > 0 and line.operations_order_line_id in changed_source_ids:
                        for key, value in proposed[line.operations_order_line_id].items():setattr(line, key, value)
                invoice.workflow_version += 1
                invoice.updated_by_user_id = actor.id; invoice.updated_at = now
                if record['workflow'] is not None:
                    record['workflow'].updated_by_user_id = actor.id
                    record['workflow'].updated_at = now
            record_history(invoice, actor, 'PO_ROUTING_RETAINED' if retained else 'PO_ROUTING_UPDATED',
                {'lines':record['before'], 'workflow':record['summary']['previous_workflow']},
                {'lines':record['before'] if retained else record['after'], 'proposed_lines':record['after'],
                 'workflow':record['summary']['previous_workflow'] if retained else record['summary']['new_workflow'],
                 'decision':record['summary']['reason'], 'orders':summary['orders'], 'source':'confirmed_sales_po_change'},
                str(reason or '').strip(), history_reference=next(references))
    return summary


def preview_po_routing_change(order, *, proposed_types, actor, new_type_ids=(), destinations=None, new_destinations=()):
    return preview_po_routing_changes([dict(order=order, proposed_types=proposed_types, destinations=destinations, new_destinations=new_destinations, new_type_ids=new_type_ids)], actor=actor)


def apply_po_routing_change(order, *, proposed_types, actor, reason, confirmation_token=None, new_type_ids=(), destinations=None, new_destinations=()):
    return apply_po_routing_changes([dict(order=order, proposed_types=proposed_types, destinations=destinations, new_destinations=new_destinations, new_type_ids=new_type_ids)],
        actor=actor, reason=reason, confirmation_token=confirmation_token)
