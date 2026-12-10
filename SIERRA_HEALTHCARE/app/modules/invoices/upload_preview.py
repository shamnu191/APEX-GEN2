"""Private, disposable pagination snapshots for the invoice upload workspace.

No invoice or financial state is staged here. Confirmation still reopens the
exact workbook and validates the authoritative records under transaction locks.
JSONL permits bounded page reads even for a 100,000-line workbook. A lost or
expired snapshot only requires another preview; it cannot partially import data.
"""
from __future__ import annotations

from dataclasses import asdict
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import tempfile
import time

from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import delivery_cost_allowed
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from .services import InvoiceValidationError

LIFETIME = 1800
MAX_SNAPSHOT_BYTES = 256 * 1024 * 1024
MAX_CACHE_BYTES = 768 * 1024 * 1024
SEARCH_FIELDS = ('po_number', 'line_number', 'invoice_number', 'item_name',
    'item_code', 'nupco_code', 'po_type', 'facility_name', 'sales_rep', 'invoice_date',
    'payment_status_entered', 'payment_status_display', 'gr_status', 'invoice_line_reference', 'remarks')
STATUSES = {'', 'new', 'updated', 'unchanged', 'duplicate', 'invalid', 'opening'}


def _invoice_key(row):
    if row.get('invoice_key'):
        return str(row['invoice_key'])
    if row.get('invoice_number'):
        from .services import normalize_invoice_number
        return normalize_invoice_number(row['invoice_number'])[1]
    return 'invalid-row:' + str(row.get('excel_row') or '')


def _result_key(row):
    return 'invalid' if row.get('errors') else {
        'new_invoice':'new', 'new_line':'new', 'update':'updated',
        'unchanged':'unchanged', 'duplicate':'duplicate',
    }.get(row.get('action_key'), 'invalid')


def _search_text(row):
    return ' '.join([*(str(row.get(field) or '') for field in SEARCH_FIELDS),
        *(str(value or '') for value in (row.get('references') or {}).values())]).casefold()


def invoice_summaries(result):
    """Yield one authorized, whole-invoice preview before item pagination.

    Totals include every retained issued line and every proposed addition once.
    They never depend on how many source rows fit on the current screen.
    """
    from .operations_services import OPERATION_BY_KEY, GR_LABELS
    from .universal_upload import _existing_financial, _json
    display_by_row = {row['excel_row']: row for row in result['rows']}
    for group in (result.get('_plan') or {}).get('groups', {}).values():
        invoice = group.get('invoice')
        summary_rows = list(dict.fromkeys([*group['rows'], *group.get('remark_rows', [])]))
        displays = [display_by_row[number] for number in summary_rows]
        values = (group.get('workflow_preview') or {}).get('values') or {}
        types = group.get('operation_types') or []
        label = group.get('invoice_po_type') or ('Multiple' if len(types) > 1 else
            OPERATION_BY_KEY.get(types[0] if types else '', {}).get('label', 'Review Required'))
        errors = list(dict.fromkeys(message for row in displays for message in row.get('errors') or ()))
        warnings = list(dict.fromkeys(message for row in displays for message in row.get('warnings') or ()))
        quantity = effective = 0
        totals = {'net_value': Decimal(0), 'vat_value': Decimal(0), 'total_value': Decimal(0)}
        financial_rows, source_ids = [], set()
        # A rejected existing invoice must not disclose its retained lines or
        # totals. The importer records this only after full invoice scope checks.
        if invoice is not None and group.get('source_scope_authorized'):
            for saved in invoice._upload_line_facts:
                quantity += int(saved.invoice_qty)
                effective += int(saved.effective_qty)
                financial_rows.append(_existing_financial(saved, invoice))
                if saved.operations_order_line_id:
                    source_ids.add(int(saved.operations_order_line_id))
        for row in group['line_rows']:
            if row['saved'] is None:
                quantity += row['quantity']
                effective += row['quantity']
                financial_rows.append(row['finance'])
            source_ids.add(int(row['line'].id))
        for finance in financial_rows:
            for key in totals:
                if finance.get(key) is None:
                    totals[key] = None
                elif totals[key] is not None:
                    totals[key] += Decimal(finance[key])
        action_key = ('conflict' if errors else 'new_invoice' if invoice is None else
            'update' if group.get('changed') or group.get('remarks_changed') or any(row['saved'] is None for row in group['line_rows']) else 'unchanged')
        summary = dict(invoice_key=group['norm'], invoice_id=str(invoice.id) if invoice else None,
            invoice_number=group['number'], invoice_date=group.get('invoice_date'), currency=group.get('currency'),
            po_type=label, operation_label=label, operation_type=group.get('operation_type'), operation_types=types,
            invoice_qty=quantity, effective_qty=effective,
            uploaded_qty=sum(int(row.get('invoice_qty') or 0) for row in displays),
            item_count=len(financial_rows), uploaded_row_count=len(displays),
            gr_status=values.get('gr_status', 'NO'), gr_status_label=GR_LABELS.get(values.get('gr_status', 'NO'), 'No GR'),
            payment_status=values.get('payment_status', 'PENDING'),
            payment_status_label={'PAID':'Paid', 'PARTIAL':'Partially Paid', 'PENDING':'Unpaid'}.get(values.get('payment_status'), 'Unpaid'),
            payment_date=values.get('payment_date'), asn_delivery_date=values.get('asn_delivery_date'),
            nupco_gr_number=values.get('nupco_gr_number') or values.get('gr_number'),
            nupco_invoice_number=values.get('nupco_invoice_number'), references=_json(values),
            remarks='\n'.join(dict.fromkeys(str(row.get('remarks') or '') for row in displays if row.get('remarks')))[:12000],
            new_remarks=group.get('remarks_count', 0), action_key=action_key,
            action={'conflict':'Conflict — review', 'new_invoice':'New invoice', 'update':'Update invoice follow-up', 'unchanged':'Unchanged'}[action_key],
            errors=errors, warnings=warnings, repeated_line=any(row.get('repeated_line') for row in displays),
            excel_rows=summary_rows[:30], excel_row_count=len(summary_rows),
            invoice_classification=result.get('invoice_classification'),
            _operations_line_ids=sorted(source_ids))
        if not result.get('money_hidden'):
            summary.update(_json(totals))
        yield summary
    ordinary = (result.get('_plan') or {}).get('groups', {})
    notes = (result.get('_plan') or {}).get('remark_groups', {})
    extras = defaultdict(list)
    for row in result['rows']:
        key = _invoice_key(row)
        if row.get('invoice_number') and key not in ordinary:
            extras[key].append(row)
    for key, displays in extras.items():
        plan = notes.get(key, {}); invoice = plan.get('invoice')
        errors = list(dict.fromkeys(message for row in displays for message in row.get('errors', [])))
        action = 'conflict' if errors else 'update' if plan.get('new_count') else 'unchanged'
        yield dict(invoice_key=key, invoice_id=str(invoice.id) if invoice else None,
            invoice_number=plan.get('number') or displays[0].get('invoice_number'),
            invoice_date=str(invoice.invoice_date) if invoice and invoice.invoice_date else None,
            currency=invoice.currency if invoice else None, operation_label='Invoice remarks', po_type='Invoice remarks',
            operation_types=[], invoice_qty=None, effective_qty=None, uploaded_qty=0, item_count=0,
            uploaded_row_count=len(displays), gr_status_label='Unchanged', payment_status_label='Unchanged',
            references={}, remarks_only=True,
            remarks='\n'.join(dict.fromkeys(str(row.get('remarks') or '') for row in displays if row.get('remarks')))[:12000],
            new_remarks=plan.get('new_count',0), action_key=action,
            action='Conflict — review' if errors else 'Add invoice remarks' if action=='update' else 'Remarks unchanged',
            errors=errors, warnings=list(dict.fromkeys(message for row in displays for message in row.get('warnings', []))),
            excel_rows=[row['excel_row'] for row in displays[:30]], excel_row_count=len(displays),
            invoice_classification=result.get('invoice_classification'), _operations_line_ids=[])
    for row in result['rows']:
        if row.get('invoice_number'):
            continue
        yield dict(invoice_key=_invoice_key(row), invoice_id=None,
            invoice_number='Invoice Number required', invoice_date=row.get('invoice_date'),
            currency=row.get('currency'), po_type=row.get('po_type') or 'Unresolved',
            operation_label=row.get('po_type') or 'Unresolved', operation_types=[],
            invoice_qty=int(row.get('invoice_qty') or 0), effective_qty=0, item_count=1, uploaded_row_count=1,
            gr_status=row.get('gr_status') or 'NO', payment_status=row.get('payment_status') or 'PENDING',
            payment_date=row.get('payment_date'), references={}, action_key='conflict', action='Conflict — review',
            errors=list(row.get('errors') or ['Enter the actual Invoice Number.']), warnings=list(row.get('warnings') or []),
            excel_rows=[row['excel_row']], excel_row_count=1,
            _operations_line_ids=[row['operations_line_id']] if row.get('operations_line_id') else [])


def _signer():
    return URLSafeTimedSerializer(business_signing_key(), salt='apex.healthcare.invoice.xlsx.pages.v1')


def _scope_key(user):
    scope = asdict(scope_for_user(user))
    scope['delivery_cost'] = delivery_cost_allowed(user)
    scope['active'] = bool(getattr(user, 'is_active', False))
    return hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()


def _root():
    key = business_signing_key()
    marker = hashlib.sha256(key if isinstance(key, bytes) else str(key).encode()).hexdigest()[:20]
    root = Path(tempfile.gettempdir()) / ('apex-healthcare-invoice-preview-' + marker)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(root, 0o700)
    return root


def _dump(value):
    return json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode('utf-8')


def _authorize_lines(user, identities):
    """Recheck page-sized Sales assignments if ownership changed after preview."""
    if not scope_for_user(user).restricted:
        return
    from sqlalchemy import select
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.core.upload_contracts import chunks
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
    from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate
    ids = sorted({int(identity) for identity in identities if identity is not None})
    predicate = operations_line_scope_predicate(user)
    for batch in chunks(ids):
        visible = set(db.session.scalars(select(OperationsOrderLine.id).where(
            OperationsOrderLine.id.in_(batch), predicate)))
        if visible != set(batch):
            raise InvoiceValidationError('Sales assignments changed after this preview. Upload & Compare again to review your current authorized records.')


def _authorize_remark_invoices(user, identities):
    # A remarks-only page has no PO line IDs. Recheck the actual invoice's
    # complete current scope before exposing an earlier server preview.
    ids = sorted({int(identity) for identity in identities if identity is not None})
    if not ids:
        return
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.core.upload_contracts import chunks
    from .models import Invoice
    from .register_queries import authorized_ids
    for batch in chunks(ids, 500):
        visible = set(db.session.scalars(authorized_ids(user).where(Invoice.id.in_(batch))))
        if visible != set(batch):
            raise InvoiceValidationError('Invoice access changed after this remarks preview. Upload & Compare again to review your current authorized invoices.')


def _private(path, mode='wb'):
    handle = open(path, mode)
    os.chmod(path, 0o600)
    return handle


def _cleanup(root, actor):
    """Bound disk use on explicit uploads only; there is no polling or worker."""
    now = time.time()
    kept = []
    for folder in root.iterdir():
        if not folder.is_dir() or folder.is_symlink():
            continue
        try:
            age = now - folder.stat().st_mtime
            # Another worker may currently be writing a temporary snapshot.
            if folder.name.startswith('.') and age < LIFETIME:
                continue
            if age > LIFETIME:
                shutil.rmtree(folder)
                continue
            with open(folder / 'meta.json', 'rb') as handle:
                meta = json.load(handle)
            size = sum(part.stat().st_size for part in folder.iterdir() if part.is_file())
            kept.append((folder.stat().st_mtime, folder, size, meta.get('actor')))
        except (OSError, ValueError, TypeError):
            continue
    kept.sort()
    actor_count = sum(entry[3] == actor for entry in kept)
    total = sum(entry[2] for entry in kept)
    for _, folder, size, owner in kept:
        if total + MAX_SNAPSHOT_BYTES <= MAX_CACHE_BYTES and (owner != actor or actor_count < 4):
            continue
        try:
            shutil.rmtree(folder)
            total -= size
            if owner == actor:
                actor_count -= 1
        except OSError:
            pass


def store_preview(result, user, *, filename, confirmation_token=None):
    """Write one immutable validation snapshot, without duplicating the plan."""
    actor = int(user.id)
    root = _root()
    _cleanup(root, actor)
    identity = secrets.token_hex(16)
    temporary = root / ('.' + identity)
    temporary.mkdir(mode=0o700)
    opening = {entry['excel_row']: entry for entry in result.get('opening_requirements') or ()}
    errors_by_row = defaultdict(list)
    for error in result.get('errors') or ():
        errors_by_row[int(error['row'])].append(error)
    metadata = {key: value for key, value in result.items()
        if key not in {'_plan', 'fingerprint', 'rows', 'invoice_summaries', 'errors', 'opening_requirements'}}
    metadata.update(actor=actor, scope=_scope_key(user),
        comparison_reference='IXP-' + identity[:12].upper(), file_name=filename,
        compared_at=datetime.now(timezone.utc).isoformat(),
        opening_requirement_count=len(opening), preview_token=confirmation_token or '')
    byte_count = 0
    source_ids = {}
    invoice_search, invoice_errors, invoice_openings = defaultdict(set), defaultdict(list), set()
    try:
        with _private(temporary / 'rows.jsonl') as rows, _private(temporary / 'index.jsonl') as index, \
                _private(temporary / 'errors.jsonl') as errors, \
                _private(temporary / 'invoices.jsonl') as invoice_rows, \
                _private(temporary / 'invoice_index.jsonl') as invoice_index:
            for row in result['rows']:
                entry = dict(row)
                invoice_key = _invoice_key(row)
                entry['invoice_key'] = invoice_key
                if errors_by_row.get(row['excel_row']):
                    source_ids[row['excel_row']] = row.get('operations_line_id')
                if errors_by_row.get(row['excel_row']):
                    entry['_errors_detail'] = errors_by_row[row['excel_row']]
                    invoice_errors[invoice_key].extend(entry['_errors_detail'])
                if row['excel_row'] in opening:
                    entry['_opening'] = opening[row['excel_row']]
                    invoice_openings.add(invoice_key)
                encoded = _dump(entry) + b'\n'
                key, search = _result_key(row), _search_text(row)
                # Parent references/statuses are indexed once on the summary;
                # retain only distinct source-item search facts per invoice.
                invoice_search[invoice_key].add(' '.join(str(row.get(field) or '') for field in
                    ('po_number','line_number','item_name','item_code','nupco_code','facility_name','sales_rep')))
                item = _dump([rows.tell(), key, bool(entry.get('_opening')), search, bool(row.get('repeated_line')), invoice_key]) + b'\n'
                rows.write(encoded)
                index.write(item)
                byte_count += len(encoded) + len(item)
                if byte_count > MAX_SNAPSHOT_BYTES:
                    raise InvoiceValidationError('This workbook contains too much preview detail. Split it into smaller workbooks and validate again.')
            for summary in invoice_summaries(result):
                entry = dict(summary)
                key = _invoice_key(entry)
                entry['_errors_detail'] = invoice_errors.get(key, [])
                entry['error_count'] = len(entry.get('errors') or [])
                entry['warning_count'] = len(entry.get('warnings') or [])
                entry['errors'] = entry.get('errors', [])[:100]
                entry['warnings'] = entry.get('warnings', [])[:20]
                encoded = _dump(entry) + b'\n'
                search = ' '.join([_search_text(entry), *invoice_search.get(key, ())])
                indexed = _dump([invoice_rows.tell(), _result_key(entry), key in invoice_openings,
                    search, bool(entry.get('repeated_line')), key]) + b'\n'
                invoice_rows.write(encoded); invoice_index.write(indexed)
                byte_count += len(encoded) + len(indexed)
                if byte_count > MAX_SNAPSHOT_BYTES:
                    raise InvoiceValidationError('This workbook contains too much preview detail. Split it into smaller workbooks and validate again.')
            for error in result.get('errors') or ():
                encoded = _dump({**error, '_operations_line_id': source_ids.get(int(error['row']))}) + b'\n'
                errors.write(encoded)
                byte_count += len(encoded)
                if byte_count > MAX_SNAPSHOT_BYTES:
                    raise InvoiceValidationError('This workbook contains too many validation issues. Correct or split it and validate again.')
        with _private(temporary / 'meta.json') as handle:
            handle.write(_dump(metadata))
        temporary.rename(root / identity)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return _signer().dumps({'id': identity, 'actor': actor, 'scope': metadata['scope'], 'workspace': 'healthcare'})


def _snapshot(token, user):
    try:
        claims = _signer().loads(str(token or ''), max_age=LIFETIME)
        identity = claims.get('id', '')
        if (claims.get('actor') != int(user.id) or claims.get('workspace') != 'healthcare'
                or claims.get('scope') != _scope_key(user)
                or len(identity) != 32 or any(c not in '0123456789abcdef' for c in identity)):
            raise ValueError('mismatch')
        folder = _root() / identity
        with open(folder / 'meta.json', 'rb') as handle:
            metadata = json.load(handle)
        if metadata['actor'] != int(user.id) or metadata['scope'] != claims['scope']:
            raise ValueError('mismatch')
        return folder, metadata
    except (BadSignature, SignatureExpired, OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise InvoiceValidationError('This preview expired or is no longer available. Upload & Compare the workbook again.') from exc


def preview_page(token, user, *, page=1, per_page=10, search='', status='', view='invoices', invoice_key=None):
    folder, metadata = _snapshot(token, user)
    try:
        page, per_page = max(1, int(page)), max(1, min(100, int(per_page)))
    except (TypeError, ValueError) as exc:
        raise InvoiceValidationError('Choose a valid preview page and a page size from 1 to 100.') from exc
    query = str(search or '').strip().casefold()[:160]
    status = str(status or '').strip().lower()
    if status not in STATUSES:
        raise InvoiceValidationError('Choose a valid comparison result filter.')
    view = str(view or 'invoices').strip().lower()
    if view not in {'invoices', 'items'}:
        raise InvoiceValidationError('Choose invoice summaries or item quantity details.')
    selected_invoice = str(invoice_key or '').strip()
    if view == 'items' and not selected_invoice:
        raise InvoiceValidationError('Select an invoice summary before inspecting its item quantities.')
    terms = query.split()
    offsets, matched, start = [], 0, (page - 1) * per_page
    try:
        with open(folder / ('invoice_index.jsonl' if view == 'invoices' else 'index.jsonl'), 'rb') as index:
            for entry in index:
                indexed = json.loads(entry)
                offset, key, has_opening, haystack = indexed[:4]
                repeated = bool(indexed[4]) if len(indexed)>4 else key=='duplicate'
                if ((view == 'items' and (len(indexed) < 6 or indexed[5] != selected_invoice))
                        or (status == 'opening' and not has_opening)
                        or (status == 'duplicate' and not repeated)
                        or (status and status not in ('opening','duplicate') and key != status)
                        or any(term not in haystack for term in terms)):
                    continue
                if start <= matched < start + per_page:
                    offsets.append(offset)
                matched += 1
        rows, requirements, page_errors = [], [], []
        with open(folder / ('invoices.jsonl' if view == 'invoices' else 'rows.jsonl'), 'rb') as handle:
            for offset in offsets:
                handle.seek(offset)
                row = json.loads(handle.readline())
                opening = row.pop('_opening', None)
                page_errors.extend(row.pop('_errors_detail', ()))
                if opening:
                    requirements.append(opening)
                rows.append(row)
    except (OSError, ValueError, TypeError) as exc:
        raise InvoiceValidationError('This preview is no longer available. Upload & Compare the workbook again.') from exc
    identities = set()
    for row in rows:
        identities.update(row.pop('_operations_line_ids', ()) or ())
        if row.get('operations_line_id'):identities.add(row['operations_line_id'])
    _authorize_lines(user, identities)
    _authorize_remark_invoices(user, (row.get('invoice_id') for row in rows if row.get('remarks_only')))
    public = {key: value for key, value in metadata.items() if key not in {'actor', 'scope'}}
    public.update(rows=rows, errors=page_errors[:200], errors_truncated=len(page_errors) > 200,
        preview_kind=view, invoice_key=selected_invoice or None,
        page_error_count=len(page_errors), opening_requirements=requirements,
        preview_cache_token=token, page=page, per_page=per_page, filtered_count=matched,
        page_count=max(1, (matched + per_page - 1) // per_page), q=query, filter_status=status,
        preview_offset=start, preview_limit=per_page, preview_truncated=start + per_page < matched)
    return public


def preview_errors(token, user):
    """Return a bounded download page and the exact full validation count."""
    folder, metadata = _snapshot(token, user)
    errors = []
    try:
        with open(folder / 'errors.jsonl', 'rb') as handle:
            for entry in handle:
                errors.append(json.loads(entry))
                if len(errors) == 10000:
                    break
    except (OSError, ValueError) as exc:
        raise InvoiceValidationError('This preview is no longer available. Upload & Compare the workbook again.') from exc
    _authorize_lines(user, (error.pop('_operations_line_id', None) for error in errors))
    return errors, int(metadata.get('error_count') or 0)
