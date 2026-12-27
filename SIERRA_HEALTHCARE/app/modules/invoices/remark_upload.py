"""Optional independent remarks in the existing atomic Invoice Excel workflow."""
from collections import defaultdict
import hashlib
import json

from sqlalchemy import select, tuple_, text

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.upload_contracts import chunks, error_record
from .models import Invoice, InvoiceRemarkTextKey
from .services import InvoiceValidationError, normalize_invoice_number
from . import remarks


def _empty(options, include_money):
    from .universal_upload import INVOICE_CLASSIFICATIONS
    return {'ok': True, 'rows': [], 'errors': [], 'error_count': 0, 'valid_rows': 0,
        'invalid_rows': 0, 'line_count': 0, 'invoice_count': 0,
        'summary': {'new_invoices': 0, 'existing_invoices': 0, 'new_lines': 0, 'proposed_updates': 0,
                    'duplicate_rows': 0, 'repeated_rows': 0, 'unchanged_rows': 0, 'total_quantity': '0',
                    'total_effective_quantity': '0', 'new_quantity': '0', 'totals_by_currency': {}},
        'invoice_classification': options['invoice_classification'],
        'invoice_classification_label': INVOICE_CLASSIFICATIONS[options['invoice_classification']],
        'opening_requirements': [], 'money_hidden': not include_money, 'fingerprint': '',
        '_plan': {'groups': {}, 'openings': {}, 'options': options}}


def build_preview(raw_rows, user, *, options, include_money, lock, business_preview):
    from .universal_upload import normalized_options
    from .operations_services import permissions
    from .register_queries import authorized_ids
    options = normalized_options(options)
    perms = permissions(user)
    if not perms.get('create'):
        raise PermissionError('You do not have permission to import invoices.')
    regular = [raw for raw in raw_rows if not raw.get('_remarks_only')]
    if lock and len(regular) != len(raw_rows):
        # Remarks-only and mixed uploads share the existing invoice-number lock
        # namespace. Acquire the entire set in order before canonical PO locks,
        # so two uploads cannot lock each other's extra remark invoice last.
        identities = set()
        for raw in raw_rows:
            if not raw.get('invoice_number'):
                continue
            try:
                _number, norm = normalize_invoice_number(raw['invoice_number'])
            except InvoiceValidationError:
                continue
            identities.add(int.from_bytes(hashlib.sha256(('invoice-number:' + norm).encode()).digest()[:8], 'big', signed=True))
        for batch in chunks(sorted(identities), 500):
            db.session.execute(text('SELECT pg_advisory_xact_lock(lock_key) FROM unnest(CAST(:keys AS bigint[])) AS invoice_locks(lock_key) ORDER BY lock_key'), {'keys': batch}).all()
    result = (business_preview(regular, user, options=options, include_money=include_money, lock=lock)
              if regular else _empty(options, include_money))
    if regular and len(regular) == len(raw_rows) and not any(raw.get('remarks') not in (None, '') for raw in raw_rows):
        # Preserve the unchanged import path without extra authorization or hash reads.
        return result
    groups = result['_plan']['groups']
    display = {row['excel_row']: row for row in result['rows']}
    occurrences = defaultdict(list)
    notes_by_norm, rows_by_norm = defaultdict(dict), defaultdict(list)
    for raw in raw_rows:
        number = raw['excel_row']
        if raw.get('_remarks_only'):
            display[number] = {k: v for k, v in raw.items() if not k.startswith('_')}
            display[number].update(errors=[], warnings=[], action='Remarks unchanged', action_key='unchanged',
                remarks_only=True, invoice_classification=options['invoice_classification'])
            for error in raw.get('_errors', ()):
                result['errors'].append(error); display[number]['errors'].append(error['reason'])
        if not raw.get('invoice_number'):
            continue
        try:
            _number, norm = normalize_invoice_number(raw['invoice_number'])
        except InvoiceValidationError as exc:
            _issue(result, display[number], raw, str(exc)); continue
        rows_by_norm[norm].append(number)
        value = raw.get('remarks')
        if value not in (None, ''):
            try:
                for part in remarks.excel_parts(value):
                    digest = remarks.text_hash(part)
                    notes_by_norm[norm].setdefault(digest, part)
                    occurrences[number].append(digest)
            except InvoiceValidationError as exc:
                _issue(result, display[number], raw, str(exc))
    targets = {norm: group.get('invoice') for norm, group in groups.items()}
    extra = sorted(set(rows_by_norm) - set(targets))
    for batch in chunks(extra, 500):
        statement = select(Invoice).where(Invoice.invoice_number_norm.in_(batch), Invoice.is_deleted.is_(False)).order_by(Invoice.id)
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        for invoice in db.session.scalars(statement):
            targets[invoice.invoice_number_norm] = invoice
    ids = sorted({int(invoice.id) for invoice in targets.values() if invoice is not None})
    permitted = set()
    for batch in chunks(ids, 500):
        permitted.update(db.session.scalars(authorized_ids(user).where(Invoice.id.in_(batch))))
    keyed = [(int(targets[norm].id), digest) for norm, values in notes_by_norm.items()
             if targets.get(norm) is not None and int(targets[norm].id) in permitted for digest in values]
    existing = set()
    for batch in chunks(keyed, 500):
        existing.update(db.session.execute(select(InvoiceRemarkTextKey.invoice_id, InvoiceRemarkTextKey.text_hash)
            .where(tuple_(InvoiceRemarkTextKey.invoice_id, InvoiceRemarkTextKey.text_hash).in_(batch))).all())
    plans, states = {}, []
    new_count = duplicate_count = 0
    raw_by_row = {raw['excel_row']: raw for raw in raw_rows}
    for norm, row_numbers in rows_by_norm.items():
        invoice = targets.get(norm)
        new_invoice = norm in groups and groups[norm].get('invoice') is None
        valid = new_invoice or invoice is not None and int(invoice.id) in permitted
        if not valid:
            for number in row_numbers:
                if raw_by_row[number].get('_remarks_only') or raw_by_row[number].get('remarks'):
                    _issue(result, display[number], raw_by_row[number], 'Invoice was not found in your complete authorized scope. Remarks-only rows require an existing Invoice Number.')
            continue
        distinct = notes_by_norm.get(norm, {})
        pending = {digest: value for digest, value in distinct.items()
                   if invoice is None or (int(invoice.id), digest) not in existing}
        ignored = sum(len(occurrences[n]) for n in row_numbers) - len(pending)
        plans[norm] = {'invoice': invoice, 'texts': list(pending.values()), 'rows': row_numbers,
            'number': (invoice.invoice_number if invoice else groups[norm]['number']),
            'distinct': list(distinct.values()), 'new_count': len(pending), 'duplicate_count': ignored}
        new_count += len(pending)
        duplicate_count += ignored
        seen = set()
        for number in row_numbers:
            row = display[number]
            row['invoice_id'] = str(invoice.id) if invoice else None
            values = occurrences[number]
            if not values:
                continue
            fresh = len((set(values) - seen).intersection(pending))
            seen.update(values)
            if fresh and not perms.get('remarks'):
                _issue(result, row, raw_by_row[number], 'Invoice Remarks edit permission is required to import remarks.')
            row['remark_action'] = f'Remarks · {fresh} new · {len(values)-fresh} ignored'
            if fresh and row.get('action_key') == 'unchanged':
                row.update(action='Add invoice remarks', action_key='update')
            row['warnings'].append(row['remark_action'])
        states.append({'invoice': norm, 'id': str(invoice.id) if invoice else None,
                       'texts': list(distinct.values()), 'new': list(pending), 'ignored': ignored})
        if norm in groups:
            groups[norm]['remarks_changed'] = bool(pending)
            groups[norm]['remarks_count'] = len(pending)
            groups[norm]['remark_rows'] = [number for number in row_numbers if raw_by_row[number].get('_remarks_only')]
    result['_plan']['remark_groups'] = plans
    result['rows'] = [display[raw['excel_row']] for raw in raw_rows]
    for row in result['rows']:
        if row['errors']:
            row.update(action='Conflict — review', action_key='conflict')
    invalid = {error['row'] for error in result['errors']}
    result.update(ok=not result['errors'], error_count=len(result['errors']), invalid_rows=len(invalid),
        valid_rows=len(raw_rows)-len(invalid), line_count=len(raw_rows), invoice_count=len(rows_by_norm))
    only = {norm: plan for norm, plan in plans.items() if norm not in groups}
    result['summary']['existing_invoices'] += len(only)
    result['summary']['proposed_updates'] += sum(bool(plan['texts']) for norm, plan in plans.items()
        if plan['invoice'] is not None and (norm not in groups or not groups[norm].get('changed')))
    result['summary'].update(new_remarks=new_count, duplicate_remarks=duplicate_count,
        remarks_only_rows=sum(bool(raw.get('_remarks_only')) for raw in raw_rows),
        unchanged_rows=sum(row['action_key'] == 'unchanged' for row in result['rows']))
    result['fingerprint'] = hashlib.sha256(json.dumps([result['fingerprint'], states],
        sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    result['message'] = ('Ready to confirm all validated changes. Blank Remarks preserve existing text; previously recorded remarks are not restored.'
        if result['ok'] else 'Correct every blocking issue and validate again. Nothing has been imported.')
    return result


def _issue(result, display, raw, message):
    result['errors'].append(error_record(raw['excel_row'], 'Remarks', raw.get('remarks', ''), message))
    display['errors'].append(message)


def apply_preview(result, user, *, upload_reference, business_apply):
    from SIERRA_HEALTHCARE.app.core.models import AuditEvent
    answer = business_apply(result, user, upload_reference=upload_reference)
    if 'remark_groups' not in result['_plan']:
        return answer
    groups = result['_plan']['groups']
    entries = []
    ids = set(answer['invoice_ids'])
    for norm, plan in result['_plan'].get('remark_groups', {}).items():
        invoice = plan['invoice'] or groups[norm]['written_invoice']
        ids.add(str(invoice.id))
        if plan['texts']:
            entries.append((invoice, plan['texts']))
    added = remarks.append_upload(user, entries, upload_reference=upload_reference,
        import_batch_id=int(answer['upload_id'])) if entries else 0
    if added != result['summary']['new_remarks']:
        raise InvoiceValidationError('Invoice remarks changed. Upload & Compare again before confirming.')
    answer.update(invoice_count=result['invoice_count'], invoice_ids=sorted(ids, key=int), remarks_added=added)
    audit = db.session.get(AuditEvent, int(answer['upload_id']))
    audit.event_metadata = {**(audit.event_metadata or {}), 'invoice_ids': answer['invoice_ids'], 'remarks_added': added}
    return answer
