"""Canonical preview and atomic upsert for the approved Healthcare workbook.

Only exact Operations IDs reach writes. Preview does not create workflow rows,
reserve references, mutate invoices or move inventory. Confirmation reconstructs
this plan while holding the same PO/line locks as ordinary invoice creation.
"""
from __future__ import annotations

from collections import defaultdict, OrderedDict
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import hashlib
import json
import re
from types import MappingProxyType

from sqlalchemy import func, select, text, tuple_
from sqlalchemy.orm import joinedload, load_only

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
    if isinstance(value, Mapping):
        return {str(k): _json(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json(v) for v in value]
    return value


_HIDDEN = object()
_EMPTY = MappingProxyType({})


class _PreviewRow(MutableMapping):
    """A row view over immutable shared facts, flattened only at the boundary.

    Fifty thousand browser-preview dictionaries need not repeat each source
    field, Decimal display and invoice workflow reference in memory. Mutable
    validation results remain private to their exact Excel row.
    """
    __slots__ = ('raw', 'values', 'source', 'finance', 'workflow')

    def __init__(self, raw):
        self.raw, self.values = raw, {}
        self.source = self.finance = self.workflow = _EMPTY

    def __getitem__(self, key):
        if str(key).startswith('_'):
            raise KeyError(key)
        for layer in (self.values, self.workflow, self.finance, self.source, self.raw):
            if key in layer:
                value = layer[key]
                if value is _HIDDEN:
                    raise KeyError(key)
                return value
        raise KeyError(key)

    def __setitem__(self, key, value):
        self.values[key] = value

    def __delitem__(self, key):
        self[key]
        self.values[key] = _HIDDEN

    def __iter__(self):
        seen = set()
        for layer in (self.values, self.workflow, self.finance, self.source, self.raw):
            for key, value in layer.items():
                if key in seen or str(key).startswith('_'):
                    continue
                seen.add(key)
                if value is not _HIDDEN:
                    yield key

    def __len__(self):
        return sum(1 for _ in self)

    def resolved_from(self, original):
        self.values['excel_row'] = self['excel_row']
        self.raw, self.source, self.finance, self.workflow = original.raw, original.source, original.finance, original.workflow
        for key, value in original.values.items():
            if key not in {'excel_row', 'errors', 'warnings', 'action', 'action_key', 'duplicate_of'}:
                self.values[key] = value


class _FinancialFacts:
    """Bounded request-local interning; every exact canonical snapshot stays immutable."""
    def __init__(self):
        self.entries = OrderedDict()

    def reuse(self, finance):
        public = _json(finance)
        key = json.dumps(public, sort_keys=True, separators=(',', ':'))
        found = self.entries.get(key)
        if found is None:
            found = (MappingProxyType(finance), MappingProxyType(public))
            self.entries[key] = found
            if len(self.entries) > 1024:
                self.entries.popitem(last=False)
        else:
            self.entries.move_to_end(key)
        return found


@dataclass(frozen=True, slots=True)
class _IssuedLine:
    """Read-only issued facts, not another persistent invoice-line entity.

    Excel never edits issued lines. The existing model supplies its canonical
    effective/cancellation/financial-review expressions directly to the query;
    keeping one ORM state graph for each of 100,000 read-only lines is unnecessary.
    """
    id: int
    invoice_id: int
    operations_order_id: int | None
    operations_order_line_id: int | None
    item_id: int
    invoice_qty: int
    cancelled_qty: int
    delivery_classification: str
    net_unit_price: Decimal | None
    vat_rate: Decimal | None
    unit_price: Decimal
    line_value: Decimal
    sales_rep_user_id: int | None
    sales_rep_name_snapshot: str | None
    effective_qty: int
    effective_value: Decimal
    financial_review_required: bool
    operations_line: OperationsOrderLine | None


class _PreviewFingerprint:
    """Same canonical JSON hash, without a second 100,000-row state tree."""
    def __init__(self, options):
        self._hash = hashlib.sha256()
        self._hash.update(b'{"options":')
        self._hash.update(json.dumps(_json(options), sort_keys=True, separators=(',', ':')).encode())
        self._hash.update(b',"states":[')
        self._first = True

    def append(self, value):
        if not self._first:
            self._hash.update(b',')
        self._first = False
        self._hash.update(json.dumps(_json(value), sort_keys=True, separators=(',', ':')).encode())

    def hexdigest(self):
        final = self._hash.copy()
        final.update(b']}')
        return final.hexdigest()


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
    if not isinstance(value, dict) or set(value) - {'opening_modes', 'opening_default', 'invoice_classification'}:
        raise InvoiceValidationError('Invalid upload confirmation options.')
    classification = str(value.get('invoice_classification') or '').strip().upper()
    if classification not in INVOICE_CLASSIFICATIONS:
        raise InvoiceValidationError('Choose Invoice Classification: Historical Invoices (Old) or New Invoices. Upload each classification separately.')
    modes = value.get('opening_modes') or {}
    if not isinstance(modes, dict) or len(modes) > 100000:
        raise InvoiceValidationError('Invalid historical-opening classifications.')
    result = {}
    for row, entry in modes.items():
        if not str(row).isdigit() or not isinstance(entry, dict) or set(entry) - {'mode', 'reason'}:
            raise InvoiceValidationError('Historical classification must identify an exact Excel row.')
        mode = str(entry.get('mode') or '').strip().upper()
        reason = str(entry.get('reason') or '').strip()
        if mode not in ('', 'NEW', 'HISTORICAL') or len(reason) > 2000:
            raise InvoiceValidationError('Choose NEW or HISTORICAL with a valid reconciliation reason.')
        result[str(int(row))] = {'mode': mode, 'reason': reason}
    default = value.get('opening_default') or {}
    if not isinstance(default, dict) or set(default) - {'mode', 'reason'}:
        raise InvoiceValidationError('Invalid default historical-opening treatment.')
    default_mode = str(default.get('mode') or '').strip().upper()
    default_reason = str(default.get('reason') or '').strip()
    if default_mode not in ('', 'NEW', 'HISTORICAL') or len(default_reason) > 2000:
        raise InvoiceValidationError('Choose NEW or HISTORICAL with a valid reconciliation reason.')
    return {'invoice_classification': classification, 'opening_modes': result,
        'opening_default': {'mode': default_mode, 'reason': default_reason} if default_mode or default_reason else {}}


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
    fields = ('id', 'operations_order_id', 'line_number', 'item_id', 'item_code', 'item_type',
        'product_description', 'type', 'po_type_id', 'facility_name', 'facility_type_id',
        'hospital', 'area', 'area_id', 'delivery_mode', 'med_rep', 'tender',
        'salesman_user_id', 'supervisor_user_id', 'price_wo_vat', 'price_w_vat', 'vat_rate',
        'is_active', 'is_cancelled', 'line_type')
    def related(relation, names):
        model = relation.property.mapper.class_
        return joinedload(relation).load_only(*(getattr(model, name) for name in names), raiseload=True)
    return (load_only(*(getattr(OperationsOrderLine, name) for name in fields), raiseload=True),
        related(OperationsOrderLine.order, ('id', 'external_po_number', 'currency', 'po_status', 'is_closed')),
        related(OperationsOrderLine.item, ('id', 'item_code', 'item_name', 'nupco_code', 'is_active')),
        # The representative may also be the signed-in actor in this session.
        # Preserve its complete authorization state across populate_existing.
        joinedload(OperationsOrderLine.salesman_user),
        related(OperationsOrderLine.po_type, ('id', 'name')),
        related(OperationsOrderLine.facility_type, ('id', 'name')),
        related(OperationsOrderLine.sales_area, ('id', 'name')))


def _resolve_lines(raw_rows, user):
    """Indexed exact identities, with bounded numeric/legacy alias resolution.

    Normalize PO headers once. Ordinary text lines use the existing unique
    (operations_order_id, line_number) index; only numeric Excel identities and
    legacy whitespace/integral-decimal aliases require an identifier-only scan
    of their already resolved POs. Never apply a 500-pair regex OR to all lines.
    """
    from sqlalchemy import or_
    po_keys = sorted({_numeric_key(raw['po_number']) for raw in raw_rows if raw.get('po_number')})
    po_candidates = defaultdict(list)
    for batch in chunks(po_keys):
        for identity, number in db.session.execute(select(OperationsOrder.id, OperationsOrder.external_po_number)
                .where(_sql_key(OperationsOrder.external_po_number).in_(batch))):
            po_candidates[_numeric_key(number)].append((int(identity), number))
    exact_pairs = set()
    numeric_by_po, literal_by_po = defaultdict(set), defaultdict(set)
    for raw in raw_rows:
        if not raw.get('po_number') or not raw.get('line_number'):
            continue
        numeric = set(raw.get('_numeric_identity') or ())
        for po_id, po_number in po_candidates.get(_numeric_key(raw['po_number']), ()):
            if 'po_number' not in numeric and _identity(po_number) != _identity(raw['po_number']):
                continue
            if 'line_number' in numeric:
                numeric_by_po[po_id].add(_numeric_key(raw['line_number']))
            else:
                exact = _identity(raw['line_number'])
                literal_by_po[po_id].add(exact)
                exact_pairs.add((po_id, exact))
    predicate = operations_line_scope_predicate(user)
    cost_allowed = item_cost_visibility_predicate(user)
    candidates, loaded_ids = defaultdict(list), set()

    def authorized(statement):
        statement = statement.outerjoin(Item, Item.id == OperationsOrderLine.item_id).options(*_line_options())
        if predicate is not None:
            statement = statement.where(predicate)
        if cost_allowed is not None:
            statement = statement.where(cost_allowed)
        return statement

    def remember(statement):
        for line in db.session.scalars(authorized(statement)).unique():
            if int(line.id) in loaded_ids:
                continue
            loaded_ids.add(int(line.id))
            candidates[(_numeric_key(line.order.external_po_number), _numeric_key(line.line_number))].append(line)

    for batch in chunks(sorted(exact_pairs)):
        remember(select(OperationsOrderLine).where(
            tuple_(OperationsOrderLine.operations_order_id, OperationsOrderLine.line_number).in_(batch)))
    fallback_ids = set()
    all_po_ids = sorted(set(literal_by_po) | set(numeric_by_po))
    for batch in chunks(all_po_ids):
        numeric_pos = [identity for identity in batch if identity in numeric_by_po]
        legacy = or_(OperationsOrderLine.line_number != func.btrim(OperationsOrderLine.line_number),
            OperationsOrderLine.line_number.op('~')(r'^[0-9]+\.0+$'))
        condition = or_(legacy, OperationsOrderLine.operations_order_id.in_(numeric_pos)) if numeric_pos else legacy
        statement = select(OperationsOrderLine.id, OperationsOrderLine.operations_order_id, OperationsOrderLine.line_number).where(
            OperationsOrderLine.operations_order_id.in_(batch), condition).execution_options(yield_per=1000)
        for identity, po_id, number in db.session.execute(statement):
            if (_numeric_key(number) in numeric_by_po.get(int(po_id), ())
                    or _identity(number) in literal_by_po.get(int(po_id), ())):
                if int(identity) not in loaded_ids:
                    fallback_ids.add(int(identity))
    for batch in chunks(sorted(fallback_ids)):
        remember(select(OperationsOrderLine).where(OperationsOrderLine.id.in_(batch)))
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


def _invoices(norms, source_lines=()):
    """Actual headers and compact immutable line facts for the whole invoice.

    All existing lines participate in scope, classification and workflow checks,
    including those absent from this workbook. Exact source IDs are shared with
    the authoritative PO objects already resolved for the uploaded rows. Rebuild
    this read projection after the transaction locks; it is never write input for
    an existing issued line.
    """
    result = {}
    sources = {int(line.id): line for line in source_lines}
    columns = (InvoiceLine.id, InvoiceLine.invoice_id, InvoiceLine.operations_order_id,
        InvoiceLine.operations_order_line_id, InvoiceLine.item_id, InvoiceLine.invoice_qty,
        InvoiceLine.cancelled_qty, InvoiceLine.delivery_classification,
        InvoiceLine.net_unit_price, InvoiceLine.vat_rate, InvoiceLine.unit_price,
        InvoiceLine.line_value, InvoiceLine.sales_rep_user_id, InvoiceLine.sales_rep_name_snapshot,
        InvoiceLine.effective_qty, InvoiceLine.effective_value, InvoiceLine.financial_review_required)
    for batch in chunks(sorted(norms)):
        stmt = (select(Invoice).where(Invoice.invoice_number_norm.in_(batch))
            .execution_options(populate_existing=True))
        headers = {}
        for invoice in db.session.scalars(stmt).unique():
            # An ordinary unmapped request-local attribute does not alter the
            # persistent Invoice.lines relationship or its identity/history.
            invoice._upload_line_facts = []
            headers[int(invoice.id)] = invoice
            result[invoice.invoice_number_norm] = invoice
        if not headers:
            continue
        source_ids = set(db.session.scalars(select(InvoiceLine.operations_order_line_id)
            .where(InvoiceLine.invoice_id.in_(headers), InvoiceLine.operations_order_line_id.is_not(None)).distinct()))
        for missing in chunks(sorted(source_ids - sources.keys())):
            statement = (select(OperationsOrderLine).where(OperationsOrderLine.id.in_(missing))
                .options(*_line_options()).execution_options(populate_existing=True))
            sources.update({int(line.id): line for line in db.session.scalars(statement).unique()})
        statement = (select(*columns).where(InvoiceLine.invoice_id.in_(headers))
            .order_by(InvoiceLine.invoice_id, InvoiceLine.id).execution_options(yield_per=1000))
        for values in db.session.execute(statement):
            headers[int(values.invoice_id)]._upload_line_facts.append(
                _IssuedLine(*values, sources.get(values.operations_order_line_id)))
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
        all_lines.update({int(line.operations_order_line_id): line.operations_line for line in invoice._upload_line_facts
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
        display = _PreviewRow(raw)
        display.update(errors=[], warnings=[], action='Conflict', action_key='conflict',
            invoice_classification=classification,
            invoice_classification_label=INVOICE_CLASSIFICATIONS[classification])
        rows.append(display); display_by_row[raw['excel_row']] = display
        for error in raw.get('_errors') or []:
            if classification == 'HISTORICAL' and error.get('historical_status'):
                continue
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
                # Record a conflict once. Mark every sibling after grouping;
                # repeated conflicting rows must not produce quadratic errors.
                group.setdefault('header_conflicts', set()).add(key)
            else:
                group['values'][key] = value
    for group in groups.values():
        for key in sorted(group.get('header_conflicts') or ()):
            for row_no in group['rows']:
                issue(row_no, key, f'Conflicting {LABELS[key]} values for Invoice {group["number"]}. One invoice header requires one explicit value.')
    resolved, resolution_errors = _resolve_lines(raw_rows, user)
    existing = _invoices(groups, resolved.values())
    if lock:
        _lock_plan(groups, resolved, existing)
        resolved, resolution_errors = _resolve_lines(raw_rows, user)
        existing = _invoices(groups, resolved.values())
    for row_no, message in resolution_errors.items():
        issue(row_no, 'PO / Line', message)
    scope = scope_for_user(user)
    line_ids = {int(line.id) for line in resolved.values()}
    # The canonical snapshot joins several commitment aggregates, each reusing
    # its ID predicate. Keep every SQL bind set bounded even at 25,000 PO lines.
    tracking = {}
    for batch in chunks(sorted(line_ids)):
        tracking.update(tracking_quantity_snapshots_by_line_ids(batch))
    openings = _opening_states(line_ids, lock=lock)
    workflow_map = {}
    for batch in chunks([int(i.id) for i in existing.values()]):
        workflow_map.update({int(w.invoice_id): w for w in db.session.scalars(select(InvoiceWorkflow).where(InvoiceWorkflow.invoice_id.in_(batch)))})
    link_ids = set()
    for batch in chunks([int(i.id) for i in existing.values()]):
        link_ids.update(db.session.scalars(select(InvoiceMarketplaceLink.invoice_id).where(InvoiceMarketplaceLink.invoice_id.in_(batch))))
    requested, historical_requested = defaultdict(int), defaultdict(int)
    unique_rows, requirements, states = [], [], _PreviewFingerprint(options)
    source_facts, financial_facts = {}, _FinancialFacts()
    for norm, group in groups.items():
        invoice = existing.get(norm)
        group['invoice'] = invoice
        group['workflow'] = workflow_map.get(int(invoice.id)) if invoice else None
        group['expected_version'] = int(invoice.workflow_version) if invoice else None
        invoice_lines = defaultdict(list)
        permitted = True
        if invoice:
            if any(saved.operations_order_line_id is None for saved in invoice._upload_line_facts):
                for row_no in group['rows']:
                    issue(row_no, 'invoice_number', 'This invoice contains actual Direct Customers items without a Sales PO. Use its reviewed manual item amendment or status editor; the Sales PO Excel template cannot replace its source identities.')
                continue
            for saved in invoice._upload_line_facts:
                invoice_lines[int(saved.operations_order_line_id)].append(saved)
                if (saved.operations_line is None or not _can_access_line_with_scope(scope, saved.operations_line)
                        or (not delivery_cost_allowed(user) and is_delivery_cost_item(saved.operations_line.item))):
                    permitted = False
            if not permitted:
                for row_no in group['rows']:
                    issue(row_no, 'invoice_number', 'The existing invoice is outside your complete authorized Sales scope.')
                continue
            issued_classes = {saved.delivery_classification for saved in invoice._upload_line_facts}
            if issued_classes != {classification}:
                recorded = ', '.join(sorted(INVOICE_CLASSIFICATIONS.get(value, 'Review Required') for value in issued_classes)) or 'Not Recorded'
                for row_no in group['rows']:
                    issue(row_no, 'Invoice Classification',
                        f'Invoice {invoice.invoice_number} is already classified as {recorded}. This upload selects {INVOICE_CLASSIFICATIONS[classification]}; Excel cannot change its original classification. Use a separate matching upload or the authorized correction workflow.')
        group_types = {operation_key((saved.operations_line.po_type.name if saved.operations_line.po_type else None) or saved.operations_line.type)
                       for saved in invoice._upload_line_facts} if invoice else set()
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
            if line_id not in source_facts:
                source_facts[line_id] = MappingProxyType(dict(operations_order_id=str(line.operations_order_id), operations_line_id=str(line.id),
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
                    invoiceable_qty=max(0, tracking[line_id].quantity - tracking[line_id].invoiced_qty) if line_id in tracking else 0,
                    remaining_qty=max(0, tracking[line_id].quantity - tracking[line_id].invoiced_qty) if line_id in tracking else 0,
                    unmatched_historical_qty=opening.unmatched_qty if opening else 0))
            display.source = source_facts[line_id]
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
                        or any(l.cancelled_qty for l in invoice._upload_line_facts)
                        or (w and any((w.proforma_number, w.rgr_number, w.nupco_gr_number, w.nupco_invoice_number,
                            w.hospital_portal_reference, w.hospital_approval_status != 'PENDING', w.payment_status != 'PENDING'))))
                    if external:
                        issue(row_no, 'invoice_number', 'New lines cannot be appended after receipt, external processing, payment or cancellation. Use the authorized invoice correction workflow.')
                # A compact bulk choice avoids sending 50,000 repeated reasons
                # through the browser. It applies only to actual opening rows;
                # fully open PO lines still add their invoice quantity normally.
                opening_treatment = options['opening_modes'].get(str(row_no),
                    options.get('opening_default', {}) if opening else {})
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
            finance, display.finance = financial_facts.reuse(finance)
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
            target = REFERENCE_FIELDS.get(family)
            if target:
                values[target] = reference
            elif classification == 'HISTORICAL':
                # Direct Customers has no operational upload stage. Preserve an
                # actual legacy shared-column value without inventing its type.
                values['unmapped_workflow_reference'] = reference
            else:
                for row_no in group['rows']:
                    issue(row_no, 'workflow_reference', 'The shared upload reference is not applicable to this invoice operation type.')
        po_ids = {int(r['line'].operations_order_id) for r in group['line_rows']}
        if invoice:
            po_ids.update(int(l.operations_order_id) for l in invoice._upload_line_facts)
        group['po_ids'] = sorted(po_ids)
        group['import_values'] = values
    prospective = [{'invoice_id': int(g['invoice'].id) if g.get('invoice') else None,
        'operation_type': g['operation_type'], 'po_ids': g['po_ids'], 'values': g['import_values'],
        'invoice_date': g['invoice_date'], 'currency': g['currency'],
        'financial_review': any(r['saved'] and r['saved'].financial_review_required
            for r in g['line_rows'])} for g in groups.values() if 'import_values' in g]
    if classification == 'HISTORICAL':
        from . import historical_upload
        context = historical_upload.preview_context(
            tuple(g['invoice'] for g in groups.values() if g.get('invoice')), workflow_map, user)
    else:
        context = import_preview_context(user, invoices=tuple(g['invoice'] for g in groups.values() if g.get('invoice')),
            po_ids={po_id for group in groups.values() for po_id in group.get('po_ids', ())},
            prospective_invoices=prospective)
    for norm, group in groups.items():
        if 'import_values' not in group:
            continue
        invoice, values, effective_date = group['invoice'], group['import_values'], group['invoice_date']
        try:
            if classification == 'HISTORICAL':
                workflow_preview = historical_upload.prepare(user, operation_type=group['operation_type'],
                    values=values, invoice=invoice, invoice_date=effective_date, context=context)
            else:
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
        workflow_facts = dict(invoice_date=effective_date, currency=group['currency'],
            workflow_status=workflow_preview.get('workflow_status'),
            workflow_label=workflow_preview.get('workflow_label') or workflow_preview.get('label'),
            reference_status=workflow_preview.get('reference_status'),
            reference_status_label=workflow_preview.get('reference_status_label'),
            references=_json(workflow_preview.get('values') or values),
            historical_auto_fields=workflow_preview.get('historical_auto_fields', []),
            historical_status_values=workflow_preview.get('historical_status_values', {}),
            gr_status=workflow_preview.get('gr_status') or (workflow_preview.get('values') or values).get('gr_status', 'NO'),
            payment_status=(workflow_preview.get('values') or values).get('payment_status', 'PENDING'))
        for row_no in group['rows']:
            display = display_by_row[row_no]
            for problem in workflow_preview.get('errors') or []:
                issue(row_no, 'Workflow', str(problem.get('message', problem)) if isinstance(problem, dict) else str(problem))
            display['warnings'].extend(workflow_preview.get('warnings') or [])
            display.workflow = workflow_facts
            if display.get('action_key') == 'unchanged' and changed:
                display.update(action='Update existing invoice fields', action_key='update')
        states.append({'invoice': norm, 'id': str(invoice.id) if invoice else None,
            'version': group['expected_version'], 'status': invoice.status if invoice else None,
            'currency': group['currency'], 'date': effective_date, 'workflow': workflow_preview,
            'line_ids': [str(l.id) for l in invoice._upload_line_facts] if invoice else []})
    from .commitments import source_capacity_by_line_ids
    invoice_capacity = {}
    for batch in chunks(sorted(tracking)):
        invoice_capacity.update(source_capacity_by_line_ids(user,
            {identity: tracking[identity] for identity in batch}, lock=lock, financial=True))
    for row_plan in unique_rows:
        line_id = int(row_plan['line'].id); row_no = row_plan['excel_row']
        if row_plan['saved']:
            continue
        if row_plan['mode'] == 'NEW' and requested[line_id] > max(0, invoice_capacity.get(line_id, 0)):
            issue(row_no, 'invoice_qty', f'Combined additional Invoice Qty is {requested[line_id]:,}; available financial Invoiceable Qty is {max(0, invoice_capacity.get(line_id, 0)):,} (Ordered Qty minus Effective Invoiced Qty). The upload exceeds this limit by {requested[line_id] - max(0, invoice_capacity.get(line_id, 0)):,} units.')
        if row_plan['mode'] == 'HISTORICAL' and historical_requested[line_id] > openings[line_id].unmatched_qty:
            issue(row_no, 'invoice_qty', f'Combined historical Invoice Qty is {historical_requested[line_id]:,}; unmatched opening quantity is {openings[line_id].unmatched_qty:,}.')
    # Repeated identical row values mirror the exact resolved first row, but are
    # excluded from every quantity/amount total and every database write.
    for row in rows:
        if row.get('duplicate_of'):
            original = display_by_row[row['duplicate_of']]
            row.resolved_from(original)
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
    fingerprint = states.hexdigest()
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


def public_preview(result, *, row_offset=0, row_limit=10, error_limit=200):
    """Only browser rendering is bounded; validation and totals cover all rows."""
    public = {key: value for key, value in result.items() if key not in ('_plan', 'fingerprint', 'rows', 'errors', 'opening_requirements')}
    offset = max(0, int(row_offset)); limit = max(1, min(100, int(row_limit)))
    displayed = {row['excel_row'] for row in result['rows'][offset:offset + limit]}
    requirements = result.get('opening_requirements') or []
    public.update(opening_requirement_count=len(requirements),
        opening_requirements=[entry for entry in requirements if entry['excel_row'] in displayed])
    public.update(rows=[dict(row) for row in result['rows'][offset:offset + limit]], preview_offset=offset,
        preview_limit=limit, preview_truncated=offset + limit < len(result['rows']),
        errors=result['errors'] if error_limit is None else result['errors'][:error_limit],
        errors_truncated=error_limit is not None and len(result['errors']) > error_limit)
    return public


def apply_preview(result, user, *, upload_reference):
    """Stage the freshly locked/revalidated plan; caller commits exactly once."""
    from .operations_services import record_history, apply_import_workflow
    if not result['ok']:
        raise InvoiceValidationError('Excel validation failed. Nothing was imported.', errors=result['errors'], line_count=result['line_count'])
    plan = result['_plan']; groups = list(plan['groups'].values())
    historical = plan['options']['invoice_classification'] == 'HISTORICAL'
    # The existing import AuditEvent is this batch's permanent identity. Reserve
    # it in the same transaction so every new history revision can link its ID;
    # an invalid import rolls back this record with all invoice changes.
    audit = add_audit_event(module='INVOICES', action='INVOICE_XLSX_ROWS_APPLIED', entity_type='InvoiceImport',
        reference=upload_reference, actor_id=user.id,
        summary=f'{upload_reference}: validated universal import processed {len(groups)} invoice headers and {result["line_count"]} uploaded rows.',
        metadata={'summary': result['summary'], 'fingerprint': result['fingerprint'],
            'invoice_classification': plan['options']['invoice_classification'],
            'opening_modes': plan['options']['opening_modes'],
            'opening_default': plan['options'].get('opening_default', {})})
    db.session.flush()
    total_new = sum(r['saved'] is None for group in groups for r in group['line_rows'])
    line_refs = iter(reserve_serial_references('INL', total_new))
    for group in groups:
        group['new_header'] = group['invoice'] is None
        group['has_additions'] = any(row['saved'] is None for row in group['line_rows'])
        group['mutates'] = bool(group['new_header'] or group.get('changed') or group['has_additions'])
    # Allocate reference ranges once, not one counter query for every invoice.
    workflow_refs = iter(reserve_serial_references('IWF', sum(
        group['mutates'] and group.get('workflow') is None for group in groups)))
    history_refs = iter(reserve_serial_references('IHT', sum(
        group['new_header'] or group['has_additions'] or group['date_changed'] for group in groups)))
    if historical:
        from .historical_upload import apply as apply_historical_documents
        historical_refs = iter(reserve_serial_references('IHT', sum(
            group['mutates'] and group['workflow_preview'].get('changed', False) for group in groups)))
    touched = []
    pending_lines = []

    def flush_lines():
        if not pending_lines:
            return
        db.session.flush()
        matching = defaultdict(list)
        for issued, source, group in pending_lines:
            group['added_references'].append(issued.line_ref)
            group['added_classifications'].append({'invoice_line_id': str(issued.id),
                'classification': issued.delivery_classification})
            if source['mode'] == 'HISTORICAL':
                matching[source['reason']].append((plan['openings'][int(source['line'].id)].opening,
                    issued, source['quantity']))
        for reason, pairs in matching.items():
            add_invoice_matches(pairs, actor=user, reason=reason)
        db.session.flush()
        # IDs and reviewed snapshots are retained in the existing history, while
        # newly inserted line objects need not accumulate across 100,000 rows.
        for issued, _, _ in pending_lines:
            db.session.expunge(issued)
        pending_lines.clear()

    for batch in chunks(groups, 200):
        for group in batch:
            invoice = group['invoice']
            if group['new_header']:
                invoice = Invoice(invoice_number=group['number'], invoice_number_norm=group['norm'],
                    invoice_date=date.fromisoformat(group['invoice_date']) if group['invoice_date'] else None,
                    currency=group['currency'], status='ACTIVE', gr_status='NO', receipt=False, paid=False,
                    created_by_user_id=user.id, updated_by_user_id=user.id)
                db.session.add(invoice)
            group['written_invoice'] = invoice
            group['previous_date'] = str(invoice.invoice_date) if invoice.invoice_date else None
            group['added_references'], group['added_classifications'] = [], []
        db.session.flush()
        for group in batch:
            invoice = group['written_invoice']
            touched.append(str(invoice.id))
            if not group['mutates']:
                continue
            if group['date_changed']:
                invoice.invoice_date = date.fromisoformat(group['invoice_date'])
            workflow = group.get('workflow')
            if workflow is None:
                # Same canonical initial state as ensure_workflow; absence was
                # re-read by the locked plan. Batch flush preserves all defaults.
                workflow = InvoiceWorkflow(workflow_ref=next(workflow_refs), invoice_id=invoice.id,
                    payment_status='PAID' if invoice.paid else 'PENDING',
                    created_by_user_id=user.id, updated_by_user_id=user.id)
                db.session.add(workflow)
            if historical:
                group['written_workflow'] = workflow
            if group['new_header']:
                workflow.pending_since = invoice.created_at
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
                db.session.add(issued)
                pending_lines.append((issued, row, group))
                if len(pending_lines) >= 500:
                    flush_lines()
        flush_lines()
        for group in batch:
            invoice = group['written_invoice']
            if group['new_header']:
                record_history(invoice, user, 'INVOICE_CREATED', {}, {'invoice_number': invoice.invoice_number,
                    'invoice_date': invoice.invoice_date, 'currency': invoice.currency,
                    'line_references': group['added_references'], 'import_reference': upload_reference, 'import_batch_id': str(audit.id),
                    'delivery_classifications': group['added_classifications']}, history_reference=next(history_refs))
            elif group['has_additions'] or group['date_changed']:
                record_history(invoice, user, 'INVOICE_IMPORTED_UPDATE', {'invoice_date': group['previous_date']},
                    {'invoice_date': invoice.invoice_date, 'added_line_references': group['added_references'],
                     'import_reference': upload_reference, 'import_batch_id': str(audit.id),
                     'delivery_classifications': group['added_classifications']},
                    'Validated universal Excel import', history_reference=next(history_refs))
                invoice.workflow_version = int(invoice.workflow_version) + 1
                invoice.updated_by_user_id = user.id
                invoice.updated_at = utcnow()
        db.session.flush()
        # Historical evidence has no cross-invoice operational dependencies. Save
        # it inside this bounded batch, then release new workflow ORM states.
        if historical:
            apply_historical_documents(batch, user, upload_reference=upload_reference,
                import_batch_id=audit.id, history_references=historical_refs)
        for group in batch:
            group.pop('written_workflow', None)
            group.pop('added_references', None)
            group.pop('added_classifications', None)
            # Workflow mutation uses the actual written invoice and canonical
            # service; processed source-line/financial plan objects are no longer
            # required and must not accumulate beside inserted invoice objects.
            group.pop('line_rows', None)
            group['written_invoice'].__dict__.pop('_upload_line_facts', None)
    db.session.flush()
    # New invoices retain every existing canonical submission/payment gate.
    for group in (() if historical else groups):
        if not group['mutates'] or not group['workflow_preview'].get('changed'):
            continue
        invoice = group['written_invoice']
        stage_values = {key: value for key, value in group['import_values'].items()
            if key not in ('nupco_invoice_number', 'payment_status', 'payment_date')}
        apply_import_workflow(user, invoice.id, operation_type=group['operation_type'],
            values=stage_values, expected_version=int(invoice.workflow_version),
            reason=f'Universal Excel import {upload_reference}')
    for group in (() if historical else groups):
        if not group['mutates'] or not group['workflow_preview'].get('changed'):
            continue
        invoice = group['written_invoice']
        apply_import_workflow(user, invoice.id, operation_type=group['operation_type'],
            values=group['import_values'], expected_version=int(invoice.workflow_version),
            reason=f'Universal Excel import {upload_reference}')
    audit.event_metadata = {**(audit.event_metadata or {}), 'invoice_ids': touched, 'import_batch_id': str(audit.id)}
    db.session.flush()
    return {'invoice_count': len(groups), 'line_count': result['line_count'], 'invoice_ids': touched,
        'summary': result['summary'], 'upload_reference': upload_reference, 'upload_id': str(audit.id),
        'invoice_classification': plan['options']['invoice_classification']}
