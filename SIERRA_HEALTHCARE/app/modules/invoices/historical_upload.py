"""Historical document snapshots inside the existing invoice audit architecture.

Historical Excel documents are evidence, not instructions to replay operational
workflow. Canonical representable fields are stored on the existing invoice and
workflow; other legacy statuses and raw Marketplace references live in immutable
InvoiceHistory revisions. No booking, submission, payment event or stock movement
is synthesized, and no additional business database or entity is introduced.
"""
from __future__ import annotations

from collections import Counter
from datetime import date
from sqlalchemy import func, select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.upload_contracts import chunks
from .models import InvoiceHistory, InvoiceMarketplaceLink, MarketplaceSubmission

ACTION = 'HISTORICAL_DOCUMENTS_IMPORTED'
MANUAL_ACTION = 'INVOICE_FOLLOWUP_CORRECTED'
EVIDENCE_ACTIONS = (ACTION, MANUAL_ACTION)
STATUS_FIELDS = {'gr_status', 'payment_status', 'hospital_approval_status'}
TEXT_FIELDS = {'asn_number', 'gr_number', 'proforma_number', 'rgr_number',
    'marketplace_reference', 'nupco_gr_number', 'nupco_invoice_number',
    'hospital_portal_reference', 'hospital_approval_reference', 'payment_reference', 'unmapped_workflow_reference'}
RAW_FIELDS = {'unmapped_workflow_reference'}
DATE_FIELDS = {'asn_delivery_date', 'payment_date'}
FIELDS = TEXT_FIELDS | DATE_FIELDS | STATUS_FIELDS


def latest_history_statement(invoice_ids=None):
    """Latest complete historical snapshot, bounded by exact invoice identities."""
    statement = select(InvoiceHistory.invoice_id,
        func.max(InvoiceHistory.id).label('history_id')).where(InvoiceHistory.action.in_(EVIDENCE_ACTIONS))
    if invoice_ids is not None:
        statement = statement.where(InvoiceHistory.invoice_id.in_(invoice_ids))
    return statement.group_by(InvoiceHistory.invoice_id)


def preview_context(invoices, workflows, user):
    from .operations_services import permissions
    identities = sorted({int(invoice.id) for invoice in invoices})
    context = {'workflows': workflows, 'history': {}, 'marketplace': {}, 'marketplace_submission_ids': {},
        'permissions': permissions(user)}
    for batch in chunks(identities):
        latest = latest_history_statement(batch).subquery()
        for identity, values in db.session.execute(select(InvoiceHistory.invoice_id,
                InvoiceHistory.new_values).join(latest, latest.c.history_id == InvoiceHistory.id)):
            context['history'][int(identity)] = values
        for identity, reference, submission_id in db.session.execute(select(InvoiceMarketplaceLink.invoice_id,
                MarketplaceSubmission.external_reference, MarketplaceSubmission.id).join(MarketplaceSubmission,
                    MarketplaceSubmission.id == InvoiceMarketplaceLink.submission_id)
                .where(InvoiceMarketplaceLink.invoice_id.in_(batch))):
            context['marketplace'][int(identity)] = reference
            context['marketplace_submission_ids'][int(identity)] = str(submission_id)
    return context


def _iso(value):
    return value.isoformat() if isinstance(value, date) else value


def _before(invoice, context):
    values = {'gr_status': 'NO', 'payment_status': 'PENDING',
        'hospital_approval_status': 'PENDING'}
    history = {}
    if invoice is not None:
        identity = int(invoice.id)
        workflow = context['workflows'].get(identity)
        history = context['history'].get(identity) or {}
        values.update({key: getattr(invoice, key) for key in ('asn_number', 'gr_number', 'gr_status', 'payment_date')})
        if workflow is not None:
            for key in FIELDS - {'asn_number', 'gr_number', 'gr_status', 'payment_date'} - RAW_FIELDS:
                values[key] = getattr(workflow, key, None)
        values['payment_status'] = 'PAID' if invoice.paid else values.get('payment_status') or 'PENDING'
        overrides = history.get('manual_overrides') or {}
        binding = (overrides.get('marketplace_reference') or {}).get('canonical_submission_id')
        linked_id = context.get('marketplace_submission_ids', {}).get(identity)
        if 'marketplace_reference' not in overrides or binding and str(binding) == linked_id:
            values['marketplace_reference'] = values.get('marketplace_reference') or context['marketplace'].get(identity) or (history.get('values') or {}).get('marketplace_reference')
        values['unmapped_workflow_reference'] = (history.get('values') or {}).get('unmapped_workflow_reference')
    return {key: _iso(value) for key, value in values.items() if value not in (None, '')}, history


def record_manual_update(invoice, workflow, user, previous, changed, *, reason=None,
        canonical_marketplace_submission_id=None):
    """Keep shared edits authoritative without rewriting archived source rows."""
    from .consolidation import REFERENCE_KEYS, evidence_counts, unique
    from .operations_services import record_history
    context = preview_context([invoice], {int(invoice.id): workflow}, user)
    current, saved = _before(invoice, context)
    changed = dict(changed)
    if canonical_marketplace_submission_id is not None:
        # A current action can bind imported evidence to an actual submission.
        # Keep the manual override's replay protection while recording which
        # canonical link now supplies its reference and approval decision.
        binding = str(canonical_marketplace_submission_id)
        if (context['marketplace_submission_ids'].get(int(invoice.id)) != binding
                or not context['marketplace'].get(int(invoice.id))):
            from .services import InvoiceValidationError
            raise InvoiceValidationError('The Marketplace submission changed. Refresh the invoice before saving.')
        changed['marketplace_reference'] = context['marketplace'][int(invoice.id)]
    current.update({key: _iso(value) for key, value in changed.items()})
    snapshot = dict(saved)
    components = dict(saved.get('reference_components') or {})
    overrides = dict(saved.get('manual_overrides') or {})
    rows = saved.get('source_row_evidence') or []
    if not rows:
        # Build 0276 kept each original source on its permanent line. Recover
        # that exact archive when the consolidation migration has no row list;
        # do not infer a source from Excel row position or displayed hyphens.
        from sqlalchemy.orm import joinedload
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
        from .models import InvoiceLine, InvoiceLineWorkflow
        from .line_workflows import canonical_operation
        statement=select(InvoiceLine,InvoiceLineWorkflow).join(InvoiceLineWorkflow,
            InvoiceLineWorkflow.invoice_line_id==InvoiceLine.id).where(
                InvoiceLine.invoice_id==invoice.id,InvoiceLine.operations_order_line_id.is_not(None)).options(
                    joinedload(InvoiceLine.operations_line).joinedload(OperationsOrderLine.po_type)).order_by(InvoiceLine.id)
        rows=[{'operations_line_id':str(line.operations_order_line_id),
            'quantity':int(line.invoice_qty),'operation_type':canonical_operation(line),
            'values':dict((archive.provenance or {}).get('import_values') or
                {key:_iso(getattr(archive,key,None)) for key in FIELDS if getattr(archive,key,None) not in (None,'')}),
            'archived_invoice_line_id':str(line.id)} for line,archive in db.session.execute(statement).unique()]
        if rows:snapshot['source_row_evidence']=rows
    for key in changed:
        if key in REFERENCE_KEYS:
            components[key] = unique([current.get(key)])
        prior = overrides.get(key) or {}
        quantity_aware=bool(rows) and all('quantity' in entry for entry in rows)
        if prior:quantity_aware=quantity_aware and bool(prior.get('quantity_aware',False))
        counts = evidence_counts(rows, key, include_quantity=quantity_aware)
        counts |= Counter(prior.get('source_counts') or {})
        original = [entry.get('values', {}).get(key) for entry in rows]
        if key in ('gr_number', 'nupco_gr_number'):
            original = [entry.get('values', {}).get('nupco_gr_number') or
                entry.get('values', {}).get('gr_number') for entry in rows]
        overrides[key] = {'value': current.get(key),
            'source_counts': dict(counts), 'quantity_aware':quantity_aware,
            'parent_only':not bool(rows),
            'source_values': unique([*(prior.get('source_values') or []), previous.get(key),
                *((saved.get('reference_components') or {}).get(key) or []), *original])}
        if key == 'marketplace_reference' and canonical_marketplace_submission_id is not None:
            overrides[key]['canonical_submission_id'] = str(canonical_marketplace_submission_id)
    legacy = dict(saved.get('legacy_status_values') or {})
    for key in changed:
        legacy.pop(key, None)
    snapshot.update(classification='HISTORICAL', values=current,
        reference_components=components, manual_overrides=overrides,
        legacy_status_values=legacy, source='shared_invoice_followup',
        parent_edit={'actor_id': str(user.id), 'fields': sorted(changed),
            'workflow_version': int(invoice.workflow_version) + 1})
    record_history(invoice, user, MANUAL_ACTION, {'values': previous}, snapshot, reason)


def prepare(user, *, operation_type, values, invoice=None, invoice_date=None, context,
        consolidated=False, components=None, automatic=None, unknown=None,
        operation_types=None, workflow_families=None, currency=None):
    """Classified import preparation; financial, authorization and identity rules remain."""
    from .operations_services import OPERATION_BY_KEY, text_value, _parse_date, workflow_projection, workflow_label, REFERENCE_LABELS
    from .services import InvoiceValidationError
    from .line_workflows import routing_family
    route_facts=dict(operation_type=operation_type,operation_types=operation_types or ())
    if workflow_families is not None:route_facts['workflow_families']=workflow_families
    family = routing_family(route_facts)
    before, old_history = _before(invoice, context)
    merged = dict(before)
    legacy = dict(old_history.get('legacy_status_values') or {})
    errors, warnings, permission_errors, auto = [], [], [], dict(automatic or {})
    if consolidated:
        for key, items in (unknown or {}).items():
            legacy[key] = ' - '.join(items)
            warnings.append(f'Historical {key.replace("_", " ")} values are preserved in the original import evidence.')
        for key, details in auto.items():
            warnings.append(f'{key.replace("_", " ").title()} automatically populated from {details["source"].replace("_", " ")}.')
    supplied = {key: value for key, value in values.items() if value not in (None, '')}
    if family == 'asn' and supplied.get('nupco_gr_number'):
        supplied['gr_number'] = supplied['nupco_gr_number']
        if not consolidated: supplied.pop('nupco_gr_number')
    for key, raw in supplied.items():
        if key not in FIELDS:
            errors.append(f'{key.replace("_", " ").title()} is not a supported historical document field.')
            continue
        try:
            if key in DATE_FIELDS:
                normalized = _iso(_parse_date(raw, key.replace('_', ' ').title()))
            elif key in STATUS_FIELDS:
                original = text_value(raw, key.replace('_', ' ').title(), 160)
                normalized = str(original or '').upper()
                choices = {
                    'gr_status': {'NO': 'NO', 'POD': 'POD', 'GR': 'GR', 'REVIEW': 'REVIEW'},
                    'payment_status': {'YES': 'PAID', 'NO': 'PENDING', 'PAID': 'PAID', 'PENDING': 'PENDING', 'PARTIAL': 'PARTIAL'},
                    'hospital_approval_status': {'SUBMITTED': 'PENDING', 'PENDING': 'PENDING', 'APPROVED': 'APPROVED', 'REJECTED': 'REJECTED'},
                }[key]
                if normalized not in choices:
                    legacy[key] = original
                    if key == 'gr_status' and invoice is None:
                        merged[key] = 'REVIEW'
                    warnings.append(f'Historical {key.replace("_", " ")}: "{original}" is preserved in import history; no operational status is invented.')
                    continue
                if (key == 'hospital_approval_status' and normalized == 'SUBMITTED'
                        and not (supplied.get('hospital_portal_reference') or before.get('hospital_portal_reference'))):
                    # PENDING is the canonical approval state, but it cannot by
                    # itself retain the supplied fact that a legacy upload was
                    # submitted. Keep that evidence without fabricating a ref.
                    legacy[key] = original
                    warnings.append('Historical Hospital Submitted status is preserved in import history; its missing upload reference has not been invented.')
                else:
                    if not (consolidated and key in (unknown or {})): legacy.pop(key, None)
                normalized = choices[normalized]
            else:
                # Workbook components are individually validated. Their combined
                # header representation uses TEXT and is never truncated.
                normalized = str(raw) if consolidated else text_value(raw, key.replace('_', ' ').title(), 160)
            old = before.get(key)
            if not consolidated and old and key in TEXT_FIELDS | DATE_FIELDS and old != normalized:
                errors.append(f'Existing {key.replace("_", " ").title()} conflicts with this upload; use the authorized correction workflow with a reason.')
            if key == 'payment_status' and before.get(key) == 'PAID' and normalized != 'PAID':
                errors.append('Received full payment cannot be erased by upload; financial reconciliation is required.')
            if key == 'payment_status' and before.get(key) == 'PARTIAL' and normalized == 'PENDING':
                normalized = 'PARTIAL'
                warnings.append('Existing partial-payment history remains recorded.')
            merged[key] = normalized
        except InvoiceValidationError as exc:
            errors.append(str(exc))
    # Missing intermediate evidence remains missing. Invoice Date is not an ASN
    # Delivery Date, and an RGR reference is not a Proforma ASN reference.
    # Existing recorded values and supplied historical evidence are preserved;
    # the canonical Next Action projection identifies any outstanding stage.
    if merged.get('hospital_portal_reference') and str(legacy.get('hospital_approval_status', '')).upper() == 'SUBMITTED':
        legacy.pop('hospital_approval_status', None)
    changed = any((before.get(key) or None) != (value or None) for key, value in merged.items())
    changed = changed or legacy != (old_history.get('legacy_status_values') or {})
    # A newly imported historical header always has a classified evidence revision,
    # even when it contains no external references or only default status values.
    changed = changed or not old_history
    if consolidated:
        changed = changed or (components or {}) != (old_history.get('reference_components') or {})
    for key, value in merged.items():
        if (before.get(key) or None) == (value or None):
            continue
        permission = 'gr' if key == 'gr_status' else 'payment' if key.startswith('payment') else 'workflow'
        if not context['permissions'].get(permission):
            message = f'You do not have permission to change {key.replace("_", " ")}.'
            permission_errors.append(message); errors.append(message)
    for key, value in legacy.items():
        if value == (old_history.get('legacy_status_values') or {}).get(key):
            continue
        permission = 'gr' if key == 'gr_status' else 'payment' if key == 'payment_status' else 'workflow'
        if not context['permissions'].get(permission):
            message = f'You do not have permission to import historical {key.replace("_", " ")}.'
            permission_errors.append(message); errors.append(message)
    if invoice is not None and invoice.status == 'CANCELLED' and changed:
        errors.append('Fully cancelled invoices are read-only.')
    facts = dict(merged, operation_type=operation_type, operation_types=operation_types or (), invoice_date=invoice_date,
        currency=invoice.currency if invoice is not None else currency or 'SAR',
        historical_document_import=True, historical_status_review=bool(legacy),
        paid=merged.get('payment_status') == 'PAID')
    if workflow_families is not None:facts['workflow_families']=workflow_families
    projection = workflow_projection(facts)
    return dict(values=merged, previous_values=before, errors=errors, warnings=warnings,
        historical_supplied_values={key: _iso(value) for key, value in supplied.items()},
        permission_errors=permission_errors, changed=changed, historical_auto_fields=list(auto),
        historical_auto_values=auto, historical_status_values=legacy, reference_components=components or {},
        previous_historical_status_values=old_history.get('legacy_status_values') or {},
        **projection, workflow_label=projection.get('next_action_label') or workflow_label(operation_type, projection['workflow_status']),
        reference_status_label=REFERENCE_LABELS[projection['reference_status']],
        gr_status=merged.get('gr_status', 'NO'), payment_status=merged.get('payment_status', 'PENDING'))


def apply(groups, user, *, upload_reference, import_batch_id, history_references):
    """Persist the locked plan in batches using existing invoice identities only."""
    from .operations_services import record_history
    pending = [group for group in groups if group['mutates'] and group['workflow_preview'].get('changed')]
    refs = history_references
    for batch in chunks(pending, 200):
        for group in batch:
            invoice, workflow = group['written_invoice'], group['written_workflow']
            plan = group['workflow_preview']
            values = plan['values']
            # These values came from the second, locked preview, not a browser DTO.
            for key, value in values.items():
                if key in RAW_FIELDS:
                    continue  # Audited raw legacy reference; never manufacture a submission.
                if key in DATE_FIELDS:
                    value = date.fromisoformat(value) if value else None
                if key in {'asn_number', 'gr_number', 'gr_status', 'payment_date'}:
                    setattr(invoice, key, value)
                elif key in FIELDS:
                    setattr(workflow, key, value)
            invoice.receipt = invoice.gr_status in ('POD', 'GR')
            invoice.paid = workflow.payment_status == 'PAID'
            # Legacy invoice-level lookup uses sus_number. Keep it synchronized
            # with the authoritative consolidated NUPCO reference.
            if values.get('nupco_invoice_number'):
                invoice.sus_number = values['nupco_invoice_number']
            # Import time is audit time. No invented historic receipt, upload or
            # payment date/event is added to complete missing operational stages.
            if values.get('hospital_portal_reference'):
                workflow.hospital_portal_status = 'UPLOADED'
            from .reference_workflow import initialize_reference_decisions
            initialize_reference_decisions(invoice, workflow, marketplace_reference=values.get('marketplace_reference'))
            invoice.workflow_version = int(invoice.workflow_version) + 1
            invoice.updated_by_user_id = user.id; invoice.updated_at = utcnow()
            workflow.updated_by_user_id = user.id
            workflow.last_status = plan['workflow_status']
            record_history(invoice, user, ACTION,
                {'values': plan['previous_values'], 'legacy_status_values': plan['previous_historical_status_values']},
                {'classification': 'HISTORICAL', 'values': values,
                 'supplied_values': plan['historical_supplied_values'],
                 'legacy_status_values': plan['historical_status_values'],
                 'automatically_populated': plan['historical_auto_values'],
                 'import_reference': upload_reference, 'import_batch_id': str(import_batch_id),
                 'excel_rows': group['rows'], 'reference_components': plan.get('reference_components', {}),
                 'source_row_evidence': group.get('source_evidence', []),
                 'manual_overrides': group.get('manual_overrides', {})},
                'Historical Excel document evidence; operational workflow was not reconstructed.',
                history_reference=next(refs))
        db.session.flush()
