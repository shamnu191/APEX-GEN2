"""Canonical Healthcare invoice workflows, atomic mutations and bounded registers.

The legacy issued header/lines remain the financial source. New rows describe
workflow and correction history; none creates stock or another invoice master.
"""
from __future__ import annotations
from apex_runtime.action_registry import destination as action_destination

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import math
import re

from flask import url_for
from sqlalchemy import Text, and_, case, cast, false, func, literal, not_, or_, select
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import joinedload, aliased
from sqlalchemy.sql.selectable import SelectBase

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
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
from .services import InvoiceValidationError, canonical_invoice_currency

MONEY = Decimal('0.001')
OPERATIONS = (
    ('bags_tender','Bags Tender','asn'), ('direct_purchase','Direct Purchase','asn'),
    ('formula_tender','Formula Tender','asn'), ('celiac_tender','Celiac Tender','rgr'),
    ('low_protein_tender','Low Protein Tender','rgr'), ('gluten_free_tender','Gluten Free Tender','rgr'),
    ('marketplace','Marketplace','marketplace'), ('hospital_po','Hospital PO','hospital'),
    ('direct_customers','Direct Customers','direct'),
)
OPERATION_BY_KEY = {key:{'key':key,'label':label,'workflow':family} for key,label,family in OPERATIONS}
OPERATION_BY_KEY['mixed'] = {'key':'mixed','label':'Multiple','workflow':'mixed'}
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
    'pod_pending':'POD Pending',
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
    'pod_pending':'Record the customer POD when received',
}
QUEUE_SETS = {
    'all': ('all','no_gr_pod','pod_received','gr_received','ready_marketplace','ready_rgr','ready_invoice_upload','payment_pending','partial'),
    'asn': ('all','reference_missing','waiting_gr','ready_invoice_upload','payment_pending','paid','partial'),
    'rgr': ('all','gr_pending','proforma_missing','ready_rgr','rgr_awaiting_gr','ready_invoice_upload','payment_pending','paid','partial'),
    'marketplace': ('all','gr_pending','ready_marketplace','marketplace_submitted','nupco_gr_pending','ready_invoice_upload','payment_pending','paid','partial'),
    'hospital': ('all','gr_pending','awaiting_upload','awaiting_hospital_approval','correction_required','payment_pending','paid','partial'),
    'direct': ('all','no_gr_pod','pod_received','payment_pending','paid','partial'),
    'mixed': ('all','gr_pending','ready_invoice_upload','payment_pending','paid','partial'),
    'cancelled': ('all',),
}
GR_LABELS = {'NO':'No GR/POD','POD':'POD Received','GR':'GR Received','REVIEW':'Receipt Needs Review'}
REFERENCE_LABELS = {'asn_reference_missing':'ASN Reference Missing','waiting_gr':'Waiting GR',
    'proforma_missing':'Proforma Reference Missing','pending':'Pending','submitted':'Submitted',
    'approved':'Approved','awaiting_upload':'Awaiting Upload','rejected':'Rejected','review':'Review Required'}
REFERENCE_LABELS.update({'pod_pending':'POD Pending','pod_received':'POD Received'})


def workflow_label(operation_type,status):
    if operation_type=='cancelled' and status=='all':return 'Cancelled Invoices'
    if operation_type=='direct_customers' and status=='no_gr_pod':return 'No POD'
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
    direct = v('operation_type') == 'direct_customers'
    non_asn_submission = either(both(rgr, either(has('rgr_number'),has('nupco_gr_number'),has('nupco_invoice_number'))),
        both(mp, either(has('marketplace_reference'),has('nupco_gr_number'),has('nupco_invoice_number'))),
        both(hospital, has('hospital_portal_reference')))
    rules = [
        (both(asn,has('gr_number'),v('gr_status','NO')!='GR'), 'The recorded NUPCO GR conflicts with the ASN receipt status. Review the actual receipt evidence.'),
        (both(asn,has('gr_number'),negate(has('asn_number'))), 'The NUPCO GR has no corresponding ASN reference.'),
        (both(asn,has('nupco_invoice_number'),either(negate(has('asn_number')),negate(has('gr_number')),negate(has('asn_delivery_date')))), 'The recorded final NUPCO invoice lacks required ASN, delivery date or NUPCO GR evidence.'),
        (both(non_asn_submission,v('gr_status','NO')!='GR'), 'The recorded submission lacks its separate hospital GR. NUPCO GR does not create hospital receipt history.'),
        (both(rgr,has('rgr_number'),negate(has('proforma_number'))), 'The recorded RGR lacks its required Proforma reference.'),
        (both(rgr,has('nupco_gr_number'),negate(has('rgr_number'))), 'The NUPCO GR has no corresponding RGR reference.'),
        (both(rgr,has('nupco_invoice_number'),either(negate(has('proforma_number')),negate(has('rgr_number')),negate(has('nupco_gr_number')))), 'The final NUPCO invoice lacks required RGR workflow evidence.'),
        (both(mp,has('nupco_gr_number'),negate(has('marketplace_reference'))), 'The NUPCO GR has no reliable canonical Marketplace submission relationship.'),
        (both(mp,v('marketplace_stored_status','SUBMITTED')=='APPROVED',negate(v('marketplace_approval_evidence',False))), 'A historical Marketplace approval has no corresponding NUPCO GR evidence. Its approval event is retained for review.'),
        (both(mp,has('nupco_invoice_number'),negate(v('final_submission_recorded',False))), 'The final NUPCO invoice lacks its canonical invoice submission relationship.'),
        (both(hospital,v('hospital_approval_status','PENDING')!='PENDING',negate(has('hospital_portal_reference'))), 'The hospital approval decision has no corresponding upload reference.'),
        (both(hospital,v('hospital_portal_status','PENDING')=='UPLOADED',negate(has('hospital_portal_reference'))), 'The historical hospital upload has no recorded upload reference.'),
        (both(negate(direct),either(v('paid',False),v('payment_status','PENDING')!='PENDING'),either(both(hospital,v('hospital_approval_status','PENDING')!='APPROVED'),both(negate(hospital),negate(has('nupco_invoice_number'))))), 'Recorded payment lacks the required approved hospital submission or final NUPCO invoice evidence.'),
        (both(direct,v('gr_status','NO')=='GR'), 'Direct Customers accepts No or POD; a GR receipt requires review of the saved document.'),
        (both(either(v('paid',False),v('payment_status','PENDING')=='PAID'),negate(has('payment_date'))), 'The actual historical Payment Date is unrecorded; the payment recording timestamp cannot replace it.'),
    ]
    # Explicit Historical Excel evidence is not required to satisfy today's
    # operational sequence. Invoice identity/financial rules remain independent.
    historical = v('historical_document_import', False)
    return [(both(negate(historical), condition), message) for condition, message in rules]


def workflow_projection(values, *, sql=False):
    """One authoritative reference-derived workflow for every Invoice surface.

    Marketplace readiness follows this invoice's own submission evidence.
    Direct Customers has an independent POD/payment lifecycle with no upload.
    """
    v, has, both, either, negate = _rule_operators(values, sql)
    asn = v('operation_type').in_(ASN_TYPES) if sql else v('operation_type') in ASN_TYPES
    rgr = v('operation_type').in_(RGR_TYPES) if sql else v('operation_type') in RGR_TYPES
    mp, hospital = v('operation_type') == 'marketplace', v('operation_type') == 'hospital_po'
    direct = v('operation_type') == 'direct_customers'
    mixed = v('operation_type') == 'mixed'
    historical = v('historical_document_import', False)
    choose = (lambda rules, default: case(*rules, else_=default)) if sql else (lambda rules, default: next((result for condition,result in rules if condition),default))
    conflicts = either(*[condition for condition,_ in _workflow_conflict_rules(values,sql=sql)])
    review = either(v('operation_type')=='review',v('gr_status','NO')=='REVIEW',v('financial_review',False),
        v('historical_status_review',False),
        negate(has('invoice_date')),negate(has('currency')),conflicts)
    mp_ready = both(v('po_count',0)==1,
        has('marketplace_reference'),has('nupco_gr_number'),v('gr_status','NO')=='GR',negate(v('financial_review',False)),negate(v('external_reconciliation_required',False)))
    reference = choose([
        (both(historical,either(has('nupco_invoice_number'),v('hospital_approval_status','PENDING')=='APPROVED')),'approved'),
        (both(historical,either(has('asn_number'),has('proforma_number'),has('rgr_number'),has('marketplace_reference'),has('hospital_portal_reference'))),'submitted'),
        (both(historical,negate(direct)),'pending'),
        (both(mixed,either(has('nupco_invoice_number'),has('hospital_portal_reference'))),'approved'),(mixed,'pending'),
        (both(direct,v('gr_status','NO')=='POD'),'pod_received'),(direct,'pod_pending'),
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
        (both(historical,either(v('payment_status','PENDING')=='PARTIAL',has('nupco_invoice_number'),v('hospital_approval_status','PENDING')=='APPROVED')),'payment_pending'),
        (both(historical,negate(direct),v('gr_status','NO')!='GR'),'gr_pending'),
        (both(historical,negate(direct)),'ready_invoice_upload'),
        (both(mixed,v('gr_status','NO')!='GR'),'gr_pending'),
        (both(mixed,either(has('nupco_invoice_number'),has('hospital_portal_reference'))),'payment_pending'),(mixed,'ready_invoice_upload'),
        (both(direct,v('gr_status','NO')!='POD'),'pod_pending'),(direct,'payment_pending'),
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
        (both(mp,mp_ready),'ready_invoice_upload'),(mp,'review_required'),
        (negate(has('hospital_portal_reference')),'ready_invoice_upload'),
        (v('hospital_approval_status','PENDING')=='REJECTED','correction_required'),
        (v('hospital_approval_status','PENDING')!='APPROVED','awaiting_hospital_approval')], 'payment_pending')
    upload_recorded=either(both(hospital,either(has('hospital_portal_reference'),v('hospital_portal_status','PENDING')=='UPLOADED')),
        both(negate(hospital),has('nupco_invoice_number')))
    uploaded=either(both(historical,upload_recorded),both(v('gr_status','NO')=='GR',either(
        both(mixed,either(has('nupco_invoice_number'),has('hospital_portal_reference'))),
        both(hospital,has('hospital_portal_reference')),
        both(asn,has('nupco_invoice_number'),has('asn_number'),has('asn_delivery_date'),has('gr_number')),
        both(rgr,has('nupco_invoice_number'),has('proforma_number'),has('rgr_number'),has('nupco_gr_number')),
        both(mp,has('nupco_invoice_number'),has('marketplace_reference'),has('nupco_gr_number'),v('final_submission_recorded',False)))))
    return {'workflow_status':status,'reference_status':reference,'review_required':review,
        'reference_conflict':conflicts,'marketplace_final_ready':mp_ready,
        'gr_complete':either(both(direct,v('gr_status','NO')=='POD'),both(negate(direct),v('gr_status','NO')=='GR')),
        'upload_recorded':upload_recorded,'uploaded_complete':uploaded,
        'paid_complete':either(v('paid',False),v('payment_status','PENDING')=='PAID'),
        'hospital_effective_status':choose([(both(hospital,either(has('hospital_portal_reference'),v('historical_document_import',False)),v('hospital_approval_status','PENDING')=='APPROVED'),'APPROVED'),
            (both(hospital,either(has('hospital_portal_reference'),v('historical_document_import',False)),v('hospital_approval_status','PENDING')=='REJECTED'),'REJECTED'),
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
    values['amend']=bool(values['create'] and values['workflow'])
    values['pdf']=bool(values['view'] and values['export'] and not values['money_hidden'])
    return values


def require_permission(user,key):
    if not permissions(user).get(key):
        raise PermissionError('You do not have permission to perform this invoice action.')


def normalize_sublist(value):
    value=str(value or 'all').strip().lower().replace('-','_')
    if value not in {'all','cancelled',*OPERATION_BY_KEY}:
        raise InvoiceValidationError('Choose a valid invoice sublist.')
    return value


def view_family(sublist):
    return sublist if sublist in ('all','cancelled') else OPERATION_BY_KEY[sublist]['workflow']


def fully_cancelled_predicate(register):
    return or_(register.c.status=='CANCELLED',register.c.total_qty<=0)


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
        return {key:('Restricted' if not money and (str(key).lower() == 'vat_rate' or any(token in str(key).lower() for token in ('price','amount','value'))) else _public_history(item,money)) for key,item in value.items()}
    if isinstance(value,list):return [_public_history(item,money) for item in value]
    # JSON numeric parsing in browsers cannot preserve the whole BIGINT range.
    # Change only the public representation; the stored audit remains original.
    if isinstance(value,int) and not isinstance(value,bool) and abs(value)>9007199254740991:return str(value)
    return value


def record_history(invoice,user,action,before,after,reason=None, *, history_reference=None):
    row=InvoiceHistory(history_ref=history_reference or next_serial_reference('IHT'),invoice_id=invoice.id,action=action,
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
    from .delivery import delivery_register_subquery, delivery_status_expression
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_transfer_refs_subquery
    from .line_workflows import canonical_operation_expr
    op=canonical_operation_expr()
    actual_type=case((InvoiceLine.operations_order_line_id.is_(None),'Direct Customers'),else_=func.coalesce(POType.name,OperationsOrderLine.type,'Review Required'))
    line_ids=order_ids=None
    if invoice_ids is not None:
        if not isinstance(invoice_ids,SelectBase):invoice_ids=tuple(invoice_ids)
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
    # Retired amendment lines remain in issued history and authorization checks.
    # Current active metadata follows only effective financial lines; cancelled
    # records retain all of their actual historical source references.
    current_line=or_(Invoice.status=='CANCELLED',InvoiceLine.effective_qty>0)
    before_cancel_qty=func.greatest(0,InvoiceLine.invoice_qty+InvoiceLine.amendment_qty_delta)
    before_cancel_net=func.round(before_cancel_qty*InvoiceLine.net_unit_price,3)
    before_cancel_value=case((~InvoiceLine.financial_review_required,
        before_cancel_net+func.round(before_cancel_net*InvoiceLine.vat_rate/100,3)),
        else_=func.round(before_cancel_qty*InvoiceLine.unit_price,3))
    line_stmt=(select(InvoiceLine.invoice_id.label('invoice_id'),func.count(InvoiceLine.id).filter(InvoiceLine.effective_qty > 0).label('item_count'),
        func.coalesce(func.sum(InvoiceLine.invoice_qty).filter(InvoiceLine.created_amendment_id.is_(None)),0).label('original_qty'),func.sum(InvoiceLine.effective_qty).label('total_qty'),
        func.sum(before_cancel_qty).label('pre_cancellation_qty'),func.sum(before_cancel_value).label('pre_cancellation_value'),
        func.sum(InvoiceLine.cancelled_qty).label('cancelled_qty'),func.coalesce(func.sum(InvoiceLine.line_value).filter(InvoiceLine.created_amendment_id.is_(None)),0).label('issued_value'),
        func.sum(InvoiceLine.effective_value).label('invoice_value'),func.count(func.distinct(op)).filter(current_line).label('operation_count'),
        func.min(op).filter(current_line).label('operation_candidate'),
        func.count(func.distinct(actual_type)).filter(current_line).label('po_type_count'),
        func.min(actual_type).filter(current_line).label('po_type_candidate'),
        func.bool_or(op=='review').filter(current_line).label('invalid_operation'),
        func.array_agg(func.distinct(op)).filter(current_line).label('operation_types'),
        func.bool_and(InvoiceLine.delivery_classification=='HISTORICAL').label('historical_classification'),func.bool_or(InvoiceLine.financial_review_required).filter(current_line).label('financial_review'),
        func.string_agg(func.distinct(OperationsOrder.external_po_number),', ').filter(current_line).label('po_number'),
        func.count(func.distinct(OperationsOrder.id)).filter(current_line).label('po_count'),func.min(OperationsOrder.id).filter(current_line).label('po_id'),
        func.string_agg(func.distinct(func.coalesce(InvoiceLine.hospital_store_snapshot,OperationsOrderLine.facility_name,OperationsOrderLine.hospital)),', ').filter(current_line).label('facility'),
        func.string_agg(func.distinct(OperationsOrderLine.area),', ').filter(current_line).label('area'),
        func.bool_and(or_(InvoiceLine.effective_qty==0,func.coalesce(OperationsOrderLine.delivered,0)+func.coalesce(doe.c.doe_qty,0)>=func.coalesce(coverage.c.required_delivery_qty,InvoiceLine.effective_qty))).label('delivery_confirmed'),
        func.max(delivered_at.c.at).label('delivered_at'),func.bool_and(func.coalesce(completion.c.complete,False)).label('po_complete'))
        .join(Invoice,Invoice.id==InvoiceLine.invoice_id)
        .outerjoin(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id)
        .outerjoin(OperationsOrder,OperationsOrder.id==InvoiceLine.operations_order_id)
        .join(Item,Item.id==InvoiceLine.item_id).outerjoin(POType,POType.id==OperationsOrderLine.po_type_id)
        .outerjoin(coverage,coverage.c.invoice_line_id==InvoiceLine.id).outerjoin(completion,completion.c.order_id==OperationsOrder.id).outerjoin(delivered_at,delivered_at.c.line_id==OperationsOrderLine.id)
        .outerjoin(doe,doe.c.operations_order_line_id==OperationsOrderLine.id))
    # Treat an invoice as one record: do not disclose its hidden lines/totals.
    from .access import invoice_line_scope_predicate
    allowed=invoice_line_scope_predicate(user)
    if invoice_ids is not None:line_stmt=line_stmt.where(InvoiceLine.invoice_id.in_(invoice_ids))
    # An unassigned line can make the Sales scope SQL predicate NULL. PostgreSQL
    # bool_and ignores NULLs, so require an explicit True for every invoice line.
    line_stmt=line_stmt.group_by(InvoiceLine.invoice_id).having(func.bool_and(func.coalesce(allowed,False)))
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
    effective_operation=case((and_(lines.c.po_type_count>1,~lines.c.invalid_operation),'mixed'),
        (InvoiceWorkflow.resolved_operation_type.is_not(None),InvoiceWorkflow.resolved_operation_type),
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
        .where(InvoicePayment.status=='PAID',InvoicePayment.payment_date.is_not(None),InvoicePayment.invoice_line_id.is_(None)))
    if invoice_ids is not None:paid_stmt=paid_stmt.where(InvoicePayment.invoice_id.in_(invoice_ids))
    last_paid_date=paid_stmt.group_by(InvoicePayment.invoice_id).subquery('invoice_actual_payment_date')
    paid_record=aliased(InvoicePayment,name='invoice_paid_date_record')
    cancelled_stmt=select(InvoiceCancellation.invoice_id.label('invoice_id'),func.max(InvoiceCancellation.id).label('cancellation_id'))
    if invoice_ids is not None:cancelled_stmt=cancelled_stmt.where(InvoiceCancellation.invoice_id.in_(invoice_ids))
    last_cancellation=cancelled_stmt.group_by(InvoiceCancellation.invoice_id).subquery('invoice_last_cancellation')
    cancellation_record=aliased(InvoiceCancellation,name='invoice_last_cancellation_record')
    cancellation_actor=aliased(User,name='invoice_cancellation_actor')
    physical=delivery_register_subquery(invoice_ids)
    transfer_refs=invoice_transfer_refs_subquery('invoice_register_transfer_refs')
    from .historical_upload import EVIDENCE_ACTIONS as historical_import_actions
    historical = (select(InvoiceHistory.new_values).where(InvoiceHistory.invoice_id==Invoice.id,
        InvoiceHistory.action.in_(historical_import_actions)).order_by(InvoiceHistory.created_at.desc(),InvoiceHistory.id.desc())
        .limit(1).correlate(Invoice).lateral('invoice_historical_document_evidence'))
    historical_import = and_(lines.c.historical_classification,
        historical.c.new_values['classification'].astext=='HISTORICAL')
    marketplace_override=and_(historical_import,func.coalesce(
        historical.c.new_values['manual_overrides'].op('?')('marketplace_reference'),False))
    base=(select(Invoice.id.label('id'),Invoice.invoice_number,Invoice.invoice_date,Invoice.currency,Invoice.created_at,
        Invoice.gr_status,Invoice.gr_received_at,or_(Invoice.paid,func.coalesce(InvoiceWorkflow.payment_status=='PAID',False)).label('paid'),
        case((historical_import,Invoice.payment_date),
            else_=func.coalesce(Invoice.payment_date,paid_record.payment_date)).label('payment_date'),Invoice.status,
        func.coalesce(Invoice.cancelled_at,cancellation_record.created_at).label('cancelled_at'),
        func.coalesce(cancellation_record.actor_name,cancellation_actor.username).label('cancelled_by'),
        Invoice.cancelled_by_user_id,func.coalesce(Invoice.cancel_reason,cancellation_record.reason).label('cancel_reason'),
        Invoice.workflow_version,Invoice.external_reconciliation_required,Invoice.asn_number,Invoice.gr_number,Invoice.sus_number,
        *[c for c in lines.c if c.name not in ('invoice_id','facility','area')],
        func.coalesce(func.nullif(func.btrim(Invoice.customer_name),''),lines.c.facility).label('facility'),
        func.coalesce(lines.c.area,Invoice.city).label('area'),
        func.coalesce(func.nullif(func.btrim(Invoice.customer_name),''),lines.c.facility).label('customer_name'),
        Invoice.city,Invoice.customer_reference,
        *[c for c in physical.c if c.name!='invoice_id'],
        func.coalesce(transfer_refs.c.transfer_count,0).label('transfer_count'),
        transfer_refs.c.first_reference.label('transfer_first_reference'),
        transfer_refs.c.references.label('transfer_references'),transfer_refs.c.transfer_ids,
        effective_operation.label('operation_type'),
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
        case((marketplace_override,InvoiceWorkflow.marketplace_reference),else_=func.coalesce(
            InvoiceWorkflow.marketplace_reference,MarketplaceSubmission.external_reference,case((historical_import,
            historical.c.new_values['values']['marketplace_reference'].astext),else_=None))).label('marketplace_reference'),
        MarketplaceSubmission.submitted_at.label('marketplace_added_at'),
        func.coalesce(historical_import,False).label('historical_document_import'),
        and_(func.coalesce(historical_import,False),
            func.coalesce(historical.c.new_values['legacy_status_values'].astext,'{}')!='{}').label('historical_status_review'),
        MarketplaceSubmission.approved_at.label('marketplace_approved_at'),func.coalesce(slots.c.used,0).label('marketplace_used'),
        func.coalesce(slots.c.joinable,0).label('marketplace_joinable'),func.coalesce(slots.c.all_approved,False).label('submissions_approved'),
        func.coalesce(sibling.c.all_ready,False).label('marketplace_siblings_ready'))
        .join(lines,lines.c.invoice_id==Invoice.id).join(physical,physical.c.invoice_id==Invoice.id)
        .outerjoin(transfer_refs,transfer_refs.c.invoice_id==Invoice.id).outerjoin(InvoiceWorkflow,InvoiceWorkflow.invoice_id==Invoice.id)
        .outerjoin(historical,literal(True))
        .outerjoin(last_paid_date,last_paid_date.c.invoice_id==Invoice.id).outerjoin(paid_record,paid_record.id==last_paid_date.c.payment_id)
        .outerjoin(last_cancellation,last_cancellation.c.invoice_id==Invoice.id)
        .outerjoin(cancellation_record,cancellation_record.id==last_cancellation.c.cancellation_id)
        .outerjoin(cancellation_actor,cancellation_actor.id==Invoice.cancelled_by_user_id)
        .outerjoin(InvoiceMarketplaceLink,InvoiceMarketplaceLink.invoice_id==Invoice.id)
        .outerjoin(MarketplaceSubmission,MarketplaceSubmission.id==InvoiceMarketplaceLink.submission_id)
        .outerjoin(submission_evidence,submission_evidence.c.submission_id==MarketplaceSubmission.id)
        .outerjoin(slots,slots.c.po_id==lines.c.po_id).outerjoin(sibling,sibling.c.po_id==lines.c.po_id)).subquery('invoice_register_base')
    projection=workflow_projection(base.c,sql=True)
    projection['physical_delivery_status']=delivery_status_expression(base.c)
    derived=select(base,*[value.label(key) for key,value in projection.items()]).subquery('invoice_register_status')
    since=case((derived.c.last_status==derived.c.workflow_status,derived.c.pending_since),else_=func.greatest(
        derived.c.gr_received_at,derived.c.asn_added_at,derived.c.gr_added_at,derived.c.proforma_added_at,derived.c.rgr_added_at,
        derived.c.nupco_gr_added_at,derived.c.nupco_invoice_added_at,derived.c.marketplace_added_at,derived.c.marketplace_approved_at,
        derived.c.hospital_portal_added_at,derived.c.hospital_approval_added_at))
    # An unknown historical stage date stays unknown rather than invoice-age fiction.
    since=case((derived.c.workflow_status.in_(('paid','cancelled')),None),else_=since)
    return select(derived,since.label('action_pending_since')).subquery('invoice_register')


def _operation_predicate(register,operation):
    """One parent can belong to several source-type views without row joins."""
    return or_(register.c.operation_type==operation,
        cast(register.c.operation_types,ARRAY(Text())).any(operation))


def _operation_counts(register):
    active=not_(fully_cancelled_predicate(register))
    keys=(*OPERATION_BY_KEY,'review')
    columns=[func.count().filter(and_(active,_operation_predicate(register,key))).label(key) for key in keys]
    columns.extend((func.count().filter(active).label('all'),
        func.count().filter(fully_cancelled_predicate(register)).label('cancelled')))
    return {key:int(value or 0) for key,value in db.session.execute(select(*columns).select_from(register)).mappings().one().items()}


def _belongs_operation(row,operation):
    return operation in ('all',row['operation_type']) or operation in (row.get('operation_types') or ())


def _filters_query(register,filters,*,include_queue=True):
    stmt=select(register)
    sublist=normalize_sublist(filters.get('sublist'))
    cancelled=fully_cancelled_predicate(register)
    stmt=stmt.where(cancelled if sublist=='cancelled' else not_(cancelled))
    if sublist not in ('all','cancelled'):stmt=stmt.where(_operation_predicate(register,sublist))
    operation=filters.get('operation_type')
    if operation:
        operation=normalize_sublist(operation)
        if operation=='cancelled':raise InvoiceValidationError('Choose an actual invoice type.')
        if operation!='all':stmt=stmt.where(_operation_predicate(register,operation))
    q=str(filters.get('q') or '').strip()[:160]
    if q:
        pattern='%'+q+'%'
        item_match=(select(InvoiceLine.id).join(Item,Item.id==InvoiceLine.item_id)
            .outerjoin(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id).where(InvoiceLine.invoice_id==register.c.id,
            or_(InvoiceLine.effective_qty>0,literal(sublist=='cancelled')),
            or_(Item.item_code.ilike(pattern),Item.nupco_code.ilike(pattern),Item.item_name.ilike(pattern),InvoiceLine.line_ref.ilike(pattern),
                OperationsOrderLine.line_number.ilike(pattern),InvoiceLine.sales_rep_name_snapshot.ilike(pattern),InvoiceLine.tender_snapshot.ilike(pattern),InvoiceLine.hospital_store_snapshot.ilike(pattern))).exists())
        stmt=stmt.where(or_(item_match,*[getattr(register.c,key).ilike(pattern) for key in ('invoice_number','po_number','facility','area','asn_number',
            'proforma_number','rgr_number','marketplace_reference','gr_number','nupco_gr_number','nupco_invoice_number','sus_number','customer_name','city','customer_reference')]))
    for key in ('area','facility','po_number'):
        value=str(filters.get(key) or '').strip()[:200]
        if value:stmt=stmt.where(getattr(register.c,key).ilike('%'+value+'%'))
    for key,op in (('date_from','gte'),('date_to','lte')):
        if filters.get(key):
            day=_parse_date(filters[key],'Invoice Date')
            stmt=stmt.where(register.c.invoice_date>=day if op=='gte' else register.c.invoice_date<=day)
    for key,end in (('cancelled_from',False),('cancelled_to',True)):
        if filters.get(key):
            day=_parse_date(filters[key],'Cancellation Date')
            boundary=datetime.combine(day+timedelta(days=1 if end else 0),datetime.min.time(),
                tzinfo=to_business_tz(utcnow()).tzinfo).astimezone(timezone.utc)
            stmt=stmt.where(register.c.cancelled_at<boundary if end else register.c.cancelled_at>=boundary)
    cancelled_by=str(filters.get('cancelled_by') or '').strip()[:200]
    if cancelled_by:stmt=stmt.where(register.c.cancelled_by.ilike('%'+cancelled_by+'%'))
    status=str(filters.get('status') or '').upper()
    if status in ('ACTIVE','CANCELLED'):stmt=stmt.where(register.c.status==status)
    currency=str(filters.get('currency') or '').upper()
    if currency:stmt=stmt.where(register.c.currency==currency)
    missing=str(filters.get('missing') or '')
    if missing=='asn':stmt=stmt.where(or_(*[_operation_predicate(register,key) for key in ASN_TYPES]),register.c.asn_number.is_(None))
    elif missing=='gr':stmt=stmt.where(or_(and_(or_(*[_operation_predicate(register,key) for key in ASN_TYPES]),register.c.gr_number.is_(None)),
        and_(or_(*[_operation_predicate(register,key) for key in (*RGR_TYPES,'marketplace')]),register.c.nupco_gr_number.is_(None)),
        and_(_operation_predicate(register,'hospital_po'),register.c.gr_status!='GR')))
    elif missing=='sus':stmt=stmt.where(register.c.operation_type.not_in(('hospital_po','direct_customers')),register.c.nupco_invoice_number.is_(None))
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
    physical_status=str(filters.get('delivery_status') or '').upper()
    if physical_status:
        from .delivery import DELIVERY_LABELS
        if physical_status not in DELIVERY_LABELS:raise InvoiceValidationError('Choose a valid physical delivery status.')
        stmt=stmt.where(register.c.physical_delivery_status==physical_status)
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
    if key=='cancelled':return fully_cancelled_predicate(r)
    if key=='gr_pending':return and_(r.c.operation_type!='direct_customers',r.c.gr_status!='GR',r.c.total_qty>0)
    if key=='payment_pending':return and_(r.c.total_qty>0,or_(r.c.workflow_status==key,and_(r.c.operation_type=='direct_customers',r.c.paid_complete.is_(False))))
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
    card={key:row.get(key) for key in ('invoice_number','po_number','facility','area','customer_name','city','customer_reference','item_count','total_qty','gr_status',
        'payment_status','asn_number','rgr_number','marketplace_reference','gr_number','nupco_gr_number','nupco_invoice_number','review_required')}
    card.update(id=str(row['id']),total_qty=int(row['total_qty']),total_qty_exact=str(row['total_qty']),original_qty_exact=str(row['original_qty']),invoice_date=_iso(row['invoice_date']),invoice_date_display=_date_display(row['invoice_date']),
        pre_cancellation_qty_exact=str(row['pre_cancellation_qty']),pre_cancellation_qty=int(row['pre_cancellation_qty']),
        pre_cancellation_value=_money(row['pre_cancellation_value']) if money else None,
        cancelled_at=_iso(row.get('cancelled_at')),cancelled_at_display=_time_display(row.get('cancelled_at')),
        cancelled_by=row.get('cancelled_by'),cancel_reason=row.get('cancel_reason'),
        operation_type=row['operation_type'],operation_label=('Multiple' if row['operation_type']=='mixed' else (row.get('po_type_candidate') or op['label']) if row['operation_type'] not in ('review','direct_customers') else op['label']),workflow_family=op['workflow'],
        invoice_value=_money(row['invoice_value']) if money else None,issued_value=_money(row['issued_value']) if money else None,
        currency=row['currency'],gr_status_label=GR_LABELS.get(row['gr_status'],'Review Required'),
        workflow_status=status,workflow_label=workflow_label(row['operation_type'],status),next_action=NEXT_ACTION.get(status,''),pending_days=days,
        reference_status=row.get('reference_status'),reference_status_label=REFERENCE_LABELS.get(row.get('reference_status'),'Review Required'),
        marketplace_status=row.get('marketplace_status'),
        hospital_status=row.get('hospital_effective_status'),
        cancellation_status='FULL' if row['status']=='CANCELLED' or row['total_qty']==0 else 'PARTIAL' if row['cancelled_qty'] else 'NONE',
        payment_status='PAID' if row['paid'] else row.get('payment_status') or 'PENDING',payment_date=_iso(row['payment_date']),
        asn_proforma_number=row.get('asn_number') if op['workflow']=='asn' else row.get('proforma_number'),
        asn_delivery_date=_iso(row['asn_delivery_date']),url=url_for('invoices.list_invoices',selected=str(row['id'])))
    card['facility_name']=card.get('facility')
    card['paid']=bool(row['paid'])
    card['document_status']=row['gr_status']
    card['operation_types']=sorted(set(row.get('operation_types') or []))
    if row['operation_type']=='direct_customers':
        card['gr_status_label']={'NO':'No POD','POD':'POD Received'}.get(row['gr_status'],'Receipt Needs Review')
    card['total_quantity']=card.get('total_qty')
    for key in ('marketplace_status','hospital_portal_status','hospital_portal_reference','hospital_approval_status','hospital_approval_reference','payment_reference','proforma_number'):
        card[key]=row.get(key)
    for key in ('asn_added_at','gr_added_at','proforma_added_at','rgr_added_at','nupco_gr_added_at','nupco_invoice_added_at','payment_added_at',
                'marketplace_added_at','marketplace_approved_at','hospital_portal_added_at','hospital_approval_added_at'):
        card[key]=_date_display(row.get(key))
    card['applicable_gr_number']=row.get('gr_number') if op['workflow']=='asn' else row.get('nupco_gr_number')
    from .delivery import DELIVERY_LABELS
    references=sorted(zip(row.get('transfer_references') or [],row.get('transfer_ids') or []))
    card['transfer_out_references']=[{'reference':ref,'id':str(identity),
        'url':url_for('customer_delivery.details',transfer_id=identity)} for ref,identity in references]
    card['transfer_out_reference']=references[0][0]+(' (+'+str(len(references)-1)+')' if len(references)>1 else '') if references else 'No Reference'
    card['transfer_out_count']=len(references)
    card['physical_delivery_status']=row['physical_delivery_status']
    card['physical_delivery_label']=DELIVERY_LABELS.get(row['physical_delivery_status'],'Delivery Classification Review')
    for key in ('delivery_required_qty','delivery_covered_qty','delivery_total_covered_qty','delivery_exempt_qty','delivery_review_lines'):
        card[key]=str(row.get(key) or 0)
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
    family=view_family(sublist)
    keys=QUEUE_SETS[family]
    summary_value=summary_base.c.pre_cancellation_value if sublist=='cancelled' else summary_base.c.invoice_value
    aggregate=[]
    for idx,key in enumerate(keys):
        pred=queue_predicate(summary_base,key)
        aggregate.extend([func.count().filter(pred).label('count_'+str(idx)),func.coalesce(func.sum(summary_value).filter(pred),0).label('value_'+str(idx))])
    totals=db.session.execute(select(*aggregate).select_from(summary_base)).one()
    summaries=[{'key':key,'label':workflow_label(sublist,key),'count':int(totals[idx*2]),'value':None,'values_by_currency':{}} for idx,key in enumerate(keys)]
    if money:
        currency_aggregates=[summary_base.c.currency]
        for idx,key in enumerate(keys):
            currency_aggregates.append(func.sum(summary_value).filter(queue_predicate(summary_base,key)).label('value_'+str(idx)))
        currencies=db.session.execute(select(*currency_aggregates).select_from(summary_base).group_by(summary_base.c.currency)).all()
        for currency_row in currencies:
            for idx,summary in enumerate(summaries):
                if currency_row[idx+1] is not None:summary['values_by_currency'][currency_row.currency or 'UNRECORDED']=_money(currency_row[idx+1])
        for summary in summaries:
            if len(summary['values_by_currency'])==1:
                summary['currency'],summary['value']=next(iter(summary['values_by_currency'].items()))
            elif not summary['values_by_currency']:
                summary['value']='0.000';summary['currency']=None
    counts=_operation_counts(r)
    options_stmt=select(r.c.area,r.c.facility).where(fully_cancelled_predicate(r) if sublist=='cancelled' else not_(fully_cancelled_predicate(r)))
    if sublist not in ('all','cancelled'):options_stmt=options_stmt.where(_operation_predicate(r,sublist))
    options=db.session.execute(options_stmt.distinct().limit(250)).all()
    workflow_keys=(('cancelled',) if sublist=='cancelled' else ('pod_pending','payment_pending','paid','review_required') if family=='direct' else
        tuple(k for k in LABELS if k not in ('all','no_gr_pod','pod_received','gr_received','partial','cancelled','gr_number_pending','awaiting_po_completion')))
    return {'ok':True,'items':items,'selected_in_view':selected_in_view,'pagination':{'page':page,'per_page':per_page,'total':count,'pages':pages},
        'summaries':summaries,'counts_by_operation':counts,
        'filter_options':{'areas':sorted({r.area for r in options if r.area}), 'facilities':sorted({r.facility for r in options if r.facility}),
            'workflow_statuses':[{'key':k,'label':workflow_label(sublist,k)} for k in workflow_keys],
            'operations':list(OPERATION_BY_KEY.values())}}


def marketplace_listing_targets(invoice_id,payload):
    """One actual shared submission; cards stay bounded, aggregates stay in SQL."""
    visible=payload.get('visible_ids',[])
    if not isinstance(visible,list) or len(visible)>500:
        raise InvoiceValidationError('The current invoice page must contain at most 500 invoice IDs.')
    visible={integer(value,'Visible invoice ID') for value in visible}
    visible.discard(int(invoice_id))
    linked=db.session.scalar(select(InvoiceMarketplaceLink.submission_id).where(InvoiceMarketplaceLink.invoice_id==invoice_id))
    values=payload.get('values') or {}
    if not isinstance(values,dict):values={}
    if linked is None and values.get('marketplace_submission_id'):
        linked=integer(values['marketplace_submission_id'],'Marketplace submission ID')
    if linked is None and values.get('marketplace_reference'):
        reference=text_value(values['marketplace_reference'],'Marketplace Reference')
        po_ids=select(InvoiceLine.operations_order_id).where(InvoiceLine.invoice_id==invoice_id,InvoiceLine.operations_order_id.is_not(None)).distinct()
        matches=list(db.session.scalars(select(MarketplaceSubmission.id).where(MarketplaceSubmission.operations_order_id.in_(po_ids),
            MarketplaceSubmission.external_reference==reference)))
        if len(matches)==1:linked=matches[0]
    selected=select(Invoice.id.label('invoice_id')).where(Invoice.id==int(invoice_id)).correlate(None)
    if linked is None:
        affected=selected.cte('invoice_mutation_affected_ids')
        return [],select(affected.c.invoice_id)
    shared=select(InvoiceMarketplaceLink.invoice_id).where(InvoiceMarketplaceLink.submission_id==linked).correlate(None)
    affected=selected.union(shared).cte('invoice_mutation_affected_ids')
    related=(sorted(db.session.scalars(shared.where(InvoiceMarketplaceLink.invoice_id.in_(visible)))) if visible else [])
    return related,select(affected.c.invoice_id)


def related_visible_listing_ids(invoice_id,payload):
    """Backward-compatible display projection for the current invoice page."""
    related,_=marketplace_listing_targets(invoice_id,payload)
    return related


def listing_aggregate_state(user,invoice_ids,filters):
    """Affected filtered counts and currency totals, without off-page cards.

    Shared-reference changes can affect more invoices than the current page.
    Reuse the authorized register and normal queue semantics, aggregating only
    the selected invoice and its actual shared-submission IDs in PostgreSQL.
    """
    register=_base_register(user,invoice_ids=invoice_ids)
    scoped=_filters_query(register,filters).subquery('invoice_mutation_total_base')
    total=int(db.session.scalar(select(func.count()).select_from(scoped)) or 0)
    sublist=normalize_sublist(filters.get('sublist'))
    family=view_family(sublist)
    keys=QUEUE_SETS[family]
    summary_base=_filters_query(register,filters,include_queue=False).subquery('invoice_mutation_summary_base')
    summary_value=summary_base.c.pre_cancellation_value if sublist=='cancelled' else summary_base.c.invoice_value
    counts=db.session.execute(select(*[func.count().filter(queue_predicate(summary_base,key))
        .label('count_'+str(idx)) for idx,key in enumerate(keys)]).select_from(summary_base)).one()
    summaries=[{'key':key,'count':int(counts[idx]),'values_by_currency':{}} for idx,key in enumerate(keys)]
    if not permissions(user)['money_hidden']:
        columns=[summary_base.c.currency,*[func.sum(summary_value)
            .filter(queue_predicate(summary_base,key)).label('value_'+str(idx)) for idx,key in enumerate(keys)]]
        for row in db.session.execute(select(*columns).select_from(summary_base).group_by(summary_base.c.currency)):
            for idx,summary in enumerate(summaries):
                if row[idx+1] is not None:summary['values_by_currency'][row.currency or 'UNRECORDED']=_money(row[idx+1])
    return {'total':total,'summaries':summaries}


def listing_state(user,invoice_id,filters):
    """Project only the changed invoice against the currently visible filters.

    Inline status saves can update or remove that one card without fetching a
    new list page, resetting selection, or replacing the surrounding table.
    """
    register=_base_register(user,invoice_ids=(int(invoice_id),))
    row=db.session.execute(select(register)).mappings().first()
    if row is None:raise PermissionError('Invoice was not found in your authorized workspace and scope.')
    matched=db.session.scalar(_filters_query(register,filters).with_only_columns(register.c.id).limit(1))
    sublist=normalize_sublist(filters.get('sublist'))
    family=view_family(sublist)
    keys=QUEUE_SETS[family]
    summary=db.session.execute(_filters_query(register,filters,include_queue=False).with_only_columns(
        *[queue_predicate(register,key).label('queue_'+str(idx)) for idx,key in enumerate(keys)]).limit(1)).first()
    summary_keys=[key for idx,key in enumerate(keys) if summary is not None and summary[idx]]
    return {'matches':matched is not None,'summary':summary_keys,'card':_card(row,money=not permissions(user)['money_hidden'])}


def register_row(user,invoice_id):
    r=_base_register(user,invoice_ids=(invoice_id,))
    row=db.session.execute(select(r).where(r.c.id==invoice_id)).mappings().one_or_none()
    if row is None:raise PermissionError('Invoice was not found in your authorized workspace and scope.')
    return row


def _load_invoice(user,invoice_id,*,lock=False,expected_version=None,active=False):
    require_permission(user,'view')
    # Lock canonical PO line rows first, matching invoice creation/reconciliation lock order.
    ids=list(db.session.scalars(select(InvoiceLine.operations_order_line_id).where(InvoiceLine.invoice_id==invoice_id,InvoiceLine.operations_order_line_id.is_not(None))))
    if lock and ids:
        po_ids=list(db.session.scalars(select(InvoiceLine.operations_order_id).where(InvoiceLine.invoice_id==invoice_id,InvoiceLine.operations_order_id.is_not(None)).distinct()))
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


def _workflow_fields(family,values,dates,locks,editable,payment_allowed,workflow_allowed=True,gr_allowed=True,operation_types=()):
    choices={'hospital_approval_status':[('SUBMITTED','Submitted'),('APPROVED','Approved'),('REJECTED','Rejected')],
        'payment_status':[('PENDING','No'),('PAID','Yes')],'gr_status':[('NO','No'),('POD','POD')]}
    if family!='direct' and values.get('payment_status')=='PARTIAL':choices['payment_status'].insert(1,('PARTIAL','Partially Paid — existing'))
    definitions={
        'asn':[('asn_number','ASN Number'),('asn_delivery_date','ASN Delivery Date'),('gr_number','NUPCO GR Number'),('nupco_invoice_number','NUPCO Invoice Number'),('payment_status','Payment Status'),('payment_date','Payment Date')],
        'rgr':[('proforma_number','Proforma Number'),('rgr_number','RGR Number'),('nupco_gr_number','NUPCO GR Number'),('nupco_invoice_number','NUPCO Invoice Number'),('payment_status','Payment Status'),('payment_date','Payment Date')],
        'marketplace':[('marketplace_reference','Marketplace Reference Number'),('nupco_gr_number','NUPCO GR Number'),('nupco_invoice_number','NUPCO Invoice Number'),('payment_status','Payment Status'),('payment_date','Payment Date')],
        'hospital':[('hospital_portal_reference','Hospital Upload Reference'),('hospital_approval_status','Hospital Approval Status'),('payment_status','Payment Status'),('payment_date','Payment Date')],
        'direct':[('gr_status','Document Status'),('payment_status','Paid')],
    }
    fields=definitions.get(family,[])
    if family=='mixed':
        families={OPERATION_BY_KEY.get(k,{}).get('workflow') for k in (operation_types or ())}
        fields=[]; seen=set()
        for f in ('asn','rgr','marketplace','hospital','direct'):
            if f not in families:continue
            for key,label in definitions[f]:
                if key in ('gr_status','payment_status','payment_date'):continue
                if key=='gr_number':key='nupco_gr_number'
                if key not in seen:fields.append((key,label));seen.add(key)
        fields.extend([('payment_status','Payment Status'),('payment_date','Payment Date')])
    datekeys={'asn_number':'asn_added_at','gr_number':'gr_added_at','proforma_number':'proforma_added_at','rgr_number':'rgr_added_at',
        'nupco_gr_number':'nupco_gr_added_at','nupco_invoice_number':'nupco_invoice_added_at','marketplace_reference':'marketplace_added_at',
        'hospital_portal_reference':'hospital_portal_added_at','hospital_approval_reference':'hospital_approval_added_at','payment_status':'payment_date','payment_reference':'payment_added_at','gr_status':'gr_received_at'}
    result=[] if family=='direct' else [{'key':'reference_status','label':'Workflow Position','type':'indicator','derived':True,'readonly':True,
        'value':values.get('reference_status_label'),'help':'Derived from the saved references and the applicable hospital approval decision.'}]
    for key,label in fields:
        value=values.get(key)
        if key=='hospital_approval_status' and value in (None,'PENDING'):value='SUBMITTED' if values.get('hospital_portal_reference') else ''
        result.append({'key':key,'label':label,'type':'select' if key in choices else 'date' if key in ('asn_delivery_date','payment_date') else 'text',
            'options':[{'value':v,'label':l} for v,l in choices.get(key,[])],
            'readonly':bool(not editable or key in locks or (not payment_allowed if key.startswith('payment') else not gr_allowed if key=='gr_status' else not workflow_allowed)),
            'lock_reason':locks.get(key,''),'added_date':dates.get(datekeys.get(key,''),''),'value':value})
    return result


def _review_reasons(row):
    reasons=[]
    if row['operation_type']=='review':reasons.append('Canonical PO lines have missing, unrecognized or conflicting operation types. An authorized administrator must review the classification.')
    if row['invoice_date'] is None:reasons.append('The original invoice date was not recorded; enter the actual document date through Review.')
    if not row['currency']:reasons.append('The original invoice currency was not recorded; confirm it from the document through Review.')
    if row['financial_review']:reasons.append('One or more historical VAT snapshots are unknown or inconsistent. Review the actual issued document; no VAT rate has been assumed.')
    if row.get('historical_status_review'):reasons.append('Supplied legacy document status values are preserved in Historical Documents Imported history; no operational status has been invented.')
    if row['gr_status']=='REVIEW':reasons.append('Legacy Receipt did not distinguish POD from GR. Confirm the actual received document using No, POD or GR.')
    reasons.extend(message for condition,message in _workflow_conflict_rules(dict(row)) if condition)
    return reasons


def _locks(row,values,*,allow_reference_review=False):
    locks={}
    family=OPERATION_BY_KEY.get(row['operation_type'],{}).get('workflow','review')
    if row['total_qty']<=0:return {'*':'Fully cancelled invoices are read-only.'}
    if row['review_required'] and not allow_reference_review:return {'*':'Complete the recorded legacy-information review before progressing workflow references.'}
    if row.get('historical_document_import'):
        # The shared editor changes historical evidence. Missing live ASN,
        # RGR or Marketplace stages must not lock its parent fields.
        return locks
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
            if row['gr_status']!='GR':missing.append('this invoice’s hospital GR')
            if not values.get('marketplace_reference'):missing.append('this invoice’s Marketplace submission')
            if not values.get('nupco_gr_number'):missing.append('this invoice’s NUPCO GR')
            if row.get('financial_review') or row.get('external_reconciliation_required'):missing.append('this invoice’s financial reconciliation')
            locks['nupco_invoice_number']='Locked until '+', '.join(missing or ['the canonical Marketplace prerequisites are complete'])+'.'
    elif family=='hospital':
        if row['gr_status']!='GR':locks['hospital_portal_reference']='Hospital GR must be received before portal upload.'
        if not values.get('hospital_portal_reference'):locks['hospital_approval_status']='Record the Hospital Upload Reference first.'
    if family=='hospital':
        if values.get('hospital_approval_status')!='APPROVED':locks['payment_status']=locks['payment_reference']='Hospital approval is required before recording received payment.'
    elif family not in ('direct','mixed') and not values.get('nupco_invoice_number'):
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
    add('pod_received' if family=='direct' else 'gr_received','POD Received' if family=='direct' else 'GR Received',gr_state,
        at=invoice.gr_received_at if invoice.gr_status in ('GR','POD') else None,
        reference=invoice.gr_number if family=='asn' and invoice.gr_status=='GR' else None,
        detail=({'POD':'Customer POD received.','NO':'Customer POD has not been recorded.'}.get(invoice.gr_status,'The saved document status requires review.') if family=='direct' else {'GR':'NUPCO GR received.' if family=='asn' else 'Hospital GR received.',
            'POD':'POD received; GR is still pending.','NO':'GR has not been recorded.',
            'REVIEW':'The historical receipt must be reviewed to distinguish POD from GR.'}.get(invoice.gr_status,'GR receipt requires review.')),
        receipt_status=invoice.gr_status)

    upload_ref=None;upload_date=None;uploaded=bool(row['uploaded_complete']);upload_recorded=bool(row['upload_recorded'])
    upload_detail='The external invoice upload has not been recorded.'
    if workflow and family=='hospital':
        upload_ref=workflow.hospital_portal_reference;upload_date=workflow.hospital_portal_added_at
        upload_detail='Invoice uploaded to the hospital portal.' if uploaded else ('Review the recorded hospital upload and its GR/reference.' if upload_recorded else 'Hospital portal upload is pending.')
        if uploaded and workflow.hospital_approval_status=='REJECTED':upload_detail='Hospital upload is recorded; the submission was rejected and needs correction.'
    elif workflow and family in ('asn','rgr','marketplace','mixed'):
        upload_ref=workflow.nupco_invoice_number or (workflow.hospital_portal_reference if family=='mixed' else None);upload_date=workflow.nupco_invoice_added_at or (workflow.hospital_portal_added_at if family=='mixed' else None)
        if family=='marketplace':
            final=db.session.get(InvoiceFinalSubmission,final_link.final_submission_id) if final_link else None
            # Keep the existing permanent submission evidence without imposing
            # completion of unrelated invoices or remaining PO quantities.
            if uploaded and upload_date is None and final:upload_date=final.created_at
        if uploaded:upload_detail='Final NUPCO invoice submission recorded.'
        elif upload_recorded:upload_detail='The recorded final invoice reference requires prerequisite review.'
        elif family=='marketplace' and row['marketplace_submission_id']:
            upload_detail='Marketplace submission is recorded; final NUPCO invoice upload is still pending.'
    elif family=='review':
        upload_detail='Review the invoice operation type before determining its external upload milestone.'
    if family!='direct':
        add('uploaded','Uploaded','completed' if uploaded else 'review' if upload_recorded or family=='review' else 'pending',
            at=upload_date if upload_recorded else None,reference=upload_ref if upload_recorded else None,detail=upload_detail)

    payment_status='PAID' if invoice.paid else (workflow.payment_status if workflow else 'PENDING')
    paid_records=[p for p in payment_records if p.status in ('PARTIAL','PAID')]
    applicable=next((p for p in paid_records if p.status==payment_status),None)
    paid_at=row.get('payment_date')
    if paid_at is None and applicable and not row.get('historical_document_import'):
        paid_at=applicable.payment_date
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
    dates={key:_date_display(row.get(key)) for key in ('gr_received_at','asn_added_at','gr_added_at','proforma_added_at','rgr_added_at','nupco_gr_added_at',
        'nupco_invoice_added_at','marketplace_added_at','marketplace_approved_at','hospital_portal_added_at','hospital_approval_added_at','payment_added_at','payment_date')}
    metadata_review=bool(row['operation_type']=='review' or row['financial_review'] or row['invoice_date'] is None or not row['currency'] or row['gr_status']=='REVIEW')
    reference_review=bool(row['reference_conflict'] and not metadata_review and perms['reconcile'] and (perms['workflow'] or perms['payment']))
    locks=_locks(row,values,allow_reference_review=reference_review)
    editable=bool((perms['workflow'] or perms['payment'] or (family=='direct' and perms['gr'])) and _belongs_operation(row,sublist) and row['operation_type'] in OPERATION_BY_KEY and row['total_qty']>0 and (not row['review_required'] or reference_review))
    if '*' in locks:
        keys={k for k in values};locks.update({key:locks['*'] for key in keys})
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_coverage_by_line_ids,invoice_delivery_details
    physical_details=invoice_delivery_details(user,invoice_id)
    exact_coverage=invoice_coverage_by_line_ids(line.id for line in lines)
    order_ids={line.operations_order_id for line in lines if line.operations_order_id is not None}
    order_numbers=dict(db.session.execute(select(OperationsOrder.id,OperationsOrder.external_po_number)
        .where(OperationsOrder.id.in_(order_ids))).all()) if order_ids else {}
    issued_order_ids=sorted({line.operations_order_id for line in lines
        if line.created_amendment_id is None and line.operations_order_id is not None})
    original_po_numbers=[order_numbers[identity] for identity in issued_order_ids if order_numbers.get(identity)]
    revised_order_ids=sorted({line.operations_order_id for line in lines
        if int(line.invoice_qty)+int(line.amendment_qty_delta)>0 and line.operations_order_id is not None})
    revised_po_numbers=[order_numbers[identity] for identity in revised_order_ids if order_numbers.get(identity)]
    line_rows=[]
    for line in lines:
        before_qty=max(0,int(line.invoice_qty)+int(line.amendment_qty_delta))
        if line.financial_review_required:
            before_value=(Decimal(before_qty)*Decimal(line.unit_price)).quantize(MONEY,rounding=ROUND_HALF_UP)
        else:
            before_net=(Decimal(before_qty)*Decimal(line.net_unit_price)).quantize(MONEY,rounding=ROUND_HALF_UP)
            before_value=before_net+(before_net*Decimal(line.vat_rate)/100).quantize(MONEY,rounding=ROUND_HALF_UP)
        line_rows.append({'id':str(line.id),'line_ref':line.line_ref,
            'created_amendment_id':str(line.created_amendment_id) if line.created_amendment_id else None,
            'replaces_invoice_line_id':str(line.replaces_invoice_line_id) if line.replaces_invoice_line_id else None,
            'pre_cancellation_qty':str(before_qty),'pre_cancellation_value':_money(before_value) if money else None,
            'operations_order_id':str(line.operations_order_id) if line.operations_order_id is not None else None,
            'po_number':order_numbers.get(line.operations_order_id),'item_id':str(line.item_id),
            'operations_line_id':str(line.operations_order_line_id) if line.operations_order_line_id is not None else None,
            'line_number':line.operations_line.line_number if line.operations_line else None,
            'code':line.item.item_code,'nupco_code':line.item.nupco_code,'name':line.item.item_name,
            'delivery_classification':line.delivery_classification,'delivery_covered_qty':str(exact_coverage.get(line.id,0)),
            'original_qty':int(line.invoice_qty),'cancelled_qty':int(line.cancelled_qty),'effective_qty':line.effective_qty,
            'original_qty_exact':str(line.invoice_qty),'cancelled_qty_exact':str(line.cancelled_qty),'effective_qty_exact':str(line.effective_qty),
            'unit_price':str(line.net_unit_price) if money and line.net_unit_price is not None else None,
            'inclusive_unit_price':str(line.unit_price) if money else None,'vat_rate':str(line.vat_rate) if money and line.vat_rate is not None else None,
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
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_reconciliation_evidence
    histories=invoice_reconciliation_evidence(histories,invoice_id,user=user)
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
    from SIERRA_HEALTHCARE.app.modules.transfer_out.navigation import source_transfer_navigation
    outcome['transfer_navigation']=source_transfer_navigation(user,'INVOICE',invoice_id)
    from .amendments import blocked_reason
    amendment_reason = blocked_reason(invoice, workflow, row)
    delivery_permissions = module_permissions(user, 'customer_delivery')
    transfer_allowed = bool(invoice.status == 'ACTIVE' and row['total_qty'] > 0 and
        delivery_permissions.view and delivery_permissions.edit and module_permissions(user, 'transfer_out').edit)
    outcome.update(version=int(invoice.workflow_version),issued_value=card['issued_value'],effective_value=card['invoice_value'],total_value=card['invoice_value'],
        amendment_allowed=bool(perms['amend'] and not amendment_reason),amendment_blocked_reason=amendment_reason,
        transfer_out_allowed=transfer_allowed,
        transfer_out_url=url_for('customer_delivery.prepare', invoice_id=invoice_id) if transfer_allowed else None,
        original_qty=int(row['original_qty']),fully_cancelled=card['cancellation_status']=='FULL',external_reconciliation_required=invoice.external_reconciliation_required,
        cancellation_summary={'cancelled_at':card['cancelled_at'],'cancelled_at_display':card['cancelled_at_display'],
            'original_po_numbers':original_po_numbers,'original_po_number':', '.join(original_po_numbers),
            'revised_po_numbers':revised_po_numbers,'revised_po_number':', '.join(revised_po_numbers),
            'cancelled_by':card['cancelled_by'],'reason':card['cancel_reason'],'original_qty':str(row['original_qty']),
            'original_value':card['issued_value'],'pre_cancellation_qty':str(row['pre_cancellation_qty']),
            'pre_cancellation_value':card['pre_cancellation_value']},
        external_processing=bool(invoice.paid or (workflow and (workflow.payment_status!='PENDING' or workflow.nupco_invoice_number or workflow.rgr_number or workflow.nupco_gr_number or workflow.hospital_portal_status=='UPLOADED' or workflow.hospital_approval_status!='PENDING')) or row['marketplace_submission_id']),
        review_reasons=_review_reasons(row),gr_received_at=_iso(invoice.gr_received_at),gr_received_display=_time_display(invoice.gr_received_at),
        info={'facility':row['facility'],'customer_name':row['customer_name'],'city':row['city'],'customer_reference':row['customer_reference'],
            'invoice_date':_iso(invoice.invoice_date),'invoice_date_display':_date_display(invoice.invoice_date),
            'operation_type':card['operation_label'],'po_number':row['po_number'],'area':row['area'],
            'delivery_status':card['physical_delivery_label'],'currency':invoice.currency},
        physical_delivery=physical_details,
        prepare_delivery_url=url_for('customer_delivery.prepare',invoice_id=invoice_id) if module_permissions(user,'customer_delivery').view and row['total_qty']>0 else None,
        lines=line_rows,remarks=remarks,cancellations=cancel_rows,history=histories,payments=payments,permissions=perms,
        lifecycle=_lifecycle(invoice,row,workflow,payment_records,cancellations,final_link,money=money),
        workflow={'family':family,'values':values,'dates':dates,'locks':locks,
            'reconciliation_required':reference_review,
            'fields':_workflow_fields(family,values,dates,locks,editable,perms['payment'],perms['workflow'],perms['gr'],row.get('operation_types')),
            'editable':editable,'marketplace_submissions':submissions,'marketplace_submission_id':str(row['marketplace_submission_id']) if row['marketplace_submission_id'] else None,
            'marketplace_capacity':max(0,4-int(row['marketplace_used'])),'final_submissions':finals,
            'final_submission_id':str(final_link.final_submission_id) if final_link else None,'asn_options':asn_options,
            'asn_booking_id':str(workflow.asn_booking_id) if workflow and workflow.asn_booking_id else None,
            'edit_url':url_for('invoices.'+row['operation_type'],selected=str(invoice_id)) if row['operation_type'] in OPERATION_BY_KEY and row['operation_type']!='mixed' else url_for('invoices.list_invoices',selected=str(invoice_id))},
        monetary_scale=3,rounding='ROUND_HALF_UP')
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_connection_history
    outcome['historical_connections'] = invoice_connection_history(user, invoice_id)
    outcome['workflow']['historical_evidence']=bool(row.get('historical_document_import'))
    if row.get('historical_document_import'):
        outcome['workflow'].update(asn_options=[],marketplace_submissions=[],final_submissions=[])
    return outcome


def update_gr(user,invoice_id,payload):
    require_permission(user,'gr')
    _require_version(payload)
    invoice,lines=_load_invoice(user,invoice_id,lock=True,expected_version=payload.get('expected_version'),active=True)
    status=payload.get('gr_status')
    if status not in ('NO','POD','GR'):raise InvoiceValidationError('Choose No, POD or GR.')
    workflow=ensure_workflow(invoice,user);row=register_row(user,invoice_id);before_status=row['workflow_status']
    if row.get('historical_document_import'):
        if invoice.gr_status==status:return invoice
        return _apply_historical_followup(user,invoice,lines,row,{'gr_status':status},
            reason=text_value(payload.get('reason'),'Reason',2000))
    if row['operation_type']=='direct_customers' and status not in ('NO','POD'):
        raise InvoiceValidationError('Direct Customers Document Status must be No or POD.')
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
    'direct':set(),
}
WORKFLOW_INPUTS['mixed']=set().union(*(WORKFLOW_INPUTS[f] for f in ('asn','rgr','marketplace','hospital')))
COMMON_WORKFLOW_INPUTS={'gr_status','payment_status','payment_date'}
REFERENCE_DATE_FIELDS={'asn_number':('invoice','asn_added_at'),'gr_number':('invoice','gr_added_at'),
    'proforma_number':('workflow','proforma_added_at'),'rgr_number':('workflow','rgr_added_at'),
    'nupco_gr_number':('workflow','nupco_gr_added_at'),'nupco_invoice_number':('workflow','nupco_invoice_added_at'),
    'hospital_portal_reference':('workflow','hospital_portal_added_at')}


def _blank(value):return value is None or isinstance(value,str) and not value.strip()


def import_preview_context(user, invoices=(), po_ids=(), *, prospective_invoices=()):
    """One bounded read context for the actual workbook, rebuilt after locks.

    Only referenced invoice/PO identities and their shared workflow relationships
    are loaded. Unrelated invoices on the same PO are not scanned for each upload.
    """
    from SIERRA_HEALTHCARE.app.core.upload_contracts import chunks
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBookingHeader
    entries=invoices.values() if isinstance(invoices,dict) else invoices
    ids={int(item.id) for item in entries if item is not None}
    pos={int(value) for value in po_ids if value is not None}
    prospective=tuple(prospective_invoices or ())
    families={OPERATION_BY_KEY[entry['operation_type']]['workflow'] for entry in prospective
        if entry.get('operation_type') in OPERATION_BY_KEY}
    # The helper remains complete for existing callers that supply no overlay.
    if not prospective:families={'asn','marketplace','hospital','rgr'}
    context={'register_rows':{},'workflows':{},'currencies':{},'po_completion':{},
        'mp_submissions':defaultdict(list),'mp_links':defaultdict(list),'mp_actual_ids':defaultdict(set),
        'mp_approval_refs':defaultdict(set),'asn_bookings':defaultdict(list),'asn_dates':defaultdict(list),
        'mp_planned_refs':defaultdict(set),'mp_planned_approvals':defaultdict(set),
        'final_by_ref':{},'final_by_id':{},'final_links':defaultdict(list), 'permissions':permissions(user)}
    final_refs=set()
    for entry in prospective:
        if entry.get('operation_type')!='marketplace':continue
        values=entry.get('values') or {}
        if values.get('nupco_invoice_number'):final_refs.add(values['nupco_invoice_number'].upper())
        reference=values.get('marketplace_reference')
        if reference:
            for po_id in entry.get('po_ids',()):
                context['mp_planned_refs'][int(po_id)].add(reference)
                if values.get('nupco_gr_number') and values.get('gr_status')=='GR':
                    context['mp_planned_approvals'][int(po_id)].add(reference)
    with db.session.no_autoflush:
        for batch in chunks(sorted(pos)):
            context['currencies'].update({int(identity):currency for identity,currency in
                db.session.execute(select(OperationsOrder.id,OperationsOrder.currency).where(OperationsOrder.id.in_(batch)))})
            if 'marketplace' in families:
                for submission in db.session.scalars(select(MarketplaceSubmission).where(MarketplaceSubmission.operations_order_id.in_(batch)).order_by(MarketplaceSubmission.slot)):
                    context['mp_submissions'][int(submission.operations_order_id)].append(submission)
                for po_id,reference in db.session.execute(select(MarketplaceSubmission.operations_order_id,MarketplaceSubmission.external_reference)
                    .join(InvoiceMarketplaceLink,InvoiceMarketplaceLink.submission_id==MarketplaceSubmission.id)
                    .join(InvoiceWorkflow,InvoiceWorkflow.invoice_id==InvoiceMarketplaceLink.invoice_id)
                    .where(MarketplaceSubmission.operations_order_id.in_(batch),InvoiceWorkflow.nupco_gr_number.is_not(None))):
                    context['mp_approval_refs'][int(po_id)].add(reference)
            if 'asn' in families:
                for booking,po_id in db.session.execute(select(ASNBooking,OperationsBookingHeader.operations_order_id)
                    .join(OperationsBookingHeader,OperationsBookingHeader.id==ASNBooking.id).where(OperationsBookingHeader.operations_order_id.in_(batch))):
                    context['asn_bookings'][int(po_id)].append(booking)
        submission_ids=[int(s.id) for entries in context['mp_submissions'].values() for s in entries]
        for batch in chunks(submission_ids):
            for sid,iid in db.session.execute(select(InvoiceMarketplaceLink.submission_id,InvoiceMarketplaceLink.invoice_id).where(InvoiceMarketplaceLink.submission_id.in_(batch))):
                context['mp_links'][int(sid)].append(int(iid));ids.add(int(iid))
        for batch in chunks(sorted(ids)):
            context['workflows'].update({int(wf.invoice_id):wf for wf in db.session.scalars(select(InvoiceWorkflow).where(InvoiceWorkflow.invoice_id.in_(batch)))})
        final_refs.update(wf.nupco_invoice_number.upper() for wf in context['workflows'].values() if wf.nupco_invoice_number)
        for batch in chunks(sorted(final_refs)):
            for final in db.session.scalars(select(InvoiceFinalSubmission).where(InvoiceFinalSubmission.external_reference_norm.in_(batch))):
                context['final_by_ref'][final.external_reference_norm]=final
                context['final_by_id'][int(final.id)]=final
        for batch in chunks(sorted(context['final_by_id'])):
            for sid,iid in db.session.execute(select(InvoiceFinalSubmissionLink.final_submission_id,InvoiceFinalSubmissionLink.invoice_id).where(InvoiceFinalSubmissionLink.final_submission_id.in_(batch))):
                context['final_links'][int(sid)].append(int(iid));ids.add(int(iid))
        for batch in chunks(sorted(ids)):
            register=_base_register(user,invoice_ids=batch)
            context['register_rows'].update({int(row['id']):dict(row) for row in db.session.execute(select(register)).mappings()})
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

    # Retain the existing submission capacity and shared-reference authority,
    # but never make another invoice's progress a prerequisite for this one.
    if preview_context is None:
        planned=[entry.get('values') or {} for entry in prospective_invoices or ()
            if entry.get('operation_type')=='marketplace' and po_id in {int(x) for x in entry.get('po_ids',()) if x is not None}]
        references={entry.get('marketplace_reference') for entry in planned if entry.get('marketplace_reference')}
        approved_refs={entry.get('marketplace_reference') for entry in planned
            if entry.get('marketplace_reference') and entry.get('nupco_gr_number') and entry.get('gr_status')=='GR'}
    else:
        references=set(preview_context['mp_planned_refs'].get(po_id,()))
        approved_refs=set(preview_context['mp_planned_approvals'].get(po_id,()))
    references.update(s.external_reference for s in submissions)
    if values.get('marketplace_reference'):references.add(values['marketplace_reference'])
    if len(references)>4:raise InvoiceValidationError('This upload would create more than four distinct Marketplace submissions for one canonical PO.')
    if values.get('marketplace_reference') and values.get('nupco_gr_number') and values.get('gr_status')=='GR':
        approved_refs.add(values['marketplace_reference'])
    existing_approval=(set(db.session.scalars(select(MarketplaceSubmission.external_reference)
        .join(InvoiceMarketplaceLink,InvoiceMarketplaceLink.submission_id==MarketplaceSubmission.id)
        .join(InvoiceWorkflow,InvoiceWorkflow.invoice_id==InvoiceMarketplaceLink.invoice_id)
        .where(MarketplaceSubmission.operations_order_id==po_id,InvoiceWorkflow.nupco_gr_number.is_not(None))))
        if preview_context is None else preview_context['mp_approval_refs'].get(po_id,set()))
    approved_refs.update(existing_approval)
    context={'po_count':1,'po_id':po_id,'marketplace_used':len(submissions),
        'marketplace_joinable':len(submissions),'marketplace_approval_evidence':bool(reference and reference in approved_refs),
        'marketplace_stored_status':saved.status if saved else None,'marketplace_submission_id':selected}
    final_ref=values.get('nupco_invoice_number')
    if final_ref:
        final_selected=values.get('final_submission_id')
        final=(db.session.scalar(select(InvoiceFinalSubmission).where(InvoiceFinalSubmission.external_reference_norm==final_ref.upper()))
            if preview_context is None else preview_context['final_by_ref'].get(final_ref.upper()))
        if final_selected:
            chosen=(db.session.get(InvoiceFinalSubmission,integer(final_selected,'Final Submission ID'))
                if preview_context is None else preview_context['final_by_id'].get(integer(final_selected,'Final Submission ID')))
            if chosen is None or chosen.operations_order_id!=po_id or chosen.external_reference!=final_ref:
                raise InvoiceValidationError('The final submission must match this canonical PO and NUPCO Invoice Number.')
            final=chosen
        if final:
            if final.operations_order_id!=po_id:raise InvoiceValidationError('This final NUPCO Invoice Number belongs to a different canonical PO.')
            linked_ids=(db.session.scalars(select(InvoiceFinalSubmissionLink.invoice_id).where(InvoiceFinalSubmissionLink.final_submission_id==final.id))
                if preview_context is None else preview_context['final_links'].get(int(final.id),()))
            for iid in linked_ids:
                if preview_context is None:register_row(user,int(iid))
                elif int(iid) not in preview_context['register_rows']:raise PermissionError('The canonical final submission includes an invoice outside your authorized scope.')
            values['final_submission_id']=str(final.id)
        # This is a proposed, validated relationship. Commit creates it only
        # after this invoice's actual prerequisites are rechecked under locks.
        context['final_submission_recorded']=True
    return context


def _prepare_workflow(user, *, operation_type, values, invoice=None, po_ids=(), invoice_date=None,
        imported=True, reason=None, prospective_invoices=(), preview_context=None, operation_types=()):
    """Pure preparation shared by manual updates and universal Excel imports."""
    errors=[];warnings=[];permission_errors=[]
    if operation_type not in OPERATION_BY_KEY:
        return {'values':{},'errors':['The canonical Sales PO type requires review.'],'warnings':[],'changed':False}
    family=OPERATION_BY_KEY[operation_type]['workflow'];perms=permissions(user) if preview_context is None else preview_context['permissions']
    if not isinstance(values,dict):return {'values':{},'errors':['Submit valid invoice workflow values.'],'warnings':[],'changed':False}
    row={};workflow=None
    if invoice is not None:
        if preview_context is None:
            row=dict(register_row(user,invoice.id));workflow=db.session.scalar(select(InvoiceWorkflow).where(InvoiceWorkflow.invoice_id==invoice.id))
        else:
            if int(invoice.id) not in preview_context['register_rows']:raise PermissionError('Invoice was not found in your authorized workspace and scope.')
            row=dict(preview_context['register_rows'][int(invoice.id)]);workflow=preview_context['workflows'].get(int(invoice.id))
    if invoice is not None and row['operation_type']!=operation_type and operation_type!='mixed':errors.append('The uploaded workflow type conflicts with the actual canonical invoice PO type.')
    if not po_ids and invoice is not None:
        po_ids=db.session.scalars(select(InvoiceLine.operations_order_id).where(InvoiceLine.invoice_id==invoice.id).distinct())
    po_ids={int(value) for value in po_ids if value is not None}
    before=_references(row,workflow) if invoice is not None else {'gr_status':'NO','payment_status':'PENDING',
        'hospital_portal_status':'PENDING','hospital_approval_status':'PENDING'}
    before['marketplace_submission_id']=str(row['marketplace_submission_id']) if row.get('marketplace_submission_id') else None
    merged=dict(before)
    incoming={key:value for key,value in values.items() if not imported or not _blank(value)}
    allowed=({'gr_status','payment_status'} if family=='direct' else WORKFLOW_INPUTS[family]|COMMON_WORKFLOW_INPUTS)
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
                if family=='direct':options={'gr_status':{'NO','POD'},'payment_status':{'PENDING','PAID'}}[key]
                if normalized not in options:
                    raise InvoiceValidationError('Direct Customers accepts only No / POD for Document Status and Yes / No for Paid.' if family=='direct' else
                        'Choose No / POD / GR for receipt, Yes / No for completed payment, or Submitted / Approved / Rejected for hospital approval.')
                if key=='payment_status' and normalized=='PENDING' and before.get(key)=='PARTIAL':
                    normalized='PARTIAL';warnings.append('Existing partial-payment history remains recorded; Payment No means the invoice is not fully paid.')
            else:normalized=before.get(key) if str(raw or '')==str(before.get(key) or '') else text_value(raw,key.replace('_',' ').title(),max(160,len(str(before.get(key) or ''))))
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
    if family=='mixed':
        prospective=next((p for p in prospective_invoices if p.get('operation_type')=='mixed' and (p.get('invoice_id')==int(invoice.id) if invoice is not None else p.get('values')==values)),{})
        types=operation_types or row.get('operation_types') or prospective.get('operation_types') or ()
        families={OPERATION_BY_KEY.get(k,{}).get('workflow') for k in types}
        if merged.get('gr_number') and not merged.get('nupco_gr_number'):merged['nupco_gr_number']=merged['gr_number']
        if 'asn' in families and merged.get('nupco_gr_number'):
            if not merged.get('asn_number'):errors.append('ASN Number is required for the ASN portion of this invoice.')
            if merged.get('gr_status')!='GR':errors.append('GR is required for the ASN portion of this invoice.')
            merged['gr_number']=merged['nupco_gr_number']
        if 'asn' in families and merged.get('nupco_invoice_number') and any(not merged.get(k) for k in ('asn_number','asn_delivery_date','gr_number')):errors.append('The ASN portion requires ASN, delivery date and GR before final upload.')
        if 'rgr' in families and merged.get('rgr_number') and (merged.get('gr_status')!='GR' or not merged.get('proforma_number')):errors.append('The RGR portion requires GR and Proforma.')
        if 'rgr' in families and merged.get('nupco_invoice_number') and any(not merged.get(k) for k in ('proforma_number','rgr_number','nupco_gr_number')):errors.append('The RGR portion requires Proforma, RGR and NUPCO GR before final upload.')
        if 'hospital' in families:
            if merged.get('hospital_portal_reference') and merged.get('gr_status')!='GR':errors.append('Hospital upload requires GR.')
            if merged.get('hospital_approval_status') in ('APPROVED','REJECTED') and not merged.get('hospital_portal_reference'):errors.append('Hospital approval requires the upload reference.')
            if merged.get('payment_status') in ('PAID','PARTIAL') and merged.get('hospital_approval_status')!='APPROVED':errors.append('Hospital approval is required before recording payment.')
        if 'marketplace' in families and any(merged.get(k)!=before.get(k) and merged.get(k) for k in ('marketplace_reference','marketplace_submission_id','nupco_invoice_number','final_submission_id')):
            errors.append('A mixed current Marketplace invoice requires authorized canonical submission reconciliation. Historical Excel references remain supported.')
        if families.intersection({'asn','rgr','marketplace'}) and merged.get('payment_status') in ('PAID','PARTIAL') and not merged.get('nupco_invoice_number'):errors.append('The required NUPCO Invoice Number is missing.')
    facts=dict(row);facts.update(merged)
    facts['historical_document_import']=False
    facts.update(operation_type=operation_type,po_count=len(po_ids),paid=merged.get('payment_status')=='PAID',
        invoice_date=invoice_date or (invoice.invoice_date if invoice is not None else None),
        financial_review=bool(row.get('financial_review',False)))
    if not facts.get('currency') and po_ids:
        currencies=({getattr(po,'currency',None) for po in db.session.scalars(select(OperationsOrder).where(OperationsOrder.id.in_(po_ids)))}
            if preview_context is None else {preview_context['currencies'].get(po_id) for po_id in po_ids})
        if invoice is None:
            try:
                currencies={canonical_invoice_currency(value) for value in currencies}
            except InvoiceValidationError as exc:
                errors.append(str(exc));currencies=set()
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
        if family not in ('hospital','direct','mixed') and not merged.get('nupco_invoice_number'):errors.append('Completed payment requires the valid final NUPCO Invoice Number.')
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
        errors.append('NUPCO Invoice Number requires this invoice’s Marketplace submission, hospital GR, corresponding NUPCO GR and reconciled financial snapshot.')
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


def preview_import_workflow(user, *, operation_type, values, invoice=None, po_ids=(), invoice_date=None, prospective_invoices=(), preview_context=None, operation_types=()):
    """Read-only merged import preview. Blank optional cells preserve existing data."""
    with db.session.no_autoflush:
        return _prepare_workflow(user,operation_type=operation_type,values=values,invoice=invoice,po_ids=po_ids,
            invoice_date=invoice_date,imported=True,prospective_invoices=prospective_invoices,preview_context=preview_context,operation_types=operation_types)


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
        raise InvoiceValidationError(_locks(row,_references(row,workflow)).get('nupco_invoice_number','This invoice’s Marketplace submission requirements are not met.'))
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
    if row.get('historical_document_import') and not imported:
        return _apply_historical_followup(user,invoice,lines,row,values,reason=reason)
    plan=_prepare_workflow(user,operation_type=operation_type,values=values,invoice=invoice,
        po_ids={line.operations_order_id for line in lines if line.operations_order_id is not None},invoice_date=invoice.invoice_date,imported=imported,reason=reason)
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
    if family in ('asn','mixed'):
        if 'asn_delivery_date' in prepared:workflow.asn_delivery_date=_parse_date(prepared['asn_delivery_date'],'ASN Delivery Date')
        if prepared.get('asn_booking_id'):workflow.asn_booking_id=integer(prepared['asn_booking_id'],'ASN Booking ID')
    if family in ('hospital','mixed'):
        workflow.hospital_portal_status='UPLOADED' if workflow.hospital_portal_reference else 'PENDING'
        new=prepared.get('hospital_approval_status',workflow.hospital_approval_status)
        if workflow.hospital_approval_status=='APPROVED' and new!='APPROVED' and workflow.payment_status!='PENDING':
            raise InvoiceValidationError('Hospital approval cannot be removed after received payment.')
        if new!=workflow.hospital_approval_status:
            workflow.hospital_approval_status=new
            if new in ('APPROVED','REJECTED') and workflow.hospital_approval_added_at is None:workflow.hospital_approval_added_at=utcnow()
    if family=='marketplace':
        _marketplace_change(user,invoice,lines,workflow,prepared,reason)
        if 'marketplace_reference' in prepared:workflow.marketplace_reference=None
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
            invoice.payment_date=payment_date
            if new_payment=='PAID':invoice.paid=True
            db.session.add(InvoicePayment(payment_ref=next_serial_reference('IPY'),invoice_id=invoice.id,status=new_payment,
                previous_status=old_payment,external_reference=workflow.payment_reference,payment_date=payment_date,
                actor_user_id=user.id,actor_name=user.username,reason=reason))
    elif new_payment in ('PARTIAL','PAID') and _iso(payment_date)!=before.get('payment_date'):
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


def _apply_historical_followup(user,invoice,lines,row,values,*,reason=None):
    """Edit one historical invoice without reconstructing operational records.

    The caller already holds the normal invoice/source locks and version check.
    Payment status is document evidence; existing cash/payment records remain
    intact and a status correction never fabricates an accounting amount.
    """
    from . import historical_upload
    if not isinstance(values,dict):raise InvoiceValidationError('Submit valid invoice follow-up values.')
    if invoice.status=='CANCELLED' or not any(line.effective_qty>0 for line in lines):
        raise InvoiceValidationError('Fully cancelled invoices are read-only.')
    if row.get('financial_review'):
        raise InvoiceValidationError('Review the existing issued financial snapshot before changing invoice follow-up.')
    workflow=ensure_workflow(invoice,user)
    before=_references(row,workflow)
    allowed=historical_upload.FIELDS-{'unmapped_workflow_reference'}
    submitted=dict(values)
    # Selecting a live record is a different operation. Retain existing links
    # when an unchanged UI value is echoed, but never resolve joined text.
    for key in ('asn_booking_id','marketplace_submission_id','final_submission_id'):
        if key in submitted:
            old=before.get(key) if key=='asn_booking_id' else row.get(key)
            if str(submitted.pop(key) or '')!=str(old or ''):
                raise InvoiceValidationError('Historical document references are saved as evidence; existing operational links cannot be reassigned here.')
    unsupported=set(submitted)-allowed
    if unsupported:
        raise InvoiceValidationError('Unsupported invoice follow-up field: '+', '.join(sorted(unsupported))+'.')
    normalized={}
    for key,value in submitted.items():
        if key in historical_upload.DATE_FIELDS:
            normalized[key]=_iso(_parse_date(value,key.replace('_',' ').title()))
        elif key in historical_upload.STATUS_FIELDS:
            code=str(value or '').strip().upper()
            if key=='payment_status':code={'YES':'PAID','NO':'PENDING'}.get(code,code)
            if key=='hospital_approval_status':code={'SUBMITTED':'PENDING','':'PENDING'}.get(code,code)
            choices={'gr_status':{'NO','POD','GR'},'payment_status':{'PENDING','PARTIAL','PAID'},
                'hospital_approval_status':{'PENDING','APPROVED','REJECTED'}}[key]
            if code not in choices:raise InvoiceValidationError('Choose a valid invoice receipt, payment or hospital approval status.')
            if key=='payment_status' and before.get(key)=='PARTIAL' and code=='PENDING':code='PARTIAL'
            normalized[key]=code
        else:
            normalized[key]=before.get(key) if str(value or '')==str(before.get(key) or '') else text_value(
                value,key.replace('_',' ').title(),max(1024*1024,len(str(before.get(key) or ''))+32767))
    if 'gr_number' in normalized or 'nupco_gr_number' in normalized:
        if all(key in normalized for key in ('gr_number','nupco_gr_number')) and normalized['gr_number']!=normalized['nupco_gr_number']:
            raise InvoiceValidationError('NUPCO GR Number must have one shared invoice-level value.')
        merged_gr=normalized.get('nupco_gr_number',normalized.get('gr_number'))
        normalized['gr_number']=normalized['nupco_gr_number']=merged_gr
    changed={key:value for key,value in normalized.items() if (before.get(key) or None)!=(value or None)}
    if not changed:raise InvoiceValidationError('No status changes to save.')
    if before.get('payment_status')=='PAID' and normalized.get('payment_status','PAID')!='PAID':
        raise InvoiceValidationError('Received full payment cannot be erased through status updates; financial reconciliation is required.')
    for key,value in changed.items():
        require_permission(user,'gr' if key=='gr_status' else 'payment' if key.startswith('payment') else 'workflow')
        old=before.get(key)
        if old and key not in ('payment_status','gr_status'):
            downstream=bool(row.get('paid') or row.get('nupco_invoice_number') or row.get('nupco_gr_number'))
            _correction(user,old,value,key.replace('_',' ').title(),reason,
                downstream and key!='nupco_invoice_number')
        if key=='gr_status' and {'NO':0,'POD':1,'GR':2}.get(value,0)<{'NO':0,'POD':1,'GR':2}.get(old,0):
            require_permission(user,'reconcile')
            if not reason:raise InvoiceValidationError('Enter the reason for correcting the recorded invoice receipt status.')
    for key,value in changed.items():
        if key in historical_upload.DATE_FIELDS:value=_parse_date(value,key.replace('_',' ').title())
        target=invoice if key in ('asn_number','gr_number','gr_status','payment_date') else workflow
        setattr(target,key,value)
    invoice.receipt=invoice.gr_status in ('GR','POD')
    invoice.paid=workflow.payment_status=='PAID'
    if 'nupco_invoice_number' in changed:invoice.sus_number=workflow.nupco_invoice_number
    if 'hospital_portal_reference' in changed:
        workflow.hospital_portal_status='UPLOADED' if workflow.hospital_portal_reference else 'PENDING'
    if 'gr_status' in changed:invoice.gr_received_at=utcnow()
    db.session.flush()
    historical_upload.record_manual_update(invoice,workflow,user,before,changed,reason=reason)
    _advance(invoice,workflow,user,row['workflow_status'])
    return invoice


def update_workflow(user,invoice_id,payload):
    perms=permissions(user)
    if not (perms['workflow'] or perms['payment'] or perms['gr']):raise PermissionError('You do not have permission to update this invoice workflow.')
    _require_version(payload)
    sublist=normalize_sublist(payload.get('sublist'))
    row=register_row(user,invoice_id);actual=row['operation_type']
    if not _belongs_operation(row,sublist):raise InvoiceValidationError('The selected invoice does not belong to this operation view.')
    return _apply_workflow_values(user,invoice_id,operation_type=actual,values=payload.get('values'),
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
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.reconciliation import (
        lock_invoice_cancellation_sources,assert_invoice_cancellation_sources)
    locked_delivery_ids=lock_invoice_cancellation_sources(user,invoice_id)
    from .booking_locks import (lock_invoice_booking_sources, assert_invoice_booking_sources,
        lock_private_booking_source_rows)
    locked_booking_sources=lock_invoice_booking_sources([invoice_id])
    invoice,lines=_load_invoice(user,invoice_id,lock=True)
    lock_private_booking_source_rows(locked_booking_sources)
    assert_invoice_booking_sources([invoice_id],locked_booking_sources)
    invoice._cancellation_replayed=False
    replay=db.session.scalar(select(InvoiceCancellation).where(InvoiceCancellation.invoice_id==invoice_id,InvoiceCancellation.idempotency_key==token))
    if replay:
        saved=dict(db.session.execute(select(InvoiceCancellationLine.invoice_line_id,InvoiceCancellationLine.cancelled_qty).where(InvoiceCancellationLine.cancellation_id==replay.id)).all())
        if replay.mode!=mode or replay.reason!=reason or {k:v for k,v in quantities.items() if v}!=saved:
            raise InvoiceValidationError('This confirmation token was already used for a different cancellation.')
        invoice._cancellation_replayed=True
        return invoice
    if payload['expected_version']!=invoice.workflow_version:raise InvoiceValidationError('Invoice quantities changed in another session. Refresh the cancellation dialog.')
    if invoice.status=='CANCELLED' or not any(l.effective_qty for l in lines):raise InvoiceValidationError('The invoice is fully cancelled; there is no quantity left to cancel.')
    available={int(line.id):line.effective_qty for line in lines}
    if set(quantities)-set(available):raise InvoiceValidationError('A submitted invoice line does not belong to this invoice.')
    if any(qty>available[line_id] for line_id,qty in quantities.items()):raise InvoiceValidationError('Cancel Qty exceeds the quantity currently available to cancel.')
    if not any(quantities.values()):raise InvoiceValidationError('Enter at least one positive cancellation quantity.')
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_coverage_by_line_ids
    covered=invoice_coverage_by_line_ids(available)
    if any(available[line_id]-qty < covered.get(line_id,0) for line_id,qty in quantities.items()):
        raise InvoiceValidationError('This cancellation would reduce an invoice below its recorded delivery coverage. Record the applicable return or authorized replacement coverage correction first.')
    all_remaining=all(quantities.get(line_id,0)==qty for line_id,qty in available.items())
    if mode=='FULL' and not all_remaining:raise InvoiceValidationError('Full Cancellation must select every currently remaining invoice quantity.')
    if mode=='PARTIAL' and all_remaining:raise InvoiceValidationError('All remaining quantities are selected. Choose Full Cancellation.')
    if all_remaining:assert_invoice_cancellation_sources(user,invoice_id,locked_delivery_ids)
    workflow=ensure_workflow(invoice,user);before_status=register_row(user,invoice_id)['workflow_status']
    external=bool(invoice.paid or workflow.payment_status!='PENDING' or workflow.nupco_invoice_number or workflow.rgr_number or workflow.nupco_gr_number or
        workflow.hospital_portal_status=='UPLOADED' or workflow.hospital_approval_status!='PENDING' or
        db.session.scalar(select(InvoiceMarketplaceLink.id).where(InvoiceMarketplaceLink.invoice_id==invoice_id)))
    reconcile_reason=text_value(payload.get('reconciliation_reason'),'Reconciliation reason',4000)
    if external:
        require_permission(user,'reconcile')
        if payload.get('acknowledge_reconciliation') is not True or not reconcile_reason:
            raise InvoiceValidationError('This invoice has external processing or payments. An authorized reconciler must acknowledge the separate external/financial correction and record its reason.')
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_booking_coverage_evidence
    booking_before=invoice_booking_coverage_evidence(invoice.id)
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
    booking_after=invoice_booking_coverage_evidence(invoice.id)
    record_history(invoice,user,'INVOICE_'+mode+'_CANCELLED',{'effective_value':before_total,'status':'ACTIVE','booking_connections':booking_before},
        {'effective_value':after_total,'status':invoice.status,'cancellation_id':str(event.id),'cancellation_reference':event.cancellation_ref,
            'lines':[{'invoice_line_id':str(l.id),'cancelled_qty':q,'previous_effective_qty':prev,'effective_qty':l.effective_qty} for l,q,prev,v in changed],
            'external_reconciliation_required':external,'reconciliation_reason':reconcile_reason,'booking_connections':booking_after},reason)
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
        if selected not in OPERATION_BY_KEY or selected=='mixed':raise InvoiceValidationError('Select the actual operation type supported by the issued invoice.')
        canonical={operation_key((line.operations_line.po_type.name if line.operations_line.po_type else line.operations_line.type)) for line in lines if line.operations_line is not None}
        if row['operation_type']=='direct_customers':
            canonical={'direct_customers'}
        elif any(line.operations_order_line_id is None for line in lines):
            raise InvoiceValidationError('An invoice without Sales PO lines must retain its established Direct Customers classification.')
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
            if not line.financial_review_required:
                if line.vat_rate!=vat:raise InvoiceValidationError('Established historical VAT snapshots cannot be overwritten by metadata review.')
                # A reliable issued net price is authoritative. Reversing its
                # rounded inclusive price would silently change that snapshot.
                continue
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
        if line_changes:after['line_reviews']=line_changes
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
    workbook=Workbook(write_only=True);register=workbook.create_sheet('Cancelled Invoices' if normalize_sublist(filters.get('sublist'))=='cancelled' else 'Invoices');items=workbook.create_sheet('Invoice Lines')
    cancellations=workbook.create_sheet('Cancellation History');remarks_sheet=workbook.create_sheet('Remarks')
    history_sheet=workbook.create_sheet('Status History');payments_sheet=workbook.create_sheet('Payments')
    overflow=workbook.create_sheet('Long Values');overflow.append(['Source Sheet','Source Row','Column','Part','Complete Value (part)'])
    sheet_rows=defaultdict(int)
    def cell_value(value):
        # Excel retains only fifteen significant decimal digits in numeric cells.
        # Keep large quantities and financial decimals exact as explicit text.
        if isinstance(value,int) and not isinstance(value,bool) and abs(value)>999999999999999:value=str(value)
        if isinstance(value,Decimal) and len(value.normalize().as_tuple().digits)>15:value=str(value)
        # Force untrusted strings to actual XLSX text, never executable formulas.
        if isinstance(value,str) and value.startswith(('=','+','-','@')):
            cell=WriteOnlyCell(register,value=value);cell.data_type='s';return cell
        return value
    def append(sheet,row):
        sheet_rows[sheet.title]+=1
        # XLSX cells have a hard 32,767-character limit. Preserve exceptionally
        # long consolidated references and original audit JSON in ordered chunks.
        values=[]
        for column,value in enumerate(row,1):
            if isinstance(value,str) and len(value)>32767:
                for part,start in enumerate(range(0,len(value),30000),1):
                    chunk=WriteOnlyCell(overflow,value=value[start:start+30000]);chunk.data_type='s'
                    overflow.append([sheet.title,sheet_rows[sheet.title],column,part,chunk])
                value=f'Full value: Long Values sheet / {sheet.title} row {sheet_rows[sheet.title]} column {column}'
            values.append(cell_value(value))
        sheet.append(values)
    extra_fields=[('ASN Added Date','asn_added_at','date'),('GR Added Date','gr_added_at','date'),('Proforma Added Date','proforma_added_at','date'),
        ('GR Received Date/Time','gr_received_at','time'),('Marketplace Status','marketplace_status','raw'),('Marketplace Added Date','marketplace_added_at','date'),
        ('Marketplace Approved Date','marketplace_approved_at','date'),('Hospital Portal Status','hospital_portal_status','raw'),
        ('Hospital Portal Reference','hospital_portal_reference','raw'),('Hospital Portal Added Date','hospital_portal_added_at','date'),
        ('Hospital Approval Status','hospital_effective_status','raw'),('Historical Hospital Approval Reference','hospital_approval_reference','raw'),
        ('Hospital Approval Added Date','hospital_approval_added_at','date'),('Payment Reference','payment_reference','raw'),('Payment Added Date','payment_added_at','date'),
        ('Original Quantity','original_qty','raw'),('Effective Quantity','total_qty','raw'),('Review Required','review_required','raw'),
        ('External Reconciliation Required','external_reconciliation_required','raw'),('SUS Number — Legacy Reference','sus_number','raw'),
        ('Derived Workflow Position','reference_status','reference'),('Customer Name','customer_name','raw'),
        ('City','city','raw'),('Customer Reference','customer_reference','raw'),
        ('Cancellation Date','cancelled_at','time'),('Cancelled By','cancelled_by','raw'),('Cancellation Reason','cancel_reason','raw'),
        ('Invoice Quantity Including Cancellations','pre_cancellation_qty','raw')]
    append(register,['Invoice Number','Invoice Date','Operation Type','Facility','Area','PO Number','ASN / Proforma Number','ASN Delivery Date','GR Status',
        'RGR Number','RGR Added Date','Marketplace Reference','GR Number','NUPCO GR Number','NUPCO GR Added Date','NUPCO Invoice Number','NUPCO Invoice Added Date',
        'Issued Invoice Value Incl VAT','Effective Invoice Value Incl VAT','Currency','Payment Status','Payment Date','Current Workflow Status','Pending Days','Cancellation Status','Remarks']+[field[0] for field in extra_fields]+['Invoice Value Including Cancellations Incl VAT','Invoice ID'])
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
                +[(_date_display(row[key]) if kind=='date' else _time_display(row[key]) if kind=='time' else REFERENCE_LABELS.get(row[key],row[key]) if kind=='reference' else row[key]) for label,key,kind in extra_fields]+[row['pre_cancellation_value'] if money else None,str(row['id'])])
        for line in db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id.in_(ids)).options(joinedload(InvoiceLine.item),joinedload(InvoiceLine.operations_line)).order_by(InvoiceLine.invoice_id,InvoiceLine.id)):
            review=line.financial_review_required
            append(items,[byid[int(line.invoice_id)]['invoice_number'],line.line_ref,line.operations_line.line_number if line.operations_line else None,line.item.item_code,line.item.item_name,line.invoice_qty,line.effective_qty,
                ('Requires Review' if review else line.net_unit_price) if money else None,('Requires Review' if review else line.vat_rate) if money else None,
                line.line_value if money else None,line.effective_value if money else None,line.unit_price if money else None,review,str(line.invoice_id),str(line.id)])
        for event,line,item in db.session.execute(select(InvoiceCancellation,InvoiceCancellationLine,Item).join(InvoiceCancellationLine,InvoiceCancellationLine.cancellation_id==InvoiceCancellation.id)
            .join(InvoiceLine,InvoiceLine.id==InvoiceCancellationLine.invoice_line_id).join(Item,Item.id==InvoiceLine.item_id).where(InvoiceCancellation.invoice_id.in_(ids)).order_by(InvoiceCancellation.id,InvoiceCancellationLine.id)):
            append(cancellations,[byid[int(event.invoice_id)]['invoice_number'],event.cancellation_ref,event.mode,event.actor_name,_time_display(event.created_at),event.reason,item.item_code,item.item_name,line.cancelled_qty,line.remaining_qty,line.amount if money else None,event.external_reconciliation_required,event.reconciliation_reason,str(event.id),str(line.id)])
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_reconciliation_evidence
        history_records=list(db.session.scalars(select(InvoiceHistory).where(InvoiceHistory.invoice_id.in_(ids)).order_by(InvoiceHistory.id)))
        by_invoice_history=defaultdict(list)
        for h in history_records:by_invoice_history[int(h.invoice_id)].append({'id':h.id,'previous':h.previous_values,'new':h.new_values})
        scoped_history={entry['id']:entry for identity,records in by_invoice_history.items()
            for entry in invoice_reconciliation_evidence(records,identity,user=user)}
        for h in history_records:
            evidence=scoped_history[h.id]
            append(history_sheet,[byid[int(h.invoice_id)]['invoice_number'],h.history_ref,h.action,h.actor_name,_time_display(h.created_at),json.dumps(_public_history(evidence['previous'],money),ensure_ascii=False),json.dumps(_public_history(evidence['new'],money),ensure_ascii=False),h.reason,str(h.invoice_id)])
        for p in db.session.scalars(select(InvoicePayment).where(InvoicePayment.invoice_id.in_(ids)).order_by(InvoicePayment.id)):
            append(payments_sheet,[byid[int(p.invoice_id)]['invoice_number'],p.payment_ref,p.status,p.external_reference,p.amount if money else None,_date_display(p.payment_date),'Legacy author unconfirmed' if p.legacy else p.actor_name,p.legacy,str(p.invoice_id)])
        offset+=len(rows)
    output=BytesIO();workbook.save(output);output.seek(0);return output


def listing_absolute_state(user, filters):
    """Current authorized counters for an acknowledgement replay only.

    A replay may follow a lost successful response. Absolute aggregates repair
    that client's stale counters without replaying a delta or fetching cards.
    The normal aggregate service enforces the current filters and financial
    visibility; operation counts use the same whole-invoice scope as the list.
    """
    require_permission(user, 'view')
    state = listing_aggregate_state(user, None, filters)
    register = _base_register(user)
    counts = _operation_counts(register)
    return {**state, 'counts_by_operation': counts}
