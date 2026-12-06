"""Canonical preview and atomic upsert for the approved Healthcare workbook.

Only exact Operations IDs reach writes. Preview does not create workflow rows,
reserve references, mutate invoices or move inventory. Confirmation reconstructs
this plan while holding the same PO/line locks as ordinary invoice creation.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
import re

from sqlalchemy import func, select, text, tuple_
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate, delivery_cost_allowed, is_delivery_cost_item
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference, reserve_serial_references
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.core.upload_contracts import chunks, error_record
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate, scope_for_user
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.historical_openings.services import add_invoice_matches
from .models import Invoice, InvoiceLine, InvoiceWorkflow, InvoiceMarketplaceLink
from .services import (
    InvoiceValidationError, normalize_invoice_number, canonical_financial_snapshot,
    _opening_states, _invoice_mode, _can_access_line_with_scope, optional_text,
)
from .uploading import LABELS

MONEY = Decimal('0.001')
HEADER_KEYS = (
    'invoice_date', 'gr_status', 'proforma_number', 'workflow_reference',
    'nupco_gr_number', 'nupco_invoice_number', 'payment_status', 'payment_date',
    'asn_delivery_date', 'hospital_approval_status',
)
REFERENCE_FIELDS = {
    'asn': 'asn_number', 'rgr': 'rgr_number',
    'marketplace': 'marketplace_reference', 'hospital': 'hospital_portal_reference',
}
INVOICE_CLASSIFICATIONS = {
    'HISTORICAL': 'Historical Invoices (Old)',
    'NEW': 'New Invoices',
}


def _json(value):
    if isinstance(value, (Decimal, date)):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json(v) for v in value]
    return value


def normalized_options(value=None):
    """Keep delivery classification separate from financial opening matching."""
    if value in (None, ''):
        value = {}
    if isinstance(value, str):
        if len(value) > 1024 * 1024:
            raise InvoiceValidationError('Upload confirmation options are too large.')
        try:
            value = json.loads(value)
        except (ValueError, TypeError) as exc:
            raise InvoiceValidationError('Invalid upload confirmation options.') from exc
    if not isinstance(value, dict) or set(value) - {'opening_modes', 'invoice_classification'}:
        raise InvoiceValidationError('Invalid upload confirmation options.')
    classification = str(value.get('invoice_classification') or '').strip().upper()
    if classification not in INVOICE_CLASSIFICATIONS:
        raise InvoiceValidationError('Choose Invoice Classification: Historical Invoices (Old) or New Invoices. Upload each classification separately.')
    modes = value.get('opening_modes') or {}
    if not isinstance(modes, dict) or len(modes) > 10000:
        raise InvoiceValidationError('Invalid historical-opening classifications.')
    result = {}
    for row, entry in modes.items():
        if not str(row).isdigit() or not isinstance(entry, dict) or set(entry) - {'mode', 'reason'}:
            raise InvoiceValidationError('Historical classification must identify an exact Excel row.')
        mode = str(entry.get('mode') or '').strip().upper()
        reason = str(entry.get('reason') or '').strip()
        if mode not in ('', 'NEW', 'HISTORICAL') or len(reason) > 2000:
            raise InvoiceValidationError('Choose NEW or HISTORICAL with a valid reconciliation reason.')
        if mode or reason:
            result[str(int(row))] = {'mode': mode, 'reason': reason}
    return {'invoice_classification': classification, 'opening_modes': result}


def _identity(value):
    """Drop only an integral decimal suffix; preserve significant leading zeros."""
    value = str(value or '').strip()
    return re.sub(r'\.0+$', '', value) if re.fullmatch(r'\d+\.0+', value) else value


def _numeric_key(value):
    value = _identity(value)
    return value.lstrip('0') or '0' if value.isdigit() else value


def _sql_key(column):
    # Non-numeric identifiers retain every character, including leading zeros.
    from sqlalchemy import case
    original = func.btrim(column)
    cleaned = case((original.op('~')(r'^[0-9]+\.0+$'), func.regexp_replace(original, r'\.0+$', '')), else_=original)
    return case((cleaned.op('~')(r'^[0-9]+$'), func.coalesce(func.nullif(func.ltrim(cleaned, '0'), ''), '0')), else_=cleaned)


def _line_options():
    return (joinedload(OperationsOrderLine.order), joinedload(OperationsOrderLine.item),
        joinedload(OperationsOrderLine.salesman_user), joinedload(OperationsOrderLine.po_type),
        joinedload(OperationsOrderLine.facility_type), joinedload(OperationsOrderLine.sales_area))


def _resolve_lines(raw_rows, user):
    """Batch candidate lookup; text and numeric identities have distinct rules."""
    pairs = sorted({(_numeric_key(r.get('po_number')), _numeric_key(r.get('line_number')))
                    for r in raw_rows if r.get('po_number') and r.get('line_number')})
    candidates = defaultdict(list)
    predicate = operations_line_scope_predicate(user)
    cost_allowed = item_cost_visibility_predicate(user)
    for batch in chunks(pairs):
        stmt = (select(OperationsOrderLine).join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
            .outerjoin(Item, Item.id == OperationsOrderLine.item_id).options(*_line_options())
            .where(tuple_(_sql_key(OperationsOrder.external_po_number), _sql_key(OperationsOrderLine.line_number)).in_(batch)))
        if predicate is not None:
            stmt = stmt.where(predicate)
        if cost_allowed is not None:
            stmt = stmt.where(cost_allowed)
        for line in db.session.scalars(stmt).unique():
            candidates[(_numeric_key(line.order.external_po_number), _numeric_key(line.line_number))].append(line)
    result, issues = {}, {}
    for raw in raw_rows:
        row = raw['excel_row']
        if not raw.get('po_number') or not raw.get('line_number'):
            continue
        found = candidates.get((_numeric_key(raw['po_number']), _numeric_key(raw['line_number'])), [])
        numeric = set(raw.get('_numeric_identity') or [])
        # A literal 00010 cannot silently become 10. A real numeric Excel cell
        # can match an omitted zero only when the canonical candidate is unique.
        found = [line for line in found
            if ('po_number' in numeric or _identity(line.order.external_po_number) == _identity(raw['po_number']))
            and ('line_number' in numeric or _identity(line.line_number) == _identity(raw['line_number']))]
        if len(found) == 1:
            result[row] = found[0]
        elif found:
            issues[row] = 'PO Number and PO Line are ambiguous. Enter both exact canonical identifiers as Excel Text, preserving leading zeros.'
        else:
            issues[row] = 'No authorized canonical Sales PO line matches this PO Number and PO Line. Check both identifiers, including leading zeros.'
    return result, issues


def _invoices(norms):
    result = {}
    for batch in chunks(sorted(norms)):
        stmt = (select(Invoice).where(Invoice.invoice_number_norm.in_(batch))
            .options(selectinload(Invoice.lines).joinedload(InvoiceLine.operations_line).options(*_line_options()))
            .execution_options(populate_existing=True))
        for invoice in db.session.scalars(stmt).unique():
            result[invoice.invoice_number_norm] = invoice
    return result


def _lock_plan(norms, lines, invoices):
    # Serialize absent as well as existing invoice numbers before revalidation.
    keys = sorted({int.from_bytes(hashlib.sha256(('invoice-number:' + norm).encode()).digest()[:8],
        'big', signed=True) for norm in norms})
    for batch in chunks(keys):
        db.session.execute(text('SELECT pg_advisory_xact_lock(lock_key) '
            'FROM unnest(CAST(:lock_keys AS bigint[])) AS invoice_locks(lock_key) ORDER BY lock_key'),
            {'lock_keys': batch}).all()
    all_lines = {int(line.id): line for line in lines.values()}
    for invoice in invoices.values():
        all_lines.update({int(line.operations_order_line_id): line.operations_line for line in invoice.lines
            if line.operations_order_line_id is not None and line.operations_line is not None})
    po_ids = sorted({int(line.operations_order_id) for line in all_lines.values()})
    for batch in chunks(po_ids):
        list(db.session.scalars(select(OperationsOrder.id).where(OperationsOrder.id.in_(batch)).order_by(OperationsOrder.id).with_for_update()))
    for batch in chunks(sorted(all_lines)):
        list(db.session.scalars(select(OperationsOrderLine.id).where(OperationsOrderLine.id.in_(batch)).order_by(OperationsOrderLine.id).with_for_update()))
    for batch in chunks(sorted(int(i.id) for i in invoices.values())):
        list(db.session.scalars(select(Invoice.id).where(Invoice.id.in_(batch)).order_by(Invoice.id).with_for_update()))
    for batch in chunks(sorted({int(line.item_id) for line in all_lines.values() if line.item_id})):
        list(db.session.scalars(select(Item.id).where(Item.id.in_(batch)).order_by(Item.id).with_for_update(read=True)))
    db.session.expire_all()


def _existing_financial(line, invoice):
    net = Decimal(line.net_unit_price) if line.net_unit_price is not None else None
    vat = Decimal(line.vat_rate) if line.vat_rate is not None else None
    qty = int(line.effective_qty)
    reliable = not line.financial_review_required
    net_value = (Decimal(qty) * net).quantize(MONEY, rounding=ROUND_HALF_UP) if reliable and net is not None else None
    vat_value = (net_value * vat / Decimal(100)).quantize(MONEY, rounding=ROUND_HALF_UP) if net_value is not None and vat is not None else None
    return {'net_unit_price': net, 'vat_rate': vat, 'net_value': net_value, 'vat_value': vat_value,
        'total_value': Decimal(line.effective_value), 'line_value': Decimal(line.line_value),
        'unit_price': Decimal(line.unit_price), 'currency': invoice.currency,
        'breakdown_complete': reliable,
        'sales_rep_user_id': line.sales_rep_user_id, 'sales_rep_name_snapshot': line.sales_rep_name_snapshot}


def build_preview(raw_rows, user, *, options=None, include_money=True, lock=False):
    from .operations_services import (OPERATION_BY_KEY, operation_key, permissions, preview_import_workflow, import_preview_context)
    options = normalized_options(options)
    classification = options['invoice_classification']
    perms = permissions(user)
    if not perms.get('create'):
        raise PermissionError('You do not have permission to import invoices.')
    groups, rows, errors = {}, [], []
    raw_by_row = {r['excel_row']: r for r in raw_rows}
    display_by_row = {}
    def issue(row_no, field, message, expected=''):
        raw = raw_by_row[row_no]
        error = error_record(row_no, LABELS.get(field, field), raw.get(field, ''), message, expected)
        errors.append(error)
        display_by_row[row_no]['errors'].append(message)
    for raw in raw_rows:
        display = {key: value for key, value in raw.items() if not key.startswith('_')}
        display.update(errors=[], warnings=[], action='Conflict', action_key='conflict',
            invoice_classification=classification,
            invoice_classification_label=INVOICE_CLASSIFICATIONS[classification])
        rows.append(display); display_by_row[raw['excel_row']] = display
        for error in raw.get('_errors') or []:
            errors.append(error); display['errors'].append(error['reason'])
        if not raw.get('invoice_number'):
            continue
        number, norm = normalize_invoice_number(raw['invoice_number'])
        group = groups.setdefault(norm, {'norm': norm, 'number': number, 'rows': [], 'values': {}, 'line_rows': []})
        group['rows'].append(raw['excel_row'])
        for key in HEADER_KEYS:
            value = raw.get(key)
            if value in (None, ''):
                continue
            if key in group['values'] and group['values'][key] != value:
                # Mark all involved rows; no first/last row wins a header conflict.
                for row_no in group['rows']:
                    issue(row_no, key, f'Conflicting {LABELS[key]} values for Invoice {number}. One invoice header requires one explicit value.')
            else:
                group['values'][key] = value
    resolved, resolution_errors = _resolve_lines(raw_rows, user)
    existing = _invoices(groups)
    if lock:
        _lock_plan(groups, resolved, existing)
        resolved, resolution_errors = _resolve_lines(raw_rows, user)
        existing = _invoices(groups)
    for row_no, message in resolution_errors.items():
        issue(row_no, 'PO / Line', message)
    scope = scope_for_user(user)
    line_ids = {int(line.id) for line in resolved.values()}
    tracking = tracking_quantity_snapshots_by_line_ids(line_ids)
    openings = _opening_states(line_ids, lock=lock)
    workflow_map = {}
    for batch in chunks([int(i.id) for i in existing.values()]):
        workflow_map.update({int(w.invoice_id): w for w in db.session.scalars(select(InvoiceWorkflow).where(InvoiceWorkflow.invoice_id.in_(batch)))})
    link_ids = set()
    for batch in chunks([int(i.id) for i in existing.values()]):
        link_ids.update(db.session.scalars(select(InvoiceMarketplaceLink.invoice_id).where(InvoiceMarketplaceLink.invoice_id.in_(batch))))
    requested, historical_requested = defaultdict(int), defaultdict(int)
    unique_rows, requirements, states = [], [], []
    for norm, group in groups.items():
        invoice = existing.get(norm)
        group['invoice'] = invoice
        group['workflow'] = workflow_map.get(int(invoice.id)) if invoice else None
        group['expected_version'] = int(invoice.workflow_version) if invoice else None
        invoice_lines = defaultdict(list)
        permitted = True
        if invoice:
            if any(saved.operations_order_line_id is None for saved in invoice.lines):
                for row_no in group['rows']:
                    issue(row_no, 'invoice_number', 'This invoice contains actual Direct Customers items without a Sales PO. Use its reviewed manual item amendment or status editor; the Sales PO Excel template cannot replace its source identities.')
                continue
            for saved in invoice.lines:
                invoice_lines[int(saved.operations_order_line_id)].append(saved)
                if (saved.operations_line is None or not _can_access_line_with_scope(scope, saved.operations_line)
                        or (not delivery_cost_allowed(user) and is_delivery_cost_item(saved.operations_line.item))):
                    permitted = False
            if not permitted:
                for row_no in group['rows']:
                    issue(row_no, 'invoice_number', 'The existing invoice is outside your complete authorized Sales scope.')
                continue
            issued_classes = {saved.delivery_classification for saved in invoice.lines}
            if issued_classes != {classification}:
                recorded = ', '.join(sorted(INVOICE_CLASSIFICATIONS.get(value, 'Review Required') for value in issued_classes)) or 'Not Recorded'
                for row_no in group['rows']:
                    issue(row_no, 'Invoice Classification',
                        f'Invoice {invoice.invoice_number} is already classified as {recorded}. This upload selects {INVOICE_CLASSIFICATIONS[classification]}; Excel cannot change its original classification. Use a separate matching upload or the authorized correction workflow.')
        group_types = {operation_key((saved.operations_line.po_type.name if saved.operations_line.po_type else None) or saved.operations_line.type)
                       for saved in invoice.lines} if invoice else set()
        seen = {}
        currencies = set()
        for row_no in group['rows']:
            raw, display, line = raw_by_row[row_no], display_by_row[row_no], resolved.get(row_no)
            if line is None:
                continue
            line_id = int(line.id)
            operation = operation_key((line.po_type.name if line.po_type else None) or line.type)
            group_types.add(operation)
            opening = openings.get(line_id)
            current = invoice_lines.get(line_id, [])
            duplicate = seen.get(line_id)
            display.update(operations_order_id=str(line.operations_order_id), operations_line_id=str(line.id),
                po_number=line.order.external_po_number, line_number=line.line_number,
                item_id=str(line.item_id) if line.item_id else None,
                item_name=line.item.item_name if line.item else line.product_description,
                item_code=line.item.item_code if line.item else line.item_code,
                nupco_code=line.item.nupco_code if line.item else None,
                operation_type=operation, po_type=OPERATION_BY_KEY.get(operation, {}).get('label', 'Review Required'),
                delivery_mode=line.delivery_mode, facility_name=line.facility_name or line.hospital,
                facility_type=line.facility_type.name if line.facility_type else None,
                area=line.sales_area.name if line.sales_area else line.area,
                sales_rep=line.med_rep or (line.salesman_user.username if line.salesman_user else None),
                remaining_qty=max(0, tracking[line_id].remaining_qty) if line_id in tracking else 0,
                unmatched_historical_qty=opening.unmatched_qty if opening else 0)
            if duplicate:
                if raw.get('invoice_qty') != raw_by_row[duplicate].get('invoice_qty'):
                    issue(row_no, 'invoice_qty', 'Repeated rows for this exact invoice and Sales PO line have different quantities.')
                    issue(duplicate, 'invoice_qty', 'Repeated rows for this exact invoice and Sales PO line have different quantities.')
                else:
                    display.update(action='Duplicate row — no additional quantity', action_key='duplicate', duplicate_of=duplicate)
                continue
            seen[line_id] = row_no
            if len(current) > 1:
                issue(row_no, 'invoice_number', 'This invoice has multiple historical lines for the same canonical Sales PO line. Controlled reconciliation is required; no line will be guessed.')
                continue
            saved = current[0] if current else None
            qty = raw.get('invoice_qty')
            if qty is None:
                continue
            if saved:
                if qty != int(saved.invoice_qty):
                    issue(row_no, 'invoice_qty', f'Existing issued quantity is {int(saved.invoice_qty):,}. Excel cannot overwrite quantities or cancellations; use the authorized correction workflow.')
                if int(saved.item_id) != int(line.item_id or 0):
                    issue(row_no, 'PO / Line', 'The Sales PO item differs from the issued invoice snapshot. Review this identity conflict before importing.')
                finance = _existing_financial(saved, invoice)
                display.update(action='Existing line — unchanged', action_key='unchanged', invoice_line_id=str(saved.id),
                    effective_qty=int(saved.effective_qty), cancelled_qty=int(saved.cancelled_qty), snapshot_preserved=True,
                    invoice_classification=saved.delivery_classification,
                    invoice_classification_label=INVOICE_CLASSIFICATIONS.get(saved.delivery_classification, 'Review Required'))
                if saved.cancelled_qty or invoice.status == 'CANCELLED':
                    display['warnings'].append('Issued quantity, cancellation records and historical financial snapshots are preserved.')
                if saved.financial_review_required:
                    display['warnings'].append('The historical net/VAT breakdown needs financial review. The existing gross value is preserved; unknown components are not treated as zero.')
            else:
                if not line.is_active or line.is_cancelled or line.order.po_status != 'Active' or line.order.is_closed or line.line_type != 'NORMAL':
                    issue(row_no, 'PO / Line', 'This Sales PO line is inactive, cancelled, closed or not an invoiceable item line.')
                if line.item is None or not line.item.is_active:
                    issue(row_no, 'PO / Line', 'The canonical Sales PO line needs an active linked Item Master record.')
                if invoice:
                    w = group['workflow']
                    external = (invoice.status != 'ACTIVE' or invoice.paid or invoice.gr_status != 'NO'
                        or invoice.asn_number or invoice.gr_number or invoice.sus_number or invoice.id in link_ids
                        or any(l.cancelled_qty for l in invoice.lines)
                        or (w and any((w.proforma_number, w.rgr_number, w.nupco_gr_number, w.nupco_invoice_number,
                            w.hospital_portal_reference, w.hospital_approval_status != 'PENDING', w.payment_status != 'PENDING'))))
                    if external:
                        issue(row_no, 'invoice_number', 'New lines cannot be appended after receipt, external processing, payment or cancellation. Use the authorized invoice correction workflow.')
                opening_treatment = options['opening_modes'].get(str(row_no), {})
                mode, reason = opening_treatment.get('mode'), opening_treatment.get('reason')
                if opening:
                    requirements.append({'excel_row': row_no, 'po_number': line.order.external_po_number,
                        'line_number': line.line_number, 'invoice_number': group['number'],
                        'unmatched_qty': opening.unmatched_qty, 'mode': mode or '', 'reason': reason or ''})
                try:
                    mode = _invoice_mode(mode, opening, user, reason)
                except InvoiceValidationError as exc:
                    issue(row_no, 'Opening balance', str(exc))
                if mode == 'HISTORICAL':
                    historical_requested[line_id] += qty
                elif mode == 'NEW':
                    requested[line_id] += qty
                try:
                    finance = canonical_financial_snapshot(line, qty, currency=invoice.currency if invoice else None,
                        default_missing=invoice is None)
                except InvoiceValidationError as exc:
                    issue(row_no, 'Financial information', str(exc)); finance = {}
                display.update(action='Add line to existing invoice' if invoice else 'New invoice / line',
                    action_key='new_line' if invoice else 'new_invoice', effective_qty=qty, cancelled_qty=0,
                    invoice_mode=mode, reconciliation_reason=reason or None)
            if finance.get('currency'):
                currencies.add(finance['currency'])
            elif saved:
                display['warnings'].append('Existing invoice currency is unrecorded; its financial snapshot is retained for controlled review.')
            display.update(_json(finance))
            row_plan = {'excel_row': row_no, 'line': line, 'saved': saved, 'quantity': qty,
                'finance': finance, 'mode': display.get('invoice_mode'), 'reason': display.get('reconciliation_reason'),
                'invoice_classification': display['invoice_classification']}
            group['line_rows'].append(row_plan); unique_rows.append(row_plan)
            # Full issued state participates in confirmation; no prices or
            # quantities from preview are trusted as write input.
            states.append({'row': row_no, 'line': str(line.id), 'po': str(line.operations_order_id),
                'item': str(line.item_id), 'canonical_identifiers': [line.order.external_po_number, line.line_number],
                'active': [line.is_active, line.is_cancelled, line.order.po_status, line.order.is_closed],
                'type': operation, 'finance': finance, 'quantity': qty,
                'saved_id': str(saved.id) if saved else None, 'cancelled': int(saved.cancelled_qty) if saved else 0,
                'invoice_classification': display['invoice_classification'],
                'remaining': display['remaining_qty'], 'unmatched': opening.unmatched_qty if opening else None,
                'assignment': [line.salesman_user_id, display['sales_rep']],
                'context': [display['facility_name'], display['facility_type'], display['area'], line.delivery_mode]})
        if len(group_types) != 1 or 'review' in group_types:
            for row_no in group['rows']:
                issue(row_no, 'PO Type', 'One invoice must resolve to one supported canonical PO type. Conflicting or missing Sales PO types require review.')
            continue
        operation = next(iter(group_types)); group['operation_type'] = operation
        if len(currencies) > 1:
            for row_no in group['rows']:
                issue(row_no, 'Currency', 'One invoice cannot combine different authoritative currencies.')
        group['currency'] = invoice.currency if invoice else (next(iter(currencies)) if len(currencies) == 1 else None)
        values = dict(group['values'])
        supplied_date = values.pop('invoice_date', None)
        if invoice and supplied_date and invoice.invoice_date and str(invoice.invoice_date) != supplied_date:
            for row_no in group['rows']:
                issue(row_no, 'invoice_date', 'The supplied Invoice Date conflicts with the issued date. Use the authorized correction workflow; Excel preserves existing dates.')
        effective_date = str(invoice.invoice_date) if invoice and invoice.invoice_date else supplied_date
        if not effective_date and not invoice:
            historical = (classification == 'HISTORICAL'
                or any(r.get('mode') == 'HISTORICAL' for r in group['line_rows'])
                or any(values.get(k) for k in ('workflow_reference', 'proforma_number', 'nupco_gr_number', 'nupco_invoice_number', 'payment_date'))
                or values.get('payment_status') == 'PAID')
            if historical:
                for row_no in group['rows']:
                    issue(row_no, 'invoice_date', 'Enter the actual Invoice Date for Historical Invoices (Old), historical opening reconciliation or external progress. A historical date will not be invented.')
            else:
                effective_date = business_today().isoformat()
                for row_no in group['rows']:
                    display_by_row[row_no]['warnings'].append('Blank Invoice Date uses the current authorized creation date shown in this preview.')
        group['invoice_date'] = effective_date
        group['date_changed'] = bool(invoice and not invoice.invoice_date and supplied_date)
        if group['date_changed'] and not perms.get('workflow'):
            for row_no in group['rows']:
                issue(row_no, 'invoice_date', 'Workflow edit permission is required to complete a missing issued Invoice Date.')
        family = OPERATION_BY_KEY[operation]['workflow']
        reference = values.pop('workflow_reference', None)
        if reference:
            values[REFERENCE_FIELDS[family]] = reference
        po_ids = {int(r['line'].operations_order_id) for r in group['line_rows']}
        if invoice:
            po_ids.update(int(l.operations_order_id) for l in invoice.lines)
        group['po_ids'] = sorted(po_ids)
        group['import_values'] = values
    prospective = [{'invoice_id': int(g['invoice'].id) if g.get('invoice') else None,
        'operation_type': g['operation_type'], 'po_ids': g['po_ids'], 'values': g['import_values'],
        'invoice_date': g['invoice_date'], 'currency': g['currency'],
        'financial_review': any(r['saved'] and r['saved'].financial_review_required
            for r in g['line_rows'])} for g in groups.values() if 'import_values' in g]
    context = import_preview_context(user, invoices=tuple(g['invoice'] for g in groups.values() if g.get('invoice')),
        po_ids={po_id for group in groups.values() for po_id in group.get('po_ids', ())})
    for norm, group in groups.items():
        if 'import_values' not in group:
            continue
        invoice, values, effective_date = group['invoice'], group['import_values'], group['invoice_date']
        try:
            workflow_preview = preview_import_workflow(user, operation_type=group['operation_type'], values=values,
                invoice=invoice, po_ids=tuple(group['po_ids']), invoice_date=effective_date,
                prospective_invoices=prospective, preview_context=context)
        except (InvoiceValidationError, PermissionError) as exc:
            workflow_preview = {'errors': [str(exc)], 'values': values, 'changed': False}
        group['workflow_preview'] = workflow_preview
        changed = bool(workflow_preview.get('changed') or group['date_changed'])
        group['changed'] = changed
        if invoice and invoice.status == 'CANCELLED' and changed:
            workflow_preview.setdefault('errors', []).append('Cancelled invoices are read-only; uploaded changes require the authorized reconciliation process.')
        for row_no in group['rows']:
            display = display_by_row[row_no]
            for problem in workflow_preview.get('errors') or []:
                issue(row_no, 'Workflow', str(problem.get('message', problem)) if isinstance(problem, dict) else str(problem))
            display['warnings'].extend(workflow_preview.get('warnings') or [])
            display.update(invoice_date=effective_date, currency=group['currency'],
                workflow_status=workflow_preview.get('workflow_status'),
                workflow_label=workflow_preview.get('workflow_label') or workflow_preview.get('label'),
                reference_status=workflow_preview.get('reference_status'),
                reference_status_label=workflow_preview.get('reference_status_label'),
                references=_json(workflow_preview.get('values') or values),
                gr_status=workflow_preview.get('gr_status') or (workflow_preview.get('values') or values).get('gr_status', 'NO'),
                payment_status=(workflow_preview.get('values') or values).get('payment_status', 'PENDING'))
            if display.get('action_key') == 'unchanged' and changed:
                display.update(action='Update existing invoice fields', action_key='update')
        states.append({'invoice': norm, 'id': str(invoice.id) if invoice else None,
            'version': group['expected_version'], 'status': invoice.status if invoice else None,
            'currency': group['currency'], 'date': effective_date, 'workflow': workflow_preview,
            'line_ids': [str(l.id) for l in invoice.lines] if invoice else []})
    from .commitments import source_capacity_by_line_ids
    invoice_capacity = source_capacity_by_line_ids(user, tracking, lock=lock)
    for row_plan in unique_rows:
        line_id = int(row_plan['line'].id); row_no = row_plan['excel_row']
        if row_plan['saved']:
            continue
        if row_plan['mode'] == 'NEW' and requested[line_id] > max(0, invoice_capacity.get(line_id, 0)):
            issue(row_no, 'invoice_qty', f'Combined new Invoice Qty is {requested[line_id]:,}; available Invoice Qty after Delivery Note commitments is {max(0, invoice_capacity.get(line_id, 0)):,}.')
        if row_plan['mode'] == 'HISTORICAL' and historical_requested[line_id] > openings[line_id].unmatched_qty:
            issue(row_no, 'invoice_qty', f'Combined historical Invoice Qty is {historical_requested[line_id]:,}; unmatched opening quantity is {openings[line_id].unmatched_qty:,}.')
    # Repeated identical row values mirror the exact resolved first row, but are
    # excluded from every quantity/amount total and every database write.
    for row in rows:
        if row.get('duplicate_of'):
            original = display_by_row[row['duplicate_of']]
            for key, value in original.items():
                if key not in ('excel_row', 'errors', 'warnings', 'action', 'action_key', 'duplicate_of'):
                    row[key] = value
            if original['errors'] and not row['errors']:
                issue(row['excel_row'], 'Duplicate row', f'This duplicates Excel row {row["duplicate_of"]}, which has validation issues. Resolve the original row before confirming.')
        if row['errors']:
            row['proposed_action'] = row['action']; row['action'] = 'Conflict — review'; row['action_key'] = 'conflict'
    invalid = {e['row'] for e in errors}
    totals, quantity, effective_quantity, missing_currency_lines = {}, 0, 0, 0
    for row_plan in unique_rows:
        row_no = row_plan['excel_row']
        if row_no in invalid:
            continue
        display = display_by_row[row_no]; finance = row_plan['finance']
        quantity += row_plan['quantity']; effective_quantity += int(display.get('effective_qty', 0))
        code = finance.get('currency')
        if code and finance.get('total_value') is not None:
            total = totals.setdefault(code, {'net': Decimal(0), 'vat': Decimal(0), 'total': Decimal(0),
                'quantity': 0, 'breakdown_complete': True, 'unknown_breakdown_lines': 0})
            if finance.get('net_value') is None or finance.get('vat_value') is None:
                total['net'] = total['vat'] = None
                total['breakdown_complete'] = False
                total['unknown_breakdown_lines'] += 1
            elif total['breakdown_complete']:
                total['net'] += finance['net_value']; total['vat'] += finance['vat_value']
            total['total'] += finance['total_value']; total['quantity'] += int(display.get('effective_qty', 0))
        elif not code:
            missing_currency_lines += 1
    summary = {'new_invoices': sum(not bool(g.get('invoice')) for g in groups.values()),
        'existing_invoices': sum(bool(g.get('invoice')) for g in groups.values()),
        'new_lines': sum(r['saved'] is None for r in unique_rows),
        'proposed_updates': sum(bool(g.get('changed')) for g in groups.values() if g.get('invoice')),
        'duplicate_rows': sum(bool(r.get('duplicate_of')) for r in rows),
        'unchanged_rows': sum(r['action_key'] == 'unchanged' for r in rows),
        'total_quantity': str(quantity), 'total_effective_quantity': str(effective_quantity),
        'missing_currency_lines': missing_currency_lines,
        'totals_by_currency': _json(totals) if include_money else {},
        'new_quantity': str(sum(r['quantity'] for r in unique_rows if not r['saved'] and r['excel_row'] not in invalid))}
    fingerprint = hashlib.sha256(json.dumps(_json({'states': states, 'options': options}), sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    if not include_money:
        for row in rows:
            for key in ('net_unit_price', 'vat_rate', 'net_value', 'vat_value', 'total_value', 'line_value', 'unit_price'):
                row.pop(key, None)
    return {'ok': not errors, 'rows': rows, 'errors': errors, 'error_count': len(errors),
        'valid_rows': len(rows) - len(invalid), 'invalid_rows': len(invalid),
        'line_count': len(rows), 'invoice_count': len(groups), 'summary': summary,
        'invoice_classification': classification,
        'invoice_classification_label': INVOICE_CLASSIFICATIONS[classification],
        'opening_requirements': requirements, 'money_hidden': not include_money, 'fingerprint': fingerprint,
        'message': 'Ready to confirm all validated changes.' if not errors else 'Correct every blocking issue and validate again. Nothing has been imported.',
        '_plan': {'groups': groups, 'openings': openings, 'options': options}}


def public_preview(result, *, row_offset=0, row_limit=100, error_limit=200):
    """Only browser rendering is bounded; validation and totals cover all rows."""
    public = {key: value for key, value in result.items() if key not in ('_plan', 'fingerprint', 'rows', 'errors')}
    offset = max(0, int(row_offset)); limit = max(1, min(250, int(row_limit)))
    public.update(rows=result['rows'][offset:offset + limit], preview_offset=offset,
        preview_limit=limit, preview_truncated=offset + limit < len(result['rows']),
        errors=result['errors'] if error_limit is None else result['errors'][:error_limit],
        errors_truncated=error_limit is not None and len(result['errors']) > error_limit)
    return public


def apply_preview(result, user, *, upload_reference):
    """Stage the freshly locked/revalidated plan; caller commits exactly once."""
    from .operations_services import ensure_workflow, record_history, apply_import_workflow
    if not result['ok']:
        raise InvoiceValidationError('Excel validation failed. Nothing was imported.', errors=result['errors'], line_count=result['line_count'])
    plan = result['_plan']; groups = list(plan['groups'].values())
    total_new = sum(r['saved'] is None for group in groups for r in group['line_rows'])
    line_refs = iter(reserve_serial_references('INL', total_new))
    matches = defaultdict(list); touched = []
    for group in groups:
        invoice = group['invoice']; new_header = invoice is None
        group['mutates'] = bool(new_header or group.get('changed') or any(r['saved'] is None for r in group['line_rows']))
        if not group['mutates']:
            group['written_invoice'] = invoice; touched.append(str(invoice.id))
            continue
        if new_header:
            invoice = Invoice(invoice_number=group['number'], invoice_number_norm=group['norm'],
                invoice_date=date.fromisoformat(group['invoice_date']) if group['invoice_date'] else None,
                currency=group['currency'], status='ACTIVE', gr_status='NO', receipt=False, paid=False,
                created_by_user_id=user.id, updated_by_user_id=user.id)
            db.session.add(invoice); db.session.flush()
        previous_date = str(invoice.invoice_date) if invoice.invoice_date else None
        if group['date_changed']:
            invoice.invoice_date = date.fromisoformat(group['invoice_date'])
        added = []
        for row in group['line_rows']:
            if row['saved']:
                continue
            line, finance = row['line'], row['finance']
            issued = InvoiceLine(invoice_id=invoice.id, operations_order_id=line.operations_order_id,
                operations_order_line_id=line.id, item_id=line.item_id, purchase_order_id=None, purchase_order_line_id=None,
                line_ref=next(line_refs), invoice_qty=row['quantity'], cancelled_qty=0,
                delivery_classification=row['invoice_classification'],
                net_unit_price=finance['net_unit_price'], vat_rate=finance['vat_rate'], financial_review=False,
                unit_price=finance['unit_price'], line_value=finance['line_value'],
                tender_snapshot=optional_text(line.tender, max_length=180),
                hospital_store_snapshot=optional_text(line.facility_name or line.hospital, max_length=300),
                sales_rep_user_id=finance['sales_rep_user_id'], sales_rep_name_snapshot=finance['sales_rep_name_snapshot'])
            db.session.add(issued); added.append(issued)
            if row['mode'] == 'HISTORICAL':
                matches[row['reason']].append((plan['openings'][int(line.id)].opening, issued, row['quantity']))
        db.session.flush()
        workflow = ensure_workflow(invoice, user)
        if new_header:
            workflow.pending_since = invoice.created_at
            record_history(invoice, user, 'INVOICE_CREATED', {}, {'invoice_number': invoice.invoice_number,
                'invoice_date': invoice.invoice_date, 'currency': invoice.currency,
                'line_references': [l.line_ref for l in added], 'import_reference': upload_reference,
                'delivery_classifications': [{'invoice_line_id':str(l.id), 'classification':l.delivery_classification} for l in added]})
        elif added or group['date_changed']:
            record_history(invoice, user, 'INVOICE_IMPORTED_UPDATE', {'invoice_date': previous_date},
                {'invoice_date': invoice.invoice_date, 'added_line_references': [l.line_ref for l in added],
                 'import_reference': upload_reference,
                 'delivery_classifications': [{'invoice_line_id':str(l.id), 'classification':l.delivery_classification} for l in added]}, 'Validated universal Excel import')
            invoice.workflow_version = int(invoice.workflow_version) + 1
            invoice.updated_by_user_id = user.id; invoice.updated_at = utcnow()
        group['written_invoice'] = invoice; touched.append(str(invoice.id))
    db.session.flush()
    for reason, pairs in matches.items():
        add_invoice_matches(pairs, actor=user, reason=reason)
    db.session.flush()
    # Stage all submission/GR relationships before final-PO approval and payment,
    # so sibling invoices in the same workbook see the complete proposed state.
    for group in groups:
        if not group['mutates'] or not group['workflow_preview'].get('changed'):
            continue
        invoice = group['written_invoice']
        stage_values = {key: value for key, value in group['import_values'].items()
            if key not in ('nupco_invoice_number', 'payment_status', 'payment_date')}
        apply_import_workflow(user, invoice.id, operation_type=group['operation_type'],
            values=stage_values, expected_version=int(invoice.workflow_version),
            reason=f'Universal Excel import {upload_reference}')
    for group in groups:
        if not group['mutates'] or not group['workflow_preview'].get('changed'):
            continue
        invoice = group['written_invoice']
        apply_import_workflow(user, invoice.id, operation_type=group['operation_type'],
            values=group['import_values'], expected_version=int(invoice.workflow_version),
            reason=f'Universal Excel import {upload_reference}')
    audit = add_audit_event(module='INVOICES', action='INVOICE_XLSX_ROWS_APPLIED', entity_type='InvoiceImport',
        reference=upload_reference, actor_id=user.id,
        summary=f'{upload_reference}: validated universal import processed {len(groups)} invoice headers and {result["line_count"]} uploaded rows.',
        metadata={'invoice_ids': touched, 'summary': result['summary'], 'fingerprint': result['fingerprint'],
            'invoice_classification': plan['options']['invoice_classification'],
            'opening_modes': plan['options']['opening_modes']})
    db.session.flush()
    return {'invoice_count': len(groups), 'line_count': result['line_count'], 'invoice_ids': touched,
        'summary': result['summary'], 'upload_reference': upload_reference, 'upload_id': str(audit.id),
        'invoice_classification': plan['options']['invoice_classification']}
