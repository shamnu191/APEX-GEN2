"""Transactional invoice-level reference corrections using canonical identities."""
from __future__ import annotations

from sqlalchemy import delete, func, null, select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference, reserve_serial_references
from .models import (Invoice, InvoiceWorkflow, InvoicePayment, MarketplaceSubmission,
    InvoiceMarketplaceLink, InvoiceMarketplaceLine, InvoiceFinalSubmissionLink)
from .services import InvoiceValidationError
from . import reference_workflow as rules


def _authorized_shared(user, submission_id):
    from .register_queries import authorized_ids
    ids = list(db.session.scalars(select(InvoiceMarketplaceLink.invoice_id).where(InvoiceMarketplaceLink.submission_id == submission_id)))
    visible = set(db.session.scalars(authorized_ids(user).where(Invoice.id.in_(ids)))) if ids else set()
    if set(ids) != visible:
        raise PermissionError('The shared Marketplace submission includes invoices outside your authorized scope.')
    return ids


def _unlink_marketplace(user, invoice, link, reason):
    from . import operations_services as ops
    evidence = {'marketplace_link_id': str(link.id), 'marketplace_submission_id': str(link.submission_id),
        'line_links': [{'id': str(line.id), 'invoice_line_id': str(line.invoice_line_id), 'quantity': str(line.submitted_qty)}
            for line in db.session.scalars(select(InvoiceMarketplaceLine).where(InvoiceMarketplaceLine.link_id == link.id))]}
    db.session.execute(delete(InvoiceMarketplaceLine).where(InvoiceMarketplaceLine.link_id == link.id))
    db.session.delete(link); db.session.flush()
    ops.record_history(invoice, user, 'MARKETPLACE_REFERENCE_REMOVED', evidence,
        {'marketplace_link_id': None}, reason)


def _sync_marketplace(user, invoice, lines, workflow, row, merged, incoming, reason, *, action_fields=()):
    """Change only this invoice's links; share approval through the real master."""
    from . import operations_services as ops
    link = db.session.scalar(select(InvoiceMarketplaceLink).where(InvoiceMarketplaceLink.invoice_id == invoice.id))
    current = db.session.get(MarketplaceSubmission, link.submission_id) if link else None
    old = current
    affected = set()
    snapshots = {}
    def remember(submission):
        if submission is None or submission.id in snapshots:return
        ids = _authorized_shared(user, submission.id); affected.update(ids)
        snapshots[submission.id] = (submission.status, submission.manual_status, submission.approved_at, submission.external_reference)
    remember(current)
    reference = merged.get('marketplace_reference')
    selected = merged.get('marketplace_submission_id')
    if reference != row.get('marketplace_reference') and 'marketplace_submission_id' not in incoming:selected=None
    reference_changed = reference != row.get('marketplace_reference')
    if current and (not reference or reference_changed and len(_authorized_shared(user, current.id)) > 1):
        _unlink_marketplace(user, invoice, link, reason); link = None; current = None
    if not reference:
        if 'marketplace_status' in incoming and merged['marketplace_status'] is not None:
            raise InvoiceValidationError('Enter the Marketplace Reference before choosing its status.')
    else:
        submission_action = bool({'marketplace_reference', 'marketplace_status', 'marketplace_submission_id'}.intersection(action_fields))
        if invoice.gr_status != 'GR' and (current is None or submission_action):
            raise InvoiceValidationError('GR must be received before Marketplace submission.')
        po_ids = {line.operations_order_id for line in lines if line.effective_qty > 0}
        if None in po_ids or len(po_ids) != 1:
            raise InvoiceValidationError('Marketplace submission requires one canonical Sales PO; use authorized reconciliation for mixed PO sources.')
        po_id = next(iter(po_ids))
        if current is None:
            recorded_manual = row.get('marketplace_manual_status') if not reference_changed else None
            recorded_manual = recorded_manual if recorded_manual in rules.STATUS_CHOICES else 'SUBMITTED'
            created = False
            if selected:
                candidate = db.session.scalar(select(MarketplaceSubmission).where(MarketplaceSubmission.id == ops.integer(selected, 'Marketplace Submission ID'), MarketplaceSubmission.operations_order_id == po_id).with_for_update())
                if candidate is None or candidate.external_reference != reference:
                    raise InvoiceValidationError('Choose the canonical Marketplace submission matching this PO and reference.')
                current = candidate
            else:
                matches = list(db.session.scalars(select(MarketplaceSubmission).where(MarketplaceSubmission.operations_order_id == po_id, MarketplaceSubmission.external_reference == reference).with_for_update()))
                if len(matches) > 1:raise InvoiceValidationError('Select the unambiguous canonical Marketplace Submission ID.')
                if matches:current = matches[0]
                else:
                    slots = set(db.session.scalars(select(MarketplaceSubmission.slot).where(MarketplaceSubmission.operations_order_id == po_id)))
                    if len(slots) >= 4:raise InvoiceValidationError('This PO already has four distinct Marketplace submissions; join an eligible existing submission.')
                    current = MarketplaceSubmission(submission_ref=next_serial_reference('MPS'), operations_order_id=po_id,
                        slot=next(slot for slot in range(1, 5) if slot not in slots), external_reference=reference,
                        status=recorded_manual, manual_status=recorded_manual,
                        # Binding an existing imported document does not make
                        # an unknown original submission date become today.
                        submitted_at=workflow.marketplace_added_at if workflow.marketplace_added_at is not None
                            else null() if row.get('marketplace_reference') and not reference_changed else utcnow(),
                        created_by_user_id=user.id, updated_by_user_id=user.id)
                    db.session.add(current); db.session.flush()
                    created = True
            if (not created and recorded_manual in ('APPROVED', 'REJECTED')
                    and recorded_manual != current.manual_status and 'marketplace_status' not in incoming):
                raise InvoiceValidationError('The recorded Marketplace approval decision conflicts with the shared submission. Reconcile the decisions before linking it.')
            remember(current)
            link = InvoiceMarketplaceLink(link_ref=next_serial_reference('MPI'), submission_id=current.id, invoice_id=invoice.id, created_by_user_id=user.id)
            db.session.add(link); db.session.flush(); affected.add(invoice.id)
            ops.record_history(invoice, user, 'MARKETPLACE_LINKED',
                {'reference': row.get('marketplace_reference'), 'manual_status': row.get('marketplace_manual_status')}, {'marketplace_link_id': str(link.id),
                'marketplace_submission_id': str(current.id), 'marketplace_reference': reference}, reason)
        elif selected and int(selected) != current.id:
            raise InvoiceValidationError('Remove the previous eligible Marketplace reference before changing its canonical submission.')
        if current.external_reference != reference:
            before_reference = current.external_reference
            current.external_reference = reference; current.manual_status = 'SUBMITTED'; current.approved_at = None
            ops.record_history(invoice, user, 'MARKETPLACE_REFERENCE_CORRECTED', {'reference': before_reference}, {'reference': reference, 'submission_id': str(current.id)}, reason)
        existing_ids = set(db.session.scalars(select(InvoiceMarketplaceLine.invoice_line_id).where(InvoiceMarketplaceLine.link_id == link.id)))
        missing = [line for line in lines if line.effective_qty > 0 and line.id not in existing_ids]
        refs = iter(reserve_serial_references('MPL', len(missing)))
        for line in missing:db.session.add(InvoiceMarketplaceLine(link_line_ref=next(refs), link_id=link.id, invoice_line_id=line.id, submitted_qty=line.effective_qty))
        if 'marketplace_status' in incoming:
            current.manual_status = merged['marketplace_status']
        workflow.marketplace_reference = None
    db.session.flush()
    for submission in {s.id: s for s in (old, current) if s is not None}.values():
        ids = _authorized_shared(user, submission.id); affected.update(ids)
        evidence = bool(db.session.scalar(select(InvoiceWorkflow.id).join(InvoiceMarketplaceLink, InvoiceMarketplaceLink.invoice_id == InvoiceWorkflow.invoice_id)
            .where(InvoiceMarketplaceLink.submission_id == submission.id, func.nullif(func.btrim(InvoiceWorkflow.nupco_gr_number), '').is_not(None)).limit(1)))
        previous = snapshots.get(submission.id, ('SUBMITTED', 'SUBMITTED', None, submission.external_reference))
        if current is submission and 'marketplace_status' in incoming and evidence and (merged['marketplace_status']=='REJECTED' or previous[0]=='APPROVED' and merged['marketplace_status']=='SUBMITTED'):
            raise InvoiceValidationError('Clear dependent NUPCO GR references on the shared submission before downgrading its approval.')
        effective = 'REJECTED' if submission.manual_status == 'REJECTED' else 'APPROVED' if submission.manual_status == 'APPROVED' or evidence else 'SUBMITTED'
        if effective == 'REJECTED' and evidence:raise InvoiceValidationError('A shared Marketplace submission with downstream GR evidence cannot be rejected.')
        submission.status = effective; submission.updated_by_user_id = user.id
        if effective == 'APPROVED' and previous[0] != 'APPROVED':submission.approved_at = utcnow()
        elif effective != 'APPROVED':submission.approved_at = None
        after = (effective, submission.manual_status, submission.approved_at, submission.external_reference)
        if previous != after:
            invoices = list(db.session.scalars(select(Invoice).where(Invoice.id.in_(ids)).order_by(Invoice.id).with_for_update()))
            for other in invoices:
                ops.record_history(other, user, 'MARKETPLACE_APPROVAL_CHANGED',
                    {'field': 'marketplace_status', 'status': previous[0], 'manual_status': previous[1], 'approved_at': previous[2], 'reference': previous[3]},
                    {'field': 'marketplace_status', 'status': effective, 'manual_status': submission.manual_status,
                     'approved_at': submission.approved_at, 'reference': submission.external_reference,
                     'mode': 'MANUAL' if 'marketplace_status' in incoming else 'AUTOMATIC', 'submission_id': str(submission.id)}, reason)
                if other.id != invoice.id:
                    other.workflow_version += 1; other.updated_by_user_id = user.id
    db.session.flush()
    return current.id if current is not None else None


def apply_manual_update(user, invoice, lines, row, values, *, reason=None):
    from . import operations_services as ops
    if not isinstance(values, dict):raise InvoiceValidationError('Submit valid invoice workflow values.')
    if invoice.status == 'CANCELLED' or row['total_qty'] <= 0:raise InvoiceValidationError('Fully cancelled invoices are read-only.')
    if row.get('financial_review'):raise InvoiceValidationError('Review the issued financial snapshot before changing invoice follow-up.')
    if row.get('operation_type') == 'review':raise InvoiceValidationError('Review the actual invoice operation type first.')
    historical = bool(row.get('historical_document_import'))
    if row.get('reference_conflict') and (not reason or not ops.permissions(user)['reconcile']):
        raise InvoiceValidationError('Correcting existing conflicting reference evidence requires reconciliation permission and a reason.')
    workflow = ops.ensure_workflow(invoice, user)
    before = ops._references(row, workflow)
    before['marketplace_submission_id'] = str(row['marketplace_submission_id']) if row.get('marketplace_submission_id') else None
    families = rules.families_for(row); definitions = rules.stage_definitions(row)
    allowed = {'payment_status', 'payment_date', 'payment_reference'}
    for stage in definitions:allowed.update((stage['reference_key'], stage['status_key']))
    if 'asn' in families:allowed.update(('asn_delivery_date', 'asn_booking_id', 'nupco_gr_number', 'gr_number'))
    if 'marketplace' in families:allowed.update(('marketplace_submission_id', 'final_submission_id'))
    if 'hospital' in families:allowed.add('hospital_approval_reference')
    if 'gr_status' in values:
        if values['gr_status'] != row['gr_status']:raise InvoiceValidationError('Update GR/POD in the existing top invoice area.')
        values = {k:v for k,v in values.items() if k != 'gr_status'}
    unsupported = set(values) - allowed
    if unsupported:raise InvoiceValidationError('Unsupported reference fields for this invoice: ' + ', '.join(sorted(unsupported)))
    incoming = dict(values); merged = dict(before)
    status_keys = {stage['status_key'] for stage in definitions}
    for key, value in incoming.items():
        if key in status_keys:
            normalized = str(value or '').strip().upper()
            if normalized and normalized not in rules.STATUS_CHOICES:raise InvoiceValidationError('Reference status must be Submitted, Approved or Rejected.')
            normalized = normalized or None
        elif key == 'payment_status':
            normalized = {'YES':'PAID', 'NO':'PENDING'}.get(str(value or '').strip().upper(), str(value or '').strip().upper())
            if normalized not in ('PENDING', 'PARTIAL', 'PAID'):raise InvoiceValidationError('Choose a valid payment status.')
        elif key in ('asn_delivery_date', 'payment_date'):normalized = ops._iso(ops._parse_date(value, key.replace('_', ' ').title()))
        elif key in ('asn_booking_id', 'marketplace_submission_id', 'final_submission_id'):
            normalized = None if ops._blank(value) else str(ops.integer(value, key.replace('_', ' ').title()))
        else:normalized = ops.text_value(value, key.replace('_', ' ').title(), max(160, len(str(before.get(key) or ''))))
        merged[key] = normalized
    if 'gr_number' in incoming or 'nupco_gr_number' in incoming:
        if all(k in incoming for k in ('gr_number','nupco_gr_number')) and merged['gr_number'] != merged['nupco_gr_number']:
            raise InvoiceValidationError('NUPCO GR must have one invoice-level value.')
        gr = merged.get('nupco_gr_number') if 'nupco_gr_number' in incoming else merged.get('gr_number')
        merged['gr_number'] = merged['nupco_gr_number'] = gr
        incoming['gr_number'] = incoming['nupco_gr_number'] = gr
    if 'asn_number' in incoming and not merged.get('asn_number'):
        merged['asn_delivery_date'] = None; merged['asn_booking_id'] = None
        incoming.update(asn_delivery_date=None, asn_booking_id=None)
    elif any(key in incoming and merged.get(key) != before.get(key) for key in ('asn_number','asn_delivery_date')) and 'asn_booking_id' not in incoming:
        # The invoice-specific reference can be corrected without changing an
        # actual Operations ASN or automatically restoring its delivery date.
        merged['asn_booking_id'] = None; incoming['asn_booking_id'] = None
    if 'asn_booking_id' in incoming and merged.get('asn_booking_id'):
        from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
        from ..operations.models import OperationsBooking, OperationsOrderLine
        from .models import InvoiceLine
        selected_id = int(merged['asn_booking_id'])
        rows = db.session.execute(select(ASNBooking.asn_number,OperationsBooking.delivery_date)
            .join(OperationsBooking,OperationsBooking.booking_header_id == ASNBooking.id)
            .join(OperationsOrderLine,OperationsOrderLine.id == OperationsBooking.operations_entry_id)
            .join(InvoiceLine, (InvoiceLine.operations_order_line_id == OperationsBooking.operations_entry_id)
                  & (InvoiceLine.item_id == OperationsBooking.item_id)
                  & (InvoiceLine.operations_order_id == OperationsOrderLine.operations_order_id))
            .where(ASNBooking.id == selected_id,InvoiceLine.invoice_id == invoice.id,InvoiceLine.effective_qty>0)
            .with_for_update(read=True,of=(ASNBooking,OperationsBooking))).all()
        if not rows or len(set(rows)) != 1:
            raise InvoiceValidationError('Choose the ASN Booking for the exact invoice line and item.')
        number, scheduled = rows[0]
        if ('asn_number' in incoming and merged.get('asn_number') and merged['asn_number'] != number
                or 'asn_delivery_date' in incoming and merged.get('asn_delivery_date')
                and merged['asn_delivery_date'] != ops._iso(scheduled)):
            raise InvoiceValidationError('The linked ASN number or delivery date changed. Review it again.')
        incoming.update(asn_number=number,asn_delivery_date=ops._iso(scheduled))
        merged.update(asn_number=number,asn_delivery_date=ops._iso(scheduled))
    # A blank control on an existing reference is not an independent decision.
    # Ignore it; new references still acquire Submitted below. This also avoids
    # converting a displayed downstream approval into a permanent manual one.
    for stage in definitions:
        status, ref = stage['status_key'], stage['reference_key']
        if status in incoming and merged.get(status) is None and merged.get(ref):
            incoming.pop(status)
            merged[status] = before.get(status) if merged.get(ref) == before.get(ref) else 'SUBMITTED'
            merged[status] = merged[status] or 'SUBMITTED'
    paid_evidence = bool(row.get('paid') or before.get('payment_status') in ('PAID','PARTIAL') or db.session.scalar(select(InvoicePayment.id)
        .where(InvoicePayment.invoice_id == invoice.id, InvoicePayment.status.in_(('PAID','PARTIAL'))).limit(1)))
    old_payment = before.get('payment_status') or 'PENDING'; new_payment = merged.get('payment_status') or old_payment
    if old_payment == 'PAID' and new_payment != 'PAID' or old_payment == 'PARTIAL' and new_payment == 'PENDING':
        raise InvoiceValidationError('Received payment history cannot be erased through status updates; use authorized financial correction.')
    changed = {key: merged.get(key) for key in incoming if (merged.get(key) or None) != (before.get(key) or None)}
    # A deliberate Approved choice retains independent evidence even if its
    # displayed status was already derived Approved. The UI sends dirty choices.
    for stage in definitions:
        key = stage['status_key']
        stored = row.get('marketplace_manual_status') if stage['key']=='marketplace' else row.get(key)
        stored = ('SUBMITTED' if stored in (None,'PENDING') else stored) if merged.get(stage['reference_key']) else None
        if key in incoming and merged[key] != stored:changed[key] = merged[key]
    # ASN dates belong only to the effective ASN family. Validate an actual
    # ASN action or its shared downstream progression, not an unrelated saved
    # legacy date while the user updates the independent RGR portion.
    if rules.asn_delivery_date_requires_number({**dict(row), **merged}, changed):
        raise InvoiceValidationError('ASN Delivery Date requires an ASN Number.')
    for key, new in changed.items():
        ops.require_permission(user, 'payment' if key.startswith('payment') else 'workflow')
        old = before.get(key)
        if old and key not in status_keys and key not in ('payment_status','asn_booking_id','marketplace_submission_id','final_submission_id'):
            if not reason:raise InvoiceValidationError('Provide a reason before correcting ' + key.replace('_',' ').title() + '.')
    for stage in definitions:
        ref, status = stage['reference_key'], stage['status_key']
        dependent = [field for field in stage['dependent_fields'] if (paid_evidence if field == 'payment_status' else bool(merged.get(field)))]
        altering = ref in changed and bool(before.get(ref))
        if stage['key']=='asn':altering = altering or ('asn_delivery_date' in changed and bool(before.get('asn_delivery_date')))
        if altering and dependent:
            raise InvoiceValidationError('Clear subsequent dependent references before editing or removing ' + stage['label'] + ('. Recorded payment requires financial correction.' if paid_evidence else '.'))
        if status in incoming and dependent and (merged[status]=='REJECTED' or before.get(status)=='APPROVED' and merged[status]=='SUBMITTED'):
            raise InvoiceValidationError('Clear dependent references before rejecting or resubmitting ' + stage['label'] + '.')
        if not merged.get(ref):
            if status in incoming and merged[status] is not None:raise InvoiceValidationError('Enter ' + stage['label'] + ' before choosing its status.')
            merged[status] = None
        elif merged.get(status) is None:
            merged[status] = 'SUBMITTED'
        if merged.get(ref) and (ref in changed or status in changed):
            prerequisite = rules.stage_prerequisite_reason(row, merged, stage)
            if prerequisite:raise InvoiceValidationError(stage['label'] + ': ' + prerequisite)
    if new_payment in ('PAID','PARTIAL'):
        if new_payment != old_payment:
            prerequisite = rules.payment_prerequisite_reason({**dict(row), **merged})
            if prerequisite:raise InvoiceValidationError(prerequisite)
        if new_payment != old_payment and not merged.get('payment_date'):
            merged['payment_date'] = business_today().isoformat(); incoming['payment_date'] = merged['payment_date']; changed['payment_date'] = merged['payment_date']
        if paid_evidence and 'payment_date' in changed and not merged.get('payment_date'):
            raise InvoiceValidationError('Recorded payment dates cannot be erased through reference corrections.')
        if 'payment_date' in changed and before.get('payment_date'):ops.require_permission(user,'reconcile')
    elif merged.get('payment_date') and {'payment_date', 'payment_status'}.intersection(changed):
        raise InvoiceValidationError('Payment Date requires actual received payment.')
    if not changed:raise InvoiceValidationError('No status changes to save.')
    before_dates = {key: getattr(workflow, date_key) for key, (_,date_key) in ops.REFERENCE_DATE_FIELDS.items()}
    before_hospital_metadata = {'approval_reference': workflow.hospital_approval_reference,
        'approval_added_at': ops._iso(workflow.hospital_approval_added_at)}
    for key, (owner, date_key) in ops.REFERENCE_DATE_FIELDS.items():
        if key not in incoming:continue
        target = invoice if owner == 'invoice' else workflow
        old = before.get(key) if key == 'marketplace_reference' else getattr(target, key); new = merged.get(key)
        if old == new:continue
        setattr(target, key, new)
        # Added Date refers to the current active reference, not the removed one.
        setattr(workflow, date_key, utcnow() if new else None)
    if 'asn_delivery_date' in incoming:workflow.asn_delivery_date = ops._parse_date(merged.get('asn_delivery_date'),'ASN Delivery Date')
    if 'asn_booking_id' in incoming:
        workflow.asn_booking_id = int(merged['asn_booking_id']) if merged.get('asn_booking_id') else None
        if workflow.asn_sources and {'asn_booking_id','asn_delivery_date','asn_number'}.intersection(changed):
            # Keep an intentional manual correction, including a cleared
            # field, even when a physical link supplies a different value.
            if workflow.asn_booking_id:
                workflow.asn_sources = dict(workflow.asn_sources, origin='explicit', manual=False, manual_date=False)
            elif workflow.asn_sources.get('origin')=='explicit' and len(workflow.asn_sources.get('entries',[]))==1:
                workflow.asn_sources = None
            else:
                workflow.asn_sources = dict(workflow.asn_sources,
                    manual='asn_number' in changed or bool(workflow.asn_sources.get('manual')),
                    manual_date='asn_delivery_date' in changed or bool(workflow.asn_sources.get('manual_date')))
    for stage in definitions:
        key = stage['status_key']; stage_key = stage['key']; ref = stage['reference_key']
        if stage_key == 'marketplace':continue
        target_key = key
        if key in incoming or ref in changed:
            chosen = merged[key] if key in incoming else 'SUBMITTED' if ref in changed else getattr(workflow,target_key)
            if not merged.get(ref):chosen = None
            if stage_key == 'hospital':chosen = 'PENDING' if chosen in (None,'SUBMITTED') else chosen
            setattr(workflow, target_key, chosen)
    if 'hospital' in families:
        workflow.hospital_portal_status = 'UPLOADED' if workflow.hospital_portal_reference else 'PENDING'
        if 'hospital_approval_reference' in changed:workflow.hospital_approval_reference = merged.get('hospital_approval_reference')
        if not workflow.hospital_portal_reference:
            workflow.hospital_approval_added_at = None
            workflow.hospital_approval_reference = None
        elif 'hospital_approval_status' in changed:workflow.hospital_approval_added_at = utcnow() if workflow.hospital_approval_status != 'PENDING' else None
    marketplace_action = 'marketplace' in families and (
        bool({'marketplace_reference', 'marketplace_status', 'marketplace_submission_id'}.intersection(changed))
        or any(key in changed and merged.get(key) for key in ('gr_number', 'nupco_gr_number', 'nupco_invoice_number', 'final_submission_id'))
        or bool(row.get('marketplace_submission_id') and {'gr_number', 'nupco_gr_number'}.intersection(changed)))
    canonical_marketplace_id = None
    if marketplace_action:
        canonical_marketplace_id = _sync_marketplace(user,invoice,lines,workflow,row,merged,incoming,reason,action_fields=changed)
    if 'nupco_invoice_number' in changed:
        final_link = db.session.scalar(select(InvoiceFinalSubmissionLink).where(InvoiceFinalSubmissionLink.invoice_id==invoice.id))
        if final_link:
            ops.record_history(invoice,user,'FINAL_SUBMISSION_UNLINKED',{'link_id':str(final_link.id),'submission_id':str(final_link.final_submission_id),'reference':before.get('nupco_invoice_number')},{'reference':merged.get('nupco_invoice_number')},reason)
            db.session.delete(final_link)
        invoice.sus_number=workflow.nupco_invoice_number
    db.session.flush()
    if ('marketplace' in families and workflow.nupco_invoice_number
            and {'nupco_invoice_number', 'final_submission_id'}.intersection(changed)):
        ops._final_submission(user,invoice,lines,workflow,merged,reason)
    if 'payment_reference' in incoming:workflow.payment_reference=merged.get('payment_reference')
    if new_payment != old_payment:
        workflow.payment_status=new_payment; invoice.paid=new_payment=='PAID'
        if new_payment in ('PARTIAL','PAID'):
            workflow.payment_added_at=workflow.payment_added_at or utcnow()
            invoice.payment_date=ops._parse_date(merged.get('payment_date'),'Payment Date')
            db.session.add(InvoicePayment(payment_ref=next_serial_reference('IPY'),invoice_id=invoice.id,status=new_payment,previous_status=old_payment,
                payment_date=invoice.payment_date,external_reference=workflow.payment_reference,actor_user_id=user.id,actor_name=user.username,reason=reason))
    elif 'payment_date' in changed:invoice.payment_date=ops._parse_date(merged.get('payment_date'),'Payment Date')
    db.session.flush()
    if historical:
        from . import historical_upload
        legacy_changes={key:value for key,value in changed.items() if key in historical_upload.FIELDS}
        if legacy_changes or canonical_marketplace_id:
            historical_upload.record_manual_update(invoice,workflow,user,before,legacy_changes,reason=reason,
                canonical_marketplace_submission_id=canonical_marketplace_id)
    after_row=ops.register_row(user,invoice.id,include_delivery=False);after=ops._references(after_row,workflow)
    before_conflicts = {message for condition, message in rules.conflict_rules(dict(row)) if condition}
    new_conflicts = [message for condition, message in rules.conflict_rules(dict(after_row))
                    if condition and message not in before_conflicts]
    if new_conflicts:raise InvoiceValidationError(' '.join(new_conflicts))
    before_stages={stage['status_key']:stage for stage in rules.stage_metadata(row,before,{})}
    after_stages={stage['status_key']:stage for stage in rules.stage_metadata(after_row,after,{})}
    for key,value in changed.items():
        stage_key=next((stage['status_key'] for stage in definitions if key in (stage['reference_key'],stage['status_key'])),key)
        old_stage=before_stages.get(stage_key,{})
        new_stage=after_stages.get(stage_key,{})
        ops.record_history(invoice,user,'REFERENCE_STATUS_CHANGED' if key in status_keys else 'REFERENCE_REMOVED' if not value else 'REFERENCE_ADDED' if not before.get(key) else 'REFERENCE_CORRECTED',
            {'field':key,'value':before.get(key),'status':before.get(next((s['status_key'] for s in definitions if s['reference_key']==key),key)), 'added_at':before_dates.get(key),'approval_source':old_stage.get('approval_source'),'manual_status':old_stage.get('manual_status'),
                **({'associated_metadata':before_hospital_metadata} if key=='hospital_portal_reference' else {})},
            {'field':key,'value':after.get(key,merged.get(key)),'status':after.get(next((s['status_key'] for s in definitions if s['reference_key']==key),key)), 'mode':'MANUAL','approval_source':new_stage.get('approval_source'),'manual_status':new_stage.get('manual_status')},reason)
    for stage in definitions:
        key=stage['status_key']
        # The reference's own add/remove audit already includes its status.
        # Separate automatic events describe only genuinely dependent stages.
        if key not in incoming and stage['reference_key'] not in changed and before.get(key) != after.get(key):
            ops.record_history(invoice,user,'REFERENCE_AUTO_APPROVED' if after.get(key)=='APPROVED' else 'REFERENCE_APPROVAL_RECALCULATED',
                {'field':stage['reference_key'],'reference':before.get(stage['reference_key']),'status':before.get(key),'approval_source':before_stages.get(key,{}).get('approval_source')},
                {'field':stage['reference_key'],'reference':after.get(stage['reference_key']),'status':after.get(key),'mode':'AUTOMATIC','evidence':stage['automatic_from'],'approval_source':after_stages.get(key,{}).get('approval_source')},reason)
    ops._advance(invoice,workflow,user,row['workflow_status'])
    return invoice
