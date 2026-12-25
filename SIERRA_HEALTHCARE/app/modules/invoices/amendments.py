"""Reviewed financial invoice amendments using the canonical delivery service.

An invoice keeps its header and issued line history. Quantity-only changes retain
the issued line identity and price snapshot. A changed PO, item or authorized
manual price retires the old effective quantity and adds a new permanent line;
the original issued snapshot, cancellations and physical deliveries are intact.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP, localcontext
from hmac import compare_digest
from math import ceil
import re

from sqlalchemy import func, or_, select

from SIERRA_HEALTHCARE.app.core.references import reserve_serial_references
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize, begin_action
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.historical_openings.models import OpeningInvoiceMatch
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from .manual import (
    _context, _fingerprint, _line_statement, _options, _page, _search_pattern,
    MAX_MANUAL_LINES, _item_statement, _item_fingerprint, item_options,
    _review_digest, DIRECT_CUSTOMERS, review_token, validate_review_token,
)
from .models import Invoice, InvoiceLine, InvoiceWorkflow, InvoicePayment
from .operations_services import (
    _advance, _load_invoice, integer, permissions, record_history, register_row,
    text_value, ensure_workflow,
)
from .services import (
    InvoiceValidationError, _load_locked_lines, canonical_financial_snapshot,
    direct_financial_snapshot, invoice_line_amounts, optional_text, validate_invoice_total,
    normalize_invoice_number, invoice_number_exists, normalize_e_inv_number,
)

MONEY = Decimal('0.001')
BIGINT_MAX = 9223372036854775807


def _authorize(user):
    authorize(user, 'invoices', edit=True)
    if not permissions(user).get('amend'):
        raise PermissionError('Invoice editing and invoice workflow editing permissions are required to amend an invoice.')


def blocked_reason(invoice, workflow, row):
    """Shared action availability and final fiscal restrictions."""
    if invoice.is_deleted:
        return 'Deleted invoices are read-only. Create a new invoice identity to reuse its released number.'
    if invoice.status != 'ACTIVE' or not row['total_qty']:
        return 'Cancelled invoices are read-only. Use the existing financial correction workflow.'
    if invoice.external_reconciliation_required or row['review_required']:
        return 'Complete the existing invoice financial or reference review before amending this invoice.'
    if not invoice.invoice_date or invoice.currency != 'SAR':
        return 'Complete the authorized invoice date or currency review before amendment.'
    if invoice.paid or invoice.payment_date or (workflow and workflow.payment_status != 'PENDING'):
        return 'This invoice has payment records. Use the existing financial correction and reconciliation workflow.'
    if row.get('final_submission_recorded') or (workflow and (
            workflow.nupco_invoice_number or workflow.hospital_approval_status == 'APPROVED')):
        return 'This invoice is finalized externally. Use the existing authorized financial correction workflow.'
    return None


def _load(user, invoice_id, *, lock=False, expected_version=None):
    _authorize(user)
    invoice, lines = _load_invoice(user, invoice_id, lock=lock, expected_version=expected_version, active=True)
    row = register_row(user, invoice_id)
    workflow = db.session.scalar(select(InvoiceWorkflow).where(InvoiceWorkflow.invoice_id == invoice_id))
    from ..celiac_notes.source import require_independent
    require_independent([invoice.id])
    issue = blocked_reason(invoice, workflow, row)
    if issue:
        raise InvoiceValidationError(issue)
    if db.session.scalar(select(InvoicePayment.id).where(InvoicePayment.invoice_id == invoice_id,
            (InvoicePayment.status.in_(('PARTIAL', 'PAID'))) | (InvoicePayment.amount > 0)).limit(1)):
        raise InvoiceValidationError('Recorded payments must be corrected through the existing financial reconciliation workflow.')
    if any(line.effective_qty and line.financial_review_required for line in lines):
        raise InvoiceValidationError('Complete the existing financial snapshot review before amending these items.')
    return invoice, lines, workflow, row


def _current_lines(lines):
    return [line for line in lines if line.effective_qty > 0]


def _normal_text(value):
    return ' '.join(str(value or '').split()).casefold()


def _amounts(line, qty):
    """Recalculate this issued line using its immutable net price and VAT."""
    if line.financial_review_required:
        raise InvoiceValidationError('An issued financial snapshot needs review before amendment.')
    with localcontext() as context:
        context.prec = 64
        net = (Decimal(qty) * Decimal(line.net_unit_price)).quantize(MONEY, rounding=ROUND_HALF_UP)
        vat = (net * Decimal(line.vat_rate) / Decimal(100)).quantize(MONEY, rounding=ROUND_HALF_UP)
        total = net + vat
    if total >= Decimal('10000000000000000000'):
        raise InvoiceValidationError('The revised invoice amount exceeds the supported monetary range.')
    return {'net_unit_price': Decimal(line.net_unit_price), 'vat_rate': Decimal(line.vat_rate),
        'unit_price': Decimal(line.unit_price), 'net_value': net, 'vat_value': vat, 'total_value': total}


def _line_fingerprint(line):
    return _review_digest({'invoice_line_id': str(line.id), 'invoice_id': str(line.invoice_id),
        'operations_order_id': str(line.operations_order_id) if line.operations_order_id else None,
        'operations_line_id': str(line.operations_order_line_id) if line.operations_order_line_id else None,
        'item_id': str(line.item_id), 'effective_qty': str(line.effective_qty),
        'net_unit_price': format(Decimal(line.net_unit_price).normalize(), 'f'),
        'vat_rate': format(Decimal(line.vat_rate).normalize(), 'f'),
        'item': _item_fingerprint(line.item)})


def _direct_revised_amounts(line, qty, entry, *, money_hidden=False):
    """Keep an unchanged issued tax/price snapshot; validate only manual edits."""
    price, rate = Decimal(line.net_unit_price), Decimal(line.vat_rate)
    edits = {}
    for field, previous in (('unit_price', price), ('vat_rate', rate)):
        if field not in entry:
            continue
        try:
            value = Decimal(entry[field])
        except Exception:
            raise InvoiceValidationError('Enter valid financial values.') from None
        if not value.is_finite():
            raise InvoiceValidationError('Enter finite financial values.')
        if value != previous:
            edits[field] = value
    if not edits:
        return _amounts(line, qty), True
    if money_hidden:
        raise PermissionError('You do not have permission to change manual financial values.')
    from SIERRA_HEALTHCARE.app.modules.operations.entry_rules import money, EntryValidationError
    from SIERRA_HEALTHCARE.app.modules.operations.services import parse_vat_rate, OperationsValidationError
    try:
        if 'unit_price' in edits:
            price = money(entry['unit_price'], 'Unit Price', optional=False)
        if 'vat_rate' in edits:
            rate = Decimal(parse_vat_rate(format(edits['vat_rate'].normalize(), 'f')))
    except (EntryValidationError, OperationsValidationError) as exc:
        raise InvoiceValidationError(str(exc)) from None
    return dict(invoice_line_amounts(qty, price, rate), currency='SAR'), False


def _direct_fingerprint(line):
    """Compatibility name retained for callers of the previous amendment API."""
    return _line_fingerprint(line)


def _direct_no_po(invoice_id):
    return bool(db.session.scalar(select(InvoiceWorkflow.id).where(
        InvoiceWorkflow.invoice_id == invoice_id,
        InvoiceWorkflow.resolved_operation_type == DIRECT_CUSTOMERS,
        ~select(InvoiceLine.id).where(InvoiceLine.invoice_id == invoice_id,
            InvoiceLine.effective_qty > 0, InvoiceLine.operations_order_line_id.is_not(None)).exists())))


def _normalize(payload, *, direct=None):
    if not isinstance(payload, dict):
        raise InvoiceValidationError('Provide valid amendment information.')
    version = payload.get('expected_version')
    if type(version) is not int or version < 1:
        raise InvoiceValidationError('Reload the invoice before amending it.')
    reason = text_value(payload.get('reason'), 'Amendment reason', 4000)
    if not reason:
        raise InvoiceValidationError('An amendment reason is required.')
    raw = payload.get('lines')
    if not isinstance(raw, list) or not 1 <= len(raw) <= MAX_MANUAL_LINES * 2:
        raise InvoiceValidationError(f'Provide up to {MAX_MANUAL_LINES} revised invoice item rows.')
    rows = []
    seen_keys, seen_existing = set(), set()
    for raw_row in raw:
        if not isinstance(raw_row, dict):
            raise InvoiceValidationError('Invalid amendment line.')
        entry = {'invoice_qty': integer(raw_row.get('invoice_qty'), 'Revised Invoice Qty', allow_zero=True)}
        for field, label in (('invoice_line_id', 'Invoice Line ID'), ('operations_line_id', 'Sales PO Line ID'),
                ('item_id', 'Item ID')):
            if field in raw_row:
                entry[field] = integer(raw_row[field], label) if raw_row[field] not in (None, '') else None
        issued = entry.get('invoice_line_id')
        if issued:
            if issued in seen_existing:
                raise InvoiceValidationError('An issued Invoice Line may appear only once in this amendment.')
            seen_existing.add(issued)
        key = raw_row.get('key')
        if key is not None and (not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', key)):
            raise InvoiceValidationError('Every amendment item needs a stable technical identifier.')
        if key:
            if key in seen_keys:
                raise InvoiceValidationError('An amendment item identifier may appear only once.')
            seen_keys.add(key)
            entry['key'] = key
        fingerprint = raw_row.get('source_fingerprint')
        if fingerprint is not None and (not isinstance(fingerprint, str) or not re.fullmatch(r'[0-9a-f]{64}', fingerprint)):
            raise InvoiceValidationError('The item source changed. Reload its actual information.')
        if fingerprint:
            entry['source_fingerprint'] = fingerprint
        for field in ('unit_price', 'vat_rate'):
            value = raw_row.get(field)
            if value not in (None, ''):
                if not isinstance(value, (str, int, float)):
                    raise InvoiceValidationError('Enter valid financial values.')
                entry[field] = str(value)
        rows.append(entry)
    if not any(entry['invoice_qty'] for entry in rows):
        raise InvoiceValidationError('Keep at least one positive invoice item. Use Cancel Invoice to cancel the entire invoice.')
    if sum(bool(entry['invoice_qty']) for entry in rows) > MAX_MANUAL_LINES:
        raise InvoiceValidationError(f'An invoice may contain at most {MAX_MANUAL_LINES} active item rows.')
    order_supplied = 'operations_order_id' in payload
    order_id = (integer(payload['operations_order_id'], 'Sales PO ID')
        if payload.get('operations_order_id') not in (None, '') else None)
    reconciliation = payload.get('reconciliation')
    if reconciliation is not None and not isinstance(reconciliation, dict):
        raise InvoiceValidationError('Provide a valid delivery reconciliation correction.')
    number_supplied = 'invoice_number' in payload
    revised_number, revised_norm = (normalize_invoice_number(payload['invoice_number'])
        if number_supplied else (None, None))
    e_inv_supplied = 'e_inv_number' in payload
    revised_e_inv_number = normalize_e_inv_number(payload.get('e_inv_number')) if e_inv_supplied else None
    return {'version': version, 'reason': reason, 'rows': rows, 'order_id': order_id,
        'order_supplied': order_supplied, 'reconciliation': reconciliation,
        'number_supplied': number_supplied, 'revised_number': revised_number,
        'revised_number_norm': revised_norm, 'e_inv_supplied': e_inv_supplied,
        'revised_e_inv_number': revised_e_inv_number}


def _historical_matches(lines, *, lock=False):
    ids = [line.id for line in lines]
    if not ids:
        return {}
    statement = select(OpeningInvoiceMatch).where(OpeningInvoiceMatch.invoice_line_id.in_(ids)).order_by(OpeningInvoiceMatch.id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    return {match.invoice_line_id: match for match in db.session.scalars(statement)}


def _capacity(user, lines, source_ids):
    """Financial capacity plus this invoice's own exact effective contribution."""
    from .commitments import source_capacity_by_line_ids
    ids = sorted(set(source_ids))
    tracking = tracking_quantity_snapshots_by_line_ids(ids)
    available = source_capacity_by_line_ids(user, tracking, financial=True)
    matches = _historical_matches(lines)
    current_qty, own_new, historical, recorded_match = defaultdict(int), defaultdict(int), defaultdict(int), defaultdict(int)
    for line in lines:
        identity = line.operations_order_line_id
        if identity is None:
            continue
        qty = line.effective_qty
        matched = min(qty, int(matches[line.id].matched_qty)) if line.id in matches else 0
        current_qty[identity] += qty
        own_new[identity] += qty - matched
        historical[identity] += matched
        if line.id in matches:
            recorded_match[identity] += int(matches[line.id].matched_qty)
    future_historical = dict(historical)
    if recorded_match:
        from SIERRA_HEALTHCARE.app.modules.historical_openings.services import opening_states, OpeningValidationError
        try:
            states = opening_states(recorded_match)
        except OpeningValidationError as exc:
            raise InvoiceValidationError(str(exc)) from None
        for identity, count in recorded_match.items():
            if identity in states:
                future_historical[identity] = min(count, historical[identity] + states[identity].unmatched_qty)
    limits = {}
    for identity in ids:
        # Bookings/holds are operational commitments and confer no second
        # financial credit. All repeated invoice rows are aggregated above.
        room = int(available.get(identity, 0)) + own_new[identity]
        limits[identity] = {'capacity': room, 'own_contribution': own_new[identity],
            'historical_qty': historical[identity], 'existing_qty': current_qty[identity],
            'max_qty': max(current_qty[identity], max(0, room) + future_historical.get(identity, 0)),
            'remaining_qty': int(tracking[identity].remaining_qty) if identity in tracking else 0}
    return limits, matches


def _existing_public(line, *, include_money=True):
    source = line.operations_line
    context = _context(source) if source is not None else {}
    if line.workflow_family_snapshot:
        from .reference_workflow import FAMILY_LABELS
        family = line.workflow_family_snapshot
        operation = line.operation_type_snapshot
        context.update(po_type=line.po_type_name_snapshot, operation_type=operation,
            workflow_family=family, route_label=FAMILY_LABELS.get(family, 'Review'),
            marketplace_asn_po=operation == 'marketplace' and family == 'asn')
    return {'key': 'line-' + str(line.id), 'invoice_line_id': str(line.id),
        'operations_order_id': str(line.operations_order_id) if line.operations_order_id else None,
        'operations_line_id': str(line.operations_order_line_id) if line.operations_order_line_id else None,
        'po_number': line.operations_order.external_po_number if line.operations_order is not None else None,
        'line_number': source.line_number if source is not None else None,
        'item_id': str(line.item_id), 'item_name': line.item.item_name, 'item_code': line.item.item_code,
        'nupco_code': line.item.nupco_code, 'existing_qty': str(line.effective_qty),
        'invoice_qty': str(line.effective_qty), 'min_qty': '0', 'max_qty': str(BIGINT_MAX),
        'net_unit_price': str(line.net_unit_price) if include_money else None,
        'vat_rate': str(line.vat_rate) if include_money else None,
        'source_fingerprint': _line_fingerprint(line), 'currency': line.invoice.currency,
        'delivery_classification': line.delivery_classification, **context}


def _invoice_metadata(invoice, lines, row):
    current = _current_lines(lines)
    orders = {line.operations_order_id for line in current if line.operations_order_id is not None}
    po_numbers = sorted({line.operations_order.external_po_number for line in current if line.operations_order is not None})
    return {'id': str(invoice.id), 'invoice_number': invoice.invoice_number, 'e_inv_number': invoice.e_inv_number,
        'invoice_date': invoice.invoice_date.isoformat(), 'version': invoice.workflow_version,
        'operation_type': row['operation_type'], 'customer_name': invoice.customer_name,
        'city': invoice.city, 'customer_reference': invoice.customer_reference, 'currency': invoice.currency,
        'operations_order_id': str(next(iter(orders))) if len(orders) == 1 else None,
        'po_number': po_numbers[0] if len(po_numbers) == 1 else ' / '.join(po_numbers) or None,
        'po_numbers': po_numbers, 'facility_name': row['facility'], 'area': row['area']}


def options(user, invoice_id, *, include_money=True, operations_order_id=None, order_supplied=False,
        query='', page=1, per_page=10):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.reconciliation import amendment_context
    invoice, lines, workflow, row = _load(user, invoice_id)
    current = _current_lines(lines)
    metadata = _invoice_metadata(invoice, lines, row)
    existing = [_existing_public(line, include_money=include_money) for line in current]
    page, per_page = _page(page, per_page)
    if order_supplied:
        order_id = integer(operations_order_id, 'Sales PO ID') if operations_order_id not in (None, '') else None
    else:
        order_id = int(metadata['operations_order_id']) if metadata['operations_order_id'] else None
    results, problems, total = [], [], 0
    if order_id is not None:
        statement = _line_statement(user).where(OperationsOrderLine.operations_order_id == order_id)
        pattern = _search_pattern(query)
        if pattern:
            statement = statement.where(or_(Item.item_name.ilike(pattern, escape='\\'),
                Item.item_code.ilike(pattern, escape='\\'), (Item.nupco_code.ilike(pattern, escape='\\') | Item.nupco_shared_code.ilike(pattern, escape='\\')),
                OperationsOrderLine.line_number.ilike(pattern, escape='\\')))
        ids = list(db.session.scalars(statement.with_only_columns(OperationsOrderLine.id).order_by(OperationsOrderLine.id)))
        limits, _ = _capacity(user, current, ids)
        # Inspect small scalar source facts for eligibility; full ORM rows are
        # loaded only for the requested page.
        from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
        facts = list(db.session.execute(statement.outerjoin(POType, POType.id == OperationsOrderLine.po_type_id)
            .with_only_columns(OperationsOrderLine.id, OperationsOrderLine.line_number,
                OperationsOrderLine.price_wo_vat, OperationsOrderLine.vat_rate,
                OperationsOrderLine.delivery_mode, OperationsOrderLine.delivery_location,
                POType.workflow_key.label('type_workflow'), POType.canonical_type_id,
                func.coalesce(POType.name, OperationsOrderLine.type).label('type_name'))
            .order_by(OperationsOrderLine.id)))
        from .operations_services import operation_key
        celiac_ids = set(db.session.scalars(select(POType.id).where(POType.workflow_key == 'CELIAC_TENDER')))
        eligible = []
        from .destination import validate_destination
        for fact in facts:
            try:
                place = validate_destination(fact)
                if row['operation_type'] == DIRECT_CUSTOMERS and place == 'nupco':
                    raise InvoiceValidationError(f'Line {fact.line_number} requires ASN invoicing.')
            except InvoiceValidationError as exc:
                if len(problems) < 20: problems.append(str(exc))
                continue
            operation = ('celiac_tender' if fact.type_workflow == 'CELIAC_TENDER' or fact.canonical_type_id in celiac_ids
                else operation_key(fact.type_name))
            if operation == 'review' and place != 'nupco':
                if len(problems) < 20:
                    problems.append(f'Line {fact.line_number}: unsupported or missing canonical PO Type {fact.type_name!r}. Correct this source PO line before adding it.')
                continue
            if limits[fact.id]['max_qty'] <= 0:
                continue
            if fact.price_wo_vat is None or fact.vat_rate is None:
                if len(problems) < 20:
                    problems.append(f'Line {fact.line_number}: record canonical net price and VAT before adding it.')
                continue
            eligible.append(fact.id)
        total = len(eligible)
        pages = max(1, ceil(total / per_page)); page = min(page, pages)
        selected = eligible[(page - 1) * per_page:page * per_page]
        sources = list(db.session.scalars(_line_statement(user).where(OperationsOrderLine.id.in_(selected))
            .options(*_options()).order_by(OperationsOrderLine.id))) if selected else []
        by_source = defaultdict(list)
        for line in current:
            if line.operations_order_line_id is not None:
                by_source[line.operations_order_line_id].append(line)
        for source in sources:
            old = by_source.get(source.id, [])
            issued = old[0] if len(old) == 1 and old[0].item_id == source.item_id else None
            finance = _amounts(issued, 1) if issued else canonical_financial_snapshot(source, 1, currency=invoice.currency, default_missing=False)
            limit = limits[source.id]
            results.append({'key': 'line-' + str(issued.id) if issued else 'po-' + str(source.id),
                'invoice_line_id': str(issued.id) if issued else None,
                'operations_order_id': str(source.operations_order_id), 'operations_line_id': str(source.id),
                'po_number': source.order.external_po_number, 'line_number': source.line_number,
                'item_id': str(source.item_id), 'item_name': source.item.item_name, 'item_code': source.item.item_code,
                'nupco_code': source.item.nupco_code, 'currency': invoice.currency,
                'existing_qty': str(issued.effective_qty) if issued else '0',
                'max_qty': str(limit['max_qty']), 'min_qty': '0', 'remaining_qty': str(max(0, limit['remaining_qty'])),
                'net_unit_price': str(finance['net_unit_price']) if include_money else None,
                'vat_rate': str(finance['vat_rate']) if include_money else None,
                'source_fingerprint': _line_fingerprint(issued) if issued else _fingerprint(source),
                **_context(source)})
    elif row['operation_type'] == DIRECT_CUSTOMERS and not permissions(user)['money_hidden']:
        catalogue = item_options(user, query, page=page, per_page=per_page)
        results, total, page, problems = catalogue['results'], catalogue['total'], catalogue['page'], catalogue['source_errors']
        for entry in results:
            entry['key'] = 'item-' + entry['item_id']
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_booking_coverage_evidence
    return {'invoice': metadata, 'results': results, 'existing_lines': existing, 'source_errors': problems,
        'total': total, 'page': page, 'pages': max(1, ceil(total / per_page)), 'per_page': per_page,
        'selected_operations_order_id': str(order_id) if order_id else None,
        'can_manual_price': not permissions(user)['money_hidden'] and row['operation_type'] == DIRECT_CUSTOMERS,
        'connections': amendment_context(user, invoice.id),
        'booking_connections': invoice_booking_coverage_evidence(invoice.id)}


def _resolve_requested(normalized, invoice, current):
    existing_by_id = {line.id: line for line in current}
    by_source, by_item = defaultdict(list), defaultdict(list)
    for line in current:
        if line.operations_order_line_id is not None:
            by_source[line.operations_order_line_id].append(line)
        else:
            by_item[line.item_id].append(line)
    resolved = []
    claimed, keys = set(), set()
    for raw in normalized['rows']:
        entry = dict(raw)
        issued_id = entry.get('invoice_line_id')
        if issued_id and issued_id not in existing_by_id:
            raise InvoiceValidationError('Select an active Invoice Line belonging to this invoice; issued historical lines remain in its history.')
        old = existing_by_id.get(issued_id)
        if not old and entry.get('operations_line_id') and len(by_source[entry['operations_line_id']]) == 1:
            old = by_source[entry['operations_line_id']][0]
        if not old and not entry.get('operations_line_id') and entry.get('item_id') and len(by_item[entry['item_id']]) == 1:
            old = by_item[entry['item_id']][0]
        if old:
            if old.id in claimed:
                raise InvoiceValidationError('An issued Invoice Line may appear only once.')
            claimed.add(old.id)
        if 'operations_line_id' not in entry:
            if old and (not normalized['order_supplied'] or normalized['order_id'] == old.operations_order_id):
                entry['operations_line_id'] = old.operations_order_line_id
            elif normalized['order_supplied'] and normalized['order_id'] is None:
                entry['operations_line_id'] = None
            elif entry['invoice_qty']:
                raise InvoiceValidationError('Select the actual revised Sales PO Line; old line identities are not inferred for a new PO.')
        if entry.get('item_id') is None and old:
            entry['item_id'] = old.item_id
        entry['old'] = old
        key = entry.get('key') or ('line-' + str(old.id) if old else
            'po-' + str(entry['operations_line_id']) if entry.get('operations_line_id') else
            'item-' + str(entry.get('item_id') or 'missing'))
        if key in keys:
            raise InvoiceValidationError('Every proposed invoice line needs a distinct technical identifier.')
        keys.add(key); entry['key'] = key
        resolved.append(entry)
    return resolved


def _validate_customers(invoice, current, prepared):
    actual = set()
    if _normal_text(invoice.customer_name):
        actual.add(_normal_text(invoice.customer_name))
    else:
        for line in current:
            value = line.hospital_store_snapshot
            if not value and line.operations_line is not None:
                value = line.operations_line.facility_name or line.operations_line.hospital
            if _normal_text(value):
                actual.add(_normal_text(value))
    proposed = {_normal_text(entry['source'].facility_name or entry['source'].hospital)
        for entry in prepared if entry['qty'] and not entry['direct']
        and _normal_text(entry['source'].facility_name or entry['source'].hospital)}
    if actual and proposed - actual:
        raise InvoiceValidationError('The revised Sales PO belongs to a different customer or facility. Select an eligible PO for this invoice’s actual customer.')
    if len(proposed) > 1 and not proposed.issubset(actual):
        raise InvoiceValidationError('The revised items must preserve this invoice’s actual customer relationship.')


def _prepare(user, invoice_id, payload, *, lock=False):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.reconciliation import (
        validate_invoice_amendment, validate_booking_amendment, lock_amendment_scope,
    )
    normalized = _normalize(payload)
    invoice, lines, workflow, row = _load(user, invoice_id, expected_version=normalized['version'])
    current = _current_lines(lines)
    requested = _resolve_requested(normalized, invoice, current)
    requested_source_ids = {entry['operations_line_id'] for entry in requested if entry.get('operations_line_id') is not None}
    all_source_ids = requested_source_ids | {line.operations_order_line_id for line in current if line.operations_order_line_id is not None}
    if lock:
        lock_amendment_scope(user, invoice_id, all_source_ids, normalized['reconciliation'])
        _load_locked_lines(all_source_ids)
        invoice, lines, workflow, row = _load(user, invoice_id, lock=True, expected_version=normalized['version'])
        current = _current_lines(lines)
        requested = _resolve_requested(normalized, invoice, current)
    normalized['revised_number'] = (normalized['revised_number'] if normalized['number_supplied']
        else invoice.invoice_number)
    normalized['revised_number_norm'] = (normalized['revised_number_norm'] if normalized['number_supplied']
        else invoice.invoice_number_norm)
    normalized['number_changed'] = normalized['revised_number'] != invoice.invoice_number
    normalized['revised_e_inv_number'] = (normalized['revised_e_inv_number'] if normalized['e_inv_supplied']
        else invoice.e_inv_number)
    normalized['e_inv_changed'] = normalized['revised_e_inv_number'] != invoice.e_inv_number
    if invoice_number_exists(normalized['revised_number'], exclude_invoice_id=invoice.id):
        raise InvoiceValidationError('Invoice Number already belongs to another invoice. Enter an available number.')
    sources = {source.id: source for source in db.session.scalars(select(OperationsOrderLine)
        .where(OperationsOrderLine.id.in_(all_source_ids)).options(*_options()))} if all_source_ids else {}
    eligible = set(db.session.scalars(_line_statement(user).where(OperationsOrderLine.id.in_(requested_source_ids))
        .with_only_columns(OperationsOrderLine.id))) if requested_source_ids else set()
    direct = row['operation_type'] == DIRECT_CUSTOMERS
    money_hidden = permissions(user)['money_hidden']
    no_po_item_ids = {entry.get('item_id') for entry in requested if entry['invoice_qty'] and not entry.get('operations_line_id')}
    if None in no_po_item_ids:
        raise InvoiceValidationError('Select an actual Item Master item for each Direct Customers row.')
    item_ids_to_check = {entry['item_id'] for entry in requested if entry['invoice_qty']
        and not entry.get('operations_line_id') and (not entry['old'] or
            entry['old'].item_id != entry['item_id'] or entry['old'].operations_order_line_id is not None)}
    new_items = {}
    if item_ids_to_check:
        statement = _item_statement(user).where(Item.id.in_(sorted(item_ids_to_check))).order_by(Item.id)
        if lock:
            statement = statement.with_for_update(read=True, of=Item).execution_options(populate_existing=True)
        new_items = {item.id: item for item in db.session.scalars(statement)}
        if set(new_items) != item_ids_to_check:
            raise InvoiceValidationError('A selected Item Master record is inactive, missing or outside your authorized scope.')
    limits, matches = _capacity(user, current, all_source_ids)
    if lock:
        matches = _historical_matches(current, lock=True)
    prepared, positive, retained_ids = [], [], set()
    used_sources = defaultdict(list)
    for entry in requested:
        qty, old = entry['invoice_qty'], entry['old']
        if not qty:
            continue
        source_id = entry.get('operations_line_id')
        is_direct = source_id is None
        if is_direct:
            if not direct:
                raise InvoiceValidationError('Only Direct Customers invoices can be amended without a Sales PO.')
            source = (old.item if old and old.item_id == entry['item_id'] else new_items.get(entry['item_id']))
            if source is None:
                raise InvoiceValidationError('Select an authorized actual Item Master record.')
            same_identity = bool(old and old.operations_order_line_id is None and old.item_id == source.id)
            if qty > (old.effective_qty if same_identity else 0) and not source.is_active:
                raise InvoiceValidationError('An inactive item cannot receive additional invoice quantity.')
            if same_identity:
                finance, same_finance = _direct_revised_amounts(old, qty, entry, money_hidden=money_hidden)
            else:
                if money_hidden:
                    raise PermissionError('Direct item and price changes require permission to view and enter financial values.')
                finance = direct_financial_snapshot(qty, entry.get('unit_price'), entry.get('vat_rate'))
                same_finance = False
            candidate_fingerprints = [_item_fingerprint(source)]
            if old and same_identity:
                candidate_fingerprints.append(_line_fingerprint(old))
            target_item_id, target_po = source.id, None
        else:
            source = sources.get(source_id)
            if source is None:
                raise InvoiceValidationError('A selected Sales PO Line does not exist.')
            same_identity = bool(old and old.operations_order_line_id == source.id and old.operations_order_id == source.operations_order_id
                and old.item_id == source.item_id)
            if source.id not in eligible and not (same_identity and qty <= old.effective_qty):
                raise InvoiceValidationError('A revised Sales PO Line is inactive, cancelled, closed or outside your authorized scope.')
            if not same_identity or qty>old.effective_qty:
                from .destination import validate_destination
                from .line_workflows import line_family
                place = validate_destination(source)
                if direct and place=='nupco':
                    raise InvoiceValidationError(f'Line {source.line_number} requires ASN invoicing.')
                if same_identity and line_family(source)!=line_family(old) and not direct:
                    raise InvoiceValidationError(f'Line {source.line_number} now has a different destination workflow. Invoice additional quantities separately.')
            if _context(source)['operation_type'] == 'review':
                saved_type = (source.po_type.name if source.po_type else None) or source.type
                raise InvoiceValidationError(f'PO {source.order.external_po_number} / Line {source.line_number}: '
                    f'unsupported or missing canonical PO Type {saved_type!r}. Correct this source PO line before amending it.')
            if entry.get('item_id') is not None and (not old or not same_identity) and entry['item_id'] != source.item_id:
                raise InvoiceValidationError('The proposed Item ID does not match the actual selected Sales PO Line.')
            finance = _amounts(old, qty) if same_identity else canonical_financial_snapshot(source, qty, currency=invoice.currency, default_missing=False)
            for field, amount in (('unit_price', finance['net_unit_price']), ('vat_rate', finance['vat_rate'])):
                if field in entry:
                    try:
                        supplied = Decimal(entry[field])
                    except Exception:
                        raise InvoiceValidationError('Enter valid financial values.') from None
                    if not supplied.is_finite() or supplied != amount:
                        raise InvoiceValidationError('PO-linked prices and VAT follow their authoritative snapshots. Select the applicable PO line; manual prices apply only without a PO.')
            same_finance = same_identity
            candidate_fingerprints = [_fingerprint(source)]
            if old and same_identity:
                candidate_fingerprints.append(_line_fingerprint(old))
            target_item_id, target_po = source.item_id, source.operations_order_id
        fingerprint = entry.get('source_fingerprint')
        if fingerprint and not any(compare_digest(fingerprint, expected) for expected in candidate_fingerprints):
            raise InvoiceValidationError('The selected item or PO information changed. Reload that item and review the amendment again.')
        keep = bool(old and same_identity and same_finance)
        if keep:
            retained_ids.add(old.id)
            if qty > BIGINT_MAX - int(old.cancelled_qty or 0):
                raise InvoiceValidationError('The revised quantity exceeds the supported range.')
        prior_qty = old.effective_qty if old else 0
        inherited_match = matches.get(old.id) if old and old.operations_order_line_id == source_id else None
        matched_qty = min(qty, int(inherited_match.matched_qty)) if inherited_match else 0
        prepared_entry = {'key': entry['key'], 'source': source, 'existing': old if keep else None,
            'replaces': old if old and not keep else None, 'qty': qty, 'finance': finance,
            'previous_qty': prior_qty, 'direct': is_direct, 'invoice_direct':direct, 'matched_qty': matched_qty,
            'opening_match': inherited_match if not keep else None}
        prepared.append(prepared_entry)
        used_sources[('item', target_item_id) if is_direct else ('po', source_id)].append(prepared_entry)
        positive.append({'key': entry['key'], 'invoice_line_id': old.id if keep else None,
            'replaces_invoice_line_id': old.id if old and not keep else None,
            'item_id': target_item_id, 'operations_order_id': target_po,
            'operations_order_line_id': source_id, 'qty': qty,
            'customer_name': invoice.customer_name or (source.facility_name or source.hospital if not is_direct else '') or row['facility'],
            'city': invoice.city or (source.area if not is_direct else '') or row['area']})
    # Quantity-only edits keep the issued route; a new source resolves its own
    # saved PO setting. Existing processing cannot be reinterpreted by replacing
    # a line with one from an incompatible workflow family.
    from .line_workflows import line_family
    from .reference_workflow import families_for
    proposed_families={line_family(entry['existing']) if entry['existing'] else
        line_family(entry['replaces']) if entry['replaces'] and entry['replaces'].operations_order_line_id == (None if entry['direct'] else entry['source'].id) else
        'direct' if entry['direct'] else line_family(entry['source']) for entry in prepared}
    if direct:proposed_families={'direct'}
    if proposed_families != set(families_for(row)):
        from .po_routing import _processed_reason
        from .models import InvoicePayment
        has_payments=db.session.scalar(select(InvoicePayment.id).where(InvoicePayment.invoice_id==invoice.id).limit(1))
        reason=_processed_reason(invoice,workflow,[True] if has_payments else [],
            [True] if row.get('marketplace_submission_id') else [],[True] if row.get('final_submission_recorded') else [])
        if reason:raise InvoiceValidationError('The revised PO lines would change a processed invoice workflow. '+reason)
    target_orders = {entry['operations_order_id'] for entry in positive}
    current_orders = {line.operations_order_id for line in current}
    if len(target_orders) != 1 and (normalized['order_supplied'] or None in target_orders or not target_orders.issubset(current_orders)):
        raise InvoiceValidationError('Select one revised Sales PO, or retain the invoice’s existing actual PO relationships.')
    target_order = next(iter(target_orders)) if len(target_orders) == 1 else None
    if normalized['order_supplied'] and normalized['order_id'] != target_order:
        raise InvoiceValidationError('Every revised item must belong to the selected actual Sales PO.')
    for group in used_sources.values():
        if len(group) > 1 and any(not entry['existing'] for entry in group):
            raise InvoiceValidationError('An added PO line or Item Master item may appear only once. Adjust its existing invoice row.')
    _validate_customers(invoice, current, prepared)
    if row.get('marketplace_submission_id') and current_orders != target_orders:
        raise InvoiceValidationError('The existing Marketplace submission belongs to its recorded PO. Correct that external submission before moving this invoice to another PO.')
    quantities, proposed_matches = defaultdict(int), defaultdict(int)
    proposed_openings, own_openings = defaultdict(int), defaultdict(int)
    for line in current:
        match = matches.get(line.id)
        if match:
            own_openings[match.opening_id] += min(line.effective_qty, int(match.matched_qty))
    for entry in prepared:
        if not entry['direct']:
            identity = entry['source'].id
            quantities[identity] += entry['qty']
            proposed_matches[identity] += entry['matched_qty']
            old = entry['existing'] or entry['replaces']
            match = matches.get(old.id) if old else None
            if match and entry['matched_qty']:
                proposed_openings[match.opening_id] += entry['matched_qty']
    if proposed_openings:
        from SIERRA_HEALTHCARE.app.modules.historical_openings.services import opening_states, OpeningValidationError
        try:
            opening_rows = opening_states(all_source_ids, lock=lock)
        except OpeningValidationError as exc:
            raise InvoiceValidationError(str(exc)) from None
        available_matches = {state.opening.id: state.unmatched_qty + own_openings[state.opening.id]
            for state in opening_rows.values()}
        if any(qty > available_matches.get(identity, 0) for identity, qty in proposed_openings.items()):
            raise InvoiceValidationError('The revised quantity would reuse historical opening coverage already assigned to another invoice. Complete the existing historical reconciliation correction first.')
    for identity, qty in quantities.items():
        limit = limits[identity]
        contribution = qty - proposed_matches[identity]
        if contribution > limit['capacity'] and contribution > limit['own_contribution']:
            raise InvoiceValidationError(f'PO Line {sources[identity].line_number}: maximum revised Invoice Qty is {limit["max_qty"]:,}; requested {qty:,}. Existing invoices, bookings and holds remain protected.')
    replaced_ids = {entry['replaces'].id for entry in prepared if entry['replaces']}
    for line in current:
        if line.id not in retained_ids:
            prepared.append({'key': 'removed-' + str(line.id), 'source': line.operations_line or line.item,
                'existing': line, 'replaces': None, 'qty': 0, 'finance': _amounts(line, 0),
                'previous_qty': line.effective_qty, 'direct': line.operations_order_line_id is None,
                'replaced': line.id in replaced_ids, 'matched_qty': 0, 'opening_match': None})
    line_changes = any(entry['replaces'] or not entry['existing'] or entry['qty'] != entry['previous_qty'] for entry in prepared)
    reconciliation_changes = bool(normalized['reconciliation'] and normalized['reconciliation'].get('groups'))
    if not line_changes and not reconciliation_changes and not normalized['number_changed'] and not normalized['e_inv_changed']:
        raise InvoiceValidationError('No invoice details have changed.')
    normalized['header_only'] = bool(not line_changes and not reconciliation_changes)
    normalized['number_only'] = bool(normalized['header_only'] and normalized['number_changed'] and not normalized['e_inv_changed'])
    validate_invoice_total(entry['finance']['total_value'] for entry in prepared)
    # Renumbering cannot claim additional booked coverage merely because an
    # existing financial line has unused capacity. Its relationships stay exact.
    booking_plan = ({'extensions': [], 'changes': []} if normalized['header_only']
        else validate_booking_amendment(invoice, prepared))
    plan = validate_invoice_amendment(user, invoice, lines, positive,
        normalized['reconciliation'], lock=lock)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_booking_coverage_evidence
    plan['booking_before'] = invoice_booking_coverage_evidence(invoice.id)
    plan['booking_amendment'] = booking_plan
    return invoice, lines, workflow, row, prepared, normalized, plan


def _totals(entries):
    return {'total_qty': str(sum(qty for qty, _ in entries)),
        'net_amount': str(sum((finance['net_value'] for _, finance in entries), Decimal('0.000'))),
        'vat_amount': str(sum((finance['vat_value'] for _, finance in entries), Decimal('0.000'))),
        'total_amount': str(sum((finance['total_value'] for _, finance in entries), Decimal('0.000')))}


def _entry_routing(entry):
    from .line_workflows import snapshot_values, SNAPSHOT_COLUMNS
    old=entry['existing'] or entry['replaces']
    source_id=None if entry['direct'] else entry['source'].id
    route=({key:getattr(old,key) for key in SNAPSHOT_COLUMNS}
        if old is not None and old.operations_order_line_id==source_id else
        snapshot_values(None if entry['direct'] else entry['source']))
    if entry.get('invoice_direct'):route['workflow_family_snapshot']='direct'
    return route


def _review(invoice, lines, row, prepared, normalized, plan):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.reconciliation import amendment_plan_review
    rows = []
    for entry in prepared:
        source, old, qty, finance = entry['source'], entry['existing'] or entry['replaces'], entry['qty'], entry['finance']
        direct = entry['direct']; item = source if direct else source.item
        # The retired row separately displays the issued quantity and price.
        # A new financial identity contributes only its revised quantity here,
        # so both column sums agree with the invoice comparison totals.
        previous_qty = 0 if entry['replaces'] else entry['previous_qty']
        route=_entry_routing(entry)
        rows.append({'key': entry['key'],
            'operations_order_id': None if direct else str(source.operations_order_id),
            'operations_line_id': None if direct else str(source.id),
            'invoice_line_id': str(entry['existing'].id) if entry['existing'] else None,
            'replaces_invoice_line_id': str(entry['replaces'].id) if entry['replaces'] else None,
            'previous_invoice_line_id': str(old.id) if old else None,
            'previous_operations_line_id': str(old.operations_order_line_id) if old and old.operations_order_line_id else None,
            'previous_po_number': old.operations_order.external_po_number if old and old.operations_order else None,
            'previous_item_name': old.item.item_name if old else None,
            'previous_item_id': str(old.item_id) if old else None,
            'po_number': None if direct else source.order.external_po_number,
            'po_type':route['po_type_name_snapshot'],'operation_type':route['operation_type_snapshot'],
            'workflow_family':route['workflow_family_snapshot'],
            'item_id': str(item.id), 'line_number': None if direct else source.line_number,
            'item_name': item.item_name, 'item_code': item.item_code, 'nupco_code': item.nupco_code,
            'invoice_qty': str(qty), 'previous_qty': str(previous_qty), 'revised_qty': str(qty),
            'quantity_difference': str(qty - previous_qty),
            'change': 'Superseded' if entry.get('replaced') else 'Removed' if not qty else
                'Revised' if entry['replaces'] else 'Added' if not entry['existing'] else
                'Changed' if qty != entry['previous_qty'] else 'Unchanged',
            'net_unit_price': format(finance['net_unit_price'].normalize(), 'f'),
            'vat_rate': format(finance['vat_rate'].normalize(), 'f'),
            'net_amount': str(finance['net_value']), 'vat_amount': str(finance['vat_value']),
            'total_amount': str(finance['total_value']),
            'source_fingerprint': _line_fingerprint(entry['existing']) if entry['existing'] else
                _item_fingerprint(item) if direct else _fingerprint(source)})
    active = _current_lines(lines)
    before_pos = sorted({line.operations_order.external_po_number for line in active if line.operations_order is not None})
    after_pos = sorted({entry['source'].order.external_po_number for entry in prepared if entry['qty'] and not entry['direct']})
    previous = _totals([(line.effective_qty, _amounts(line, line.effective_qty)) for line in active])
    totals = _totals([(entry['qty'], entry['finance']) for entry in prepared])
    types={entry['po_type'] for entry in rows};operations={entry['operation_type'] for entry in rows}
    proposed_operation=('direct_customers' if row['operation_type']==DIRECT_CUSTOMERS else
        next(iter(operations)) if len(types)==1 and len(operations)==1 else 'mixed')
    return {'invoice_id': str(invoice.id), 'invoice_number': invoice.invoice_number,
        'previous_invoice_number': invoice.invoice_number,
        'revised_invoice_number': normalized['revised_number'],
        'e_inv_number': normalized['revised_e_inv_number'],
        'previous_e_inv_number': invoice.e_inv_number,
        'revised_e_inv_number': normalized['revised_e_inv_number'],
        'header_only': normalized['header_only'],
        'number_only': normalized['number_only'],
        'invoice_date': invoice.invoice_date.isoformat(), 'version': invoice.workflow_version,
        'previous_po_numbers': before_pos, 'revised_po_numbers': after_pos,
        'previous_po_number': ' / '.join(before_pos) or None,
        'revised_po_number': ' / '.join(after_pos) or None,
        'po_number': ' / '.join(after_pos) or None, 'currency': invoice.currency,
        'operation_type': proposed_operation, 'previous_operation_type':row['operation_type'],
        'workflow_families':sorted({entry['workflow_family'] for entry in rows}),
        'customer_name': invoice.customer_name, 'city': invoice.city, 'customer_reference': invoice.customer_reference,
        'facility_name': row['facility'], 'area': row['area'],
        'po_type': 'Direct Customers' if row['operation_type'] == DIRECT_CUSTOMERS else
            next(iter(types)) if len(types)==1 else 'Multiple',
        'line_count': sum(bool(entry['qty']) for entry in prepared), 'lines': rows,
        'reason': normalized['reason'], 'previous_totals': previous, **totals,
        'connections': amendment_plan_review(plan),
        'booking_connections': plan.get('booking_before', []),
        'booking_connection_changes': plan.get('booking_amendment', {}).get('changes', []),
        'monetary_scale': 3, 'rounding': 'ROUND_HALF_UP'}


def _redact(value):
    if isinstance(value, dict):
        return {key: (None if key == 'vat_rate' or any(token in key for token in ('price', 'amount', 'value'))
            else _redact(item)) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item) for item in value]
    return value


def preview(user, invoice_id, payload, *, include_money=True):
    invoice, lines, workflow, row, prepared, normalized, plan = _prepare(user, invoice_id, payload)
    review = _review(invoice, lines, row, prepared, normalized, plan)
    return {'review': review if include_money else _redact(review),
        'review_token': review_token(user, 'amend', review)}


def _snapshot(lines):
    return [{'invoice_line_id': str(line.id), 'line_ref': line.line_ref,
        'created_amendment_id': str(line.created_amendment_id) if line.created_amendment_id else None,
        'replaces_invoice_line_id': str(line.replaces_invoice_line_id) if line.replaces_invoice_line_id else None,
        'operations_order_id': str(line.operations_order_id) if line.operations_order_id else None,
        'operations_line_id': str(line.operations_order_line_id) if line.operations_order_line_id else None,
        'po_number': line.operations_order.external_po_number if line.operations_order is not None else None,
        'item_id': str(line.item_id), 'item_name': line.item.item_name,
        'issued_qty': str(line.invoice_qty), 'amendment_qty_delta': str(line.amendment_qty_delta or 0),
        'cancelled_qty': str(line.cancelled_qty), 'effective_qty': str(line.effective_qty),
        'net_unit_price': str(line.net_unit_price), 'vat_rate': str(line.vat_rate),
        'issued_value': str(line.line_value), 'effective_value': str(line.effective_value),
        'delivery_classification': line.delivery_classification} for line in lines]


def _copy_financial_line(invoice, entry, user, line_ref, current):
    source, finance, qty, old = entry['source'], entry['finance'], entry['qty'], entry['replaces']
    classes = {line.delivery_classification for line in current}
    classification = old.delivery_classification if old else 'HISTORICAL' if classes == {'HISTORICAL'} else 'NEW'
    kwargs = dict(invoice_id=invoice.id, line_ref=line_ref, invoice_qty=qty,
        replaces_invoice_line_id=old.id if old else None,
        amendment_qty_delta=0, cancelled_qty=0, delivery_classification=classification,
        net_unit_price=finance['net_unit_price'], vat_rate=finance['vat_rate'],
        unit_price=finance['unit_price'], line_value=finance['total_value'], financial_review=False)
    if entry['direct']:
        kwargs.update(operations_order_id=None, operations_order_line_id=None, item_id=source.id,
            hospital_store_snapshot=invoice.customer_name, sales_rep_user_id=invoice.created_by_user_id,
            sales_rep_name_snapshot=(old.sales_rep_name_snapshot if old else
                current[0].sales_rep_name_snapshot if current else optional_text(user.username, max_length=200)))
    else:
        kwargs.update(operations_order_id=source.operations_order_id, operations_order_line_id=source.id,
            item_id=source.item_id, tender_snapshot=optional_text(source.tender, max_length=180),
            hospital_store_snapshot=optional_text(source.facility_name or source.hospital, max_length=300),
            sales_rep_user_id=source.salesman_user_id,
            sales_rep_name_snapshot=finance['sales_rep_name_snapshot'])
    from .line_workflows import snapshot_values, SNAPSHOT_COLUMNS
    if old is not None and old.operations_order_line_id == kwargs.get('operations_order_line_id'):
        kwargs.update({key:getattr(old,key) for key in SNAPSHOT_COLUMNS})
    else:
        kwargs.update(snapshot_values(None if entry['direct'] else source))
    if entry.get('invoice_direct'):kwargs['workflow_family_snapshot']='direct'
    return InvoiceLine(**kwargs)


def _copy_source_credits(old, new, entry, user, reason):
    """Carry recorded same-source credits onto the revised financial identity.

    Canonical projections bound active credit by the invoice's effective
    quantity and the shared source budget. Keeping the recorded quantity also
    preserves any unused credit for a later authorized quantity increase.
    """
    if old is None:
        return
    same_po = old.operations_order_line_id is not None and old.operations_order_line_id == new.operations_order_line_id
    same_private_item = (old.operations_order_line_id is None and new.operations_order_line_id is None
        and old.item_id == new.item_id)
    if not (same_po or same_private_item):
        return
    match = entry.get('opening_match')
    if same_po and match and entry['matched_qty']:
        db.session.add(OpeningInvoiceMatch(opening_id=match.opening_id, invoice_line_id=new.id,
            matched_qty=match.matched_qty, created_by=user.id,
            reason='Invoice amendment: ' + reason, import_batch_id=match.import_batch_id))
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import BookingInvoiceAllocation, DeliveryReconciliationCommitment
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import booking_allocation_source_validity
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
        DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine)
    allocations = list(db.session.scalars(select(BookingInvoiceAllocation)
        .join(InvoiceLine, InvoiceLine.id == BookingInvoiceAllocation.invoice_line_id)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .outerjoin(OperationsBooking, OperationsBooking.id == BookingInvoiceAllocation.booking_id)
        .outerjoin(DeliveryRequestOfferLine, DeliveryRequestOfferLine.id == BookingInvoiceAllocation.delivery_request_offer_line_id)
        .outerjoin(DeliveryRequestLine, DeliveryRequestLine.id == DeliveryRequestOfferLine.delivery_request_line_id)
        .outerjoin(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .outerjoin(DeliveryRequest, DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id)
        .where(BookingInvoiceAllocation.invoice_line_id == old.id, booking_allocation_source_validity(),
            old.item_id == new.item_id).order_by(BookingInvoiceAllocation.id)))
    references = iter(reserve_serial_references('BIA', len(allocations)))
    for allocation in allocations:
        db.session.add(BookingInvoiceAllocation(allocation_ref=next(references), booking_id=allocation.booking_id,
            delivery_request_offer_line_id=allocation.delivery_request_offer_line_id,
            invoice_line_id=new.id, quantity=allocation.quantity, created_by=user.id))
    if not same_po:
        return
    commitments = list(db.session.scalars(select(DeliveryReconciliationCommitment)
        .where(DeliveryReconciliationCommitment.invoice_line_id == old.id).order_by(DeliveryReconciliationCommitment.id)))
    references = iter(reserve_serial_references('DRC', len(commitments)))
    for commitment in commitments:
        db.session.add(DeliveryReconciliationCommitment(commitment_ref=next(references),
            reconciliation_id=commitment.reconciliation_id, invoice_line_id=new.id,
            delivery_note_line_id=commitment.delivery_note_line_id,
            po_link_coverage_id=commitment.po_link_coverage_id, quantity=commitment.quantity))


def confirm(user, invoice_id, payload, *, listing_filters=None, visible_ids=None):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.reconciliation import (
        apply_invoice_amendment_reconciliation, apply_booking_amendment)
    _authorize(user)
    normalized = _normalize(payload)
    replay_payload = {'request_key': payload.get('request_key'), 'invoice_id': str(invoice_id),
        'expected_version': normalized['version'], 'reason': normalized['reason'],
        'operations_order_id': normalized['order_id'], 'order_supplied': normalized['order_supplied'],
        'lines': normalized['rows'], 'reconciliation': normalized['reconciliation']}
    if normalized['number_supplied']:
        replay_payload['invoice_number'] = normalized['revised_number']
    if normalized['e_inv_supplied']:
        replay_payload['e_inv_number'] = normalized['revised_e_inv_number']
    displayed = set()
    if listing_filters is not None:
        if not isinstance(visible_ids, list) or len(visible_ids) > 500:
            raise InvoiceValidationError('The current invoice page must contain at most 500 invoice IDs.')
        displayed = {integer(value, 'Visible invoice ID') for value in visible_ids}
    try:
        action, replay = begin_action(user, 'invoice_item_amendment', replay_payload)
    except ValueError as exc:
        raise InvoiceValidationError(str(exc)) from None
    if replay:
        current_invoice, _ = _load_invoice(user, invoice_id)
        result = dict(action.result)
        result['invoice_number'] = current_invoice.invoice_number
        result['e_inv_number'] = current_invoice.e_inv_number
        result['version'] = current_invoice.workflow_version
        if listing_filters is not None:
            from .operations_services import listing_state
            current = listing_state(user, invoice_id, listing_filters)
            result['replayed'] = True
            result['listing'] = {'matches': current['matches'], 'matched_before': current['matches'],
                'card': current['card'], 'previous_card': current['card'],
                'summary_before': current['summary'], 'summary_after': current['summary']}
            result['related_listings'] = []
            correction = result.get('reconciliation') or {}
            affected = {integer(value, 'Affected invoice ID')
                for value in correction.get('affected_invoice_ids', ())}
            for identity in sorted((affected & displayed) - {int(invoice_id)}):
                related = listing_state(user, identity, listing_filters)
                result['related_listings'].append({'matches': related['matches'], 'matched_before': related['matches'],
                    'card': related['card'], 'previous_card': related['card'],
                    'summary_before': related['summary'], 'summary_after': related['summary']})
        return result
    invoice, lines, workflow, row, prepared, normalized, plan = _prepare(user, invoice_id, payload, lock=True)
    review = _review(invoice, lines, row, prepared, normalized, plan)
    validate_review_token(user, 'amend', review, payload.get('review_token'))
    before_listing, related_before, aggregate_before = None, {}, None
    affected_ids = sorted(set(plan.get('affected_invoice_ids', ())) | {invoice.id})
    if listing_filters is not None:
        from .operations_services import listing_state, listing_aggregate_state
        before_listing = listing_state(user, invoice.id, listing_filters)
        related_before = {identity: listing_state(user, identity, listing_filters)
            for identity in affected_ids if identity != invoice.id and identity in displayed}
        if len(affected_ids) > 1:
            aggregate_before = listing_aggregate_state(user, affected_ids, listing_filters)
    previous = _snapshot(lines)
    previous_number = invoice.invoice_number
    previous_e_inv_number = invoice.e_inv_number
    if normalized['e_inv_changed']:
        invoice.e_inv_number = normalized['revised_e_inv_number']
    if normalized['number_changed']:
        invoice.invoice_number = normalized['revised_number']
        invoice.invoice_number_norm = normalized['revised_number_norm']
        # The existing workspace-wide unique index is also the final guard
        # against another creation/import/amendment using this reference.
        db.session.flush()
    current = _current_lines(lines)
    references = iter(reserve_serial_references('INL', sum(1 for entry in prepared if not entry['existing'] and entry['qty'])))
    added, line_id_map, revision_pairs = [], {}, []
    for entry in prepared:
        line = entry['existing']
        if line is not None:
            if not normalized['header_only']:
                line.amendment_qty_delta = entry['qty'] + int(line.cancelled_qty) - int(line.invoice_qty)
            if entry['qty']:
                line_id_map[entry['key']] = line.id
        elif entry['qty']:
            line = _copy_financial_line(invoice, entry, user, next(references), current)
            db.session.add(line); added.append(line)
            revision_pairs.append((entry, line))
    db.session.flush()
    for entry, line in revision_pairs:
        line_id_map[entry['key']] = line.id
        _copy_source_credits(entry['replaces'], line, entry, user, normalized['reason'])
    db.session.flush()
    booking_correction = (None if normalized['header_only'] else
        apply_booking_amendment(user, invoice, plan.get('booking_amendment'), line_id_map, normalized['reason']))
    correction = (None if normalized['header_only'] else
        apply_invoice_amendment_reconciliation(user, plan, line_id_map, normalized['reason']))
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_booking_coverage_evidence
    booking_after = invoice_booking_coverage_evidence(invoice.id)
    all_lines = lines + added
    history = record_history(invoice, user, 'INVOICE_AMENDED',
        {'invoice_id': str(invoice.id), 'invoice_number': previous_number,
            'e_inv_number': previous_e_inv_number,
            'lines': previous, 'totals': review['previous_totals'], 'po_numbers': review['previous_po_numbers'],
            'version': normalized['version'], 'booking_connections': plan.get('booking_before', [])},
        {'invoice_id': str(invoice.id), 'invoice_number': invoice.invoice_number,
            'e_inv_number': invoice.e_inv_number,
            'number_only': normalized['number_only'], 'header_only': normalized['header_only'],
            'lines': _snapshot(all_lines), 'totals': {key: review[key] for key in ('total_qty', 'net_amount', 'vat_amount', 'total_amount')},
            'po_numbers': review['revised_po_numbers'], 'changes': review['lines'],
            'added_invoice_line_ids': [str(line.id) for line in added],
            'removed_invoice_line_ids': [str(entry['existing'].id) for entry in prepared if entry['existing'] and not entry['qty']],
            'line_id_map': {key: str(value) for key, value in line_id_map.items()},
            'reconciliation': review['connections'], 'booking_connections': booking_after,
            'booking_connection_correction': booking_correction,
            'version': normalized['version'] + 1},
        normalized['reason'])
    db.session.flush()
    for line in added:
        line.created_amendment_id = history.id
    db.session.flush()
    history.new_values = {**history.new_values, 'lines': _snapshot(all_lines)}
    workflow = workflow or ensure_workflow(invoice, user)
    # A Direct Customers header remains explicitly Direct even after adding a PO.
    if row['operation_type'] == DIRECT_CUSTOMERS:
        workflow.resolved_operation_type = DIRECT_CUSTOMERS
    _advance(invoice, workflow, user, row['workflow_status'])
    db.session.flush()
    result = {'invoice_id': str(invoice.id), 'invoice_number': invoice.invoice_number,
        'e_inv_number': invoice.e_inv_number,
        'version': invoice.workflow_version, 'amendment_id': str(history.id),
        'amendment_reference': history.history_ref,
        'line_id_map': {key: str(value) for key, value in line_id_map.items()}}
    if isinstance(correction, dict):
        result['reconciliation'] = correction
    # The durable idempotency receipt contains business identities only. View
    # projections are rebuilt using current authorization and never replay old
    # financial values or an already-applied count/summary delta.
    action.result = dict(result)
    if listing_filters is not None:
        def listing_delta(before, after):
            return {'matches': after['matches'], 'matched_before': before['matches'],
                'card': after['card'], 'previous_card': before['card'],
                'summary_before': before['summary'], 'summary_after': after['summary']}
        result['listing'] = listing_delta(before_listing, listing_state(user, invoice.id, listing_filters))
        result['related_listings'] = []
        for identity, before in related_before.items():
            after = listing_state(user, identity, listing_filters)
            if after != before:
                result['related_listings'].append(listing_delta(before, after))
        if aggregate_before is not None:
            result['aggregate_updates'] = {'before': aggregate_before,
                'after': listing_aggregate_state(user, affected_ids, listing_filters)}
    return dict(result)

