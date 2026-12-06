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
    'item_code', 'nupco_code', 'po_type', 'facility_name', 'sales_rep', 'invoice_date')
STATUSES = {'', 'new', 'updated', 'unchanged', 'duplicate', 'invalid', 'opening'}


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
        if key not in {'_plan', 'fingerprint', 'rows', 'errors', 'opening_requirements'}}
    metadata.update(actor=actor, scope=_scope_key(user),
        comparison_reference='IXP-' + identity[:12].upper(), file_name=filename,
        compared_at=datetime.now(timezone.utc).isoformat(),
        opening_requirement_count=len(opening), preview_token=confirmation_token or '')
    byte_count = 0
    source_ids = {}
    try:
        with _private(temporary / 'rows.jsonl') as rows, _private(temporary / 'index.jsonl') as index, \
                _private(temporary / 'errors.jsonl') as errors:
            for row in result['rows']:
                entry = dict(row)
                if errors_by_row.get(row['excel_row']):
                    source_ids[row['excel_row']] = row.get('operations_line_id')
                if errors_by_row.get(row['excel_row']):
                    entry['_errors_detail'] = errors_by_row[row['excel_row']]
                if row['excel_row'] in opening:
                    entry['_opening'] = opening[row['excel_row']]
                encoded = _dump(entry) + b'\n'
                key = 'invalid' if row.get('errors') else {
                    'new_invoice': 'new', 'new_line': 'new', 'update': 'updated',
                    'unchanged': 'unchanged', 'duplicate': 'duplicate',
                }.get(row.get('action_key'), 'invalid')
                search = ' '.join(str(row.get(field) or '') for field in SEARCH_FIELDS).casefold()
                item = _dump([rows.tell(), key, bool(entry.get('_opening')), search]) + b'\n'
                rows.write(encoded)
                index.write(item)
                byte_count += len(encoded) + len(item)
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


def preview_page(token, user, *, page=1, per_page=10, search='', status=''):
    folder, metadata = _snapshot(token, user)
    try:
        page, per_page = max(1, int(page)), max(1, min(100, int(per_page)))
    except (TypeError, ValueError) as exc:
        raise InvoiceValidationError('Choose a valid preview page and a page size from 1 to 100.') from exc
    query = str(search or '').strip().casefold()[:160]
    status = str(status or '').strip().lower()
    if status not in STATUSES:
        raise InvoiceValidationError('Choose a valid comparison result filter.')
    terms = query.split()
    offsets, matched, start = [], 0, (page - 1) * per_page
    try:
        with open(folder / 'index.jsonl', 'rb') as index:
            for entry in index:
                offset, key, has_opening, haystack = json.loads(entry)
                if ((status == 'opening' and not has_opening)
                        or (status and status != 'opening' and key != status)
                        or any(term not in haystack for term in terms)):
                    continue
                if start <= matched < start + per_page:
                    offsets.append(offset)
                matched += 1
        rows, requirements, page_errors = [], [], []
        with open(folder / 'rows.jsonl', 'rb') as handle:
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
    _authorize_lines(user, (row.get('operations_line_id') for row in rows))
    public = {key: value for key, value in metadata.items() if key not in {'actor', 'scope'}}
    public.update(rows=rows, errors=page_errors[:200], errors_truncated=len(page_errors) > 200,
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
