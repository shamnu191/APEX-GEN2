"""Canonical Healthcare invoice workflows, atomic mutations and bounded registers.

The legacy issued header/lines remain the financial source. New rows describe
workflow and correction history; none creates stock or another invoice master.
"""
from __future__ import annotations
from apex_runtime.action_registry import destination as action_destination

from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import math
import re

from flask import url_for
from sqlalchemy import and_, case, false, func, literal, not_, or_, select
from sqlalchemy.orm import joinedload, aliased

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference, reserve_serial_references
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import business_today, to_business_tz, utcnow
from SIERRA_HEALTHCARE.app.core.workspaces import access_state
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine, OperationsBooking
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate, scope_for_user
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from .models import (Invoice, InvoiceLine, InvoiceWorkflow, InvoiceHistory, InvoiceRemark, InvoicePayment,
    InvoiceCancellation, InvoiceCancellationLine, MarketplaceSubmission, InvoiceMarketplaceLink,
    InvoiceMarketplaceLine, InvoiceFinalSubmission, InvoiceFinalSubmissionLink)
from .services import InvoiceValidationError

MONEY = Decimal('0.001')
OPERATIONS = (
    ('bags_tender','Bags Tender','asn'), ('direct_purchase','Direct Purchase','asn'),
    ('formula_tender','Formula Tender','asn'), ('celiac_tender','Celiac Tender','rgr'),
    ('low_protein_tender','Low Protein Tender','rgr'), ('gluten_free_tender','Gluten Free Tender','rgr'),
    ('marketplace','Marketplace','marketplace'), ('hospital_po','Hospital PO','hospital'),
)
OPERATION_BY_KEY = {key:{'key':key,'label':label,'workflow':family} for key,label,family in OPERATIONS}
ASN_TYPES = ('bags_tender','direct_purchase','formula_tender')
RGR_TYPES = ('celiac_tender','low_protein_tender','gluten_free_tender')
LABELS = {
    'all':'All Invoices','no_gr_pod':'No GR/POD','pod_received':'POD Received','gr_received':'GR Received',
    'gr_pending':'GR Pending','reference_missing':'ASN Reference Missing','gr_number_pending':'Waiting GR','waiting_gr':'Waiting GR',
    'proforma_missing':'Proforma Reference Missing','ready_rgr':'Ready for RGR',
    'rgr_awaiting_gr':'Submitted — Awaiting NUPCO GR','ready_marketplace':'Ready for Marketplace',
    'marketplace_submitted':'Submitted — Awaiting NUPCO GR','nupco_gr_pending':'NUPCO GR Pending',
    'awaiting_po_completion':'Awaiting PO Completion','ready_invoice_upload':'Ready for Invoice Upload',
    'awaiting_hospital_approval':'Submitted — Awaiting Approval','correction_required':'Rejected — Correction Required',
    'payment_pending':'Payment Pending','paid':'Paid','partial':'Partially Cancelled','cancelled':'Cancelled',
    'review_required':'Review Required','submission_limit':'Marketplace Submission Limit',
    'awaiting_upload':'Awaiting Upload','submitted':'Submitted','approved':'Approved',
}
NEXT_ACTION = {
    'gr_pending':'Receive the required GR','reference_missing':'Record ASN Number',
    'gr_number_pending':'Record the applicable NUPCO GR Number','waiting_gr':'Record the applicable NUPCO GR Number','proforma_missing':'Record Proforma Number',
    'ready_rgr':'Record RGR Number','rgr_awaiting_gr':'Record NUPCO GR Number',
    'ready_marketplace':'Submit or join an eligible Marketplace submission',
    'marketplace_submitted':'Record the corresponding NUPCO GR Number','nupco_gr_pending':'Record NUPCO GR Number',
    'awaiting_po_completion':'Complete the PO and all required Marketplace processing',
    'ready_invoice_upload':'Record the required invoice submission',
    'awaiting_hospital_approval':'Record Hospital Approval','correction_required':'Correct the rejected hospital submission',
    'payment_pending':'Record payment','paid':'No payment action pending','cancelled':'No active workflow',
    'review_required':'Review missing or conflicting legacy information',
    'submission_limit':'Join an eligible existing submission or review the four-submission limit',
    'awaiting_upload':'Record the Hospital Upload Reference after the applicable hospital GR is received',
}
QUEUE_SETS = {
    'all': ('all','no_gr_pod','pod_received','gr_received','ready_marketplace','ready_rgr','ready_invoice_upload','payment_pending','partial','cancelled'),
    'asn': ('all','reference_missing','waiting_gr','ready_invoice_upload','payment_pending','paid','partial','cancelled'),
    'rgr': ('all','gr_pending','proforma_missing','ready_rgr','rgr_awaiting_gr','ready_invoice_upload','payment_pending','paid','partial','cancelled'),
    'marketplace': ('all','gr_pending','ready_marketplace','marketplace_submitted','nupco_gr_pending','awaiting_po_completion','ready_invoice_upload','payment_pending','paid','partial','cancelled'),
    'hospital': ('all','gr_pending','awaiting_upload','awaiting_hospital_approval','correction_required','payment_pending','paid','partial','cancelled'),
}
GR_LABELS = {'NO':'No GR/POD','POD':'POD Received','GR':'GR Received','REVIEW':'Receipt Needs Review'}
REFERENCE_LABELS = {'asn_reference_missing':'ASN Reference Missing','waiting_gr':'Waiting GR',
    'proforma_missing':'Proforma Reference Missing','pending':'Pending','submitted':'Submitted',
    'approved':'Approved','awaiting_upload':'Awaiting Upload','rejected':'Rejected','review':'Review Required'}


def workflow_label(operation_type,status):
    if operation_type=='hospital_po':
        return {'ready_invoice_upload':'Awaiting Upload','payment_pending':'Approved — Awaiting Payment'}.get(status,LABELS[status])
    return LABELS[status]


def _rule_operators(values, sql):
    """The same rule table runs in SQL registers and non-mutating upload previews."""
    def value(key, default=None):
        raw = values[key] if sql else values.get(key)
        return func.coalesce(raw, default) if sql and default is not None else (default if raw is None else raw)
    def present(key):
        return values[key].is_not(None) if sql else bool(values.get(key))
    return value, present, and_ if sql else lambda *args: all(args), or_ if sql else lambda *args: any(args), not_ if sql else lambda x: not x


def _workflow_conflict_rules(values, *, sql=False):
    v, has, both, either, negate = _rule_operators(values, sql)
    asn = v('operation_type').in_(ASN_TYPES) if sql else v('operation_type') in ASN_TYPES
    rgr = v('operation_type').in_(RGR_TYPES) if sql else v('operation_type') in RGR_TYPES
    mp, hospital = v('operation_type') == 'marketplace', v('operation_type') == 'hospital_po'
    non_asn_submission = either(both(rgr, either(has('rgr_number'),has('nupco_gr_number'),has('nupco_invoice_number'))),
        both(mp, either(has('marketplace_reference'),has('nupco_gr_number'),has('nupco_invoice_number'))),
        both(hospital, has('hospital_portal_reference')))
    return [
        (both(asn,has('gr_number'),v('gr_status','NO')!='GR'), 'The recorded NUPCO GR conflicts with the ASN receipt status. Review the actual receipt evidence.'),
        (both(asn,has('gr_number'),negate(has('asn_number'))), 'The NUPCO GR has no corresponding ASN reference.'),
        (both(asn,has('nupco_invoice_number'),either(negate(has('asn_number')),negate(has('gr_number')),negate(has('asn_delivery_date')))), 'The recorded final NUPCO invoice lacks required ASN, delivery date or NUPCO GR evidence.'),
        (both(non_asn_submission,v('gr_status','NO')!='GR'), 'The recorded submission lacks its separate hospital GR. NUPCO GR does not create hospital receipt history.'),
        (both(rgr,has('rgr_number'),negate(has('proforma_number'))), 'The recorded RGR lacks its required Proforma reference.'),
        (both(rgr,has('nupco_gr_number'),negate(has('rgr_number'))), 'The NUPCO GR has no corresponding RGR reference.'),
        (both(rgr,has('nupco_invoice_number'),either(negate(has('proforma_number')),negate(has('rgr_number')),negate(has('nupco_gr_number')))), 'The final NUPCO invoice lacks required RGR workflow evidence.'),
        (both(mp,has('nupco_gr_number'),negate(has('marketplace_reference'))), 'The NUPCO GR has no reliable canonical Marketplace submission relationship.'),
        (both(mp,v('marketplace_stored_status','SUBMITTED')=='APPROVED',negate(v('marketplace_approval_evidence',False))), 'A historical Marketplace approval has no corresponding NUPCO GR evidence. Its approval event is retained for review.'),
        (both(mp,has('nupco_invoice_number'),negate(v('final_submission_recorded',False))), 'The final NUPCO invoice lacks its canonical whole-PO submission relationship.'),
        (both(hospital,v('hospital_approval_status','PENDING')!='PENDING',negate(has('hospital_portal_reference'))), 'The hospital approval decision has no corresponding upload reference.'),
        (both(hospital,v('hospital_portal_status','PENDING')=='UPLOADED',negate(has('hospital_portal_reference'))), 'The historical hospital upload has no recorded upload reference.'),
        (both(either(v('paid',False),v('payment_status','PENDING')!='PENDING'),either(both(hospital,v('hospital_approval_status','PENDING')!='APPROVED'),both(negate(hospital),negate(has('nupco_invoice_number'))))), 'Recorded payment lacks the required approved hospital submission or final NUPCO invoice evidence.'),
        (both(either(v('paid',False),v('payment_status','PENDING')=='PAID'),negate(has('payment_date'))), 'The actual historical Payment Date is unrecorded; the payment recording timestamp cannot replace it.'),
    ]


def workflow_projection(values, *, sql=False):
    """One authoritative reference-derived workflow for every Invoice surface.

    Readiness remains separate from the Submitted/Approved reference milestone:
    an approved Marketplace submission can still await whole-PO completion.
    """
    v, has, both, either, negate = _rule_operators(values, sql)
    asn = v('operation_type').in_(ASN_TYPES) if sql else v('operation_type') in ASN_TYPES
    rgr = v('operation_type').in_(RGR_TYPES) if sql else v('operation_type') in RGR_TYPES
    mp, hospital = v('operation_type') == 'marketplace', v('operation_type') == 'hospital_po'
    choose = (lambda rules, default: case(*rules, else_=default)) if sql else (lambda rules, default: next((result for condition,result in rules if condition),default))
    conflicts = either(*[condition for condition,_ in _workflow_conflict_rules(values,sql=sql)])
    review = either(v('operation_type')=='review',v('gr_status','NO')=='REVIEW',v('financial_review',False),
        negate(has('invoice_date')),negate(has('currency')),conflicts)
    mp_ready = both(v('po_count',0)==1,v('po_complete',False),v('submissions_approved',False),v('marketplace_siblings_ready',False),
        has('marketplace_reference'),has('nupco_gr_number'),v('gr_status','NO')=='GR',negate(v('financial_review',False)),negate(v('external_reconciliation_required',False)))
    reference = choose([
        (both(asn,negate(has('asn_number'))),'asn_reference_missing'),
        (both(asn,negate(has('gr_number'))),'waiting_gr'),(asn,'approved'),
        (both(rgr,negate(has('proforma_number'))),'proforma_missing'),
        (both(rgr,negate(has('rgr_number'))),'pending'),
        (both(rgr,negate(has('nupco_gr_number'))),'submitted'),(rgr,'approved'),
        (both(mp,negate(has('marketplace_reference'))),'pending'),
        (both(mp,negate(has('nupco_gr_number'))),'submitted'),(mp,'approved'),
        (both(hospital,negate(has('hospital_portal_reference'))),'awaiting_upload'),
        (both(hospital,v('hospital_approval_status','PENDING')=='REJECTED'),'rejected'),
        (both(hospital,v('hospital_approval_status','PENDING')=='APPROVED'),'approved'),(hospital,'submitted')], 'review')
    status = choose([
        (either(v('total_qty',1)<=0,v('status','ACTIVE')=='CANCELLED'),'cancelled'),
        (review,'review_required'),(either(v('paid',False),v('payment_status','PENDING')=='PAID'),'paid'),
        (both(asn,negate(has('asn_number'))),'reference_missing'),
        (both(asn,negate(has('gr_number'))),'waiting_gr'),
        (both(asn,has('nupco_invoice_number')),'payment_pending'),(asn,'ready_invoice_upload'),
        (both(hospital,negate(has('hospital_portal_reference'))),'awaiting_upload'),
        (v('gr_status','NO')!='GR','gr_pending'),
        (both(rgr,negate(has('proforma_number'))),'proforma_missing'),
        (both(rgr,negate(has('rgr_number'))),'ready_rgr'),
        (both(rgr,negate(has('nupco_gr_number'))),'rgr_awaiting_gr'),
        (both(rgr,negate(has('nupco_invoice_number'))),'ready_invoice_upload'),(rgr,'payment_pending'),
        (both(mp,negate(has('marketplace_reference')),v('marketplace_used',0)>=4,v('marketplace_joinable',0)==0),'submission_limit'),
        (both(mp,negate(has('marketplace_reference'))),'ready_marketplace'),
        (both(mp,negate(has('nupco_gr_number'))),'marketplace_submitted'),
        (both(mp,has('nupco_invoice_number')),'payment_pending'),
        (both(mp,mp_ready),'ready_invoice_upload'),(mp,'awaiting_po_completion'),
        (negate(has('hospital_portal_reference')),'ready_invoice_upload'),
        (v('hospital_approval_status','PENDING')=='REJECTED','correction_required'),
        (v('hospital_approval_status','PENDING')!='APPROVED','awaiting_hospital_approval')], 'payment_pending')
    upload_recorded=either(both(hospital,either(has('hospital_portal_reference'),v('hospital_portal_status','PENDING')=='UPLOADED')),
        both(negate(hospital),has('nupco_invoice_number')))
    uploaded=both(v('gr_status','NO')=='GR',either(
        both(hospital,has('hospital_portal_reference')),
        both(asn,has('nupco_invoice_number'),has('asn_number'),has('asn_delivery_date'),has('gr_number')),
        both(rgr,has('nupco_invoice_number'),has('proforma_number'),has('rgr_number'),has('nupco_gr_number')),
        both(mp,has('nupco_invoice_number'),has('marketplace_reference'),has('nupco_gr_number'),v('final_submission_recorded',False))))
    return {'workflow_status':status,'reference_status':reference,'review_required':review,
        'reference_conflict':conflicts,'marketplace_final_ready':mp_ready,
        'gr_complete':v('gr_status','NO')=='GR','upload_recorded':upload_recorded,'uploaded_complete':uploaded,
        'paid_complete':either(v('paid',False),v('payment_status','PENDING')=='PAID'),
        'hospital_effective_status':choose([(both(hospital,has('hospital_portal_reference'),v('hospital_approval_status','PENDING')=='APPROVED'),'APPROVED'),
            (both(hospital,has('hospital_portal_reference'),v('hospital_approval_status','PENDING')=='REJECTED'),'REJECTED'),
            (both(hospital,has('hospital_portal_reference')),'SUBMITTED')],None),
        'marketplace_status':choose([(both(has('marketplace_reference'),has('nupco_gr_number')),'APPROVED'),(has('marketplace_reference'),'SUBMITTED')],'PENDING')}


def operation_key(value):
    raw = re.sub(r'[^a-z0-9]+',' ',str(value or '').lower()).strip()
    aliases = {re.sub(r'[^a-z0-9]+',' ',label.lower()).strip():key for key,label,_ in OPERATIONS}
    aliases.update({'bags':'bags_tender','bag tender':'bags_tender','formula':'formula_tender','celiac':'celiac_tender',
        'low protein':'low_protein_tender','gluten free':'gluten_free_tender','market place':'marketplace','hospital':'hospital_po'})
    return aliases.get(raw,'review')


def _operation_expr():
    value = func.btrim(func.regexp_replace(func.lower(func.coalesce(POType.name,OperationsOrderLine.type,'')), '[^a-z0-9]+',' ','g'))
    choices = []
    for key,label,_family in OPERATIONS:
        names={re.sub(r'[^a-z0-9]+',' ',label.lower()).strip()}
        names.update(name for name in ('bags','bag tender','formula','celiac','low protein','gluten free','market place','hospital') if operation_key(name)==key)
        choices.append((value.in_(sorted(names)),key))
    return case(*choices,else_='review')


def permissions(user):
    values = {'view': module_permissions(user,'invoices').view,
        'create':module_permissions(user,'invoices').edit,
        'money_hidden':bool(scope_for_user(user).restricted)}
    for key in ('gr','workflow','payment','remarks','cancel_partial','cancel_full','export','reconcile'):
        grant=module_permissions(user,'invoices_'+key)
        values[key]=bool(grant.view if key=='export' else grant.edit)
    values['review']=bool(values['workflow'] and access_state(user)['admin'])
    return values


def require_permission(user,key):
    if not permissions(user).get(key):
        raise PermissionError('You do not have permission to perform this invoice action.')


def normalize_sublist(value):
    value=str(value or 'all').strip().lower().replace('-','_')
    if value not in {'all',*OPERATION_BY_KEY}:
        raise InvoiceValidationError('Choose a valid invoice sublist.')
    return value


def _parse_date(value,label='Date'):
    from apex_runtime.date_formats import parse_date
    try:return parse_date(value,label,optional=True)
    except ValueError as exc:raise InvoiceValidationError(str(exc)) from None


def text_value(value,label='Reference',limit=160):
    if value is not None and not isinstance(value,str):raise InvoiceValidationError(f'{label} must be text.')
    clean=str(value or '').strip()
    if len(clean)>limit:raise InvoiceValidationError(f'{label} must not exceed {limit:,} characters.')
    return clean or None


def integer(value,label='Quantity',allow_zero=False):
    if isinstance(value,bool) or not re.fullmatch(r'[0-9]{1,19}',str(value)):
        raise InvoiceValidationError(f'{label} must be a whole number.')
    result=int(value)
    if result<(0 if allow_zero else 1) or result>9223372036854775807:
        raise InvoiceValidationError(f'{label} is outside the permitted range.')
    return result


def _money(value):return f'{Decimal(value or 0).quantize(MONEY,rounding=ROUND_HALF_UP):.3f}'
def _iso(value):return value.isoformat() if value is not None else None
def _date_display(value):
    if value is None:return ''
    if isinstance(value,datetime):value=to_business_tz(value)
    return value.strftime('%d-%m-%Y')
def _time_display(value):
    return to_business_tz(value).strftime('%d-%m-%Y %H:%M') if value else ''
def _json(value):
    if isinstance(value,(date,datetime)):return value.isoformat()
    if isinstance(value,Decimal):return str(value)
    return value


def _public_history(value,money):
    if isinstance(value,dict):
        return {key:('Restricted' if not money and any(token in str(key).lower() for token in ('price','amount','value')) else _public_history(item,money)) for key,item in value.items()}
    if isinstance(value,list):return [_public_history(item,money) for item in value]
    # JSON numeric parsing in browsers cannot preserve the whole BIGINT range.
    # Change only the public representation; the stored audit remains original.
    if isinstance(value,int) and not isinstance(value,bool) and abs(value)>9007199254740991:return str(value)
    return value


def record_history(invoice,user,action,before,after,reason=None):
    row=InvoiceHistory(history_ref=next_serial_reference('IHT'),invoice_id=invoice.id,action=action,
        previous_values={k:_json(v) for k,v in before.items()},new_values={k:_json(v) for k,v in after.items()},
        reason=reason,actor_user_id=user.id,actor_name=user.username)
    db.session.add(row)
    add_audit_event(module='INVOICES',action=action,entity_type='Invoice',entity_id=invoice.id,
        reference=invoice.invoice_number,summary=f'{action.replace("_"," ").title()} — {invoice.invoice_number}',
        actor_id=user.id,metadata={'previous':row.previous_values,'new':row.new_values,'reason':reason,'actor_name':user.username})
    return row


def ensure_workflow(invoice,user=None):
    workflow=db.session.execute(select(InvoiceWorkflow).where(InvoiceWorkflow.invoice_id==invoice.id)).scalar_one_or_none()
    if workflow is None:
        workflow=InvoiceWorkflow(workflow_ref=next_serial_reference('IWF'),invoice_id=invoice.id,
            payment_status='PAID' if invoice.paid else 'PENDING',created_by_user_id=getattr(user,'id',None),updated_by_user_id=getattr(user,'id',None))
        db.session.add(workflow);db.session.flush()
    return workflow


def _invoice_doe_subquery(name, *, line_ids=None):
    """Reuse canonical DOE arithmetic, optionally restricting its aggregate input."""
    from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_aggregates import effective_doe_qty_subquery
    aggregate=effective_doe_qty_subquery(name)
    if line_ids is None:return aggregate
    from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_models import SalesDOEEntry
    return aggregate.element.where(SalesDOEEntry.operations_order_line_id.in_(line_ids)).subquery(name)


def _po_completion_subquery(name='invoice_po_completion', *, order_ids=None):
    # Completion needs every line of the affected PO, including uninvoiced lines.
    line_ids=None if order_ids is None else select(OperationsOrderLine.id).where(OperationsOrderLine.operations_order_id.in_(order_ids))
    doe=_invoice_doe_subquery(name+'_doe',line_ids=line_ids)
    stmt=(select(OperationsOrderLine.operations_order_id.label('order_id'),
        func.bool_and(or_(OperationsOrderLine.is_active.is_(False),OperationsOrderLine.is_cancelled.is_(True),
            OperationsOrderLine.line_type=='PENALTY',func.coalesce(OperationsOrderLine.delivered,0)+func.coalesce(doe.c.doe_qty,0)>=func.coalesce(OperationsOrderLine.quantity,0))).label('complete'))
        .outerjoin(doe,doe.c.operations_order_line_id==OperationsOrderLine.id))
    if order_ids is not None:stmt=stmt.where(OperationsOrderLine.operations_order_id.in_(order_ids))
    return stmt.group_by(OperationsOrderLine.operations_order_id).subquery(name)


def _base_register(user, *, invoice_ids=None):
    """One SQL row per fully authorized invoice, with no multiplicative history join."""
    op=_operation_expr()
    line_ids=order_ids=None
    if invoice_ids is not None:
        invoice_ids=tuple(invoice_ids)
        targets=(select(InvoiceLine.operations_order_line_id,InvoiceLine.operations_order_id)
            .where(InvoiceLine.invoice_id.in_(invoice_ids)).distinct().cte('invoice_register_targets'))
        line_ids=select(targets.c.operations_order_line_id)
        order_ids=select(targets.c.operations_order_id)
    doe=_invoice_doe_subquery('invoice_po_doe',line_ids=line_ids)
    completion=_po_completion_subquery(order_ids=order_ids)
    delivered_stmt=(select(OperationsBooking.operations_entry_id.label('line_id'),func.max(OperationsBooking.delivered_at).label('at'))
        .where(OperationsBooking.status=='DELIVERED'))
    if line_ids is not None:delivered_stmt=delivered_stmt.where(OperationsBooking.operations_entry_id.in_(line_ids))
    delivered_at=delivered_stmt.group_by(OperationsBooking.operations_entry_id).subquery('invoice_delivery_time')
    # Delivery coverage follows the canonical invoice issue sequence for each exact
    # Operations line. Earlier partial invoices retain coverage; a later invoice
    # cannot reuse their delivered quantity. This creates no inventory movement.
    coverage_stmt=(select(InvoiceLine.id.label('invoice_line_id'),
        func.sum(InvoiceLine.effective_qty).over(partition_by=InvoiceLine.operations_order_line_id,
            order_by=(Invoice.created_at,Invoice.id,InvoiceLine.id),rows=(None,0)).label('required_delivery_qty'))
        .join(Invoice,Invoice.id==InvoiceLine.invoice_id).where(Invoice.status=='ACTIVE'))
    # Keep the entire selected line's issue sequence, not just changed invoices.
    if line_ids is not None:coverage_stmt=coverage_stmt.where(InvoiceLine.operations_order_line_id.in_(line_ids))
    coverage=coverage_stmt.subquery('invoice_delivery_coverage')
    line_stmt=(select(InvoiceLine.invoice_id.label('invoice_id'),func.count(InvoiceLine.id).label('item_count'),
        func.sum(InvoiceLine.invoice_qty).label('original_qty'),func.sum(InvoiceLine.effective_qty).label('total_qty'),
        func.sum(InvoiceLine.cancelled_qty).label('cancelled_qty'),func.sum(InvoiceLine.line_value).label('issued_value'),
        func.sum(InvoiceLine.effective_value).label('invoice_value'),func.count(func.distinct(op)).label('operation_count'),
        func.min(op).label('operation_candidate'),func.bool_or(InvoiceLine.financial_review_required).label('financial_review'),
        func.string_agg(func.distinct(OperationsOrder.external_po_number),', ').label('po_number'),
        func.count(func.distinct(OperationsOrder.id)).label('po_count'),func.min(OperationsOrder.id).label('po_id'),
        func.string_agg(func.distinct(func.coalesce(OperationsOrderLine.facility_name,InvoiceLine.hospital_store_snapshot,OperationsOrderLine.hospital)),', ').label('facility'),
        func.string_agg(func.distinct(OperationsOrderLine.area),', ').label('area'),
        func.bool_and(or_(InvoiceLine.effective_qty==0,func.coalesce(OperationsOrderLine.delivered,0)+func.coalesce(doe.c.doe_qty,0)>=func.coalesce(coverage.c.required_delivery_qty,InvoiceLine.effective_qty))).label('delivery_confirmed'),
        func.max(delivered_at.c.at).label('delivered_at'),func.bool_and(func.coalesce(completion.c.complete,False)).label('po_complete'))
        .join(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id)
        .join(OperationsOrder,OperationsOrder.id==InvoiceLine.operations_order_id)
        .join(Item,Item.id==InvoiceLine.item_id).outerjoin(POType,POType.id==OperationsOrderLine.po_type_id)
        .outerjoin(coverage,coverage.c.invoice_line_id==InvoiceLine.id).outerjoin(completion,completion.c.order_id==OperationsOrder.id).outerjoin(delivered_at,delivered_at.c.line_id==OperationsOrderLine.id)
        .outerjoin(doe,doe.c.operations_order_line_id==OperationsOrderLine.id))
    # Treat an invoice as one record: do not disclose its hidden lines/totals.
    allowed=item_cost_visibility_predicate(user)
    scope=operations_line_scope_predicate(user)
    if scope is not None:allowed=and_(allowed,scope)
    if invoice_ids is not None:line_stmt=line_stmt.where(InvoiceLine.invoice_id.in_(invoice_ids))
    line_stmt=line_stmt.group_by(InvoiceLine.invoice_id).having(func.bool_and(allowed))
    lines=line_stmt.subquery('invoice_register_lines')
    evidence_stmt=(select(MarketplaceSubmission.id.label('submission_id'),
        func.bool_or(InvoiceWorkflow.nupco_gr_number.is_not(None)).label('has_nupco_gr'))
        .outerjoin(InvoiceMarketplaceLink,InvoiceMarketplaceLink.submission_id==MarketplaceSubmission.id)
        .outerjoin(InvoiceWorkflow,InvoiceWorkflow.invoice_id==InvoiceMarketplaceLink.invoice_id))
    if order_ids is not None:
        linked_submissions=select(InvoiceMarketplaceLink.submission_id).where(InvoiceMarketplaceLink.invoice_id.in_(invoice_ids))
        evidence_stmt=evidence_stmt.where(or_(MarketplaceSubmission.operations_order_id.in_(order_ids),MarketplaceSubmission.id.in_(linked_submissions)))
    submission_evidence=evidence_stmt.group_by(MarketplaceSubmission.id).subquery('invoice_marketplace_evidence')
    slots_stmt=(select(MarketplaceSubmission.operations_order_id.label('po_id'),func.count(MarketplaceSubmission.id).label('used'),
        func.bool_and(submission_evidence.c.has_nupco_gr).label('all_approved'),
        func.count(MarketplaceSubmission.id).label('joinable'))
        .join(submission_evidence,submission_evidence.c.submission_id==MarketplaceSubmission.id))
    if order_ids is not None:slots_stmt=slots_stmt.where(MarketplaceSubmission.operations_order_id.in_(order_ids))
    slots=slots_stmt.group_by(MarketplaceSubmission.operations_order_id).subquery('invoice_marketplace_slots')
    effective_operation=case((InvoiceWorkflow.resolved_operation_type.is_not(None),InvoiceWorkflow.resolved_operation_type),
        (and_(lines.c.operation_count==1,lines.c.operation_candidate!='review'),lines.c.operation_candidate),else_='review')
    # Required sibling invoice stages are evaluated against real canonical IDs.
    sibling_stmt=(select(InvoiceLine.operations_order_id.label('po_id'),
        func.bool_and(or_(Invoice.status=='CANCELLED',and_(InvoiceMarketplaceLink.id.is_not(None),
            MarketplaceSubmission.external_reference.is_not(None),InvoiceWorkflow.nupco_gr_number.is_not(None),
            Invoice.gr_status=='GR',InvoiceLine.financial_review_required.is_(False),Invoice.external_reconciliation_required.is_(False)))).label('all_ready'))
        .join(Invoice,Invoice.id==InvoiceLine.invoice_id).outerjoin(InvoiceWorkflow,InvoiceWorkflow.invoice_id==Invoice.id)
        .outerjoin(InvoiceMarketplaceLink,InvoiceMarketplaceLink.invoice_id==Invoice.id)
        .outerjoin(MarketplaceSubmission,MarketplaceSubmission.id==InvoiceMarketplaceLink.submission_id)
        .join(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id)
        .outerjoin(POType,POType.id==OperationsOrderLine.po_type_id).where(op=='marketplace'))
    if order_ids is not None:sibling_stmt=sibling_stmt.where(InvoiceLine.operations_order_id.in_(order_ids))
    sibling=sibling_stmt.group_by(InvoiceLine.operations_order_id).subquery('invoice_marketplace_siblings')
    paid_stmt=(select(InvoicePayment.invoice_id.label('invoice_id'),func.max(InvoicePayment.id).label('payment_id'))
        .where(InvoicePayment.status=='PAID',InvoicePayment.payment_date.is_not(None)))
    if invoice_ids is not None:paid_stmt=paid_stmt.where(InvoicePayment.invoice_id.in_(invoice_ids))
    last_paid_date=paid_stmt.group_by(InvoicePayment.invoice_id).subquery('invoice_actual_payment_date')
    paid_record=aliased(InvoicePayment,name='invoice_paid_date_record')
    base=(select(Invoice.id.label('id'),Invoice.invoice_number,Invoice.invoice_date,Invoice.currency,Invoice.created_at,
        Invoice.gr_status,Invoice.gr_received_at,or_(Invoice.paid,func.coalesce(InvoiceWorkflow.payment_status=='PAID',False)).label('paid'),
        func.coalesce(Invoice.payment_date,paid_record.payment_date).label('payment_date'),Invoice.status,
        Invoice.workflow_version,Invoice.external_reconciliation_required,Invoice.asn_number,Invoice.gr_number,Invoice.sus_number,
        *[c for c in lines.c if c.name!='invoice_id'],effective_operation.label('operation_type'),
        InvoiceWorkflow.id.label('workflow_id'),InvoiceWorkflow.asn_delivery_date,InvoiceWorkflow.asn_added_at,InvoiceWorkflow.gr_added_at,
        InvoiceWorkflow.proforma_number,InvoiceWorkflow.proforma_added_at,InvoiceWorkflow.rgr_number,InvoiceWorkflow.rgr_added_at,
        InvoiceWorkflow.nupco_gr_number,InvoiceWorkflow.nupco_gr_added_at,InvoiceWorkflow.nupco_invoice_number,InvoiceWorkflow.nupco_invoice_added_at,
        InvoiceWorkflow.hospital_portal_status,InvoiceWorkflow.hospital_portal_reference,InvoiceWorkflow.hospital_portal_added_at,
        InvoiceWorkflow.hospital_approval_status,InvoiceWorkflow.hospital_approval_reference,InvoiceWorkflow.hospital_approval_added_at,
        InvoiceWorkflow.payment_status,InvoiceWorkflow.payment_reference,InvoiceWorkflow.payment_added_at,
        InvoiceWorkflow.pending_since,InvoiceWorkflow.last_status,
        InvoiceMarketplaceLink.submission_id.label('marketplace_submission_id'),MarketplaceSubmission.status.label('marketplace_stored_status'),
        func.coalesce(submission_evidence.c.has_nupco_gr,False).label('marketplace_approval_evidence'),
        select(InvoiceFinalSubmissionLink.id).join(InvoiceFinalSubmission,InvoiceFinalSubmission.id==InvoiceFinalSubmissionLink.final_submission_id)
            .where(InvoiceFinalSubmissionLink.invoice_id==Invoice.id,InvoiceFinalSubmission.operations_order_id==lines.c.po_id,
                InvoiceFinalSubmission.external_reference==InvoiceWorkflow.nupco_invoice_number).exists().label('final_submission_recorded'),
        MarketplaceSubmission.external_reference.label('marketplace_reference'),MarketplaceSubmission.submitted_at.label('marketplace_added_at'),
        MarketplaceSubmission.approved_at.label('marketplace_approved_at'),func.coalesce(slots.c.used,0).label('marketplace_used'),
        func.coalesce(slots.c.joinable,0).label('marketplace_joinable'),func.coalesce(slots.c.all_approved,False).label('submissions_approved'),
        func.coalesce(sibling.c.all_ready,False).label('marketplace_siblings_ready'))
        .join(lines,lines.c.invoice_id==Invoice.id).outerjoin(InvoiceWorkflow,InvoiceWorkflow.invoice_id==Invoice.id)
        .outerjoin(last_paid_date,last_paid_date.c.invoice_id==Invoice.id).outerjoin(paid_record,paid_record.id==last_paid_date.c.payment_id)
        .outerjoin(InvoiceMarketplaceLink,InvoiceMarketplaceLink.invoice_id==Invoice.id)
        .outerjoin(MarketplaceSubmission,MarketplaceSubmission.id==InvoiceMarketplaceLink.submission_id)
        .outerjoin(submission_evidence,submission_evidence.c.submission_id==MarketplaceSubmission.id)
        .outerjoin(slots,slots.c.po_id==lines.c.po_id).outerjoin(sibling,sibling.c.po_id==lines.c.po_id)).subquery('invoice_register_base')
    projection=workflow_projection(base.c,sql=True)
    derived=select(base,*[value.label(key) for key,value in projection.items()]).subquery('invoice_register_status')
    since=case((derived.c.last_status==derived.c.workflow_status,derived.c.pending_since),else_=func.greatest(
        derived.c.gr_received_at,derived.c.asn_added_at,derived.c.gr_added_at,derived.c.proforma_added_at,derived.c.rgr_added_at,
        derived.c.nupco_gr_added_at,derived.c.nupco_invoice_added_at,derived.c.marketplace_added_at,derived.c.marketplace_approved_at,
        derived.c.hospital_portal_added_at,derived.c.hospital_approval_added_at))
    # An unknown historical stage date stays unknown rather than invoice-age fiction.
    since=case((derived.c.workflow_status.in_(('paid','cancelled')),None),else_=since)
    return select(derived,since.label('action_pending_since')).subquery('invoice_register')


def _filters_query(register,filters,*,include_queue=True):
    stmt=select(register)
    sublist=normalize_sublist(filters.get('sublist'))
    if sublist!='all':stmt=stmt.where(register.c.operation_type==sublist)
    operation=filters.get('operation_type')
    if operation:
        operation=normalize_sublist(operation)
        if operation!='all':stmt=stmt.where(register.c.operation_type==operation)
    q=str(filters.get('q') or '').strip()[:160]
    if q:
        pattern='%'+q+'%'
        item_match=(select(InvoiceLine.id).join(Item,Item.id==InvoiceLine.item_id)
            .join(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id).where(InvoiceLine.invoice_id==register.c.id,
            or_(Item.item_code.ilike(pattern),Item.nupco_code.ilike(pattern),Item.item_name.ilike(pattern),InvoiceLine.line_ref.ilike(pattern),
                OperationsOrderLine.line_number.ilike(pattern),InvoiceLine.sales_rep_name_snapshot.ilike(pattern),InvoiceLine.tender_snapshot.ilike(pattern),InvoiceLine.hospital_store_snapshot.ilike(pattern))).exists())
        stmt=stmt.where(or_(item_match,*[getattr(register.c,key).ilike(pattern) for key in ('invoice_number','po_number','facility','area','asn_number',
            'proforma_number','rgr_number','marketplace_reference','gr_number','nupco_gr_number','nupco_invoice_number','sus_number')]))
    for key in ('area','facility'):
        value=str(filters.get(key) or '').strip()[:200]
        if value:stmt=stmt.where(getattr(register.c,key).ilike('%'+value+'%'))
    for key,op in (('date_from','gte'),('date_to','lte')):
        if filters.get(key):
            day=_parse_date(filters[key],'Invoice Date')
            stmt=stmt.where(register.c.invoice_date>=day if op=='gte' else register.c.invoice_date<=day)
    status=str(filters.get('status') or '').upper()
    if status in ('ACTIVE','CANCELLED'):stmt=stmt.where(register.c.status==status)
    currency=str(filters.get('currency') or '').upper()
    if currency:stmt=stmt.where(register.c.currency==currency)
    missing=str(filters.get('missing') or '')
    if missing=='asn':stmt=stmt.where(register.c.operation_type.in_(ASN_TYPES),register.c.asn_number.is_(None))
    elif missing=='gr':stmt=stmt.where(or_(and_(register.c.operation_type.in_(ASN_TYPES),register.c.gr_number.is_(None)),
        and_(register.c.operation_type.in_((*RGR_TYPES,'marketplace')),register.c.nupco_gr_number.is_(None)),
        and_(register.c.operation_type=='hospital_po',register.c.gr_status!='GR')))
    elif missing=='sus':stmt=stmt.where(register.c.operation_type!='hospital_po',register.c.nupco_invoice_number.is_(None))
    if str(filters.get('receipt') or '').lower()=='no':stmt=stmt.where(register.c.gr_status!='GR')
    elif str(filters.get('receipt') or '').lower()=='yes':stmt=stmt.where(register.c.gr_status=='GR')
    for key in ('gr_status','payment_status','workflow_status'):
        value=str(filters.get(key) or '').strip()
        if value:
            value=value.lower() if key=='workflow_status' else value.upper()
            if key=='workflow_status' and value=='delivery_pending':
                # Old saved links point to the formerly blocked actionable queue.
                stmt=stmt.where(register.c.workflow_status.in_(('ready_invoice_upload','ready_rgr','ready_marketplace')))
            elif key=='workflow_status' and value in ('submitted','approved'):
                stmt=stmt.where(register.c.reference_status==value)
            elif key=='workflow_status' and value=='gr_number_pending':stmt=stmt.where(register.c.workflow_status=='waiting_gr')
            elif key=='payment_status' and value in ('UNPAID','PAID'):
                stmt=stmt.where(register.c.paid_complete.is_(value=='PAID'))
            elif key=='payment_status' and value=='PENDING':
                stmt=stmt.where(register.c.paid_complete.is_(False),func.coalesce(register.c.payment_status,'PENDING')=='PENDING')
            else:stmt=stmt.where(getattr(register.c,key)==value)
    cancellation=str(filters.get('cancellation_status') or '').upper()
    if cancellation=='FULL':stmt=stmt.where(register.c.total_qty==0)
    elif cancellation=='PARTIAL':stmt=stmt.where(register.c.cancelled_qty>0,register.c.total_qty>0)
    elif cancellation=='NONE':stmt=stmt.where(register.c.cancelled_qty==0)
    elif cancellation:raise InvoiceValidationError('Choose a valid cancellation status.')
    if include_queue and filters.get('queue'):
        stmt=stmt.where(queue_predicate(register,str(filters['queue'])))
    return action_destination((stmt), 'invoice', register.c.id)


def queue_predicate(r,key):
    if key=='all':return literal(True)
    if key=='no_gr_pod':return and_(r.c.gr_status=='NO',r.c.total_qty>0)
    if key=='pod_received':return and_(r.c.gr_status=='POD',r.c.total_qty>0)
    if key=='gr_received':return and_(r.c.gr_status=='GR',r.c.total_qty>0)
    if key=='partial':return and_(r.c.cancelled_qty>0,r.c.total_qty>0)
    if key=='cancelled':return r.c.total_qty==0
    if key=='gr_pending':return and_(r.c.gr_status!='GR',r.c.total_qty>0)
    if key=='gr_number_pending':return r.c.workflow_status=='waiting_gr'
    if key in ('submitted','approved'):return and_(r.c.reference_status==key,r.c.total_qty>0)
    if key=='ready_invoice_upload':return or_(r.c.workflow_status==key,and_(r.c.workflow_status=='awaiting_upload',r.c.gr_status=='GR'))
    if key=='delivery_pending':return r.c.workflow_status.in_(('ready_invoice_upload','ready_rgr','ready_marketplace'))
    if key not in LABELS:raise InvoiceValidationError('Choose a valid invoice queue.')
    return r.c.workflow_status==key


def _card(row,*,money=True):
    row=dict(row)
    op=OPERATION_BY_KEY.get(row['operation_type'],{'label':'Review Required','workflow':'review'})
    pending=row.get('action_pending_since')
    days=max(0,(business_today()-to_business_tz(pending).date()).days) if pending else None
    status=row['workflow_status']
    card={key:row.get(key) for key in ('invoice_number','po_number','facility','area','item_count','total_qty','gr_status',
        'payment_status','asn_number','rgr_number','marketplace_reference','gr_number','nupco_gr_number','nupco_invoice_number','review_required')}
    card.update(id=str(row['id']),total_qty=int(row['total_qty']),total_qty_exact=str(row['total_qty']),original_qty_exact=str(row['original_qty']),invoice_date=_iso(row['invoice_date']),invoice_date_display=_date_display(row['invoice_date']),
        operation_type=row['operation_type'],operation_label=op['label'],workflow_family=op['workflow'],
        invoice_value=_money(row['invoice_value']) if money else None,issued_value=_money(row['issued_value']) if money else None,
        currency=row['currency'],gr_status_label=GR_LABELS.get(row['gr_status'],'Review Required'),
        workflow_status=status,workflow_label=workflow_label(row['operation_type'],status),next_action=NEXT_ACTION.get(status,''),pending_days=days,
        reference_status=row.get('reference_status'),reference_status_label=REFERENCE_LABELS.get(row.get('reference_status'),'Review Required'),
        marketplace_status=row.get('marketplace_status'),
        hospital_status=row.get('hospital_effective_status'),
        cancellation_status='FULL' if row['total_qty']==0 else 'PARTIAL' if row['cancelled_qty'] else 'NONE',
        payment_status='PAID' if row['paid'] else row.get('payment_status') or 'PENDING',payment_date=_iso(row['payment_date']),
        asn_proforma_number=row.get('asn_number') if op['workflow']=='asn' else row.get('proforma_number'),
        asn_delivery_date=_iso(row['asn_delivery_date']),url=url_for('invoices.list_invoices',selected=str(row['id'])))
    card['facility_name']=card.get('facility')
    card['total_quantity']=card.get('total_qty')
    for key in ('marketplace_status','hospital_portal_status','hospital_portal_reference','hospital_approval_status','hospital_approval_reference','payment_reference','proforma_number'):
        card[key]=row.get(key)
    for key in ('asn_added_at','gr_added_at','proforma_added_at','rgr_added_at','nupco_gr_added_at','nupco_invoice_added_at','payment_added_at',
                'marketplace_added_at','marketplace_approved_at','hospital_portal_added_at','hospital_approval_added_at'):
        card[key]=_date_display(row.get(key))
    card['applicable_gr_number']=row.get('gr_number') if op['workflow']=='asn' else row.get('nupco_gr_number')
    return card


def list_data(user,filters):
    require_permission(user,'view');sublist=normalize_sublist(filters.get('sublist'))
    try:page=integer(filters.get('page') or 1,'Page');per_page=integer(filters.get('per_page') or 10,'Page size')
    except InvoiceValidationError:raise
    if per_page>500:raise InvoiceValidationError('Page size must be between 1 and 500 invoices.')
    r=_base_register(user);scoped=_filters_query(r,filters)
    count=int(db.session.scalar(select(func.count()).select_from(scoped.order_by(None).subquery())) or 0)
    pages=max(1,math.ceil(count/per_page));page=min(page,pages)
    sort=str(filters.get('sort') or 'newest')
    if sort=='oldest':order=(r.c.invoice_date.asc().nulls_last(),r.c.created_at.asc(),r.c.id.asc())
    elif sort=='oldest_pending':order=(r.c.action_pending_since.asc().nulls_last(),r.c.id.asc())
    elif sort=='newest':order=(r.c.invoice_date.desc().nulls_last(),r.c.created_at.desc(),r.c.id.desc())
    else:raise InvoiceValidationError('Choose a valid invoice sort order.')
    rows=db.session.execute(scoped.order_by(*order).offset((page-1)*per_page).limit(per_page)).mappings().all()
    selected_in_view=None
    if filters.get('selected') not in (None,''):
        selected=integer(filters['selected'],'Selected invoice ID')
        selected_in_view=bool(db.session.scalar(select(scoped.with_only_columns(r.c.id).where(r.c.id==selected).exists())))
    money=not permissions(user)['money_hidden']
    items=[_card(row,money=money) for row in rows]
    # Compact remarks use one bounded batch and never multiply money or record counts.
    ids=[int(row['id']) for row in rows]
    remarks=defaultdict(list)
    if ids:
        for iid,remark in db.session.execute(select(InvoiceRemark.invoice_id,InvoiceRemark.text).where(InvoiceRemark.invoice_id.in_(ids),InvoiceRemark.removed_at.is_(None)).order_by(InvoiceRemark.created_at.desc().nulls_last(),InvoiceRemark.id.desc())):
            remarks[iid].append(remark)
    for item in items:item['remarks']='\n\n'.join(remarks[int(item['id'])])
    summary_base=_filters_query(r,filters,include_queue=False).subquery('invoice_summary_base')
    family='all' if sublist=='all' else OPERATION_BY_KEY[sublist]['workflow']
    keys=QUEUE_SETS[family]
    aggregate=[]
    for idx,key in enumerate(keys):
        pred=queue_predicate(summary_base,key)
        aggregate.extend([func.count().filter(pred).label('count_'+str(idx)),func.coalesce(func.sum(summary_base.c.invoice_value).filter(pred),0).label('value_'+str(idx))])
    totals=db.session.execute(select(*aggregate).select_from(summary_base)).one()
    summaries=[{'key':key,'label':workflow_label(sublist,key),'count':int(totals[idx*2]),'value':None,'values_by_currency':{}} for idx,key in enumerate(keys)]
    if money:
        currency_aggregates=[summary_base.c.currency]
        for idx,key in enumerate(keys):
            currency_aggregates.append(func.sum(summary_base.c.invoice_value).filter(queue_predicate(summary_base,key)).label('value_'+str(idx)))
        currencies=db.session.execute(select(*currency_aggregates).select_from(summary_base).group_by(summary_base.c.currency)).all()
        for currency_row in currencies:
            for idx,summary in enumerate(summaries):
                if currency_row[idx+1] is not None:summary['values_by_currency'][currency_row.currency or 'UNRECORDED']=_money(currency_row[idx+1])
        for summary in summaries:
            if len(summary['values_by_currency'])==1:
                summary['currency'],summary['value']=next(iter(summary['values_by_currency'].items()))
            elif not summary['values_by_currency']:
                summary['value']='0.000';summary['currency']=None
    counts={key:int(value) for key,value in db.session.execute(select(r.c.operation_type,func.count()).group_by(r.c.operation_type))}
    options_stmt=select(r.c.area,r.c.facility)
    if sublist!='all':options_stmt=options_stmt.where(r.c.operation_type==sublist)
    options=db.session.execute(options_stmt.distinct().limit(250)).all()
    return {'ok':True,'items':items,'selected_in_view':selected_in_view,'pagination':{'page':page,'per_page':per_page,'total':count,'pages':pages},
        'summaries':summaries,'counts_by_operation':counts,
        'filter_options':{'areas':sorted({r.area for r in options if r.area}), 'facilities':sorted({r.facility for r in options if r.facility}),
            'workflow_statuses':[{'key':k,'label':workflow_label(sublist,k)} for k,v in LABELS.items() if k not in ('all','no_gr_pod','pod_received','gr_received','partial','gr_number_pending')],
            'operations':list(OPERATION_BY_KEY.values())}}


def register_row(user,invoice_id):
    r=_base_register(user)
    row=db.session.execute(select(r).where(r.c.id==invoice_id)).mappings().one_or_none()
    if row is None:raise PermissionError('Invoice was not found in your authorized workspace and scope.')
    return row


def _load_invoice(user,invoice_id,*,lock=False,expected_version=None,active=False):
    require_permission(user,'view')
    # Lock canonical PO line rows first, matching invoice creation/reconciliation lock order.
    ids=list(db.session.scalars(select(InvoiceLine.operations_order_line_id).where(InvoiceLine.invoice_id==invoice_id)))
    if lock and ids:
        po_ids=list(db.session.scalars(select(InvoiceLine.operations_order_id).where(InvoiceLine.invoice_id==invoice_id).distinct()))
        list(db.session.scalars(select(OperationsOrder.id).where(OperationsOrder.id.in_(sorted(po_ids))).order_by(OperationsOrder.id).with_for_update()))
        list(db.session.scalars(select(OperationsOrderLine.id).where(OperationsOrderLine.id.in_(sorted(set(ids)))).order_by(OperationsOrderLine.id).with_for_update()))
    stmt=select(Invoice).where(Invoice.id==invoice_id)
    if lock:stmt=stmt.with_for_update().execution_options(populate_existing=True)
    invoice=db.session.scalar(stmt)
    if invoice is None:raise PermissionError('Invoice was not found in your authorized workspace and scope.')
    register_row(user,invoice_id)
    stmt=select(InvoiceLine).where(InvoiceLine.invoice_id==invoice_id).order_by(InvoiceLine.id)
    if lock:stmt=stmt.with_for_update().execution_options(populate_existing=True)
    lines=list(db.session.scalars(stmt))
    if active and (invoice.status=='CANCELLED' or not any(line.effective_qty for line in lines)):
        raise InvoiceValidationError('Fully cancelled invoices are read-only.')
    if expected_version is not None:
        if type(expected_version) is not int or expected_version!=invoice.workflow_version:
            raise InvoiceValidationError('This invoice changed in another session. Refresh its preview before confirming.')
    return invoice,lines


def _advance(invoice,workflow,user,before_status):
    invoice.workflow_version+=1;invoice.updated_by_user_id=user.id
    workflow.updated_by_user_id=user.id
    db.session.flush()
    row=register_row(user,invoice.id)
    if row['workflow_status']!=before_status:
        workflow.last_status=row['workflow_status'];workflow.pending_since=utcnow()
    db.session.flush()


def _references(row,workflow):
    result={key:row.get(key) for key in ('asn_number','gr_number','marketplace_status','marketplace_reference','gr_status','payment_date')}
    for key in ('asn_delivery_date','proforma_number','rgr_number','nupco_gr_number','nupco_invoice_number',
        'hospital_portal_status','hospital_portal_reference','hospital_approval_status','hospital_approval_reference','payment_status','payment_reference'):
        result[key]=getattr(workflow,key,None) if workflow else None
    result['asn_booking_id']=str(workflow.asn_booking_id) if workflow and workflow.asn_booking_id else None
    result['asn_delivery_date']=_iso(result['asn_delivery_date'])
    result['payment_date']=_iso(result['payment_date'])
    result['marketplace_status']=result.get('marketplace_status') or 'PENDING'
    result['payment_status']='PAID' if row['paid'] else result.get('payment_status') or 'PENDING'
    result['reference_status']=row.get('reference_status')
    result['reference_status_label']=REFERENCE_LABELS.get(row.get('reference_status'),'Review Required')
    return result


def _workflow_fields(family,values,dates,locks,editable,payment_allowed,workflow_allowed=True):
    choices={'hospital_approval_status':[('SUBMITTED','Submitted'),('APPROVED','Approved'),('REJECTED','Rejected')],
        'payment_status':[('PENDING','No'),('PAID','Yes')]}
    if values.get('payment_status')=='PARTIAL':choices['payment_status'].insert(1,('PARTIAL','Partially Paid — existing'))
    fields={
        'asn':[('asn_number','ASN Number'),('asn_delivery_date','ASN Delivery Date'),('gr_number','NUPCO GR Number'),('nupco_invoice_number','NUPCO Invoice Number'),('payment_status','Payment Status'),('payment_date','Payment Date')],
        'rgr':[('proforma_number','Proforma Number'),('rgr_number','RGR Number'),('nupco_gr_number','NUPCO GR Number'),('nupco_invoice_number','NUPCO Invoice Number'),('payment_status','Payment Status'),('payment_date','Payment Date')],
        'marketplace':[('marketplace_reference','Marketplace Reference Number'),('nupco_gr_number','NUPCO GR Number'),('nupco_invoice_number','NUPCO Invoice Number'),('payment_status','Payment Status'),('payment_date','Payment Date')],
        'hospital':[('hospital_portal_reference','Hospital Upload Reference'),('hospital_approval_status','Hospital Approval Status'),('payment_status','Payment Status'),('payment_date','Payment Date')],
    }.get(family,[])
    datekeys={'asn_number':'asn_added_at','gr_number':'gr_added_at','proforma_number':'proforma_added_at','rgr_number':'rgr_added_at',
        'nupco_gr_number':'nupco_gr_added_at','nupco_invoice_number':'nupco_invoice_added_at','marketplace_reference':'marketplace_added_at',
        'hospital_portal_reference':'hospital_portal_added_at','hospital_approval_reference':'hospital_approval_added_at','payment_status':'payment_date','payment_reference':'payment_added_at'}
    result=[{'key':'reference_status','label':'Workflow Position','type':'indicator','derived':True,'readonly':True,
        'value':values.get('reference_status_label'),'help':'Derived from the saved references and the applicable hospital approval decision.'}]
    for key,label in fields:
        value=values.get(key)
        if key=='hospital_approval_status' and value in (None,'PENDING'):value='SUBMITTED' if values.get('hospital_portal_reference') else ''
        result.append({'key':key,'label':label,'type':'select' if key in choices else 'date' if key in ('asn_delivery_date','payment_date') else 'text',
            'options':[{'value':v,'label':l} for v,l in choices.get(key,[])],
            'readonly':bool(not editable or key in locks or (not payment_allowed if key.startswith('payment') else not workflow_allowed)),
            'lock_reason':locks.get(key,''),'added_date':dates.get(datekeys.get(key,''),''),'value':value})
    return result


def _review_reasons(row):
    reasons=[]
    if row['operation_type']=='review':reasons.append('Canonical PO lines have missing, unrecognized or conflicting operation types. An authorized administrator must review the classification.')
    if row['invoice_date'] is None:reasons.append('The original invoice date was not recorded; enter the actual document date through Review.')
    if not row['currency']:reasons.append('The original invoice currency was not recorded; confirm it from the document through Review.')
    if row['financial_review']:reasons.append('One or more historical VAT snapshots are unknown or inconsistent. Review the actual issued document; no VAT rate has been assumed.')
    if row['gr_status']=='REVIEW':reasons.append('Legacy Receipt did not distinguish POD from GR. Confirm the actual received document using No, POD or GR.')
    reasons.extend(message for condition,message in _workflow_conflict_rules(dict(row)) if condition)
    return reasons


def _locks(row,values,*,allow_reference_review=False):
    locks={}
    family=OPERATION_BY_KEY.get(row['operation_type'],{}).get('workflow','review')
    if row['total_qty']<=0:return {'*':'Fully cancelled invoices are read-only.'}
    if row['review_required'] and not allow_reference_review:return {'*':'Complete the recorded legacy-information review before progressing workflow references.'}
    if family=='asn':
        if not values.get('asn_number'):locks['gr_number']='Record the corresponding ASN Number first.'
        missing=[]
        if not values.get('asn_number'):missing.append('ASN Number')
        if not values.get('asn_delivery_date'):missing.append('ASN Delivery Date')
        if row['gr_status']!='GR':missing.append('NUPCO GR receipt')
        if not values.get('gr_number'):missing.append('GR Number')
        if missing:locks['nupco_invoice_number']='Required first: '+', '.join(missing)+'.'
    elif family=='rgr':
        missing=[]
        if row['gr_status']!='GR':missing.append('hospital GR receipt')
        if not values.get('proforma_number'):missing.append('Proforma Number')
        if missing:locks['rgr_number']='Required first: '+', '.join(missing)+'.'
        if not values.get('rgr_number') or row['gr_status']!='GR':locks['nupco_gr_number']='Hospital GR and RGR Number must be recorded first.'
        if row['gr_status']!='GR' or any(not values.get(k) for k in ('proforma_number','rgr_number','nupco_gr_number')):
            locks['nupco_invoice_number']='Hospital GR, Proforma Number, RGR Number and subsequent NUPCO GR Number are required.'
    elif family=='marketplace':
        if row['gr_status']!='GR':
            locks['marketplace_status']=locks['marketplace_reference']='Hospital GR is required before Marketplace submission.'
        if not values.get('marketplace_reference'):locks['nupco_gr_number']='Record or select the corresponding Marketplace submission first.'
        if not row['marketplace_final_ready']:
            missing=[]
            if row['po_count']!=1:missing.append('a single reviewed canonical PO')
            if not row['po_complete']:missing.append('whole-PO physical fulfilment or formally closed requirements')
            if not row['submissions_approved']:missing.append('approval of every required Marketplace submission')
            if not row['marketplace_siblings_ready']:missing.append('approved submission and NUPCO GR for every effective Marketplace invoice on this PO')
            if not values.get('nupco_gr_number'):missing.append('this invoice’s NUPCO GR')
            locks['nupco_invoice_number']='Locked until '+', '.join(missing or ['the canonical Marketplace prerequisites are complete'])+'.'
    elif family=='hospital':
        if row['gr_status']!='GR':locks['hospital_portal_reference']='Hospital GR must be received before portal upload.'
        if not values.get('hospital_portal_reference'):locks['hospital_approval_status']='Record the Hospital Upload Reference first.'
    if family=='hospital':
        if values.get('hospital_approval_status')!='APPROVED':locks['payment_status']=locks['payment_reference']='Hospital approval is required before recording received payment.'
    elif not values.get('nupco_invoice_number'):
        locks['payment_status']='Record the required NUPCO Invoice Number before marking payment Yes.'
    if 'payment_status' in locks:locks['payment_date']=locks['payment_status']
    return locks


def _lifecycle(invoice,row,workflow,payment_records,cancellations,final_link,*,money):
    """Invoice-level evidence only; no positional inference or business writes."""
    family=OPERATION_BY_KEY.get(row['operation_type'],{}).get('workflow','review')
    fully_cancelled=bool(invoice.status=='CANCELLED' or row['total_qty']<=0)
    stages=[]

    def add(key,label,state,*,at=None,reference=None,detail='',**evidence):
        facts={k:_json(v) for k,v in evidence.items() if v is not None}
        if at is not None:facts['date']=_date_display(at)
        if reference:facts['reference']=reference
        stages.append({'id':f'invoice-{invoice.id}-lifecycle-{key}','key':key,'label':label,
            'state':state,'completed':state=='completed','date':_iso(at),'date_display':_date_display(at),
            'reference':reference,'detail':detail,'evidence':facts})

    add('invoiced','Invoiced','completed',at=invoice.invoice_date,reference=invoice.invoice_number,
        detail='Invoice recorded in APEX.' if invoice.invoice_date else 'Invoice recorded; the original invoice date needs review.')
    gr_state='completed' if row['gr_complete'] else 'review' if invoice.gr_status=='REVIEW' else 'pending'
    add('gr_received','GR Received',gr_state,
        at=invoice.gr_received_at if invoice.gr_status in ('GR','POD') else None,
        reference=invoice.gr_number if family=='asn' and invoice.gr_status=='GR' else None,
        detail={'GR':'NUPCO GR received.' if family=='asn' else 'Hospital GR received.',
            'POD':'POD received; GR is still pending.','NO':'GR has not been recorded.',
            'REVIEW':'The historical receipt must be reviewed to distinguish POD from GR.'}.get(invoice.gr_status,'GR receipt requires review.'),
        receipt_status=invoice.gr_status)

    upload_ref=None;upload_date=None;uploaded=bool(row['uploaded_complete']);upload_recorded=bool(row['upload_recorded'])
    upload_detail='The external invoice upload has not been recorded.'
    if workflow and family=='hospital':
        upload_ref=workflow.hospital_portal_reference;upload_date=workflow.hospital_portal_added_at
        upload_detail='Invoice uploaded to the hospital portal.' if uploaded else ('Review the recorded hospital upload and its GR/reference.' if upload_recorded else 'Hospital portal upload is pending.')
        if uploaded and workflow.hospital_approval_status=='REJECTED':upload_detail='Hospital upload is recorded; the submission was rejected and needs correction.'
    elif workflow and family in ('asn','rgr','marketplace'):
        upload_ref=workflow.nupco_invoice_number;upload_date=workflow.nupco_invoice_added_at
        if family=='marketplace':
            final=db.session.get(InvoiceFinalSubmission,final_link.final_submission_id) if final_link else None
            # The immutable final link is evidence that the canonical whole-PO
            # gate was met when uploaded. Later physical changes do not erase it.
            if uploaded and upload_date is None:upload_date=final.created_at
        if uploaded:upload_detail='Final NUPCO invoice submission recorded.'
        elif upload_recorded:upload_detail='The recorded final invoice reference requires prerequisite review.'
        elif family=='marketplace' and row['marketplace_submission_id']:
            upload_detail='Marketplace submission is recorded; final NUPCO invoice upload is still pending.'
    elif family=='review':
        upload_detail='Review the invoice operation type before determining its external upload milestone.'
    add('uploaded','Uploaded','completed' if uploaded else 'review' if upload_recorded or family=='review' else 'pending',
        at=upload_date if upload_recorded else None,reference=upload_ref if upload_recorded else None,detail=upload_detail)

    payment_status='PAID' if invoice.paid else (workflow.payment_status if workflow else 'PENDING')
    paid_records=[p for p in payment_records if p.status in ('PARTIAL','PAID')]
    applicable=next((p for p in paid_records if p.status==payment_status),None)
    paid_at=(row.get('payment_date') if payment_status=='PAID' else None)
    if paid_at is None and applicable:paid_at=applicable.payment_date
    payment_ref=(workflow.payment_reference if workflow else None) or (applicable.external_reference if applicable else None)
    payment_detail={'PAID':'Full payment recorded.','PARTIAL':'Partially paid; the invoice is not fully paid.',
        'PENDING':'Payment has not been recorded.'}.get(payment_status,'Payment information requires review.')
    evidence={'payment_status':payment_status}
    if paid_at is None and payment_status in ('PARTIAL','PAID') and workflow and workflow.payment_added_at:
        evidence['payment_recorded_at']=_iso(workflow.payment_added_at)
        payment_detail+=' The actual Payment Date is unrecorded; the recording timestamp is retained separately.'
    if applicable:evidence['payment_record_reference']=applicable.payment_ref
    recorded_amounts=[Decimal(p.amount) for p in paid_records if p.amount is not None]
    if money and recorded_amounts:
        amount=sum(recorded_amounts,Decimal(0));evidence['recorded_payment_amount']=_money(amount);evidence['currency']=invoice.currency
        complete_amounts=len(recorded_amounts)==len(paid_records)
        evidence['all_payment_amounts_recorded']=complete_amounts
        if complete_amounts and Decimal(row['invoice_value'])>0:
            evidence['payment_percentage']=str((amount/Decimal(row['invoice_value'])*100).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP))
    add('paid','Paid','completed' if payment_status=='PAID' else 'partial' if payment_status=='PARTIAL' else 'pending',
        at=paid_at,reference=payment_ref,detail=payment_detail,**evidence)
    if not fully_cancelled:
        first_open=next((s for s in stages if s['state'] not in ('completed',)),None)
        if first_open and first_open['state']=='pending':first_open['state']='current'

    cancellation=None
    if row['cancelled_qty'] or fully_cancelled:
        event=next((c for c in cancellations if c.mode=='FULL'),None) if fully_cancelled else next(iter(cancellations),None)
        at=(event.created_at if event else None) or (invoice.cancelled_at if fully_cancelled else None)
        cancellation={'id':str(event.id) if event else None,'reference':event.cancellation_ref if event else None,
            'status':'FULL' if fully_cancelled else 'PARTIAL','state':'cancelled' if fully_cancelled else 'partial',
            'label':'Cancelled' if fully_cancelled else 'Partially Cancelled','date':_iso(at),'date_display':_date_display(at),
            'reason':event.reason if event else invoice.cancel_reason,
            'cancelled_qty_exact':str(row['cancelled_qty']),'remaining_qty_exact':str(row['total_qty'])}
    return {'id':str(invoice.id),'reference':invoice.invoice_number,'stages':stages,'cancellation':cancellation,
        'fully_cancelled':fully_cancelled,'partially_cancelled':bool(row['cancelled_qty'] and not fully_cancelled)}


def detail_data(user,invoice_id,sublist='all'):
    require_permission(user,'view');sublist=normalize_sublist(sublist)
    row=register_row(user,invoice_id);invoice=db.session.get(Invoice,invoice_id)
    lines=list(db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id==invoice_id).options(
        joinedload(InvoiceLine.operations_line),joinedload(InvoiceLine.item)).order_by(InvoiceLine.id)))
    workflow=db.session.scalar(select(InvoiceWorkflow).where(InvoiceWorkflow.invoice_id==invoice_id))
    perms=permissions(user);money=not perms['money_hidden'];card=_card(row,money=money)
    family=card['workflow_family'];values=_references(row,workflow)
    dates={key:_date_display(row.get(key)) for key in ('asn_added_at','gr_added_at','proforma_added_at','rgr_added_at','nupco_gr_added_at',
        'nupco_invoice_added_at','marketplace_added_at','marketplace_approved_at','hospital_portal_added_at','hospital_approval_added_at','payment_added_at','payment_date')}
    metadata_review=bool(row['operation_type']=='review' or row['financial_review'] or row['invoice_date'] is None or not row['currency'] or row['gr_status']=='REVIEW')
    reference_review=bool(row['reference_conflict'] and not metadata_review and perms['reconcile'] and (perms['workflow'] or perms['payment']))
    locks=_locks(row,values,allow_reference_review=reference_review)
    editable=bool((perms['workflow'] or perms['payment']) and sublist!='all' and sublist==row['operation_type'] and row['total_qty']>0 and (not row['review_required'] or reference_review))
    if '*' in locks:
        keys={k for k in values};locks.update({key:locks['*'] for key in keys})
    line_rows=[]
    for line in lines:
        line_rows.append({'id':str(line.id),'line_ref':line.line_ref,
            'operations_line_id':str(line.operations_order_line_id),'line_number':line.operations_line.line_number,
            'code':line.item.item_code,'nupco_code':line.item.nupco_code,'name':line.item.item_name,
            'original_qty':int(line.invoice_qty),'cancelled_qty':int(line.cancelled_qty),'effective_qty':line.effective_qty,
            'original_qty_exact':str(line.invoice_qty),'cancelled_qty_exact':str(line.cancelled_qty),'effective_qty_exact':str(line.effective_qty),
            'unit_price':str(line.net_unit_price) if money and line.net_unit_price is not None else None,
            'inclusive_unit_price':str(line.unit_price) if money else None,'vat_rate':str(line.vat_rate) if line.vat_rate is not None else None,
            'effective_value':_money(line.effective_value) if money else None,'issued_value':_money(line.line_value) if money else None,
            'financial_review':bool(line.financial_review_required)})
    remarks=[{'id':str(r.id),'reference':r.remark_ref,'text':r.text,'actor_name':'Legacy author unconfirmed' if r.legacy else r.actor_name or 'Author not recorded',
        'actor_user_id':str(r.actor_user_id) if r.actor_user_id is not None else None,
        'can_remove':bool(perms['remarks'] and not r.legacy and r.actor_user_id==user.id),
        'legacy_attribution':r.actor_name if r.legacy else None,'created_at':_iso(r.created_at),'created_display':_time_display(r.created_at) or 'Date not recorded','legacy':r.legacy}
        for r in db.session.scalars(select(InvoiceRemark).where(InvoiceRemark.invoice_id==invoice_id,InvoiceRemark.removed_at.is_(None)).order_by(InvoiceRemark.created_at.desc().nulls_last(),InvoiceRemark.id.desc()))]
    cancellations=list(db.session.scalars(select(InvoiceCancellation).where(InvoiceCancellation.invoice_id==invoice_id).order_by(InvoiceCancellation.created_at.desc().nulls_last(),InvoiceCancellation.id.desc())))
    cancel_lines=defaultdict(list);line_by_id={int(r.id):r for r in lines}
    if cancellations:
        for r in db.session.scalars(select(InvoiceCancellationLine).where(InvoiceCancellationLine.cancellation_id.in_([c.id for c in cancellations])).order_by(InvoiceCancellationLine.id)):
            line=line_by_id[int(r.invoice_line_id)]
            cancel_lines[int(r.cancellation_id)].append({'id':str(r.id),'reference':r.cancellation_line_ref,'invoice_line_id':str(r.invoice_line_id),
                'code':line.item.item_code,'name':line.item.item_name,'cancelled_qty':int(r.cancelled_qty),'remaining_qty':int(r.remaining_qty),
                'cancelled_qty_exact':str(r.cancelled_qty),'remaining_qty_exact':str(r.remaining_qty),'amount':_money(r.amount) if money else None})
    cancel_rows=[{'id':str(r.id),'reference':r.cancellation_ref,'mode':r.mode,'reason':r.reason,'actor_name':r.actor_name or 'Legacy author not recorded',
        'created_at':_iso(r.created_at),'created_display':_time_display(r.created_at),'amount':_money(r.amount) if money else None,
        'remaining_value':_money(r.remaining_value) if money else None,'external_reconciliation_required':r.external_reconciliation_required,
        'reconciliation_reason':r.reconciliation_reason,'legacy':r.legacy,'lines':cancel_lines[int(r.id)]} for r in cancellations]
    histories=[{'id':str(r.id),'reference':r.history_ref,'action':r.action,'actor_name':r.actor_name,'created_at':_iso(r.created_at),
        'created_display':_time_display(r.created_at),'previous':_public_history(r.previous_values,money),'new':_public_history(r.new_values,money),'reason':r.reason}
        for r in db.session.scalars(select(InvoiceHistory).where(InvoiceHistory.invoice_id==invoice_id).order_by(InvoiceHistory.id.desc()))]
    payment_records=list(db.session.scalars(select(InvoicePayment).where(InvoicePayment.invoice_id==invoice_id).order_by(InvoicePayment.id.desc())))
    payments=[{'id':str(r.id),'reference':r.payment_ref,'status':r.status,'external_reference':r.external_reference,
        'amount':_money(r.amount) if money and r.amount is not None else None,'payment_date':_date_display(r.payment_date),
        'actor_name':'Legacy author unconfirmed' if r.legacy else r.actor_name or 'Author not recorded','legacy_attribution':r.actor_name if r.legacy else None,
        'created_display':_time_display(r.created_at) or 'Date not recorded','legacy':r.legacy}
        for r in payment_records]
    submissions=[];finals=[];final_link=None;asn_options=[]
    if row['po_count']==1:
        if family=='marketplace':
            visible_register=_base_register(user)
            visible_ids=select(visible_register.c.id)
            hidden_link=select(InvoiceMarketplaceLink.id).where(InvoiceMarketplaceLink.submission_id==MarketplaceSubmission.id,
                InvoiceMarketplaceLink.invoice_id.not_in(visible_ids)).exists()
            for s in db.session.scalars(select(MarketplaceSubmission).where(MarketplaceSubmission.operations_order_id==row['po_id'],~hidden_link).order_by(MarketplaceSubmission.slot)):
                submissions.append({'id':str(s.id),'reference':s.submission_ref,'external_reference':s.external_reference,'status':s.status,
                    'slot':int(s.slot),'eligible':s.status=='SUBMITTED' or s.id==row['marketplace_submission_id'],
                    'added_date':_date_display(s.submitted_at),'approved_date':_date_display(s.approved_at)})
            finals=[{'id':str(s.id),'reference':s.submission_ref,'external_reference':s.external_reference,'added_date':_date_display(s.created_at)}
                for s in db.session.scalars(select(InvoiceFinalSubmission).where(InvoiceFinalSubmission.operations_order_id==row['po_id'],
                    ~select(InvoiceFinalSubmissionLink.id).where(InvoiceFinalSubmissionLink.final_submission_id==InvoiceFinalSubmission.id,InvoiceFinalSubmissionLink.invoice_id.not_in(visible_ids)).exists()).order_by(InvoiceFinalSubmission.id))]
            final_link=db.session.scalar(select(InvoiceFinalSubmissionLink).where(InvoiceFinalSubmissionLink.invoice_id==invoice_id))
        if family=='asn':
            from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
            from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBookingHeader
            results=db.session.execute(select(ASNBooking.id,ASNBooking.asn_number,func.min(OperationsBooking.delivery_date).label('delivery_date'))
                .join(OperationsBookingHeader,OperationsBookingHeader.id==ASNBooking.id)
                .join(OperationsBooking,OperationsBooking.booking_header_id==ASNBooking.id)
                .where(OperationsBookingHeader.operations_order_id==row['po_id'])
                .group_by(ASNBooking.id,ASNBooking.asn_number).order_by(ASNBooking.id.desc()).limit(100))
            asn_options=[{'id':str(r.id),'reference':r.asn_number,'delivery_date':_iso(r.delivery_date)} for r in results]
    outcome=dict(card)
    outcome.update(version=int(invoice.workflow_version),issued_value=card['issued_value'],effective_value=card['invoice_value'],total_value=card['invoice_value'],
        original_qty=int(row['original_qty']),fully_cancelled=row['total_qty']==0,external_reconciliation_required=invoice.external_reconciliation_required,
        external_processing=bool(invoice.paid or (workflow and (workflow.payment_status!='PENDING' or workflow.nupco_invoice_number or workflow.rgr_number or workflow.nupco_gr_number or workflow.hospital_portal_status=='UPLOADED' or workflow.hospital_approval_status!='PENDING')) or row['marketplace_submission_id']),
        review_reasons=_review_reasons(row),gr_received_at=_iso(invoice.gr_received_at),gr_received_display=_time_display(invoice.gr_received_at),
        info={'facility':row['facility'],'invoice_date':_iso(invoice.invoice_date),'invoice_date_display':_date_display(invoice.invoice_date),
            'operation_type':card['operation_label'],'po_number':row['po_number'],'area':row['area'],
            'delivery_status':'Recorded physical delivery' if row['delivery_confirmed'] else 'Physical delivery not recorded','currency':invoice.currency},
        lines=line_rows,remarks=remarks,cancellations=cancel_rows,history=histories,payments=payments,permissions=perms,
        lifecycle=_lifecycle(invoice,row,workflow,payment_records,cancellations,final_link,money=money),
        workflow={'family':family,'values':values,'dates':dates,'locks':locks,
            'reconciliation_required':reference_review,
            'fields':_workflow_fields(family,values,dates,locks,editable,perms['payment'],perms['workflow']),
            'editable':editable,'marketplace_submissions':submissions,'marketplace_submission_id':str(row['marketplace_submission_id']) if row['marketplace_submission_id'] else None,
            'marketplace_capacity':max(0,4-int(row['marketplace_used'])),'final_submissions':finals,
            'final_submission_id':str(final_link.final_submission_id) if final_link else None,'asn_options':asn_options,
            'asn_booking_id':str(workflow.asn_booking_id) if workflow and workflow.asn_booking_id else None,
            'edit_url':url_for('invoices.'+row['operation_type'],selected=str(invoice_id)) if row['operation_type'] in OPERATION_BY_KEY else url_for('invoices.list_invoices',selected=str(invoice_id))},
        monetary_scale=3,rounding='ROUND_HALF_UP')
    return outcome


def update_gr(user,invoice_id,payload):
    require_permission(user,'gr')
    _require_version(payload)
    invoice,lines=_load_invoice(user,invoice_id,lock=True,expected_version=payload.get('expected_version'),active=True)
    status=payload.get('gr_status')
    if status not in ('NO','POD','GR'):raise InvoiceValidationError('Choose No, POD or GR.')
    workflow=ensure_workflow(invoice,user);before_status=register_row(user,invoice_id)['workflow_status']
    if invoice.gr_status==status:return invoice
    if invoice.gr_status=='GR' and status!='GR':
        dependent=any((invoice.gr_number,workflow.rgr_number,workflow.nupco_gr_number,workflow.nupco_invoice_number,
            workflow.hospital_portal_status=='UPLOADED',invoice.paid)) or db.session.scalar(select(InvoiceMarketplaceLink.id).where(InvoiceMarketplaceLink.invoice_id==invoice_id))
        if dependent:raise InvoiceValidationError('GR cannot be removed while dependent submission, receipt or payment records exist. Reconcile the downstream records first.')
    before={'gr_status':invoice.gr_status,'gr_received_at':invoice.gr_received_at}
    invoice.gr_status=status;invoice.receipt=status in ('POD','GR');invoice.gr_received_at=utcnow()
    record_history(invoice,user,'GR_STATUS_CHANGED',before,{'gr_status':status,'gr_received_at':invoice.gr_received_at},text_value(payload.get('reason'),'Reason',2000))
    _advance(invoice,workflow,user,before_status)
    return invoice


def add_remark(user,invoice_id,payload):
    require_permission(user,'remarks')
    invoice,_lines=_load_invoice(user,invoice_id,lock=True)
    text=text_value(payload.get('text'),'Remark',12000)
    if not text:raise InvoiceValidationError('Enter a non-empty remark.')
    row=InvoiceRemark(remark_ref=next_serial_reference('IRM'),invoice_id=invoice.id,text=text,actor_user_id=user.id,actor_name=user.username)
    db.session.add(row);db.session.flush()
    record_history(invoice,user,'REMARK_ADDED',{}, {'remark_id':str(row.id),'remark_reference':row.remark_ref,'text':text})
    # Remarks intentionally do not alter workflow status, pending_since or version.
    return invoice


def remove_remark(user,invoice_id,remark_id,payload):
    """Remove only a proven author's remark; retain its text and linked audit."""
    require_permission(user,'remarks')
    invoice,_lines=_load_invoice(user,invoice_id,lock=True)
    remark_id=integer(remark_id,'Remark ID')
    remark=db.session.scalar(select(InvoiceRemark).where(InvoiceRemark.id==remark_id,
        InvoiceRemark.invoice_id==invoice.id).with_for_update().execution_options(populate_existing=True))
    # The legacy migration retained last-editor attribution, not proven authorship.
    if remark is None or remark.legacy or remark.actor_user_id!=user.id:
        raise PermissionError('Only the original author may remove this invoice remark.')
    if remark.removed_at is not None:return invoice
    removed_at=utcnow()
    history=record_history(invoice,user,'REMARK_REMOVED',
        {'remark_id':str(remark.id),'remark_reference':remark.remark_ref,'text':remark.text,
         'author_user_id':str(remark.actor_user_id),'author_name':remark.actor_name,'created_at':remark.created_at},
        {'remark_id':str(remark.id),'remark_reference':remark.remark_ref,'removed_by_user_id':str(user.id),
         'removed_by_name':user.username,'removed_at':removed_at})
    db.session.flush()
    remark.removed_at=removed_at;remark.removed_by_user_id=user.id
    remark.removed_by_name=user.username;remark.removal_history_id=history.id
    db.session.flush()
    # This independent action does not advance workflow or change financial data.
    return invoice


def _require_version(payload):
    if type(payload.get('expected_version')) is not int:raise InvoiceValidationError('A current invoice version is required. Refresh the preview.')


def _correction(user,old,new,label,reason,downstream=False):
    if old==new:return
    if old:
        if not reason:raise InvoiceValidationError(f'Provide a reason before correcting {label}.')
        if downstream:
            if not new:raise InvoiceValidationError(f'{label} cannot be cleared while downstream records depend on it.')
            require_permission(user,'reconcile')


WORKFLOW_INPUTS = {
    'asn':{'asn_number','asn_delivery_date','asn_booking_id','gr_number','nupco_gr_number','nupco_invoice_number'},
    'rgr':{'proforma_number','rgr_number','nupco_gr_number','nupco_invoice_number'},
    'marketplace':{'marketplace_reference','marketplace_submission_id','nupco_gr_number','nupco_invoice_number','final_submission_id'},
    'hospital':{'hospital_portal_reference','hospital_approval_status'},
}
COMMON_WORKFLOW_INPUTS={'gr_status','payment_status','payment_date'}
REFERENCE_DATE_FIELDS={'asn_number':('invoice','asn_added_at'),'gr_number':('invoice','gr_added_at'),
    'proforma_number':('workflow','proforma_added_at'),'rgr_number':('workflow','rgr_added_at'),
    'nupco_gr_number':('workflow','nupco_gr_added_at'),'nupco_invoice_number':('workflow','nupco_invoice_added_at'),
    'hospital_portal_reference':('workflow','hospital_portal_added_at')}


def _blank(value):return value is None or isinstance(value,str) and not value.strip()


def import_preview_context(user, invoices=(), po_ids=()):
    """One bounded, request-owned read context for a whole workbook preview.

    A confirmation builds a fresh context after locking. This object is never
    persisted, reused across requests, or consulted by the mutation service.
    """
    from SIERRA_HEALTHCARE.app.core.upload_contracts import chunks
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBookingHeader
    entries=invoices.values() if isinstance(invoices,dict) else invoices
    ids={int(item.id) for item in entries if item is not None}
    pos={int(value) for value in po_ids}
    context={'register_rows':{},'workflows':{},'currencies':{},'po_completion':{},
        'mp_submissions':defaultdict(list),'mp_links':defaultdict(list),'mp_actual_ids':defaultdict(set),
        'mp_approval_refs':defaultdict(set),'asn_bookings':defaultdict(list),'asn_dates':defaultdict(list)}
    with db.session.no_autoflush:
        for batch in chunks(sorted(pos)):
            ids.update(db.session.scalars(select(InvoiceLine.invoice_id).where(InvoiceLine.operations_order_id.in_(batch)).distinct()))
            for po in db.session.scalars(select(OperationsOrder).where(OperationsOrder.id.in_(batch))):context['currencies'][int(po.id)]=po.currency
            completion=_po_completion_subquery('invoice_batch_po_completion')
            context['po_completion'].update({int(identity):bool(complete) for identity,complete in db.session.execute(select(completion).where(completion.c.order_id.in_(batch)))})
            for submission in db.session.scalars(select(MarketplaceSubmission).where(MarketplaceSubmission.operations_order_id.in_(batch)).order_by(MarketplaceSubmission.slot)):
                context['mp_submissions'][int(submission.operations_order_id)].append(submission)
            for po_id,iid in db.session.execute(select(InvoiceLine.operations_order_id,Invoice.id).join(Invoice,Invoice.id==InvoiceLine.invoice_id)
                .join(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id).outerjoin(POType,POType.id==OperationsOrderLine.po_type_id)
                .where(InvoiceLine.operations_order_id.in_(batch),Invoice.status=='ACTIVE',InvoiceLine.effective_qty>0,_operation_expr()=='marketplace').distinct()):
                context['mp_actual_ids'][int(po_id)].add(int(iid))
            for po_id,reference in db.session.execute(select(MarketplaceSubmission.operations_order_id,MarketplaceSubmission.external_reference)
                .join(InvoiceMarketplaceLink,InvoiceMarketplaceLink.submission_id==MarketplaceSubmission.id)
                .join(InvoiceWorkflow,InvoiceWorkflow.invoice_id==InvoiceMarketplaceLink.invoice_id)
                .where(MarketplaceSubmission.operations_order_id.in_(batch),InvoiceWorkflow.nupco_gr_number.is_not(None))):
                context['mp_approval_refs'][int(po_id)].add(reference)
            for booking,po_id in db.session.execute(select(ASNBooking,OperationsBookingHeader.operations_order_id)
                .join(OperationsBookingHeader,OperationsBookingHeader.id==ASNBooking.id).where(OperationsBookingHeader.operations_order_id.in_(batch))):
                context['asn_bookings'][int(po_id)].append(booking)
        for batch in chunks(sorted(ids)):
            register=_base_register(user,invoice_ids=batch)
            context['register_rows'].update({int(row['id']):dict(row) for row in db.session.execute(select(register)).mappings()})
            context['workflows'].update({int(wf.invoice_id):wf for wf in db.session.scalars(select(InvoiceWorkflow).where(InvoiceWorkflow.invoice_id.in_(batch)))})
        submission_ids=[int(s.id) for entries in context['mp_submissions'].values() for s in entries]
        for batch in chunks(submission_ids):
            for sid,iid in db.session.execute(select(InvoiceMarketplaceLink.submission_id,InvoiceMarketplaceLink.invoice_id).where(InvoiceMarketplaceLink.submission_id.in_(batch))):
                context['mp_links'][int(sid)].append(int(iid))
        asn_ids=[int(booking.id) for entries in context['asn_bookings'].values() for booking in entries]
        for batch in chunks(asn_ids):
            for bid,day in db.session.execute(select(OperationsBooking.booking_header_id,OperationsBooking.delivery_date).where(OperationsBooking.booking_header_id.in_(batch)).distinct()):
                context['asn_dates'][int(bid)].append(day)
    return context


def _resolve_asn_values(values, before, po_ids, preview_context=None):
    """Resolve only a proven ASN Booking on the invoice's canonical Sales PO."""
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBookingHeader
    selected=values.get('asn_booking_id')
    reference=values.get('asn_number')
    if not selected and not reference:return
    statement=select(ASNBooking).join(OperationsBookingHeader,OperationsBookingHeader.id==ASNBooking.id).where(OperationsBookingHeader.operations_order_id.in_(po_ids))
    if selected:statement=statement.where(ASNBooking.id==integer(selected,'ASN Booking ID'))
    else:statement=statement.where(ASNBooking.asn_number==reference)
    if preview_context is None:bookings=list(db.session.scalars(statement))
    else:
        bookings=[booking for po_id in po_ids for booking in preview_context['asn_bookings'].get(po_id,())
            if (int(booking.id)==int(selected) if selected else booking.asn_number==reference)]
    if len(bookings)>1:raise InvoiceValidationError('ASN reference matches more than one canonical booking. Select the correct ASN Booking explicitly.')
    if not bookings:
        if selected:raise InvoiceValidationError('ASN Booking does not belong to the invoice’s canonical PO.')
        return  # A documented historical ASN reference need not invent a booking.
    booking=bookings[0]
    if reference and reference!=booking.asn_number:raise InvoiceValidationError('ASN Number conflicts with the linked canonical ASN Booking.')
    dates=(list(db.session.scalars(select(OperationsBooking.delivery_date).where(OperationsBooking.booking_header_id==booking.id).distinct()))
        if preview_context is None else preview_context['asn_dates'].get(int(booking.id),[]))
    if len(dates)!=1 or dates[0] is None:raise InvoiceValidationError('The linked ASN Booking has no single authoritative Delivery Date; review that booking.')
    authoritative=dates[0].isoformat()
    if values.get('asn_delivery_date') and values['asn_delivery_date']!=authoritative:
        raise InvoiceValidationError('ASN Delivery Date conflicts with the authoritative linked ASN Booking.')
    if before.get('asn_booking_id') and str(before['asn_booking_id'])!=str(booking.id):
        raise InvoiceValidationError('The saved canonical ASN Booking relationship cannot be replaced through invoice status updates.')
    values.update(asn_number=booking.asn_number,asn_booking_id=str(booking.id),asn_delivery_date=authoritative)


def _visible_submission(user, submission, preview_context=None):
    ids=(list(db.session.scalars(select(InvoiceMarketplaceLink.invoice_id).where(InvoiceMarketplaceLink.submission_id==submission.id)))
        if preview_context is None else preview_context['mp_links'].get(int(submission.id),()))
    for iid in ids:
        if preview_context is None:register_row(user,int(iid))
        elif int(iid) not in preview_context['register_rows']:raise PermissionError('The canonical shared submission includes an invoice outside your authorized scope.')


def _marketplace_preview_context(user, values, row, po_ids, *, invoice=None, prospective_invoices=(), preview_context=None):
    """Read canonical PO/submission identities and overlay this transaction's plan."""
    if len(po_ids)!=1:
        if any(values.get(key) for key in ('marketplace_reference','marketplace_submission_id','nupco_gr_number','nupco_invoice_number')):
            raise InvoiceValidationError('Marketplace workflow requires one reviewed canonical Sales PO.')
        return {}
    po_id=next(iter(po_ids))
    submissions=(list(db.session.scalars(select(MarketplaceSubmission).where(MarketplaceSubmission.operations_order_id==po_id).order_by(MarketplaceSubmission.slot)))
        if preview_context is None else preview_context['mp_submissions'].get(po_id,[]))
    by_id={int(item.id):item for item in submissions}
    linked_id=row.get('marketplace_submission_id')
    selected=values.get('marketplace_submission_id') or linked_id
    if selected:selected=integer(selected,'Marketplace Submission ID')
    if linked_id and selected!=int(linked_id):raise InvoiceValidationError('The saved canonical Marketplace relationship cannot be silently reassigned.')
    reference=values.get('marketplace_reference')
    matching=[s for s in submissions if s.external_reference==reference] if reference else []
    if selected:
        saved=by_id.get(selected)
        if saved is None:raise InvoiceValidationError('The selected Marketplace submission does not belong to the canonical PO.')
        _visible_submission(user,saved,preview_context)
        if not reference:reference=saved.external_reference
        elif saved.external_reference!=reference and not linked_id:
            raise InvoiceValidationError('Use the selected canonical Marketplace submission’s existing reference.')
        if any(s.id!=saved.id for s in matching):raise InvoiceValidationError('Marketplace Reference conflicts with a different submission on this PO.')
    elif matching:
        if len(matching)!=1:raise InvoiceValidationError('Marketplace Reference is ambiguous on this canonical PO; select its actual submission ID.')
        saved=matching[0];selected=int(saved.id);_visible_submission(user,saved,preview_context)
    else:saved=None
    values['marketplace_submission_id']=str(selected) if selected else None
    values['marketplace_reference']=reference
    if reference and selected is None and len(submissions)>=4:
        raise InvoiceValidationError('This canonical PO already has four distinct Marketplace submissions. Use an authorized existing submission.')

    if preview_context is None:
        register=_base_register(user)
        records=[dict(item) for item in db.session.execute(select(register).where(register.c.po_id==po_id,register.c.po_count==1,register.c.operation_type=='marketplace')).mappings()]
    else:records=[dict(item) for item in preview_context['register_rows'].values() if item['po_id']==po_id and item['po_count']==1 and item['operation_type']=='marketplace']
    visible_ids={int(item['id']) for item in records}
    all_ids=(set(db.session.scalars(select(Invoice.id).join(InvoiceLine,InvoiceLine.invoice_id==Invoice.id)
        .join(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id)
        .outerjoin(POType,POType.id==OperationsOrderLine.po_type_id)
        .where(InvoiceLine.operations_order_id==po_id,Invoice.status=='ACTIVE',InvoiceLine.effective_qty>0,_operation_expr()=='marketplace').distinct()))
        if preview_context is None else preview_context['mp_actual_ids'].get(po_id,set()))
    if all_ids-visible_ids and values.get('nupco_invoice_number'):
        raise PermissionError('Final Marketplace submission requires authorized access to every effective invoice on the canonical PO.')
    states={int(item['id']):item for item in records if item['status']=='ACTIVE' and item['total_qty']>0}
    planned=[]
    for index,entry in enumerate(prospective_invoices or ()):
        if entry.get('operation_type')!='marketplace' or po_id not in {int(x) for x in entry.get('po_ids',())}:continue
        identity=entry.get('invoice_id')
        original=dict(states.get(int(identity),{})) if identity else {}
        incoming={key:value for key,value in (entry.get('values') or {}).items() if not _blank(value)}
        original.update(incoming)
        original.setdefault('gr_status','NO');original.setdefault('financial_review',bool(entry.get('financial_review',False)))
        if identity:states[int(identity)]=original
        else:planned.append(original)
    current=dict(row);current.update(values)
    if invoice is not None:states[int(invoice.id)]=current
    else:planned.append(current)
    all_states=list(states.values())+planned
    references={s.external_reference for s in submissions}
    references.update(s.get('marketplace_reference') for s in all_states if s.get('marketplace_reference'))
    if len(references)>4:raise InvoiceValidationError('This upload would create more than four distinct Marketplace submissions for one canonical PO.')
    approved_refs={s.get('marketplace_reference') for s in all_states if s.get('marketplace_reference') and s.get('nupco_gr_number') and s.get('gr_status')=='GR'}
    existing_approval=(set(db.session.scalars(select(MarketplaceSubmission.external_reference)
        .join(InvoiceMarketplaceLink,InvoiceMarketplaceLink.submission_id==MarketplaceSubmission.id)
        .join(InvoiceWorkflow,InvoiceWorkflow.invoice_id==InvoiceMarketplaceLink.invoice_id)
        .where(MarketplaceSubmission.operations_order_id==po_id,InvoiceWorkflow.nupco_gr_number.is_not(None))))
        if preview_context is None else preview_context['mp_approval_refs'].get(po_id,set()))
    approved_refs.update(existing_approval)
    siblings_ready=all(s.get('marketplace_reference') and s.get('nupco_gr_number') and s.get('gr_status')=='GR'
        and not s.get('financial_review') and not s.get('external_reconciliation_required') for s in all_states)
    if preview_context is None:
        completion=_po_completion_subquery('invoice_preview_po_completion')
        complete=bool(db.session.scalar(select(completion.c.complete).where(completion.c.order_id==po_id)))
    else:complete=preview_context['po_completion'].get(po_id,False)
    context={'po_count':1,'po_id':po_id,'po_complete':complete,'marketplace_used':len(submissions),
        'marketplace_joinable':len(submissions),'submissions_approved':bool(references) and references<=approved_refs,
        'marketplace_siblings_ready':siblings_ready,'marketplace_approval_evidence':bool(reference and reference in approved_refs),
        'marketplace_stored_status':saved.status if saved else None,'marketplace_submission_id':selected}
    final_ref=values.get('nupco_invoice_number')
    if final_ref:
        final_selected=values.get('final_submission_id')
        final=db.session.scalar(select(InvoiceFinalSubmission).where(InvoiceFinalSubmission.external_reference_norm==final_ref.upper()))
        if final_selected:
            chosen=db.session.get(InvoiceFinalSubmission,integer(final_selected,'Final Submission ID'))
            if chosen is None or chosen.operations_order_id!=po_id or chosen.external_reference!=final_ref:
                raise InvoiceValidationError('The final submission must match this canonical PO and NUPCO Invoice Number.')
            final=chosen
        if final:
            if final.operations_order_id!=po_id:raise InvoiceValidationError('This final NUPCO Invoice Number belongs to a different canonical PO.')
            for iid in db.session.scalars(select(InvoiceFinalSubmissionLink.invoice_id).where(InvoiceFinalSubmissionLink.final_submission_id==final.id)):register_row(user,int(iid))
            values['final_submission_id']=str(final.id)
        # This is a proposed, validated relationship. Commit creates it only
        # after every actual shared prerequisite has been rechecked under locks.
        context['final_submission_recorded']=True
    return context


def _prepare_workflow(user, *, operation_type, values, invoice=None, po_ids=(), invoice_date=None,
        imported=True, reason=None, prospective_invoices=(), preview_context=None):
    """Pure preparation shared by manual updates and universal Excel imports."""
    errors=[];warnings=[];permission_errors=[]
    if operation_type not in OPERATION_BY_KEY:
        return {'values':{},'errors':['The canonical Sales PO type requires review.'],'warnings':[],'changed':False}
    family=OPERATION_BY_KEY[operation_type]['workflow'];perms=permissions(user)
    if not isinstance(values,dict):return {'values':{},'errors':['Submit valid invoice workflow values.'],'warnings':[],'changed':False}
    row={};workflow=None
    if invoice is not None:
        if preview_context is None:
            row=dict(register_row(user,invoice.id));workflow=db.session.scalar(select(InvoiceWorkflow).where(InvoiceWorkflow.invoice_id==invoice.id))
        else:
            if int(invoice.id) not in preview_context['register_rows']:raise PermissionError('Invoice was not found in your authorized workspace and scope.')
            row=dict(preview_context['register_rows'][int(invoice.id)]);workflow=preview_context['workflows'].get(int(invoice.id))
    if invoice is not None and row['operation_type']!=operation_type:errors.append('The uploaded workflow type conflicts with the actual canonical invoice PO type.')
    if not po_ids and invoice is not None:
        po_ids=db.session.scalars(select(InvoiceLine.operations_order_id).where(InvoiceLine.invoice_id==invoice.id).distinct())
    po_ids={int(value) for value in po_ids}
    before=_references(row,workflow) if invoice is not None else {'gr_status':'NO','payment_status':'PENDING',
        'hospital_portal_status':'PENDING','hospital_approval_status':'PENDING'}
    before['marketplace_submission_id']=str(row['marketplace_submission_id']) if row.get('marketplace_submission_id') else None
    merged=dict(before)
    incoming={key:value for key,value in values.items() if not imported or not _blank(value)}
    allowed=WORKFLOW_INPUTS[family]|COMMON_WORKFLOW_INPUTS
    for key in set(incoming)-allowed:errors.append(f'{key.replace("_"," ").title()} is not applicable to this invoice operation type.')
    incoming={key:value for key,value in incoming.items() if key in allowed}
    if family=='asn' and 'nupco_gr_number' in incoming:
        if incoming.get('gr_number') and incoming['gr_number']!=incoming['nupco_gr_number']:errors.append('NUPCO GR Number conflicts with the supplied GR Number.')
        incoming['gr_number']=incoming.pop('nupco_gr_number')
    explicit_gr='gr_status' in incoming
    for key,raw in incoming.items():
        try:
            if key in ('asn_delivery_date','payment_date'):
                normalized=_iso(_parse_date(raw,key.replace('_',' ').title()))
            elif key in ('asn_booking_id','marketplace_submission_id','final_submission_id'):
                normalized=None if _blank(raw) else str(integer(raw,key.replace('_',' ').title()))
            elif key in ('gr_status','payment_status','hospital_approval_status'):
                normalized=str(raw or '').strip().upper()
                if key=='payment_status':normalized={'YES':'PAID','NO':'PENDING'}.get(normalized,normalized)
                if key=='hospital_approval_status':normalized={'SUBMITTED':'PENDING','':'PENDING'}.get(normalized,normalized)
                options={'gr_status':{'NO','POD','GR'},'payment_status':{'PENDING','PARTIAL','PAID'},'hospital_approval_status':{'PENDING','APPROVED','REJECTED'}}[key]
                if normalized not in options:raise InvoiceValidationError('Choose No / POD / GR for receipt, Yes / No for completed payment, or Submitted / Approved / Rejected for hospital approval.')
                if key=='payment_status' and normalized=='PENDING' and before.get(key)=='PARTIAL':
                    normalized='PARTIAL';warnings.append('Existing partial-payment history remains recorded; Payment No means the invoice is not fully paid.')
            else:normalized=text_value(raw,key.replace('_',' ').title())
            merged[key]=normalized
        except InvoiceValidationError as exc:errors.append(str(exc))
    same_invoice_date=invoice is None or not invoice_date or _parse_date(invoice_date,'Invoice Date')==invoice.invoice_date
    if invoice is not None and imported and same_invoice_date and not errors and all((before.get(key) or None)==(value or None) for key,value in merged.items()):
        # Re-uploading an unchanged issued invoice is a read-only operation,
        # including cancelled and review-marked historical invoices. It cannot
        # repair history or manufacture dates simply because a file was read.
        existing_projection=workflow_projection(row)
        existing_values={key:_json(value) for key,value in merged.items() if key in allowed and (key!='nupco_gr_number' or family!='asn')}
        return {'values':existing_values,'errors':[],'warnings':warnings+(_review_reasons(row) if row.get('review_required') else []),'changed':False,
            **existing_projection,'label':workflow_label(operation_type,row['workflow_status']),'workflow_label':workflow_label(operation_type,row['workflow_status']),
            'reference_status_label':REFERENCE_LABELS[existing_projection['reference_status']],
            'gr_status':row['gr_status'],'hospital_status':('SUBMITTED' if merged.get('hospital_portal_reference') else None) if merged.get('hospital_approval_status','PENDING')=='PENDING' else merged.get('hospital_approval_status'),
            'marketplace_status':existing_projection['marketplace_status'],'payment_status':merged.get('payment_status','PENDING')}
    if invoice is not None and (invoice.status=='CANCELLED' or row['total_qty']<=0):errors.append('Fully cancelled invoices are read-only.')
    if family=='asn':
        try:_resolve_asn_values(merged,before,po_ids,preview_context)
        except InvoiceValidationError as exc:errors.append(str(exc))
        if merged.get('gr_number'):
            if explicit_gr and merged.get('gr_status') in ('NO','POD'):errors.append('An explicit No or POD conflicts with the supplied NUPCO GR Number.')
            elif not explicit_gr:merged['gr_status']='GR'
            if not merged.get('asn_number'):errors.append('NUPCO GR Number requires the corresponding ASN Number.')
        if merged.get('nupco_invoice_number') and any(not merged.get(key) for key in ('asn_number','asn_delivery_date','gr_number')):
            errors.append('Final NUPCO invoice upload requires ASN Number, its actual Delivery Date, and the corresponding NUPCO GR Number.')
    elif family=='rgr':
        if merged.get('rgr_number') and (merged.get('gr_status')!='GR' or not merged.get('proforma_number')):
            errors.append('RGR Number requires the separate hospital GR and Proforma Number.')
        if merged.get('nupco_gr_number') and not merged.get('rgr_number'):errors.append('NUPCO GR Number requires the corresponding RGR Number.')
        if merged.get('nupco_invoice_number') and any(not merged.get(key) for key in ('proforma_number','rgr_number','nupco_gr_number')):
            errors.append('Final NUPCO invoice upload requires Proforma, RGR and corresponding NUPCO GR references.')
    elif family=='hospital':
        merged['hospital_portal_status']='UPLOADED' if merged.get('hospital_portal_reference') else 'PENDING'
        if imported and before.get('hospital_approval_status') in ('APPROVED','REJECTED') and merged.get('hospital_approval_status')=='PENDING':
            errors.append('Excel cannot reset a completed Hospital approval decision to Submitted. Use the authorized workflow correction with a recorded reason.')
        if merged.get('hospital_portal_reference') and merged.get('gr_status')!='GR':errors.append('Hospital Upload Reference requires the separately recorded hospital GR.')
        if merged.get('hospital_approval_status') in ('APPROVED','REJECTED') and not merged.get('hospital_portal_reference'):
            errors.append('Hospital Approved or Rejected requires the corresponding Hospital Upload Reference.')
        if 'hospital_approval_status' in incoming and not merged.get('hospital_portal_reference') and str(incoming['hospital_approval_status']).strip().upper()=='SUBMITTED':
            errors.append('Hospital Submitted requires a Hospital Upload Reference.')
    facts=dict(row);facts.update(merged)
    facts.update(operation_type=operation_type,po_count=len(po_ids),paid=merged.get('payment_status')=='PAID',
        invoice_date=invoice_date or (invoice.invoice_date if invoice is not None else None),
        financial_review=bool(row.get('financial_review',False)))
    if not facts.get('currency') and po_ids:
        currencies=({getattr(po,'currency',None) for po in db.session.scalars(select(OperationsOrder).where(OperationsOrder.id.in_(po_ids)))}
            if preview_context is None else {preview_context['currencies'].get(po_id) for po_id in po_ids})
        if len(currencies)==1:facts['currency']=next(iter(currencies))
    if family=='marketplace':
        try:facts.update(_marketplace_preview_context(user,merged,row,po_ids,invoice=invoice,prospective_invoices=prospective_invoices,preview_context=preview_context))
        except (InvoiceValidationError,PermissionError) as exc:errors.append(str(exc))
        facts.update(merged)
        if merged.get('marketplace_reference') and merged.get('gr_status')!='GR':errors.append('Marketplace submission requires the separately recorded hospital GR.')
        if merged.get('nupco_gr_number') and not merged.get('marketplace_reference'):errors.append('NUPCO GR Number requires a reliable canonical Marketplace submission reference.')
    old_payment=before.get('payment_status','PENDING');new_payment=merged.get('payment_status','PENDING')
    if old_payment=='PAID' and new_payment!='PAID':errors.append('Received full payment cannot be erased by upload or status updates; financial reconciliation is required.')
    if new_payment in ('PARTIAL','PAID'):
        if family=='hospital' and merged.get('hospital_approval_status')!='APPROVED':errors.append('Hospital approval is required before recording received payment.')
        if family!='hospital' and not merged.get('nupco_invoice_number'):errors.append('Completed payment requires the valid final NUPCO Invoice Number.')
        if new_payment!=old_payment and not merged.get('payment_date'):
            historical=imported and facts.get('invoice_date') and _parse_date(facts['invoice_date'],'Invoice Date')<business_today()
            if historical:errors.append('The actual Payment Date is required for a historical completed-payment import; today cannot be substituted.')
            else:merged['payment_date']=business_today().isoformat();warnings.append('Payment Date will use today for this newly recorded current payment.')
        if new_payment=='PAID' and not merged.get('payment_date'):errors.append('The actual historical Payment Date is missing; review the payment record.')
    elif merged.get('payment_date'):errors.append('Payment Date requires a corresponding completed or legitimate partial payment; an unexplained date with No is invalid.')
    if invoice is not None:
        if row.get('financial_review'):errors.append('Existing issued financial snapshots require review; upload cannot rewrite their net price or VAT.')
        if row.get('reference_conflict') and imported:errors.append('Existing reference/status history conflicts. Use authorized workflow reconciliation before importing changes.')
        if row.get('reference_conflict') and not imported and (not reason or not perms.get('reconcile')):
            errors.append('Reconciling conflicting historical workflow evidence requires reconciliation permission and a reason.')
    for key,value in merged.items():
        old=before.get(key)
        if value==old or key in ('marketplace_status','hospital_portal_status','final_submission_id','marketplace_submission_id'):continue
        if key=='gr_status':required='gr'
        elif key.startswith('payment'):required='payment'
        else:required='workflow'
        if not perms.get(required):
            message=f'You do not have permission to change {key.replace("_"," ")}.'
            errors.append(message);permission_errors.append(message)
        if imported and old and key in (*REFERENCE_DATE_FIELDS,'asn_delivery_date','payment_date') and value!=old:
            errors.append(f'Existing {key.replace("_"," ").title()} conflicts with this upload; use the authorized correction workflow with a reason.')
        elif not imported and old and key not in ('payment_status','gr_status'):
            downstream=bool(row.get('paid') or row.get('nupco_invoice_number') or row.get('nupco_gr_number') or row.get('hospital_approval_status')=='APPROVED')
            if key=='nupco_invoice_number':downstream=False
            elif key=='asn_delivery_date':downstream=bool(row.get('paid') or row.get('nupco_invoice_number'))
            elif key=='hospital_approval_status':downstream=bool(row.get('paid'))
            try:_correction(user,old,value,key.replace('_',' ').title(),reason,downstream)
            except PermissionError as exc:errors.append(str(exc));permission_errors.append(str(exc))
            except InvoiceValidationError as exc:errors.append(str(exc))
    if not facts.get('invoice_date'):errors.append('The actual Invoice Date is required before progressing workflow references.')
    if not facts.get('currency'):errors.append('The actual Sales PO or established issued invoice currency is missing.')
    facts.update(merged)
    result=workflow_projection(facts)
    if family=='marketplace' and merged.get('nupco_invoice_number') and not result['marketplace_final_ready'] and not row.get('final_submission_recorded'):
        errors.append('Final NUPCO invoice upload requires whole-PO completion, approved corresponding submissions, hospital GR and NUPCO GR for every effective Marketplace invoice, and reconciled financial snapshots.')
    for condition,message in _workflow_conflict_rules(facts):
        if condition:errors.append(message)
    output={key:_json(value) for key,value in merged.items() if key in (WORKFLOW_INPUTS[family]|COMMON_WORKFLOW_INPUTS)}
    if family=='asn':output.pop('nupco_gr_number',None)
    errors=list(dict.fromkeys(errors));warnings=list(dict.fromkeys(warnings))
    return {'values':output,'errors':errors,'permission_errors':permission_errors,'warnings':warnings,'changed':any((before.get(key) or None)!=(value or None) for key,value in output.items()),
        **result,'label':workflow_label(operation_type,result['workflow_status']),'workflow_label':workflow_label(operation_type,result['workflow_status']),
        'reference_status_label':REFERENCE_LABELS[result['reference_status']],
        'gr_status':merged.get('gr_status','NO'),'hospital_status':('SUBMITTED' if merged.get('hospital_portal_reference') else None) if merged.get('hospital_approval_status','PENDING')=='PENDING' else merged['hospital_approval_status'],
        'marketplace_status':result['marketplace_status'],'payment_status':new_payment}


def preview_import_workflow(user, *, operation_type, values, invoice=None, po_ids=(), invoice_date=None, prospective_invoices=(), preview_context=None):
    """Read-only merged import preview. Blank optional cells preserve existing data."""
    with db.session.no_autoflush:
        return _prepare_workflow(user,operation_type=operation_type,values=values,invoice=invoice,po_ids=po_ids,
            invoice_date=invoice_date,imported=True,prospective_invoices=prospective_invoices,preview_context=preview_context)


def _marketplace_change(user,invoice,lines,workflow,values,reason):
    """Persist canonical links; submission approval follows corresponding GR evidence."""
    link=db.session.scalar(select(InvoiceMarketplaceLink).where(InvoiceMarketplaceLink.invoice_id==invoice.id))
    current=db.session.get(MarketplaceSubmission,link.submission_id) if link else None
    reference=values.get('marketplace_reference')
    selected=values.get('marketplace_submission_id')
    if not reference and not current:return
    if invoice.gr_status!='GR':raise InvoiceValidationError('The separately recorded hospital GR is required for Marketplace submission.')
    po_ids={int(line.operations_order_id) for line in lines}
    if len(po_ids)!=1:raise InvoiceValidationError('Marketplace submission requires one canonical Sales PO.')
    po_id=next(iter(po_ids))
    db.session.scalar(select(OperationsOrder.id).where(OperationsOrder.id==po_id).with_for_update())
    if current is None:
        if selected:
            current=db.session.scalar(select(MarketplaceSubmission).where(MarketplaceSubmission.id==integer(selected,'Marketplace Submission ID'),
                MarketplaceSubmission.operations_order_id==po_id).with_for_update())
            if current is None:raise InvoiceValidationError('The selected Marketplace submission is not on this canonical PO.')
            if reference!=current.external_reference:raise InvoiceValidationError('Marketplace Reference conflicts with the selected canonical submission.')
            _visible_submission(user,current)
        else:
            # Re-read matching canonical references under the PO lock. Concurrent
            # imports can join the same proven submission, never consume a fifth slot.
            matching=list(db.session.scalars(select(MarketplaceSubmission).where(MarketplaceSubmission.operations_order_id==po_id,
                MarketplaceSubmission.external_reference==reference).with_for_update()))
            if len(matching)>1:raise InvoiceValidationError('Marketplace Reference is ambiguous on this PO; select its canonical submission ID.')
            if matching:
                current=matching[0];_visible_submission(user,current)
            else:
                used=set(db.session.scalars(select(MarketplaceSubmission.slot).where(MarketplaceSubmission.operations_order_id==po_id)))
                if len(used)>=4:raise InvoiceValidationError('This canonical PO already has four distinct Marketplace submissions.')
                current=MarketplaceSubmission(submission_ref=next_serial_reference('MPS'),operations_order_id=po_id,
                    slot=next(slot for slot in range(1,5) if slot not in used),external_reference=reference,status='SUBMITTED',
                    created_by_user_id=user.id,updated_by_user_id=user.id)
                db.session.add(current);db.session.flush()
        link=InvoiceMarketplaceLink(link_ref=next_serial_reference('MPI'),submission_id=current.id,invoice_id=invoice.id,created_by_user_id=user.id)
        db.session.add(link);db.session.flush()
        record_history(invoice,user,'MARKETPLACE_LINKED',{}, {'submission_id':str(current.id),
            'submission_reference':current.submission_ref,'external_reference':current.external_reference})
    elif selected and int(selected)!=current.id:
        raise InvoiceValidationError('The saved Marketplace relationship cannot be reassigned silently.')
    existing_line_ids=set(db.session.scalars(select(InvoiceMarketplaceLine.invoice_line_id).where(InvoiceMarketplaceLine.link_id==link.id)))
    missing=[line for line in lines if line.id not in existing_line_ids and line.effective_qty>0]
    refs=iter(reserve_serial_references('MPL',len(missing)))
    for line in missing:db.session.add(InvoiceMarketplaceLine(link_line_ref=next(refs),link_id=link.id,invoice_line_id=line.id,submitted_qty=line.effective_qty))
    linked_ids=sorted(db.session.scalars(select(InvoiceMarketplaceLink.invoice_id).where(InvoiceMarketplaceLink.submission_id==current.id)))
    linked_invoices={int(other.id):other for other in db.session.scalars(select(Invoice).where(Invoice.id.in_(linked_ids)).order_by(Invoice.id).with_for_update())}
    linked_statuses={int(iid):register_row(user,int(iid))['workflow_status'] for iid in linked_ids}
    before={'marketplace_status':current.status,'marketplace_reference':current.external_reference}
    _correction(user,current.external_reference,reference,'Marketplace Reference',reason,current.status=='APPROVED')
    current.external_reference=reference
    # Approval is shared evidence. Each invoice's effective status still derives
    # from its own corresponding NUPCO GR; another invoice's receipt is not copied.
    evidence=bool(workflow.nupco_gr_number) or bool(db.session.scalar(select(InvoiceWorkflow.id)
        .join(InvoiceMarketplaceLink,InvoiceMarketplaceLink.invoice_id==InvoiceWorkflow.invoice_id)
        .where(InvoiceMarketplaceLink.submission_id==current.id,InvoiceWorkflow.nupco_gr_number.is_not(None)).limit(1)))
    if evidence:
        if current.status!='APPROVED' and current.approved_at is None:current.approved_at=utcnow()
        current.status='APPROVED'
    # A previously recorded exceptional approval is never erased by derivation.
    current.updated_by_user_id=user.id
    after={'marketplace_status':current.status,'marketplace_reference':current.external_reference}
    if before!=after:
        for iid in linked_ids:
            other=linked_invoices[int(iid)]
            record_history(other,user,'MARKETPLACE_UPDATED',before,after,reason)
            if iid!=invoice.id:
                other.workflow_version+=1;other.updated_by_user_id=user.id
        db.session.flush()
        for iid in linked_ids:
            if iid==invoice.id:continue
            status=register_row(user,int(iid))['workflow_status']
            if status!=linked_statuses[int(iid)]:
                other_workflow=ensure_workflow(linked_invoices[int(iid)],user)
                other_workflow.last_status=status;other_workflow.pending_since=utcnow();other_workflow.updated_by_user_id=user.id
    db.session.flush()


def _final_submission(user,invoice,lines,workflow,values,reason):
    if not workflow.nupco_invoice_number:return
    po_ids={int(line.operations_order_id) for line in lines}
    if len(po_ids)!=1:raise InvoiceValidationError('Final Marketplace invoice upload requires one canonical PO.')
    po_id=next(iter(po_ids));db.session.execute(select(OperationsOrder.id).where(OperationsOrder.id==po_id).with_for_update()).scalar_one()
    link=db.session.scalar(select(InvoiceFinalSubmissionLink).where(InvoiceFinalSubmissionLink.invoice_id==invoice.id))
    selected=values.get('final_submission_id')
    if link:
        saved=db.session.get(InvoiceFinalSubmission,link.final_submission_id)
        if selected and int(selected)!=saved.id:raise InvoiceValidationError('The saved final submission relationship cannot be replaced.')
        if workflow.nupco_invoice_number!=saved.external_reference:raise InvoiceValidationError('Shared final NUPCO reference must be corrected through an authorized reconciliation of every linked invoice.')
        return
    row=register_row(user,invoice.id)
    if not row['marketplace_final_ready']:
        raise InvoiceValidationError(_locks(row,_references(row,workflow)).get('nupco_invoice_number','Whole-PO Marketplace completion requirements are not met.'))
    if selected:
        saved=db.session.scalar(select(InvoiceFinalSubmission).where(InvoiceFinalSubmission.id==integer(selected,'Final submission ID'),InvoiceFinalSubmission.operations_order_id==po_id))
        if saved is None:raise InvoiceValidationError('Selected final submission does not belong to this canonical PO.')
        for linked_id in db.session.scalars(select(InvoiceFinalSubmissionLink.invoice_id).where(InvoiceFinalSubmissionLink.final_submission_id==saved.id)):
            register_row(user,int(linked_id))
        if workflow.nupco_invoice_number!=saved.external_reference:raise InvoiceValidationError('Use the selected final submission’s NUPCO Invoice Number.')
    else:
        norm=workflow.nupco_invoice_number.upper()
        saved=db.session.scalar(select(InvoiceFinalSubmission).where(InvoiceFinalSubmission.external_reference_norm==norm))
        if saved:
            if saved.operations_order_id!=po_id or saved.external_reference!=workflow.nupco_invoice_number:
                raise InvoiceValidationError('This final NUPCO reference belongs to a different canonical PO or conflicts with its saved reference.')
            for linked_id in db.session.scalars(select(InvoiceFinalSubmissionLink.invoice_id).where(InvoiceFinalSubmissionLink.final_submission_id==saved.id)):register_row(user,int(linked_id))
        else:
            saved=InvoiceFinalSubmission(submission_ref=next_serial_reference('NIF'),operations_order_id=po_id,
                external_reference=workflow.nupco_invoice_number,external_reference_norm=norm,created_by_user_id=user.id)
            db.session.add(saved);db.session.flush()
    db.session.add(InvoiceFinalSubmissionLink(link_ref=next_serial_reference('NIL'),final_submission_id=saved.id,invoice_id=invoice.id,created_by_user_id=user.id))


def _apply_workflow_values(user,invoice_id,*,operation_type,values,expected_version=None,reason=None,imported=False):
    invoice,lines=_load_invoice(user,invoice_id,lock=True,expected_version=expected_version,active=False)
    row=register_row(user,invoice.id);before_status=row['workflow_status']
    plan=_prepare_workflow(user,operation_type=operation_type,values=values,invoice=invoice,
        po_ids={line.operations_order_id for line in lines},invoice_date=invoice.invoice_date,imported=imported,reason=reason)
    if plan.get('permission_errors'):raise PermissionError(' '.join(plan['permission_errors']))
    if plan['errors']:raise InvoiceValidationError(' '.join(plan['errors']))
    if not plan['changed']:
        if imported:return invoice
        raise InvoiceValidationError('No status changes to save.')
    if invoice.status=='CANCELLED' or not any(line.effective_qty for line in lines):raise InvoiceValidationError('Fully cancelled invoices are read-only.')
    prepared=plan['values'];family=OPERATION_BY_KEY[operation_type]['workflow']
    workflow=ensure_workflow(invoice,user);before=_references(row,workflow)
    before['marketplace_submission_id']=str(row['marketplace_submission_id']) if row.get('marketplace_submission_id') else None
    status=prepared.get('gr_status',invoice.gr_status)
    if status!=invoice.gr_status:
        require_permission(user,'gr')
        dependent=bool(invoice.gr_number or workflow.rgr_number or workflow.nupco_gr_number or workflow.nupco_invoice_number
            or workflow.hospital_portal_reference or invoice.paid or row.get('marketplace_submission_id'))
        if invoice.gr_status=='GR' and status!='GR' and dependent:
            raise InvoiceValidationError('GR cannot be removed while later workflow or payment evidence depends on it.')
        old={'gr_status':invoice.gr_status,'gr_received_at':invoice.gr_received_at}
        invoice.gr_status=status;invoice.receipt=status in ('GR','POD');invoice.gr_received_at=utcnow()
        record_history(invoice,user,'GR_STATUS_CHANGED',old,{'gr_status':status,'gr_received_at':invoice.gr_received_at,
            'source':'Reference evidence' if family=='asn' and prepared.get('gr_number') else 'Recorded receipt'},reason)
    for key,(owner,date_key) in REFERENCE_DATE_FIELDS.items():
        if key not in prepared:continue
        target=invoice if owner=='invoice' else workflow
        old=getattr(target,key);new=prepared[key]
        if old==new:continue
        if old and not new:
            downstream={'asn_number':(invoice.gr_number,workflow.nupco_invoice_number),
                'gr_number':(workflow.nupco_invoice_number,), 'proforma_number':(workflow.rgr_number,workflow.nupco_gr_number,workflow.nupco_invoice_number),
                'rgr_number':(workflow.nupco_gr_number,workflow.nupco_invoice_number),'nupco_gr_number':(workflow.nupco_invoice_number,),
                'nupco_invoice_number':(invoice.paid,workflow.payment_status!='PENDING'),
                'hospital_portal_reference':(workflow.hospital_approval_status!='PENDING',invoice.paid)}.get(key,())
            if any(downstream):raise InvoiceValidationError(f'{key.replace("_"," ").title()} cannot be cleared while subsequent records depend on it.')
        setattr(target,key,new)
        if new and getattr(workflow,date_key) is None:setattr(workflow,date_key,utcnow())
    if family=='asn':
        if 'asn_delivery_date' in prepared:workflow.asn_delivery_date=_parse_date(prepared['asn_delivery_date'],'ASN Delivery Date')
        if prepared.get('asn_booking_id'):workflow.asn_booking_id=integer(prepared['asn_booking_id'],'ASN Booking ID')
    if family=='hospital':
        workflow.hospital_portal_status='UPLOADED' if workflow.hospital_portal_reference else 'PENDING'
        new=prepared.get('hospital_approval_status',workflow.hospital_approval_status)
        if workflow.hospital_approval_status=='APPROVED' and new!='APPROVED' and workflow.payment_status!='PENDING':
            raise InvoiceValidationError('Hospital approval cannot be removed after received payment.')
        if new!=workflow.hospital_approval_status:
            workflow.hospital_approval_status=new
            if new in ('APPROVED','REJECTED') and workflow.hospital_approval_added_at is None:workflow.hospital_approval_added_at=utcnow()
    if family=='marketplace':_marketplace_change(user,invoice,lines,workflow,prepared,reason)
    # All normal final-submission gates see real staged references and canonical
    # links. No physical delivery, ASN booking or stock movement is created here.
    db.session.flush()
    if family=='marketplace' and workflow.nupco_invoice_number:_final_submission(user,invoice,lines,workflow,prepared,reason)
    new_payment=prepared.get('payment_status',workflow.payment_status);old_payment='PAID' if invoice.paid else workflow.payment_status
    payment_date=_parse_date(prepared.get('payment_date'),'Payment Date')
    if new_payment!=old_payment:
        require_permission(user,'payment')
        if old_payment=='PAID' or old_payment=='PARTIAL' and new_payment=='PENDING':raise InvoiceValidationError('Received payment cannot be erased through status updates.')
        workflow.payment_status=new_payment
        if new_payment in ('PARTIAL','PAID'):
            if workflow.payment_added_at is None:workflow.payment_added_at=utcnow()
            if new_payment=='PAID':invoice.paid=True;invoice.payment_date=payment_date
            db.session.add(InvoicePayment(payment_ref=next_serial_reference('IPY'),invoice_id=invoice.id,status=new_payment,
                previous_status=old_payment,external_reference=workflow.payment_reference,payment_date=payment_date,
                actor_user_id=user.id,actor_name=user.username,reason=reason))
    elif new_payment=='PAID' and _iso(payment_date)!=before.get('payment_date'):
        require_permission(user,'payment')
        if before.get('payment_date'):require_permission(user,'reconcile')
        record_history(invoice,user,'PAYMENT_DATE_CORRECTED',{'payment_date':invoice.payment_date},{'payment_date':payment_date},reason)
        invoice.payment_date=payment_date
    db.session.flush()
    updated=register_row(user,invoice.id);after=_references(updated,workflow)
    after['marketplace_submission_id']=str(updated['marketplace_submission_id']) if updated.get('marketplace_submission_id') else None
    if updated['reference_conflict']:raise InvoiceValidationError(' '.join(message for condition,message in _workflow_conflict_rules(dict(updated)) if condition))
    record_history(invoice,user,'WORKFLOW_IMPORTED' if imported else 'WORKFLOW_UPDATED',before,after,reason)
    _advance(invoice,workflow,user,before_status)
    return invoice


def update_workflow(user,invoice_id,payload):
    if not (permissions(user)['workflow'] or permissions(user)['payment']):raise PermissionError('You do not have permission to update this invoice workflow.')
    _require_version(payload)
    sublist=normalize_sublist(payload.get('sublist'))
    if sublist=='all':raise InvoiceValidationError('Open the applicable invoice operation view to edit status updates.')
    return _apply_workflow_values(user,invoice_id,operation_type=sublist,values=payload.get('values'),
        expected_version=payload['expected_version'],reason=text_value(payload.get('reason'),'Correction reason',2000),imported=False)


def apply_import_workflow(user,invoice_id,*,operation_type,values,expected_version=None,reason=None):
    """Stage a validated import in the caller's transaction; never commit here.

    The import orchestrator locks/revalidates its complete preview first. Missing
    expected_version is reserved for a newly staged header in that transaction.
    """
    return _apply_workflow_values(user,invoice_id,operation_type=operation_type,values=values,
        expected_version=expected_version,reason=text_value(reason,'Import reason',2000),imported=True)


def cancel_invoice(user,invoice_id,payload):
    mode=str(payload.get('mode') or '').upper()
    if mode not in ('FULL','PARTIAL'):raise InvoiceValidationError('Choose Full Cancellation or Partial Cancellation.')
    require_permission(user,'cancel_full' if mode=='FULL' else 'cancel_partial')
    reason=text_value(payload.get('reason'),'Cancellation reason',4000)
    if not reason:raise InvoiceValidationError('A non-empty cancellation reason is required.')
    token=payload.get('idempotency_key')
    if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,100}',token):raise InvoiceValidationError('A valid cancellation confirmation token is required. Reopen the cancellation dialog.')
    requested=payload.get('lines')
    if not isinstance(requested,list) or not requested:raise InvoiceValidationError('Provide cancellation quantities against the exact invoice lines.')
    quantities={}
    for entry in requested:
        if not isinstance(entry,dict):raise InvoiceValidationError('Invalid cancellation line.')
        line_id=integer(entry.get('invoice_line_id'),'Invoice line ID');qty=integer(entry.get('quantity'),'Cancel Qty',allow_zero=True)
        if line_id in quantities:raise InvoiceValidationError('An invoice line may appear only once in a cancellation.')
        quantities[line_id]=qty
    _require_version(payload)
    invoice,lines=_load_invoice(user,invoice_id,lock=True)
    replay=db.session.scalar(select(InvoiceCancellation).where(InvoiceCancellation.invoice_id==invoice_id,InvoiceCancellation.idempotency_key==token))
    if replay:
        saved=dict(db.session.execute(select(InvoiceCancellationLine.invoice_line_id,InvoiceCancellationLine.cancelled_qty).where(InvoiceCancellationLine.cancellation_id==replay.id)).all())
        if replay.mode!=mode or replay.reason!=reason or {k:v for k,v in quantities.items() if v}!=saved:
            raise InvoiceValidationError('This confirmation token was already used for a different cancellation.')
        return invoice
    if payload['expected_version']!=invoice.workflow_version:raise InvoiceValidationError('Invoice quantities changed in another session. Refresh the cancellation dialog.')
    if invoice.status=='CANCELLED' or not any(l.effective_qty for l in lines):raise InvoiceValidationError('The invoice is fully cancelled; there is no quantity left to cancel.')
    available={int(line.id):line.effective_qty for line in lines}
    if set(quantities)-set(available):raise InvoiceValidationError('A submitted invoice line does not belong to this invoice.')
    if any(qty>available[line_id] for line_id,qty in quantities.items()):raise InvoiceValidationError('Cancel Qty exceeds the quantity currently available to cancel.')
    if not any(quantities.values()):raise InvoiceValidationError('Enter at least one positive cancellation quantity.')
    all_remaining=all(quantities.get(line_id,0)==qty for line_id,qty in available.items())
    if mode=='FULL' and not all_remaining:raise InvoiceValidationError('Full Cancellation must select every currently remaining invoice quantity.')
    if mode=='PARTIAL' and all_remaining:raise InvoiceValidationError('All remaining quantities are selected. Choose Full Cancellation.')
    workflow=ensure_workflow(invoice,user);before_status=register_row(user,invoice_id)['workflow_status']
    external=bool(invoice.paid or workflow.payment_status!='PENDING' or workflow.nupco_invoice_number or workflow.rgr_number or workflow.nupco_gr_number or
        workflow.hospital_portal_status=='UPLOADED' or workflow.hospital_approval_status!='PENDING' or
        db.session.scalar(select(InvoiceMarketplaceLink.id).where(InvoiceMarketplaceLink.invoice_id==invoice_id)))
    reconcile_reason=text_value(payload.get('reconciliation_reason'),'Reconciliation reason',4000)
    if external:
        require_permission(user,'reconcile')
        if payload.get('acknowledge_reconciliation') is not True or not reconcile_reason:
            raise InvoiceValidationError('This invoice has external processing or payments. An authorized reconciler must acknowledge the separate external/financial correction and record its reason.')
    before_total=sum((l.effective_value for l in lines),Decimal(0));changed=[]
    for line in lines:
        qty=quantities.get(int(line.id),0)
        if not qty:continue
        previous_value=line.effective_value;previous_qty=line.effective_qty
        line.cancelled_qty=int(line.cancelled_qty)+qty
        changed.append((line,qty,previous_qty,previous_value-line.effective_value))
    after_total=sum((l.effective_value for l in lines),Decimal(0));amount=before_total-after_total
    event=InvoiceCancellation(cancellation_ref=next_serial_reference('ICN'),invoice_id=invoice.id,mode=mode,reason=reason,
        idempotency_key=token,amount=amount,remaining_value=after_total,external_reconciliation_required=external,
        reconciliation_reason=reconcile_reason,actor_user_id=user.id,actor_name=user.username)
    db.session.add(event);db.session.flush()
    refs=iter(reserve_serial_references('ICL',len(changed)))
    for line,qty,previous_qty,value in changed:
        db.session.add(InvoiceCancellationLine(cancellation_line_ref=next(refs),cancellation_id=event.id,invoice_line_id=line.id,
            cancelled_qty=qty,remaining_qty=line.effective_qty,amount=value,original_unit_price=line.unit_price,
            original_net_unit_price=line.net_unit_price,vat_rate=line.vat_rate))
    if all_remaining:
        invoice.status='CANCELLED';invoice.cancel_reason=reason;invoice.cancelled_at=utcnow();invoice.cancelled_by_user_id=user.id
    if external:invoice.external_reconciliation_required=True
    record_history(invoice,user,'INVOICE_'+mode+'_CANCELLED',{'effective_value':before_total,'status':'ACTIVE'},
        {'effective_value':after_total,'status':invoice.status,'cancellation_id':str(event.id),'cancellation_reference':event.cancellation_ref,
            'lines':[{'invoice_line_id':str(l.id),'cancelled_qty':q,'previous_effective_qty':prev,'effective_qty':l.effective_qty} for l,q,prev,v in changed],
            'external_reconciliation_required':external,'reconciliation_reason':reconcile_reason},reason)
    _advance(invoice,workflow,user,before_status)
    return invoice


def review_invoice(user,invoice_id,payload):
    require_permission(user,'review');_require_version(payload)
    reason=text_value(payload.get('reason'),'Review reason',4000)
    if not reason:raise InvoiceValidationError('A documented review reason is required.')
    invoice,lines=_load_invoice(user,invoice_id,lock=True,expected_version=payload['expected_version'],active=True)
    workflow=ensure_workflow(invoice,user);row=register_row(user,invoice_id);before_status=row['workflow_status'];before={};after={}
    allowed={'expected_version','reason','operation_type','invoice_date','currency','lines'}
    if set(payload)-allowed:raise InvoiceValidationError('The review includes unsupported fields.')
    if 'operation_type' in payload:
        selected=normalize_sublist(payload['operation_type'])
        if selected=='all':raise InvoiceValidationError('Select the actual operation type supported by the issued invoice.')
        canonical={operation_key((line.operations_line.po_type.name if line.operations_line.po_type else line.operations_line.type)) for line in lines}
        if selected not in canonical and canonical!={'review'}:
            raise InvoiceValidationError('The reviewed operation type must match a canonical operation type on this invoice’s PO lines.')
        if any((workflow.rgr_number,workflow.nupco_gr_number,workflow.nupco_invoice_number,workflow.hospital_portal_status=='UPLOADED')) and selected!=row['operation_type']:
            raise InvoiceValidationError('An invoice with downstream processing cannot be reclassified without a separate financial/external reconciliation.')
        before['operation_type']=row['operation_type'];after['operation_type']=selected
        workflow.resolved_operation_type=selected;workflow.classification_reason=reason;workflow.classified_by_user_id=user.id;workflow.classified_at=utcnow()
    if 'invoice_date' in payload:
        actual=_parse_date(payload['invoice_date'],'Original Invoice Date')
        if actual is None:raise InvoiceValidationError('Enter the actual original Invoice Date.')
        if invoice.invoice_date and invoice.invoice_date!=actual:require_permission(user,'reconcile')
        before['invoice_date']=invoice.invoice_date;after['invoice_date']=actual;invoice.invoice_date=actual
    if 'currency' in payload:
        currency=str(payload['currency'] or '').strip().upper()
        if not re.fullmatch(r'[A-Z]{3}',currency):raise InvoiceValidationError('Enter the actual three-letter invoice currency code.')
        if invoice.currency and invoice.currency!=currency:raise InvoiceValidationError('An established issued currency cannot be changed by metadata review.')
        before['currency']=invoice.currency;after['currency']=currency;invoice.currency=currency
    if 'lines' in payload:
        if not isinstance(payload['lines'],list):raise InvoiceValidationError('Invalid financial review lines.')
        byid={int(l.id):l for l in lines};seen=set();line_changes=[]
        for data in payload['lines']:
            if not isinstance(data,dict):raise InvoiceValidationError('Invalid financial review line.')
            iid=integer(data.get('invoice_line_id'),'Invoice line ID')
            if iid not in byid or iid in seen:raise InvoiceValidationError('Review each exact invoice line only once.')
            seen.add(iid);line=byid[iid]
            try:vat=Decimal(str(data.get('vat_rate')))
            except (InvalidOperation,ValueError):raise InvoiceValidationError('VAT must be a finite percentage from 0 to 100.') from None
            if not vat.is_finite() or vat<0 or vat>100 or vat.as_tuple().exponent < -3:raise InvoiceValidationError('VAT must be a finite percentage from 0 to 100 with at most three decimals.')
            if not line.financial_review_required and line.vat_rate!=vat:raise InvoiceValidationError('Established historical VAT snapshots cannot be overwritten by metadata review.')
            net=(Decimal(line.unit_price)/(Decimal(1)+vat/Decimal(100))).quantize(Decimal('0.000000001'),rounding=ROUND_HALF_UP)
            before_value=line.effective_value
            original_net=(Decimal(line.invoice_qty)*net).quantize(MONEY,rounding=ROUND_HALF_UP)
            original_total=original_net+(original_net*vat/100).quantize(MONEY,rounding=ROUND_HALF_UP)
            if original_total!=Decimal(line.line_value):raise InvoiceValidationError('The entered VAT does not reconcile to the original issued line value at canonical currency precision. Correct the source financial record through the existing reconciliation process.')
            old={'vat_rate':_json(line.vat_rate),'net_unit_price':_json(line.net_unit_price)}
            line.vat_rate=vat;line.net_unit_price=net;line.financial_review=False
            if line.effective_value!=before_value and line.cancelled_qty:
                raise InvoiceValidationError('VAT review would change an already-cancelled line’s remaining value. Financial reconciliation is required.')
            line_changes.append({'invoice_line_id':str(iid),'previous':old,'new':{'vat_rate':str(vat),'net_unit_price':str(net)}})
        after['line_reviews']=line_changes
    if not after:raise InvoiceValidationError('Choose the actual missing information to review.')
    record_history(invoice,user,'LEGACY_INFORMATION_REVIEWED',before,after,reason)
    _advance(invoice,workflow,user,before_status)
    return invoice


def export_data(user,filters):
    """Bounded server-side batches, one financial row per invoice plus audit sheets."""
    require_permission(user,'export');money=not permissions(user)['money_hidden'];r=_base_register(user)
    stmt=_filters_query(r,filters).order_by(r.c.id)
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from io import BytesIO
    workbook=Workbook(write_only=True);register=workbook.create_sheet('Invoices');items=workbook.create_sheet('Invoice Lines')
    cancellations=workbook.create_sheet('Cancellation History');remarks_sheet=workbook.create_sheet('Remarks')
    history_sheet=workbook.create_sheet('Status History');payments_sheet=workbook.create_sheet('Payments')
    def cell_value(value):
        # Excel retains only fifteen significant decimal digits in numeric cells.
        # Keep large quantities and financial decimals exact as explicit text.
        if isinstance(value,int) and not isinstance(value,bool) and abs(value)>999999999999999:value=str(value)
        if isinstance(value,Decimal) and len(value.normalize().as_tuple().digits)>15:value=str(value)
        # Force untrusted strings to actual XLSX text, never executable formulas.
        if isinstance(value,str) and value.startswith(('=','+','-','@')):
            cell=WriteOnlyCell(register,value=value);cell.data_type='s';return cell
        return value
    def append(sheet,row):sheet.append([cell_value(v) for v in row])
    extra_fields=[('ASN Added Date','asn_added_at','date'),('GR Added Date','gr_added_at','date'),('Proforma Added Date','proforma_added_at','date'),
        ('GR Received Date/Time','gr_received_at','time'),('Marketplace Status','marketplace_status','raw'),('Marketplace Added Date','marketplace_added_at','date'),
        ('Marketplace Approved Date','marketplace_approved_at','date'),('Hospital Portal Status','hospital_portal_status','raw'),
        ('Hospital Portal Reference','hospital_portal_reference','raw'),('Hospital Portal Added Date','hospital_portal_added_at','date'),
        ('Hospital Approval Status','hospital_effective_status','raw'),('Historical Hospital Approval Reference','hospital_approval_reference','raw'),
        ('Hospital Approval Added Date','hospital_approval_added_at','date'),('Payment Reference','payment_reference','raw'),('Payment Added Date','payment_added_at','date'),
        ('Original Quantity','original_qty','raw'),('Effective Quantity','total_qty','raw'),('Review Required','review_required','raw'),
        ('External Reconciliation Required','external_reconciliation_required','raw'),('SUS Number — Legacy Reference','sus_number','raw'),
        ('Derived Workflow Position','reference_status','reference')]
    append(register,['Invoice Number','Invoice Date','Operation Type','Facility','Area','PO Number','ASN / Proforma Number','ASN Delivery Date','GR Status',
        'RGR Number','RGR Added Date','Marketplace Reference','GR Number','NUPCO GR Number','NUPCO GR Added Date','NUPCO Invoice Number','NUPCO Invoice Added Date',
        'Issued Invoice Value Incl VAT','Effective Invoice Value Incl VAT','Currency','Payment Status','Payment Date','Current Workflow Status','Pending Days','Cancellation Status','Remarks']+[field[0] for field in extra_fields]+['Invoice ID'])
    append(items,['Invoice Number','Line Reference','PO Line','Item Code','Item Name','Original Qty','Effective Qty','Unit Price Excl VAT','VAT (%)','Issued Value Incl VAT','Effective Value Incl VAT','Issued Unit Price Incl VAT','Financial Review','Invoice ID','Invoice Line ID'])
    append(cancellations,['Invoice Number','Cancellation Reference','Type','Cancelled By','Date/Time','Reason','Item Code','Item Name','Cancelled Qty','Remaining Qty','Cancelled Value Incl VAT','External Reconciliation Required','Reconciliation Reason','Cancellation ID','Cancellation Line ID'])
    append(remarks_sheet,['Invoice Number','Remark Reference','Remarker','Date/Time','Remark','Legacy','Invoice ID'])
    append(history_sheet,['Invoice Number','History Reference','Action','User','Date/Time','Previous Values','New Values','Reason','Invoice ID'])
    append(payments_sheet,['Invoice Number','Payment Reference','Status','External Reference','Amount','Payment Date','User','Legacy','Invoice ID'])
    import json
    offset=0
    while True:
        rows=db.session.execute(stmt.limit(200).offset(offset)).mappings().all()
        if not rows:break
        ids=[int(row['id']) for row in rows];byid={int(row['id']):row for row in rows};remarks=defaultdict(list)
        for rm in db.session.scalars(select(InvoiceRemark).where(InvoiceRemark.invoice_id.in_(ids),InvoiceRemark.removed_at.is_(None)).order_by(InvoiceRemark.id.desc())):
            remarks[int(rm.invoice_id)].append(rm.text)
            append(remarks_sheet,[byid[int(rm.invoice_id)]['invoice_number'],rm.remark_ref,'Legacy author unconfirmed' if rm.legacy else rm.actor_name,_time_display(rm.created_at) or 'Date not recorded',rm.text,rm.legacy,str(rm.invoice_id)])
        for row in rows:
            c=_card(row,money=money)
            append(register,[c['invoice_number'],c['invoice_date_display'],c['operation_label'],c['facility'],c['area'],c['po_number'],c['asn_proforma_number'],_date_display(row['asn_delivery_date']),c['gr_status_label'],
                row['rgr_number'],_date_display(row['rgr_added_at']),row['marketplace_reference'],row['gr_number'],row['nupco_gr_number'],_date_display(row['nupco_gr_added_at']),row['nupco_invoice_number'],_date_display(row['nupco_invoice_added_at']),
                Decimal(c['issued_value']) if money else None,Decimal(c['invoice_value']) if money else None,c['currency'],c['payment_status'],_date_display(row['payment_date']),c['workflow_label'],c['pending_days'],c['cancellation_status'],'\n\n'.join(remarks[int(row['id'])])]
                +[(_date_display(row[key]) if kind=='date' else _time_display(row[key]) if kind=='time' else REFERENCE_LABELS.get(row[key],row[key]) if kind=='reference' else row[key]) for label,key,kind in extra_fields]+[str(row['id'])])
        for line in db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id.in_(ids)).options(joinedload(InvoiceLine.item),joinedload(InvoiceLine.operations_line)).order_by(InvoiceLine.invoice_id,InvoiceLine.id)):
            review=line.financial_review_required
            append(items,[byid[int(line.invoice_id)]['invoice_number'],line.line_ref,line.operations_line.line_number,line.item.item_code,line.item.item_name,line.invoice_qty,line.effective_qty,
                ('Requires Review' if review else line.net_unit_price) if money else None,'Requires Review' if review else line.vat_rate,
                line.line_value if money else None,line.effective_value if money else None,line.unit_price if money else None,review,str(line.invoice_id),str(line.id)])
        for event,line,item in db.session.execute(select(InvoiceCancellation,InvoiceCancellationLine,Item).join(InvoiceCancellationLine,InvoiceCancellationLine.cancellation_id==InvoiceCancellation.id)
            .join(InvoiceLine,InvoiceLine.id==InvoiceCancellationLine.invoice_line_id).join(Item,Item.id==InvoiceLine.item_id).where(InvoiceCancellation.invoice_id.in_(ids)).order_by(InvoiceCancellation.id,InvoiceCancellationLine.id)):
            append(cancellations,[byid[int(event.invoice_id)]['invoice_number'],event.cancellation_ref,event.mode,event.actor_name,_time_display(event.created_at),event.reason,item.item_code,item.item_name,line.cancelled_qty,line.remaining_qty,line.amount if money else None,event.external_reconciliation_required,event.reconciliation_reason,str(event.id),str(line.id)])
        for h in db.session.scalars(select(InvoiceHistory).where(InvoiceHistory.invoice_id.in_(ids)).order_by(InvoiceHistory.id)):
            append(history_sheet,[byid[int(h.invoice_id)]['invoice_number'],h.history_ref,h.action,h.actor_name,_time_display(h.created_at),json.dumps(_public_history(h.previous_values,money),ensure_ascii=False),json.dumps(_public_history(h.new_values,money),ensure_ascii=False),h.reason,str(h.invoice_id)])
        for p in db.session.scalars(select(InvoicePayment).where(InvoicePayment.invoice_id.in_(ids)).order_by(InvoicePayment.id)):
            append(payments_sheet,[byid[int(p.invoice_id)]['invoice_number'],p.payment_ref,p.status,p.external_reference,p.amount if money else None,_date_display(p.payment_date),'Legacy author unconfirmed' if p.legacy else p.actor_name,p.legacy,str(p.invoice_id)])
        offset+=len(rows)
    output=BytesIO();workbook.save(output);output.seek(0);return output
