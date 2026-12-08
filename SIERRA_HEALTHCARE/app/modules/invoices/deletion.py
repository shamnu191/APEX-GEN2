"""Invoice number release guards and retained deletion audit.

Deletion follows the existing full-cancellation service; it never changes stock,
payment evidence, old connections or the original invoice business reference.
"""
from decimal import Decimal
import re

from sqlalchemy import or_, select

from SIERRA_HEALTHCARE.app.core.references import next_serial_reference, reserve_serial_references
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from .models import InvoiceCancellation, InvoiceFinalSubmissionLink, InvoiceMarketplaceLink, InvoicePayment
from .services import InvoiceValidationError


def confirmation_key(payload):
    token=payload.get('idempotency_key')
    if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',token):
        raise InvoiceValidationError('A valid deletion confirmation token is required. Reopen the confirmation dialog.')
    return token


def processing_reason(invoice,workflow,*,paid_evidence=False,marketplace_link=False,final_link=False):
    """An acknowledgement cannot turn unresolved financial history into release."""
    if invoice.is_deleted:return 'This invoice is already Deleted and remains read-only.'
    if invoice.external_reconciliation_required:
        return 'Complete the outstanding authorized financial or external reconciliation before releasing this Invoice Number. A cancellation acknowledgement does not complete it.'
    if invoice.paid or invoice.payment_date or paid_evidence or (workflow and workflow.payment_status in ('PAID','PARTIAL')):
        return 'This invoice has received or partial payment evidence. Its Invoice Number cannot be released through deletion; retain the invoice for the applicable financial correction.'
    if marketplace_link or final_link or invoice.gr_number or invoice.sus_number or (workflow and any((
            workflow.proforma_number,workflow.rgr_number,workflow.nupco_gr_number,workflow.nupco_invoice_number,
            workflow.marketplace_reference,workflow.hospital_portal_reference,
            workflow.hospital_portal_status=='UPLOADED',workflow.hospital_approval_status!='PENDING'))):
        return 'This invoice has active external submission or approval evidence. Complete the authorized reference or external correction before cancelling and releasing its Invoice Number.'
    return ''


def needs_reconciliation_permission(invoice,workflow):
    return bool(invoice.gr_status!='NO' or invoice.receipt or invoice.asn_number or (workflow and (
        workflow.asn_booking_id or workflow.asn_delivery_date)))


def assert_release_allowed(user,invoice,workflow):
    from .operations_services import require_permission
    require_permission(user,'delete')
    evidence=db.session.execute(select(
        select(InvoicePayment.id).where(InvoicePayment.invoice_id==invoice.id,
            or_(InvoicePayment.status.in_(('PAID','PARTIAL')),InvoicePayment.amount>0)).exists().label('paid'),
        select(InvoiceMarketplaceLink.id).where(InvoiceMarketplaceLink.invoice_id==invoice.id).exists().label('marketplace'),
        select(InvoiceFinalSubmissionLink.id).where(InvoiceFinalSubmissionLink.invoice_id==invoice.id).exists().label('final'))).mappings().one()
    reason=processing_reason(invoice,workflow,paid_evidence=evidence['paid'],marketplace_link=evidence['marketplace'],final_link=evidence['final'])
    if reason:raise InvoiceValidationError(reason)
    if needs_reconciliation_permission(invoice,workflow):require_permission(user,'reconcile')


def mark_deleted(invoice,lines,workflow,user,*,reason,token,cancellation,previous_status,previous_quantity,previous_value):
    """Called only with locked, fully cancelled and validated invoice records."""
    from .operations_services import record_history
    if invoice.is_deleted:raise InvoiceValidationError('This invoice has already been marked Deleted.')
    if invoice.status!='CANCELLED' or any(line.effective_qty for line in lines):
        raise InvoiceValidationError('Only a fully cancelled invoice may release its Invoice Number.')
    # Reference allocation executes SQL and can autoflush the session. Allocate
    # it before changing the invoice so the audit constraint never sees a
    # partially populated deletion record.
    deletion_reference=next_serial_reference('IDL')
    invoice.is_deleted=True;invoice.deleted_at=utcnow();invoice.deleted_by_user_id=user.id
    invoice.deleted_by_name=user.username;invoice.deletion_reason=reason
    invoice.deletion_reference=deletion_reference;invoice.deletion_request_key=token
    audit_references=iter(reserve_serial_references('IHT',2))
    cancellation_values={'cancellation_id':str(cancellation.id) if cancellation else None,
        'cancellation_reference':cancellation.cancellation_ref if cancellation else None}
    original={'invoice_id':str(invoice.id),'invoice_number':invoice.invoice_number,
        'invoice_number_norm':invoice.invoice_number_norm,'record_status':previous_status,
        'effective_qty':str(previous_quantity),'effective_value':previous_value}
    retained={'invoice_id':str(invoice.id),'invoice_number':invoice.invoice_number,'record_status':'DELETED',
        'effective_qty':'0','effective_value':Decimal('0.000'),'deletion_reference':invoice.deletion_reference,
        'deleted_at':invoice.deleted_at,'deleted_by_user_id':str(user.id),'deleted_by_name':user.username,
        'number_released':True,'external_reconciliation_required':invoice.external_reconciliation_required,
        'document_reconciliation_permission_required':needs_reconciliation_permission(invoice,workflow),
        **cancellation_values}
    event=record_history(invoice,user,'INVOICE_DELETED',original,retained,reason,history_reference=next(audit_references))
    db.session.flush()
    record_history(invoice,user,'INVOICE_NUMBER_RELEASED',
        {'invoice_id':str(invoice.id),'invoice_number':invoice.invoice_number,'number_reserved':True},
        {'invoice_id':str(invoice.id),'invoice_number':invoice.invoice_number,'number_reserved':False,
         'deletion_event_id':str(event.id),'deletion_reference':invoice.deletion_reference,
         'new_invoice_requires_new_id':True},reason,history_reference=next(audit_references))


def delete_cancelled(user,invoice_id,payload):
    from .operations_services import (_advance,_load_invoice,_require_version,ensure_workflow,
        register_row,require_permission,text_value)
    require_permission(user,'delete');_require_version(payload)
    if set(payload)-{'expected_version','reason','idempotency_key'}:
        raise InvoiceValidationError('The deletion includes unsupported fields.')
    reason=text_value(payload.get('reason'),'Deletion reason',4000)
    if not reason:raise InvoiceValidationError('A non-empty deletion reason is required.')
    token=confirmation_key(payload)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.reconciliation import (
        lock_invoice_cancellation_sources,assert_invoice_cancellation_sources)
    from .booking_locks import lock_invoice_booking_sources,lock_private_booking_source_rows,assert_invoice_booking_sources
    transfers=lock_invoice_cancellation_sources(user,invoice_id)
    sources=lock_invoice_booking_sources([invoice_id])
    invoice,lines=_load_invoice(user,invoice_id,lock=True,allow_deleted=True)
    lock_private_booking_source_rows(sources);assert_invoice_booking_sources([invoice_id],sources)
    invoice._deletion_replayed=False
    if invoice.is_deleted:
        if invoice.deletion_request_key==token and invoice.deletion_reason==reason:
            invoice._deletion_replayed=True;return invoice
        raise InvoiceValidationError('This invoice has already been marked Deleted and its number has already been released.')
    if payload['expected_version']!=invoice.workflow_version:
        raise InvoiceValidationError('This invoice changed in another session. Refresh its preview before confirming deletion.')
    if db.session.scalar(select(InvoiceCancellation.id).where(InvoiceCancellation.invoice_id==invoice_id,
            InvoiceCancellation.idempotency_key==token).limit(1)) is not None:
        raise InvoiceValidationError('This confirmation token already belongs to a cancellation. Reopen Delete Invoice for a new confirmation.')
    if invoice.status!='CANCELLED' or any(line.effective_qty for line in lines):
        raise InvoiceValidationError('Use Cancel & Delete Invoice to fully cancel the remaining invoice quantities first.')
    workflow=ensure_workflow(invoice,user);assert_release_allowed(user,invoice,workflow)
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_coverage_by_line_ids
    coverage=invoice_coverage_by_line_ids([int(line.id) for line in lines])
    if any(coverage.values()):
        raise InvoiceValidationError('Recorded delivery coverage must be returned or corrected through the authorized connection workflow before this Invoice Number can be released.')
    assert_invoice_cancellation_sources(user,invoice_id,transfers)
    previous=register_row(user,invoice_id,include_delivery=False)['workflow_status']
    cancellation=db.session.scalar(select(InvoiceCancellation).where(InvoiceCancellation.invoice_id==invoice_id,
        InvoiceCancellation.mode=='FULL').order_by(InvoiceCancellation.id.desc()).limit(1))
    mark_deleted(invoice,lines,workflow,user,reason=reason,token=token,cancellation=cancellation,
        previous_status='CANCELLED',previous_quantity=0,previous_value=Decimal('0.000'))
    _advance(invoice,workflow,user,previous)
    return invoice
