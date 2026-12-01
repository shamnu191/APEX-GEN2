"""Canonical Healthcare invoice workflows, atomic mutations and bounded registers.

The legacy issued header/lines remain the financial source. New rows describe
workflow and correction history; none creates stock or another invoice master.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import math
import re

from flask import url_for
from sqlalchemy import and_, case, false, func, literal, not_, or_, select
from sqlalchemy.orm import joinedload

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
    'gr_pending':'GR Pending','reference_missing':'Reference Missing','gr_number_pending':'GR Number Pending',
    'proforma_missing':'Proforma Reference Missing','ready_rgr':'Ready for RGR',
    'rgr_awaiting_gr':'RGR Added — Awaiting NUPCO GR','ready_marketplace':'Ready for Marketplace',
    'marketplace_submitted':'Marketplace Submitted','nupco_gr_pending':'NUPCO GR Pending',
    'awaiting_po_completion':'Awaiting PO Completion','ready_invoice_upload':'Ready for Invoice Upload',
    'awaiting_hospital_approval':'Awaiting Hospital Approval','correction_required':'Rejected / Correction Required',
    'payment_pending':'Payment Pending','paid':'Paid','partial':'Partially Cancelled','cancelled':'Cancelled',
    'review_required':'Review Required','submission_limit':'Marketplace Submission Limit',
}
NEXT_ACTION = {
    'gr_pending':'Receive the required GR','reference_missing':'Record ASN Number and Delivery Date',
    'gr_number_pending':'Record GR Number','proforma_missing':'Record Proforma Number',
    'ready_rgr':'Record RGR Number','rgr_awaiting_gr':'Record NUPCO GR Number',
    'ready_marketplace':'Submit or join an eligible Marketplace submission',
    'marketplace_submitted':'Record Marketplace approval','nupco_gr_pending':'Record NUPCO GR Number',
    'awaiting_po_completion':'Complete the PO and all required Marketplace processing',
    'ready_invoice_upload':'Record the required invoice submission',
    'awaiting_hospital_approval':'Record Hospital Approval','correction_required':'Correct the rejected hospital submission',
    'payment_pending':'Record payment','paid':'No payment action pending','cancelled':'No active workflow',
    'review_required':'Review missing or conflicting legacy information',
    'submission_limit':'Join an eligible existing submission or review the four-submission limit',
}
QUEUE_SETS = {
    'all': ('all','no_gr_pod','pod_received','gr_received','ready_marketplace','ready_rgr','ready_invoice_upload','payment_pending','partial','cancelled'),
    'asn': ('all','gr_pending','reference_missing','gr_number_pending','ready_invoice_upload','payment_pending','paid','partial','cancelled'),
    'rgr': ('all','gr_pending','proforma_missing','ready_rgr','rgr_awaiting_gr','ready_invoice_upload','payment_pending','paid','partial','cancelled'),
    'marketplace': ('all','gr_pending','ready_marketplace','marketplace_submitted','nupco_gr_pending','awaiting_po_completion','ready_invoice_upload','payment_pending','paid','partial','cancelled'),
    'hospital': ('all','gr_pending','ready_invoice_upload','awaiting_hospital_approval','correction_required','payment_pending','paid','partial','cancelled'),
}
GR_LABELS = {'NO':'No GR/POD','POD':'POD Received','GR':'GR Received','REVIEW':'Receipt Needs Review'}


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


def _base_register(user):
    """One SQL row per fully authorized invoice, with no multiplicative history join."""
    op=_operation_expr()
    from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_aggregates import effective_doe_qty_subquery
    doe=effective_doe_qty_subquery('invoice_po_doe')
    completion=(select(OperationsOrderLine.operations_order_id.label('order_id'),
        func.bool_and(or_(OperationsOrderLine.is_active.is_(False),OperationsOrderLine.is_cancelled.is_(True),
            OperationsOrderLine.line_type=='PENALTY',func.coalesce(OperationsOrderLine.delivered,0)+func.coalesce(doe.c.doe_qty,0)>=func.coalesce(OperationsOrderLine.quantity,0))).label('complete'))
        .outerjoin(doe,doe.c.operations_order_line_id==OperationsOrderLine.id).group_by(OperationsOrderLine.operations_order_id).subquery('invoice_po_completion'))
    delivered_at=(select(OperationsBooking.operations_entry_id.label('line_id'),func.max(OperationsBooking.delivered_at).label('at'))
        .where(OperationsBooking.status=='DELIVERED').group_by(OperationsBooking.operations_entry_id).subquery('invoice_delivery_time'))
    # Delivery coverage follows the canonical invoice issue sequence for each exact
    # Operations line. Earlier partial invoices retain coverage; a later invoice
    # cannot reuse their delivered quantity. This creates no inventory movement.
    coverage=(select(InvoiceLine.id.label('invoice_line_id'),
        func.sum(InvoiceLine.effective_qty).over(partition_by=InvoiceLine.operations_order_line_id,
            order_by=(Invoice.created_at,Invoice.id,InvoiceLine.id),rows=(None,0)).label('required_delivery_qty'))
        .join(Invoice,Invoice.id==InvoiceLine.invoice_id).where(Invoice.status=='ACTIVE').subquery('invoice_delivery_coverage'))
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
    line_stmt=line_stmt.group_by(InvoiceLine.invoice_id).having(func.bool_and(allowed))
    lines=line_stmt.subquery('invoice_register_lines')
    slots=(select(MarketplaceSubmission.operations_order_id.label('po_id'),func.count(MarketplaceSubmission.id).label('used'),
        func.bool_and(MarketplaceSubmission.status=='APPROVED').label('all_approved'),
        func.count(MarketplaceSubmission.id).filter(MarketplaceSubmission.status=='SUBMITTED').label('joinable'))
        .group_by(MarketplaceSubmission.operations_order_id).subquery('invoice_marketplace_slots'))
    effective_operation=case((InvoiceWorkflow.resolved_operation_type.is_not(None),InvoiceWorkflow.resolved_operation_type),
        (and_(lines.c.operation_count==1,lines.c.operation_candidate!='review'),lines.c.operation_candidate),else_='review')
    # Required sibling invoice stages are evaluated against real canonical IDs.
    sibling=(select(InvoiceLine.operations_order_id.label('po_id'),
        func.bool_and(or_(Invoice.status=='CANCELLED',and_(InvoiceMarketplaceLink.id.is_not(None),
            MarketplaceSubmission.status=='APPROVED',InvoiceWorkflow.nupco_gr_number.is_not(None)))).label('all_ready'))
        .join(Invoice,Invoice.id==InvoiceLine.invoice_id).outerjoin(InvoiceWorkflow,InvoiceWorkflow.invoice_id==Invoice.id)
        .outerjoin(InvoiceMarketplaceLink,InvoiceMarketplaceLink.invoice_id==Invoice.id)
        .outerjoin(MarketplaceSubmission,MarketplaceSubmission.id==InvoiceMarketplaceLink.submission_id)
        .join(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id)
        .outerjoin(POType,POType.id==OperationsOrderLine.po_type_id).where(op=='marketplace')
        .group_by(InvoiceLine.operations_order_id).subquery('invoice_marketplace_siblings'))
    base=(select(Invoice.id.label('id'),Invoice.invoice_number,Invoice.invoice_date,Invoice.currency,Invoice.created_at,
        Invoice.gr_status,Invoice.gr_received_at,Invoice.paid,Invoice.payment_date,Invoice.status,
        Invoice.workflow_version,Invoice.external_reconciliation_required,Invoice.asn_number,Invoice.gr_number,Invoice.sus_number,
        *[c for c in lines.c if c.name!='invoice_id'],effective_operation.label('operation_type'),
        InvoiceWorkflow.id.label('workflow_id'),InvoiceWorkflow.asn_delivery_date,InvoiceWorkflow.asn_added_at,InvoiceWorkflow.gr_added_at,
        InvoiceWorkflow.proforma_number,InvoiceWorkflow.proforma_added_at,InvoiceWorkflow.rgr_number,InvoiceWorkflow.rgr_added_at,
        InvoiceWorkflow.nupco_gr_number,InvoiceWorkflow.nupco_gr_added_at,InvoiceWorkflow.nupco_invoice_number,InvoiceWorkflow.nupco_invoice_added_at,
        InvoiceWorkflow.hospital_portal_status,InvoiceWorkflow.hospital_portal_reference,InvoiceWorkflow.hospital_portal_added_at,
        InvoiceWorkflow.hospital_approval_status,InvoiceWorkflow.hospital_approval_reference,InvoiceWorkflow.hospital_approval_added_at,
        InvoiceWorkflow.payment_status,InvoiceWorkflow.payment_reference,InvoiceWorkflow.payment_added_at,
        InvoiceWorkflow.pending_since,InvoiceWorkflow.last_status,
        InvoiceMarketplaceLink.submission_id.label('marketplace_submission_id'),MarketplaceSubmission.status.label('marketplace_status'),
        MarketplaceSubmission.external_reference.label('marketplace_reference'),MarketplaceSubmission.submitted_at.label('marketplace_added_at'),
        MarketplaceSubmission.approved_at.label('marketplace_approved_at'),func.coalesce(slots.c.used,0).label('marketplace_used'),
        func.coalesce(slots.c.joinable,0).label('marketplace_joinable'),func.coalesce(slots.c.all_approved,False).label('submissions_approved'),
        func.coalesce(sibling.c.all_ready,False).label('marketplace_siblings_ready'))
        .join(lines,lines.c.invoice_id==Invoice.id).outerjoin(InvoiceWorkflow,InvoiceWorkflow.invoice_id==Invoice.id)
        .outerjoin(InvoiceMarketplaceLink,InvoiceMarketplaceLink.invoice_id==Invoice.id)
        .outerjoin(MarketplaceSubmission,MarketplaceSubmission.id==InvoiceMarketplaceLink.submission_id)
        .outerjoin(slots,slots.c.po_id==lines.c.po_id).outerjoin(sibling,sibling.c.po_id==lines.c.po_id)).subquery('invoice_register_base')
    mp_ready=and_(base.c.po_count==1,base.c.po_complete,base.c.submissions_approved,base.c.marketplace_siblings_ready,
        base.c.marketplace_status=='APPROVED',base.c.nupco_gr_number.is_not(None))
    review=or_(base.c.operation_type=='review',base.c.gr_status=='REVIEW',base.c.financial_review,
        base.c.invoice_date.is_(None),base.c.currency.is_(None))
    status=case(
        (or_(base.c.total_qty<=0,base.c.status=='CANCELLED'),'cancelled'),
        (review,'review_required'),
        (or_(base.c.paid,base.c.payment_status=='PAID'),'paid'),
        (base.c.gr_status!='GR','gr_pending'),
        (and_(base.c.operation_type.in_(ASN_TYPES),or_(base.c.asn_number.is_(None),base.c.asn_delivery_date.is_(None))),'reference_missing'),
        (and_(base.c.operation_type.in_(ASN_TYPES),base.c.gr_number.is_(None)),'gr_number_pending'),
        (and_(base.c.operation_type.in_(ASN_TYPES),base.c.nupco_invoice_number.is_not(None)),'payment_pending'),
        (base.c.operation_type.in_(ASN_TYPES),'ready_invoice_upload'),
        (and_(base.c.operation_type.in_(RGR_TYPES),base.c.proforma_number.is_(None)),'proforma_missing'),
        (and_(base.c.operation_type.in_(RGR_TYPES),base.c.rgr_number.is_(None)),'ready_rgr'),
        (and_(base.c.operation_type.in_(RGR_TYPES),base.c.nupco_gr_number.is_(None)),'rgr_awaiting_gr'),
        (and_(base.c.operation_type.in_(RGR_TYPES),base.c.nupco_invoice_number.is_(None)),'ready_invoice_upload'),
        (base.c.operation_type.in_(RGR_TYPES),'payment_pending'),
        (and_(base.c.operation_type=='marketplace',base.c.marketplace_submission_id.is_(None),base.c.marketplace_used>=4,base.c.marketplace_joinable==0),'submission_limit'),
        (and_(base.c.operation_type=='marketplace',base.c.marketplace_submission_id.is_(None)),'ready_marketplace'),
        (and_(base.c.operation_type=='marketplace',base.c.marketplace_status!='APPROVED'),'marketplace_submitted'),
        (and_(base.c.operation_type=='marketplace',base.c.nupco_gr_number.is_(None)),'nupco_gr_pending'),
        (and_(base.c.operation_type=='marketplace',base.c.nupco_invoice_number.is_not(None)),'payment_pending'),
        (and_(base.c.operation_type=='marketplace',mp_ready),'ready_invoice_upload'),
        (base.c.operation_type=='marketplace','awaiting_po_completion'),
        (base.c.hospital_portal_status!='UPLOADED','ready_invoice_upload'),
        (base.c.hospital_approval_status=='REJECTED','correction_required'),
        (base.c.hospital_approval_status!='APPROVED','awaiting_hospital_approval'),else_='payment_pending')
    derived=select(base,status.label('workflow_status'),review.label('review_required'),mp_ready.label('marketplace_final_ready')).subquery('invoice_register_status')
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
        item_match=(select(InvoiceLine.id).join(Item,Item.id==InvoiceLine.item_id).where(InvoiceLine.invoice_id==register.c.id,
            or_(Item.item_code.ilike(pattern),Item.nupco_code.ilike(pattern),Item.item_name.ilike(pattern),InvoiceLine.line_ref.ilike(pattern))).exists())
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
            else:
                stmt=stmt.where(register.c.paid.is_(False)) if key=='payment_status' and value=='UNPAID' else stmt.where(getattr(register.c,key)==value)
    cancellation=str(filters.get('cancellation_status') or '').upper()
    if cancellation=='FULL':stmt=stmt.where(register.c.total_qty==0)
    elif cancellation=='PARTIAL':stmt=stmt.where(register.c.cancelled_qty>0,register.c.total_qty>0)
    elif cancellation=='NONE':stmt=stmt.where(register.c.cancelled_qty==0)
    elif cancellation:raise InvoiceValidationError('Choose a valid cancellation status.')
    if include_queue and filters.get('queue'):
        stmt=stmt.where(queue_predicate(register,str(filters['queue'])))
    return stmt


def queue_predicate(r,key):
    if key=='all':return literal(True)
    if key=='no_gr_pod':return and_(r.c.gr_status=='NO',r.c.total_qty>0)
    if key=='pod_received':return and_(r.c.gr_status=='POD',r.c.total_qty>0)
    if key=='gr_received':return and_(r.c.gr_status=='GR',r.c.total_qty>0)
    if key=='partial':return and_(r.c.cancelled_qty>0,r.c.total_qty>0)
    if key=='cancelled':return r.c.total_qty==0
    if key=='gr_pending':return and_(r.c.gr_status!='GR',r.c.total_qty>0)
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
        workflow_status=status,workflow_label=LABELS[status],next_action=NEXT_ACTION.get(status,''),pending_days=days,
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
    summaries=[{'key':key,'label':LABELS[key],'count':int(totals[idx*2]),'value':None,'values_by_currency':{}} for idx,key in enumerate(keys)]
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
            'workflow_statuses':[{'key':k,'label':v} for k,v in LABELS.items() if k not in ('all','no_gr_pod','pod_received','gr_received','partial')],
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
    result={key:row.get(key) for key in ('asn_number','gr_number','marketplace_status','marketplace_reference')}
    for key in ('asn_delivery_date','proforma_number','rgr_number','nupco_gr_number','nupco_invoice_number',
        'hospital_portal_status','hospital_portal_reference','hospital_approval_status','hospital_approval_reference','payment_status','payment_reference'):
        result[key]=getattr(workflow,key,None) if workflow else None
    result['asn_booking_id']=str(workflow.asn_booking_id) if workflow and workflow.asn_booking_id else None
    result['asn_delivery_date']=_iso(result['asn_delivery_date'])
    result['marketplace_status']=result.get('marketplace_status') or 'PENDING'
    result['payment_status']='PAID' if row['paid'] else result.get('payment_status') or 'PENDING'
    return result


def _workflow_fields(family,values,dates,locks,editable,payment_allowed,workflow_allowed=True):
    choices={'marketplace_status':[('PENDING','Pending'),('SUBMITTED','Submitted'),('APPROVED','Approved')],
        'hospital_portal_status':[('PENDING','Pending'),('UPLOADED','Uploaded')],
        'hospital_approval_status':[('PENDING','Pending'),('APPROVED','Approved'),('REJECTED','Rejected')],
        'payment_status':[('PENDING','No'),('PAID','Yes')] if family!='hospital' else [('PENDING','Pending'),('PARTIAL','Partially Paid'),('PAID','Paid')]}
    fields={
        'asn':[('asn_number','ASN Number'),('asn_delivery_date','ASN Delivery Date'),('gr_number','GR Number'),('nupco_invoice_number','NUPCO Invoice Number'),('payment_status','Payment Status')],
        'rgr':[('proforma_number','Proforma Number'),('rgr_number','RGR Number'),('nupco_gr_number','NUPCO GR Number'),('nupco_invoice_number','NUPCO Invoice Number'),('payment_status','Payment Status')],
        'marketplace':[('marketplace_status','Marketplace Upload Status'),('marketplace_reference','Marketplace Reference Number'),('nupco_gr_number','NUPCO GR Number'),('nupco_invoice_number','NUPCO Invoice Number'),('payment_status','Payment Status')],
        'hospital':[('hospital_portal_status','Hospital Portal Upload'),('hospital_portal_reference','Portal Reference'),('hospital_approval_status','Hospital Approval'),('hospital_approval_reference','Approval Reference'),('payment_status','Payment Status'),('payment_reference','Payment Reference')],
    }.get(family,[])
    datekeys={'asn_number':'asn_added_at','gr_number':'gr_added_at','proforma_number':'proforma_added_at','rgr_number':'rgr_added_at',
        'nupco_gr_number':'nupco_gr_added_at','nupco_invoice_number':'nupco_invoice_added_at','marketplace_reference':'marketplace_added_at',
        'hospital_portal_reference':'hospital_portal_added_at','hospital_approval_reference':'hospital_approval_added_at','payment_status':'payment_date','payment_reference':'payment_added_at'}
    result=[]
    for key,label in fields:
        result.append({'key':key,'label':label,'type':'select' if key in choices else 'date' if key=='asn_delivery_date' else 'text',
            'options':[{'value':v,'label':l} for v,l in choices.get(key,[])],
            'readonly':bool(not editable or key in locks or (not payment_allowed if key.startswith('payment') else not workflow_allowed)),
            'lock_reason':locks.get(key,''),'added_date':dates.get(datekeys.get(key,''),''),'value':values.get(key)})
    return result


def _review_reasons(row):
    reasons=[]
    if row['operation_type']=='review':reasons.append('Canonical PO lines have missing, unrecognized or conflicting operation types. An authorized administrator must review the classification.')
    if row['invoice_date'] is None:reasons.append('The original invoice date was not recorded; enter the actual document date through Review.')
    if not row['currency']:reasons.append('The original invoice currency was not recorded; confirm it from the document through Review.')
    if row['financial_review']:reasons.append('One or more historical VAT snapshots are unknown or inconsistent. Review the actual issued document; no VAT rate has been assumed.')
    if row['gr_status']=='REVIEW':reasons.append('Legacy Receipt did not distinguish POD from GR. Confirm the actual received document using No, POD or GR.')
    return reasons


def _locks(row,values):
    locks={}
    family=OPERATION_BY_KEY.get(row['operation_type'],{}).get('workflow','review')
    if row['total_qty']<=0:return {'*':'Fully cancelled invoices are read-only.'}
    if row['review_required']:return {'*':'Complete the recorded legacy-information review before progressing workflow references.'}
    if family=='asn':
        if row['gr_status']!='GR':locks['gr_number']='Receive NUPCO GR before recording its GR number.'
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
        if values.get('marketplace_status')!='APPROVED':locks['nupco_gr_number']='Marketplace submission must be approved before recording NUPCO GR.'
        if not row['marketplace_final_ready']:
            missing=[]
            if row['po_count']!=1:missing.append('a single reviewed canonical PO')
            if not row['po_complete']:missing.append('whole-PO physical fulfilment or formally closed requirements')
            if not row['submissions_approved']:missing.append('approval of every required Marketplace submission')
            if not row['marketplace_siblings_ready']:missing.append('approved submission and NUPCO GR for every effective Marketplace invoice on this PO')
            if not values.get('nupco_gr_number'):missing.append('this invoice’s NUPCO GR')
            locks['nupco_invoice_number']='Locked until '+', '.join(missing or ['the canonical Marketplace prerequisites are complete'])+'.'
    elif family=='hospital':
        if row['gr_status']!='GR':locks['hospital_portal_status']=locks['hospital_portal_reference']='Hospital GR must be received before portal upload.'
        if values.get('hospital_portal_status')!='UPLOADED':locks['hospital_approval_status']=locks['hospital_approval_reference']='Upload the invoice to the hospital portal first.'
    if family=='hospital':
        if values.get('hospital_approval_status')!='APPROVED':locks['payment_status']=locks['payment_reference']='Hospital approval is required before recording received payment.'
    elif not values.get('nupco_invoice_number'):
        locks['payment_status']='Record the required NUPCO Invoice Number before marking payment Yes.'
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
    gr_state='completed' if invoice.gr_status=='GR' else 'review' if invoice.gr_status=='REVIEW' else 'pending'
    add('gr_received','GR Received',gr_state,
        at=invoice.gr_received_at if invoice.gr_status in ('GR','POD') else None,
        reference=invoice.gr_number if family=='asn' and invoice.gr_status=='GR' else None,
        detail={'GR':'NUPCO GR received.' if family=='asn' else 'Hospital GR received.',
            'POD':'POD received; GR is still pending.','NO':'GR has not been recorded.',
            'REVIEW':'The historical receipt must be reviewed to distinguish POD from GR.'}.get(invoice.gr_status,'GR receipt requires review.'),
        receipt_status=invoice.gr_status)

    upload_ref=None;upload_date=None;uploaded=False;upload_recorded=False
    upload_detail='The external invoice upload has not been recorded.'
    if workflow and family=='hospital':
        upload_ref=workflow.hospital_portal_reference;upload_date=workflow.hospital_portal_added_at
        upload_recorded=workflow.hospital_portal_status=='UPLOADED'
        uploaded=bool(upload_recorded and upload_ref and invoice.gr_status=='GR')
        upload_detail='Invoice uploaded to the hospital portal.' if uploaded else ('Review the recorded hospital upload and its GR/reference.' if upload_recorded else 'Hospital portal upload is pending.')
    elif workflow and family in ('asn','rgr','marketplace'):
        upload_ref=workflow.nupco_invoice_number;upload_date=workflow.nupco_invoice_added_at
        upload_recorded=bool(upload_ref)
        if family=='asn':
            uploaded=bool(upload_ref and invoice.gr_status=='GR' and invoice.asn_number and workflow.asn_delivery_date and invoice.gr_number)
        elif family=='rgr':
            uploaded=bool(upload_ref and invoice.gr_status=='GR' and workflow.proforma_number and workflow.rgr_number and workflow.nupco_gr_number)
        else:
            final=db.session.get(InvoiceFinalSubmission,final_link.final_submission_id) if final_link else None
            # The immutable final link is evidence that the canonical whole-PO
            # gate was met when uploaded. Later physical changes do not erase it.
            uploaded=bool(upload_ref and invoice.gr_status=='GR' and row['marketplace_status']=='APPROVED'
                and workflow.nupco_gr_number and final and final.operations_order_id==row['po_id']
                and final.external_reference==upload_ref)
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
    paid_at=(invoice.payment_date if payment_status=='PAID' else None)
    if paid_at is None and applicable:paid_at=applicable.payment_date
    if paid_at is None and payment_status in ('PARTIAL','PAID') and workflow:paid_at=workflow.payment_added_at
    payment_ref=(workflow.payment_reference if workflow else None) or (applicable.external_reference if applicable else None)
    payment_detail={'PAID':'Full payment recorded.','PARTIAL':'Partially paid; the invoice is not fully paid.',
        'PENDING':'Payment has not been recorded.'}.get(payment_status,'Payment information requires review.')
    evidence={'payment_status':payment_status}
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
    locks=_locks(row,values)
    editable=bool((perms['workflow'] or perms['payment']) and sublist!='all' and sublist==row['operation_type'] and row['total_qty']>0 and not row['review_required'])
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


def _marketplace_change(user,invoice,lines,workflow,values,reason):
    requested=values.get('marketplace_status')
    link=db.session.scalar(select(InvoiceMarketplaceLink).where(InvoiceMarketplaceLink.invoice_id==invoice.id))
    current=db.session.get(MarketplaceSubmission,link.submission_id) if link else None
    status=requested or (current.status if current else 'PENDING')
    if status not in ('PENDING','SUBMITTED','APPROVED'):raise InvoiceValidationError('Choose a valid Marketplace Upload Status.')
    ref=text_value(values.get('marketplace_reference',current.external_reference if current else None),'Marketplace Reference')
    selected=values.get('marketplace_submission_id')
    if selected in ('',None):selected=None
    else:selected=integer(selected,'Marketplace submission ID')
    if current and selected not in (None,current.id):raise InvoiceValidationError('A saved Marketplace relationship cannot be reassigned silently. Reconcile the existing submission first.')
    if status=='PENDING':
        if current:raise InvoiceValidationError('A submitted Marketplace record cannot be reset to Pending.')
        if ref or selected:raise InvoiceValidationError('Select Submitted to record or join a Marketplace submission.')
        return
    row=register_row(user,invoice.id)
    if invoice.gr_status!='GR':raise InvoiceValidationError('Hospital GR is required for Marketplace submission.')
    po_ids={int(line.operations_order_id) for line in lines}
    if len(po_ids)!=1:raise InvoiceValidationError('Marketplace submission requires a single reviewed canonical PO.')
    po_id=next(iter(po_ids))
    db.session.execute(select(OperationsOrder.id).where(OperationsOrder.id==po_id).with_for_update()).scalar_one()
    if current is None:
        if selected:
            current=db.session.scalar(select(MarketplaceSubmission).where(MarketplaceSubmission.id==selected,MarketplaceSubmission.operations_order_id==po_id).with_for_update())
            if current is None:raise InvoiceValidationError('Selected Marketplace submission does not belong to this invoice’s canonical PO.')
            if current.status!='SUBMITTED':raise InvoiceValidationError('Invoices may join an existing submission only before it is approved.')
            if ref and ref!=current.external_reference:raise InvoiceValidationError('Use the selected submission’s existing external reference.')
            if status=='APPROVED':raise InvoiceValidationError('Join the submitted record first, then explicitly approve the complete shared submission.')
        else:
            if not ref:raise InvoiceValidationError('Marketplace Reference Number is required when Submitted.')
            used=set(db.session.scalars(select(MarketplaceSubmission.slot).where(MarketplaceSubmission.operations_order_id==po_id)))
            if len(used)>=4:raise InvoiceValidationError('This canonical PO already has four distinct Marketplace submissions. Select an eligible existing submission.')
            current=MarketplaceSubmission(submission_ref=next_serial_reference('MPS'),operations_order_id=po_id,
                slot=next(slot for slot in range(1,5) if slot not in used),external_reference=ref,status='SUBMITTED',
                created_by_user_id=user.id,updated_by_user_id=user.id)
            db.session.add(current);db.session.flush()
        link=InvoiceMarketplaceLink(link_ref=next_serial_reference('MPI'),submission_id=current.id,invoice_id=invoice.id,created_by_user_id=user.id)
        db.session.add(link);db.session.flush()
        refs=iter(reserve_serial_references('MPL',len(lines)))
        for line in lines:db.session.add(InvoiceMarketplaceLine(link_line_ref=next(refs),link_id=link.id,invoice_line_id=line.id,submitted_qty=line.effective_qty))
        record_history(invoice,user,'MARKETPLACE_LINKED',{}, {'submission_id':str(current.id),'submission_reference':current.submission_ref,'external_reference':current.external_reference})
    # Updating a shared object requires visibility of every linked invoice.
    linked_ids=list(db.session.scalars(select(InvoiceMarketplaceLink.invoice_id).where(InvoiceMarketplaceLink.submission_id==current.id)))
    linked_ids=sorted(linked_ids)
    linked_invoices={int(other.id):other for other in db.session.scalars(select(Invoice).where(Invoice.id.in_(linked_ids)).order_by(Invoice.id).with_for_update().execution_options(populate_existing=True))}
    linked_statuses={int(iid):register_row(user,int(iid))['workflow_status'] for iid in linked_ids}
    old={'marketplace_status':current.status,'marketplace_reference':current.external_reference}
    target_ref=ref or current.external_reference
    downstream=current.status=='APPROVED'
    _correction(user,current.external_reference,target_ref,'Marketplace Reference',reason,downstream)
    if current.status=='APPROVED' and status!='APPROVED':raise InvoiceValidationError('Marketplace approval cannot be removed while the external submission remains approved.')
    current.external_reference=target_ref
    if status=='APPROVED' and current.status!='APPROVED':current.approved_at=utcnow()
    current.status=status;current.updated_by_user_id=user.id
    after={'marketplace_status':current.status,'marketplace_reference':current.external_reference}
    if old!=after:
        for iid in linked_ids:
            other=linked_invoices[int(iid)]
            record_history(other,user,'MARKETPLACE_UPDATED',old,after,reason)
            if iid!=invoice.id:
                other.workflow_version+=1;other.updated_by_user_id=user.id
        db.session.flush()
        for iid in linked_ids:
            if iid==invoice.id:continue
            new_status=register_row(user,int(iid))['workflow_status']
            if new_status!=linked_statuses[int(iid)]:
                other_workflow=ensure_workflow(linked_invoices[int(iid)],user)
                other_workflow.last_status=new_status;other_workflow.pending_since=utcnow();other_workflow.updated_by_user_id=user.id
    db.session.flush()


def _final_submission(user,invoice,lines,workflow,values,reason):
    if not workflow.nupco_invoice_number:return
    po_ids={int(line.operations_order_id) for line in lines}
    if len(po_ids)!=1:raise InvoiceValidationError('Final Marketplace invoice upload requires one canonical PO.')
    po_id=next(iter(po_ids));db.session.execute(select(OperationsOrder.id).where(OperationsOrder.id==po_id).with_for_update()).scalar_one()
    row=register_row(user,invoice.id)
    if not row['marketplace_final_ready']:
        raise InvoiceValidationError(_locks(row,_references(row,workflow)).get('nupco_invoice_number','Whole-PO Marketplace completion requirements are not met.'))
    link=db.session.scalar(select(InvoiceFinalSubmissionLink).where(InvoiceFinalSubmissionLink.invoice_id==invoice.id))
    selected=values.get('final_submission_id')
    if link:
        saved=db.session.get(InvoiceFinalSubmission,link.final_submission_id)
        if selected and int(selected)!=saved.id:raise InvoiceValidationError('The saved final submission relationship cannot be replaced.')
        if workflow.nupco_invoice_number!=saved.external_reference:raise InvoiceValidationError('Shared final NUPCO reference must be corrected through an authorized reconciliation of every linked invoice.')
        return
    if selected:
        saved=db.session.scalar(select(InvoiceFinalSubmission).where(InvoiceFinalSubmission.id==integer(selected,'Final submission ID'),InvoiceFinalSubmission.operations_order_id==po_id))
        if saved is None:raise InvoiceValidationError('Selected final submission does not belong to this canonical PO.')
        for linked_id in db.session.scalars(select(InvoiceFinalSubmissionLink.invoice_id).where(InvoiceFinalSubmissionLink.final_submission_id==saved.id)):
            register_row(user,int(linked_id))
        if workflow.nupco_invoice_number!=saved.external_reference:raise InvoiceValidationError('Use the selected final submission’s NUPCO Invoice Number.')
    else:
        norm=workflow.nupco_invoice_number.upper()
        duplicate=db.session.scalar(select(InvoiceFinalSubmission.id).where(InvoiceFinalSubmission.external_reference_norm==norm))
        if duplicate:raise InvoiceValidationError('This final NUPCO reference already exists. Select its explicit shared submission relationship.')
        saved=InvoiceFinalSubmission(submission_ref=next_serial_reference('NIF'),operations_order_id=po_id,
            external_reference=workflow.nupco_invoice_number,external_reference_norm=norm,created_by_user_id=user.id)
        db.session.add(saved);db.session.flush()
    db.session.add(InvoiceFinalSubmissionLink(link_ref=next_serial_reference('NIL'),final_submission_id=saved.id,invoice_id=invoice.id,created_by_user_id=user.id))


def update_workflow(user,invoice_id,payload):
    if not (permissions(user)['workflow'] or permissions(user)['payment']):raise PermissionError('You do not have permission to update this invoice workflow.')
    _require_version(payload)
    invoice,lines=_load_invoice(user,invoice_id,lock=True,expected_version=payload['expected_version'],active=True)
    workflow=ensure_workflow(invoice,user);row=register_row(user,invoice_id);before_status=row['workflow_status']
    sublist=normalize_sublist(payload.get('sublist'))
    if sublist=='all' or sublist!=row['operation_type']:raise InvoiceValidationError('Open the invoice’s applicable operation-specific sublist to edit status updates.')
    if row['review_required']:raise InvoiceValidationError('Complete the invoice’s recorded legacy-information review before progressing workflow references.')
    values=payload.get('values')
    if not isinstance(values,dict):raise InvoiceValidationError('Submit a valid status-update form.')
    family=OPERATION_BY_KEY[sublist]['workflow'];reason=text_value(payload.get('reason'),'Correction reason',2000)
    allowed={'asn':{'asn_number','asn_delivery_date','asn_booking_id','gr_number','nupco_invoice_number','payment_status'},
        'rgr':{'proforma_number','rgr_number','nupco_gr_number','nupco_invoice_number','payment_status'},
        'marketplace':{'marketplace_status','marketplace_reference','marketplace_submission_id','nupco_gr_number','nupco_invoice_number','final_submission_id','payment_status'},
        'hospital':{'hospital_portal_status','hospital_portal_reference','hospital_approval_status','hospital_approval_reference','payment_status','payment_reference'}}[family]
    if set(values)-allowed:raise InvoiceValidationError('The submitted form includes fields outside this invoice workflow.')
    before=_references(row,workflow)
    if not permissions(user)['workflow']:
        for key,value in values.items():
            if key not in ('payment_status','payment_reference') and (value or None)!=(before.get(key) or None):
                raise PermissionError('Only an authorized workflow editor may change invoice references or submission status.')
        values={key:value for key,value in values.items() if key in ('payment_status','payment_reference')}
    reference_dates={'asn_number':('invoice','asn_added_at'),'gr_number':('invoice','gr_added_at'),'proforma_number':('workflow','proforma_added_at'),
        'rgr_number':('workflow','rgr_added_at'),'nupco_gr_number':('workflow','nupco_gr_added_at'),
        'nupco_invoice_number':('workflow','nupco_invoice_added_at'),'hospital_portal_reference':('workflow','hospital_portal_added_at'),
        'hospital_approval_reference':('workflow','hospital_approval_added_at'),'payment_reference':('workflow','payment_added_at')}
    downstream=bool(invoice.paid or workflow.nupco_invoice_number or workflow.nupco_gr_number or workflow.hospital_approval_status=='APPROVED')
    for key,(owner,date_key) in reference_dates.items():
        if key not in values:continue
        if key.startswith('payment'):require_permission(user,'payment')
        obj=invoice if owner=='invoice' else workflow;new=text_value(values[key],key.replace('_',' ').title());old=getattr(obj,key)
        _correction(user,old,new,key.replace('_',' ').title(),reason,downstream and key not in ('nupco_invoice_number','payment_reference'))
        if old and not new:
            dependents={'asn_number':(invoice.gr_number,workflow.nupco_invoice_number),'gr_number':(workflow.nupco_invoice_number,),
                'proforma_number':(workflow.rgr_number,workflow.nupco_gr_number,workflow.nupco_invoice_number),
                'rgr_number':(workflow.nupco_gr_number,workflow.nupco_invoice_number),'nupco_gr_number':(workflow.nupco_invoice_number,),
                'nupco_invoice_number':(invoice.paid,),'hospital_portal_reference':(workflow.hospital_approval_status=='APPROVED',),
                'hospital_approval_reference':(invoice.paid,),'payment_reference':(invoice.paid,)}.get(key,())
            if any(dependents):raise InvoiceValidationError(f'{key.replace("_"," ").title()} cannot be cleared while later workflow records depend on it.')
        setattr(obj,key,new)
        if new and getattr(workflow,date_key) is None:setattr(workflow,date_key,utcnow())
    if family=='asn' and 'asn_booking_id' in values and values['asn_booking_id'] not in (None,''):
        from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBookingHeader
        aid=integer(values['asn_booking_id'],'ASN booking ID')
        asn=db.session.scalar(select(ASNBooking).join(OperationsBookingHeader,OperationsBookingHeader.id==ASNBooking.id)
            .where(ASNBooking.id==aid,OperationsBookingHeader.operations_order_id.in_({l.operations_order_id for l in lines})))
        if asn is None:raise InvoiceValidationError('ASN Booking does not belong to this invoice’s canonical PO.')
        dates=list(db.session.scalars(select(OperationsBooking.delivery_date).where(OperationsBooking.booking_header_id==aid).distinct()))
        if len(dates)!=1 or dates[0] is None:raise InvoiceValidationError('Linked ASN has no single confirmed delivery date. Review the canonical ASN booking.')
        invoice.asn_number=asn.asn_number;workflow.asn_booking_id=asn.id;workflow.asn_delivery_date=dates[0]
        if workflow.asn_added_at is None:workflow.asn_added_at=utcnow()
    elif family=='asn' and 'asn_delivery_date' in values:
        new=_parse_date(values['asn_delivery_date'],'ASN Delivery Date')
        _correction(user,workflow.asn_delivery_date,new,'ASN Delivery Date',reason,bool(workflow.nupco_invoice_number or invoice.paid))
        if workflow.asn_booking_id:
            if new!=workflow.asn_delivery_date:raise InvoiceValidationError('Update the linked canonical ASN booking’s date instead of creating a conflicting invoice date.')
        workflow.asn_delivery_date=new
    if family=='marketplace':_marketplace_change(user,invoice,lines,workflow,values,reason)
    if family=='hospital':
        for key,choices,date_key in (('hospital_portal_status',('PENDING','UPLOADED'),'hospital_portal_added_at'),
                ('hospital_approval_status',('PENDING','APPROVED','REJECTED'),'hospital_approval_added_at')):
            if key not in values:continue
            new=values[key];old=getattr(workflow,key)
            if new not in choices:raise InvoiceValidationError('Choose a valid Hospital workflow status.')
            if old!=new and old!='PENDING':
                _correction(user,old,new,key.replace('_',' ').title(),reason,invoice.paid)
            if key=='hospital_portal_status' and old=='UPLOADED' and new!='UPLOADED' and workflow.hospital_approval_status!='PENDING':
                raise InvoiceValidationError('Hospital upload cannot be cleared after an approval decision.')
            if key=='hospital_approval_status' and old=='APPROVED' and new!='APPROVED' and workflow.payment_status!='PENDING':
                raise InvoiceValidationError('Hospital approval cannot be removed after payment has been recorded.')
            setattr(workflow,key,new)
            if new!='PENDING' and getattr(workflow,date_key) is None:setattr(workflow,date_key,utcnow())
    if 'payment_status' in values:
        new=values['payment_status'];old=workflow.payment_status
        choices=('PENDING','PARTIAL','PAID') if family=='hospital' else ('PENDING','PAID')
        if new not in choices:raise InvoiceValidationError('Choose a valid payment status.')
        if new!=old:
            require_permission(user,'payment')
            if old=='PAID' or (old=='PARTIAL' and new=='PENDING'):raise InvoiceValidationError('Received payments cannot be erased or reversed by this workflow. Financial reconciliation is required.')
            workflow.payment_status=new
            if new in ('PARTIAL','PAID'):
                if workflow.payment_added_at is None:workflow.payment_added_at=utcnow()
                if new=='PAID':invoice.paid=True;invoice.payment_date=business_today()
                db.session.add(InvoicePayment(payment_ref=next_serial_reference('IPY'),invoice_id=invoice.id,status=new,
                    previous_status=old,external_reference=workflow.payment_reference,payment_date=business_today(),
                    actor_user_id=user.id,actor_name=user.username,reason=reason))
    db.session.flush()
    updated=register_row(user,invoice_id);after=_references(updated,workflow);locks=_locks(updated,after)
    # Validate the complete prospective state. Every mutation is still uncommitted.
    if family=='asn':
        if invoice.gr_number and invoice.gr_status!='GR':raise InvoiceValidationError('Receive NUPCO GR before recording GR Number.')
        if workflow.nupco_invoice_number and 'nupco_invoice_number' in locks:raise InvoiceValidationError(locks['nupco_invoice_number'])
    elif family=='rgr':
        if workflow.rgr_number and (invoice.gr_status!='GR' or not workflow.proforma_number):
            raise InvoiceValidationError('RGR requires Hospital GR and Proforma Number.')
        if workflow.nupco_gr_number and (invoice.gr_status!='GR' or not workflow.rgr_number):raise InvoiceValidationError('NUPCO GR requires Hospital GR and RGR Number.')
        if workflow.nupco_invoice_number and 'nupco_invoice_number' in locks:raise InvoiceValidationError(locks['nupco_invoice_number'])
    elif family=='marketplace':
        if workflow.nupco_gr_number and after['marketplace_status']!='APPROVED':raise InvoiceValidationError('Marketplace must be approved before recording NUPCO GR.')
        if workflow.nupco_invoice_number:_final_submission(user,invoice,lines,workflow,values,reason)
    elif family=='hospital':
        if workflow.hospital_portal_status=='UPLOADED' and (invoice.gr_status!='GR' or not workflow.hospital_portal_reference):
            raise InvoiceValidationError('Hospital GR and Portal Reference are required for Uploaded status.')
        if workflow.hospital_approval_status!='PENDING' and workflow.hospital_portal_status!='UPLOADED':raise InvoiceValidationError('Upload to the Hospital Portal before recording an approval decision.')
        if workflow.hospital_approval_status=='APPROVED' and not workflow.hospital_approval_reference:raise InvoiceValidationError('Approval Reference is required when Hospital Approval is Approved.')
    if workflow.payment_status!='PENDING':
        if family=='hospital' and workflow.hospital_approval_status!='APPROVED':raise InvoiceValidationError('Hospital approval is required before recording received payment.')
        if family!='hospital' and not workflow.nupco_invoice_number:raise InvoiceValidationError('NUPCO Invoice Number is required before marking payment Yes.')
    if before==after and not any(k in values for k in ('asn_booking_id','marketplace_submission_id','final_submission_id')):
        raise InvoiceValidationError('No status changes to save.')
    record_history(invoice,user,'WORKFLOW_UPDATED',before,after,reason)
    _advance(invoice,workflow,user,before_status)
    return invoice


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
        ('Hospital Approval Status','hospital_approval_status','raw'),('Hospital Approval Reference','hospital_approval_reference','raw'),
        ('Hospital Approval Added Date','hospital_approval_added_at','date'),('Payment Reference','payment_reference','raw'),('Payment Added Date','payment_added_at','date'),
        ('Original Quantity','original_qty','raw'),('Effective Quantity','total_qty','raw'),('Review Required','review_required','raw'),
        ('External Reconciliation Required','external_reconciliation_required','raw'),('SUS Number — Legacy Reference','sus_number','raw')]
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
                +[(_date_display(row[key]) if kind=='date' else _time_display(row[key]) if kind=='time' else row[key]) for label,key,kind in extra_fields]+[str(row['id'])])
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
