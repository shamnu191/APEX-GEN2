"""Independent invoice remarks, durable Excel deduplication and bounded reads.

The invoice header is locked only as an ordering/identity guard. No line, stock,
financial or workflow projection is needed for a remark. Text fingerprints are
retained after editing and removal so an older workbook cannot restore it.
"""
from __future__ import annotations

import hashlib
import unicodedata

from sqlalchemy import select, tuple_
from sqlalchemy.dialects.postgresql import insert

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference, reserve_serial_references
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.upload_contracts import chunks
from .models import Invoice, InvoiceRemark, InvoiceRemarkTextKey
from .services import InvoiceValidationError

MAX_TEXT = 12000


def normalized_text(value):
    return ' '.join(unicodedata.normalize('NFKC', str(value or '')).split()).casefold()


def text_hash(value):
    return hashlib.sha256(normalized_text(value).encode('utf-8')).hexdigest()


def clean_text(value):
    if not isinstance(value, str):
        raise InvoiceValidationError('Remark must be text.')
    text = value.strip()
    if not normalized_text(text):
        raise InvoiceValidationError('Enter a non-empty remark.')
    if len(text) > MAX_TEXT:
        raise InvoiceValidationError(f'Remark must not exceed {MAX_TEXT:,} characters.')
    return text


def excel_parts(value):
    # Only the workbook treats an ASCII comma as a delimiter. Validate each
    # resulting remark independently and retain its internal whitespace.
    return [clean_text(part) for part in str(value or '').split(',') if part.strip()]


def authorized_invoice(user, invoice_id, *, lock=False):
    from .operations_services import integer, require_permission
    from .register_queries import authorized_ids
    require_permission(user, 'view')
    identity = integer(invoice_id, 'Invoice ID')
    statement = select(Invoice).where(Invoice.id == identity,
        Invoice.id.in_(authorized_ids(user).where(Invoice.id == identity)))
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    invoice = db.session.scalar(statement)
    if invoice is None:
        raise PermissionError('Invoice was not found in your authorized workspace and scope.')
    if lock and invoice.is_deleted:
        raise InvoiceValidationError('Deleted invoices are read-only. Their remarks and history are retained.')
    return invoice


def remember_texts(rows):
    """One bulk upsert per bounded batch; existing keys are immutable tombstones."""
    values = [{'invoice_id': row.invoice_id, 'remark_id': row.id, 'text_hash': text_hash(text)}
              for row, text in rows if normalized_text(text)]
    for batch in chunks(values, 500):
        db.session.execute(insert(InvoiceRemarkTextKey).values(batch).on_conflict_do_nothing(
            constraint='uq_invoice_remark_text_key'))


def serialize(row, user, *, invoice_deleted=False, may_edit=False):
    from .operations_services import _iso, _time_display
    own = bool(not invoice_deleted and may_edit and not row.legacy and row.actor_user_id == user.id)
    return {'id': str(row.id), 'invoice_id': str(row.invoice_id), 'reference': row.remark_ref,
        'text': row.text, 'actor_name': 'Legacy author unconfirmed' if row.legacy else row.actor_name or 'Author not recorded',
        'actor_user_id': str(row.actor_user_id) if row.actor_user_id is not None else None,
        'can_remove': own, 'can_edit': own, 'legacy_attribution': row.actor_name if row.legacy else None,
        'created_at': _iso(row.created_at), 'created_display': _time_display(row.created_at) or 'Date not recorded',
        'legacy': row.legacy, 'edit_version': str(row.edit_version or 1),
        'edited_at': _iso(row.edited_at), 'edited_display': _time_display(row.edited_at),
        'edited_by_name': row.edited_by_name, 'source_kind': row.source_kind,
        'import_batch_id': str(row.import_batch_id) if row.import_batch_id is not None else None}


def read(user, invoice_id, *, invoice=None):
    from .operations_services import permissions
    invoice = invoice or authorized_invoice(user, invoice_id)
    may_edit = permissions(user)['remarks']
    rows = list(db.session.scalars(select(InvoiceRemark).where(InvoiceRemark.invoice_id == invoice.id,
        InvoiceRemark.removed_at.is_(None)).order_by(InvoiceRemark.created_at.desc().nulls_last(), InvoiceRemark.id.desc())))
    return {'ok': True, 'invoice_id': str(invoice.id),
        'remarks': [serialize(row, user, invoice_deleted=invoice.is_deleted, may_edit=may_edit) for row in rows],
        'remarks_text': '\n\n'.join(row.text for row in rows)}


def add(user, invoice_id, payload):
    from .operations_services import record_history, require_permission
    require_permission(user, 'remarks')
    invoice = authorized_invoice(user, invoice_id, lock=True)
    text = clean_text(payload.get('text'))
    row = InvoiceRemark(remark_ref=next_serial_reference('IRM'), invoice_id=invoice.id, text=text,
        actor_user_id=user.id, actor_name=user.username, source_kind='MANUAL')
    db.session.add(row); db.session.flush()
    remember_texts([(row, text)])
    record_history(invoice, user, 'REMARK_ADDED', {},
        {'remark_id': str(row.id), 'remark_reference': row.remark_ref, 'text': text, 'source_kind': 'MANUAL'})
    return invoice


def _owned(user, invoice, remark_id):
    from .operations_services import integer
    row = db.session.scalar(select(InvoiceRemark).where(InvoiceRemark.id == integer(remark_id, 'Remark ID'),
        InvoiceRemark.invoice_id == invoice.id).with_for_update().execution_options(populate_existing=True))
    if row is None or row.legacy or row.actor_user_id != user.id:
        raise PermissionError('Only the original author may edit or delete this invoice remark.')
    return row


def edit(user, invoice_id, remark_id, payload):
    from .operations_services import record_history, require_permission
    require_permission(user, 'remarks')
    text = clean_text(payload.get('text'))
    invoice = authorized_invoice(user, invoice_id, lock=True)
    row = _owned(user, invoice, remark_id)
    if row.removed_at is not None:
        raise InvoiceValidationError('This remark was deleted. Refresh Remarks before continuing.')
    expected = str(payload.get('expected_version') or '')
    if expected != str(row.edit_version):
        # A lost successful response may safely repeat the same edit.
        if row.text == text:
            return invoice
        raise InvoiceValidationError('This remark changed in another session. Refresh Remarks, then review your edit.')
    if row.text == text:
        return invoice
    previous = row.text
    remember_texts([(row, previous), (row, text)])
    modified = utcnow()
    record_history(invoice, user, 'REMARK_EDITED',
        {'remark_id': str(row.id), 'text': previous, 'edit_version': str(row.edit_version),
         'author_user_id': str(row.actor_user_id), 'author_name': row.actor_name, 'created_at': row.created_at},
        {'remark_id': str(row.id), 'text': text, 'edited_at': modified,
         'edited_by_user_id': str(user.id), 'edited_by_name': user.username, 'edit_version': str(row.edit_version + 1)})
    row.text = text; row.edited_at = modified; row.edited_by_user_id = user.id
    row.edited_by_name = user.username; row.edit_version += 1
    return invoice


def remove(user, invoice_id, remark_id, payload):
    from .operations_services import record_history, require_permission
    require_permission(user, 'remarks')
    invoice = authorized_invoice(user, invoice_id, lock=True)
    row = _owned(user, invoice, remark_id)
    if row.removed_at is not None:
        return invoice
    remember_texts([(row, row.text)])
    removed_at = utcnow()
    history = record_history(invoice, user, 'REMARK_REMOVED',
        {'remark_id': str(row.id), 'remark_reference': row.remark_ref, 'text': row.text,
         'author_user_id': str(row.actor_user_id), 'author_name': row.actor_name, 'created_at': row.created_at},
        {'remark_id': str(row.id), 'removed_by_user_id': str(user.id), 'removed_by_name': user.username, 'removed_at': removed_at})
    db.session.flush()
    row.removed_at = removed_at; row.removed_by_user_id = user.id
    row.removed_by_name = user.username; row.removal_history_id = history.id
    return invoice


def append_upload(user, entries, *, upload_reference, import_batch_id):
    """Caller owns invoice locks, authorized preview and the atomic upload commit.

    A batched indexed key read handles retries and other uploads; no per-line
    query or invoice workflow evaluation is introduced.
    """
    from .operations_services import record_history, require_permission
    require_permission(user, 'remarks')
    by_id = {}
    for invoice, texts in entries:
        record = by_id.setdefault(int(invoice.id), (invoice, {}))
        for value in texts:
            text = clean_text(value)
            record[1].setdefault(text_hash(text), text)
    seen = set()
    requested = [(identity, digest) for identity, (_invoice, texts) in by_id.items() for digest in texts]
    for batch in chunks(requested, 500):
        seen.update(db.session.execute(select(InvoiceRemarkTextKey.invoice_id, InvoiceRemarkTextKey.text_hash)
            .where(tuple_(InvoiceRemarkTextKey.invoice_id, InvoiceRemarkTextKey.text_hash).in_(batch))).all())
    new = [(invoice, fingerprint, value) for identity, (invoice, texts) in by_id.items()
           for fingerprint, value in texts.items() if (identity, fingerprint) not in seen]
    remark_refs = iter(reserve_serial_references('IRM', len(new)))
    history_refs = iter(reserve_serial_references('IHT', len(new)))
    count = 0
    for batch in chunks(new, 200):
        saved = []
        for invoice, fingerprint, text in batch:
            if invoice.is_deleted:
                raise InvoiceValidationError('Deleted invoices cannot receive uploaded remarks.')
            row = InvoiceRemark(remark_ref=next(remark_refs), invoice_id=invoice.id, text=text,
                actor_user_id=user.id, actor_name=user.username, source_kind='EXCEL', import_batch_id=import_batch_id)
            db.session.add(row); saved.append((invoice, row))
        db.session.flush()
        remember_texts([(row, row.text) for _, row in saved])
        for invoice, row in saved:
            record_history(invoice, user, 'REMARK_ADDED', {},
                {'remark_id': str(row.id), 'remark_reference': row.remark_ref, 'text': row.text,
                 'source_kind': 'EXCEL', 'upload_reference': upload_reference, 'import_batch_id': str(import_batch_id)},
                history_reference=next(history_refs))
        db.session.flush()
        for _, row in saved:
            db.session.expunge(row)
        count += len(saved)
    return count
