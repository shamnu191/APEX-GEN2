"""Bounded XLSX preview/confirmation tied to exact bytes and current actor.
No persistent staging file or second database. Canonical service owns writes.
"""

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key
import hashlib
import json
import secrets
from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from sqlalchemy import select, text
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import AuditEvent
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.upload_contracts import error_record
from .services import InvoiceValidationError


def _signer():
    return URLSafeTimedSerializer(business_signing_key(), salt='apex.invoice.xlsx.preview.v3')


def _options_digest(options):
    return hashlib.sha256(json.dumps(options or {}, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def bound_large_import():
    """One memory-heavy invoice import per business database at a time.

    This nonblocking resource guard is independent from financial authority locks.
    Other invoice, warehouse and reconciliation actions never acquire this key.
    PostgreSQL releases it on preview rollback, confirmation commit or disconnect.
    """
    key = int.from_bytes(hashlib.sha256(b'apex.healthcare.invoice.xlsx.resource.v1').digest()[:8], 'big', signed=True)
    acquired = db.session.scalar(text('SELECT pg_try_advisory_xact_lock(:key)'), {'key': key})
    if not acquired:
        raise InvoiceValidationError('Another invoice workbook is being validated or confirmed. Your file and choices are preserved. Try again when that upload finishes.')


def preview_token(data, actor_id, *, fingerprint, options):
    return _signer().dumps({'actor':int(actor_id), 'digest':hashlib.sha256(data).hexdigest(),
        'nonce':secrets.token_hex(16), 'state':fingerprint, 'options':_options_digest(options)})


def checked_preview(token, data, actor_id, *, options):
    try:
        claims=_signer().loads(str(token or ''), max_age=1800)
        if (claims.get('actor') != int(actor_id) or claims.get('digest') != hashlib.sha256(data).hexdigest()
                or not isinstance(claims.get('nonce'),str) or len(claims['nonce']) != 32
                or claims.get('options') != _options_digest(options)
                or not isinstance(claims.get('state'),str) or len(claims['state']) != 64):
            raise ValueError('mismatch')
        return claims
    except (BadSignature, SignatureExpired, ValueError, TypeError, AttributeError) as exc:
        raise InvoiceValidationError('The preview expired, changed or belongs to another account. Validate this workbook again.') from exc


def begin_idempotent_import(claims):
    # Transaction lock serializes the same confirmed upload, released on commit/rollback.
    lock_key=int.from_bytes(hashlib.sha256(('invoice-xlsx:'+claims['nonce']).encode()).digest()[:8], 'big', signed=True)
    db.session.execute(text('SELECT pg_advisory_xact_lock(:key)'), {'key':lock_key})
    prior=db.session.execute(select(AuditEvent).where(AuditEvent.reference==claims['nonce'],
        AuditEvent.actor_id==claims['actor'],AuditEvent.action=='INVOICE_XLSX_IMPORTED').limit(1)).scalar_one_or_none()
    if prior:
        metadata=prior.event_metadata or {}
        if metadata.get('digest') != claims['digest']:
            raise InvoiceValidationError('Upload confirmation identity conflicts with the recorded import.')
        return {'invoice_count':int(metadata.get('invoice_count',0)), 'line_count':int(metadata.get('line_count',0)),
            'summary':metadata.get('summary') or {}, 'invoice_ids':metadata.get('invoice_ids') or [],
            'upload_reference':metadata.get('upload_reference'), 'upload_id':str(metadata.get('upload_id') or prior.id),
            'invoice_classification':metadata.get('invoice_classification'), 'replayed':True}
    return None


def record_import(claims, invoice_count, line_count, **result):
    return add_audit_event(module='INVOICES',action='INVOICE_XLSX_IMPORTED',entity_type='InvoiceImport',
        reference=claims['nonce'],actor_id=claims['actor'],
        summary=f'{result.get("upload_reference", "Invoice upload")}: processed {invoice_count} invoice headers and {line_count} uploaded lines from {result.get("file_name", "validated XLSX")}.',
        metadata={'digest':claims['digest'],'state':claims['state'],'invoice_count':invoice_count,'line_count':line_count,
            **{key:result[key] for key in ('summary','invoice_ids','upload_reference','upload_id','file_name','invoice_classification') if key in result}})


def confirmation_outcome(token, actor_id):
    """Read the atomic receipt after an interrupted response, without retrying writes."""
    try:
        claims = _signer().loads(str(token or ''), max_age=86400)
        if (claims.get('actor') != int(actor_id) or not isinstance(claims.get('nonce'), str)
                or len(claims['nonce']) != 32 or len(claims.get('digest', '')) != 64):
            raise ValueError('mismatch')
    except (BadSignature, SignatureExpired, ValueError, TypeError, AttributeError) as exc:
        raise InvoiceValidationError('This confirmation identity expired or belongs to another account.') from exc
    event = db.session.scalar(select(AuditEvent).where(AuditEvent.reference == claims['nonce'],
        AuditEvent.actor_id == claims['actor'], AuditEvent.action == 'INVOICE_XLSX_IMPORTED').limit(1))
    if event is None:
        return {'committed': False, 'message': 'No completed import is recorded yet. If the original request is still running, wait before checking again. Retrying the same confirmation checks its recorded result safely.'}
    metadata = event.event_metadata or {}
    if metadata.get('digest') != claims['digest']:
        raise InvoiceValidationError('Upload confirmation identity conflicts with the recorded import.')
    return {'committed': True, **{key: metadata.get(key) for key in
        ('invoice_count', 'line_count', 'summary', 'upload_reference', 'upload_id', 'invoice_classification')},
        'message': 'The complete invoice import was committed successfully.'}


def public_preview(result, raw_rows, *, error_limit=200):
    errors=[]
    for err in result.get('errors') or []:
        idx=int(err.get('row') or 1)-1
        raw=raw_rows[idx] if 0 <= idx < len(raw_rows) else {}
        message=str(err.get('message') or err.get('reason') or '')
        field=err.get('column') or ('NUPCO Code' if 'NUPCO' in message or 'Item Master' in message else
              'Invoice Quantity' if 'Quantity' in message else 'Value' if 'Value' in message else
              'Payment' if 'Payment' in message else 'PO / Line / Header')
        value=raw.get('nupco_code') if field=='NUPCO Code' else raw.get('invoice_qty') if field=='Invoice Quantity' else ''
        errors.append(error_record(raw.get('excel_row',idx+2),field,value,message))
    rows=[]
    for result_row,raw in zip(result.get('rows') or [],raw_rows):
        entry=dict(result_row);entry['excel_row']=raw.get('excel_row',entry.get('row',0)+1)
        rows.append(entry)
    invalid=len({e['row'] for e in errors})
    return {'ok':bool(result.get('ok')), 'rows':rows[:100], 'errors':errors[:error_limit] if error_limit is not None else errors,
        'error_count':len(errors), 'invalid_rows':invalid, 'valid_rows':len(raw_rows)-invalid,
        'line_count':len(raw_rows),'invoice_count':result.get('invoice_count',0),
        'preview_truncated':len(rows)>100, 'errors_truncated':len(errors)>200,
        'message':'Ready to import all rows atomically.' if result.get('ok') else 'Correct every blocking error; nothing has been imported.'}


def public_validation_failure(exc):
    """Count all invalid rows accurately; cap only the browser display."""
    errors=exc.errors or []
    count=getattr(exc,'line_count',None)
    invalid=len({e.get('row') for e in errors if e.get('row') is not None})
    return {'ok':False,'error':str(exc),'errors':errors[:200],
        'error_count':len(errors),'errors_truncated':len(errors)>200,
        'line_count':count if count is not None else 0,
        'invalid_rows':invalid if count is not None else 0,
        'valid_rows':max(0,count-invalid) if count is not None else 0,
        'message':'Nothing has been imported. Correct every blocking error.'}
