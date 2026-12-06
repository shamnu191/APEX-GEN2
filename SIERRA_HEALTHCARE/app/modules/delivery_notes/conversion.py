"""Convert reviewed physical deliveries through the authoritative invoice service.

This module never posts stock and does not implement finance calculation. The
delivery ledger validates exact sources/coverage and returns trusted commitment
credits; the existing manual invoice service owns quantities, prices and totals.
"""
from uuid import uuid5,NAMESPACE_URL
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize,begin_action
from SIERRA_HEALTHCARE.app.modules.invoices import manual
from SIERRA_HEALTHCARE.app.modules.invoices.models import InvoiceLine
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
from .services import authorize_notes,DeliveryNoteError,load_note


def _parts(payload):
    if not isinstance(payload,dict) or not isinstance(payload.get('invoice'),dict) or not isinstance(payload.get('reconciliation'),dict):
        raise DeliveryNoteError('Provide the invoice and delivered quantities to reconcile.')
    invoice = payload['invoice']; reconciliation = payload['reconciliation']
    # Neither browser values nor an old draft can supply commitment credits.
    if any(key in payload or key in invoice or key in reconciliation for key in ('note_credits','booking_credits','credit_override','booking_header_id','source_booking_header_id')):
        raise DeliveryNoteError('Delivery commitment credits are calculated from authorized saved records.')
    return dict(invoice),dict(reconciliation)


def _prepare(user,payload,lock=False):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import prepare_reconciliation
    from SIERRA_HEALTHCARE.app.modules.invoices.commitments import invoice_source_credits
    authorize_notes(user,reconcile=True);authorize(user,'invoices',edit=True)
    invoice,reconciliation=_parts(payload)
    direct=invoice.get('operation_type')=='direct_customers' and not invoice.get('operations_order_id')
    prepared=prepare_reconciliation(user,reconciliation,target='ITEM' if direct else 'PO',lock=lock,purpose='CONVERSION')
    credits=prepared['note_credits']
    with invoice_source_credits(note_credits=credits,booking_header_id=prepared.get('booking_header_id')):
        finance=manual.preview(user,invoice,include_money=True)
    identity_key='item_id' if direct else 'operations_line_id'
    invoice_by_line={row[identity_key]:int(row['invoice_qty']) for row in finance['review']['lines']}
    covered={}
    for row in reconciliation.get('targets',[]):
        identity=str(row.get(identity_key) or '')
        try:covered[identity]=covered.get(identity,0)+int(row.get('covered_qty'))
        except (ValueError,TypeError):raise DeliveryNoteError('Provide a valid covered quantity for each selected PO line.') from None
    if any(identity not in invoice_by_line or amount>invoice_by_line[identity] for identity,amount in covered.items()):
        raise DeliveryNoteError('Covered Invoice Qty must fit within the new invoice quantity on each selected canonical PO line.')
    review={'invoice':finance['review'],'reconciliation':prepared['review'],
        'coverage':[{identity_key:identity,'covered_qty':str(amount),'pending_delivery_qty':str(invoice_by_line[identity]-amount)} for identity,amount in sorted(covered.items())],
        'new_invoice_pending_qty':str(sum(invoice_by_line.values())-sum(covered.values()))}
    return invoice,reconciliation,prepared,finance,review


def preview(user,payload):
    invoice,reconciliation,prepared,finance,review=_prepare(user,payload)
    displayed=review
    if scope_for_user(user).restricted:
        from copy import deepcopy
        displayed=deepcopy(review)
        for key in ('net_amount','vat_amount','total_amount'):displayed['invoice'][key]=None
        for row in displayed['invoice']['lines']:
            for key in ('net_unit_price','vat_rate','net_amount','vat_amount','total_amount'):row[key]=None
    return {'review':displayed,'review_token':manual.review_token(user,'delivery-note-convert',review)}


def create(user,payload):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import reconciliation_preview,reconcile_delivery_notes
    from SIERRA_HEALTHCARE.app.modules.invoices.commitments import invoice_source_credits
    authorize_notes(user,reconcile=True);authorize(user,'invoices',edit=True)
    invoice,reconciliation=_parts(payload)
    try:action,replay=begin_action(user,'delivery_note_convert',{'request_key':payload.get('request_key'),'invoice':invoice,'reconciliation':reconciliation})
    except ValueError as exc:raise DeliveryNoteError(str(exc)) from None
    if replay:
        from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
        _load_invoice(user,int(action.result['invoice_id']))
        return dict(action.result)
    invoice,reconciliation,prepared,finance,review=_prepare(user,payload,lock=True)
    manual.validate_review_token(user,'delivery-note-convert',review,payload.get('review_token'))
    token=str(payload['request_key'])
    invoice.update(request_key=str(uuid5(NAMESPACE_URL,'dn-invoice:'+token)),review_token=finance['review_token'])
    with invoice_source_credits(note_credits=prepared['note_credits'],booking_header_id=prepared.get('booking_header_id')):
        result=manual.create(user,invoice)
    db.session.flush()
    direct=invoice.get('operation_type')=='direct_customers' and not invoice.get('operations_order_id')
    new_lines={(line.item_id if direct else line.operations_order_line_id):line for line in db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == int(result['invoice_id'])))}
    targets=[]
    for row in prepared['target_ownership']:
        line=new_lines.get(int(row['item_id'] if direct else row['operations_line_id']))
        if line is None:raise DeliveryNoteError('The created invoice does not contain a reviewed PO line.')
        targets.append({'invoice_line_id':str(line.id),'covered_qty':str(row['qty']),'delivery_note_id':str(row['note_id']) if row['note_id'] else None})
    connection={**reconciliation,'targets':targets,'request_key':str(uuid5(NAMESPACE_URL,'dn-connection:'+token))}
    # The user approved the combined evidence above. Bind the same exact
    # physical choices to newly assigned real InvoiceLine IDs under the locks.
    checked=reconciliation_preview(user,connection,target='INVOICE',purpose='CONNECT')
    connection['review_token']=checked['review_token']
    saved=reconcile_delivery_notes(user,connection,target='INVOICE',purpose='CONNECT')
    result={**result,'connection':saved,'pending_delivery_qty':review['new_invoice_pending_qty']}
    action.result=result
    return result
