"""Parent-ID selection for the Healthcare invoice register.

No delivery, financial, Marketplace slot or audit aggregate belongs in the
ordinary page/count query. Calculated workflow filters are applied separately,
against these candidate IDs, before pagination.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import Text, and_, case, cast, func, literal, not_, or_, select
from sqlalchemy.dialects.postgresql import ARRAY

from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from .models import Invoice, InvoiceLine, InvoiceWorkflow, InvoiceHistory, InvoiceMarketplaceLink, MarketplaceSubmission, InvoiceCancellation
from SIERRA_HEALTHCARE.app.core.register_choices import selections
from .access import invoice_line_scope_predicate
from .line_workflows import canonical_operation_expr, canonical_type_expr, canonical_family_expr


def line_facility():
    # Older PO invoices captured Delivery Type in hospital_store_snapshot.
    # Prefer a genuine saved facility and resolve that legacy value to the PO.
    snapshot = func.nullif(func.btrim(InvoiceLine.hospital_store_snapshot), '')
    facility = func.nullif(func.btrim(OperationsOrderLine.facility_name), '')
    legacy_type = func.nullif(func.btrim(OperationsOrderLine.hospital), '')
    return func.coalesce(func.nullif(snapshot, legacy_type), facility, snapshot, legacy_type)


def facility_sources(filters):
    """One current, same-line pair per source. Callers always restrict invoice IDs."""
    name = func.coalesce(func.nullif(func.btrim(Invoice.customer_name), ''), line_facility())
    region = func.coalesce(func.nullif(func.btrim(OperationsOrderLine.area), ''), func.btrim(Invoice.city))
    pairs = (select(InvoiceLine.invoice_id, name.label('facility'), region.label('area'))
        .select_from(InvoiceLine).join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .outerjoin(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id))
    # The cancelled register also contains fully reversed documents with
    # zero effective quantity. Its candidate query authorizes those parents.
    if filters.get('sublist') != 'cancelled':
        pairs = pairs.where(or_(Invoice.status == 'CANCELLED', InvoiceLine.effective_qty > 0))
    for key, column in (('facility_name', name), ('area', region)):
        values = selections(filters, key)
        if values:
            pairs = pairs.where(column.in_(values))
    return pairs


def facility_matches(filters):
    # A single semijoin, even for a document with multiple matches.
    pairs = facility_sources(filters).subquery()
    return select(pairs.c.invoice_id)


def authorized_ids(user, *, bounded=False):
    """All lines must be visible, including retired/cancelled source lines.

    The negative EXISTS is equivalent to the canonical bool_and(coalesce(...,
    false)) authorization, without grouping the entire financial register.
    """
    lines=(select(InvoiceLine.id).join(Item,Item.id==InvoiceLine.item_id)
        .outerjoin(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id)
        .where(InvoiceLine.invoice_id==Invoice.id).correlate(Invoice))
    hidden=lines.where(not_(func.coalesce(invoice_line_scope_predicate(user),False)))
    if bounded:
        # For an ordered early page, retain indexed per-parent probes instead
        # of pulling EXISTS into a whole-table hash anti-join. OFFSET 0 is a
        # planner fence, not a filter or a limit on authorization coverage.
        lines=lines.limit(1).offset(0);hidden=hidden.limit(1).offset(0)
    return select(Invoice.id).where(lines.exists(),not_(hidden.exists()))


def _line_exists(*conditions, current=True, bounded=False):
    statement=(select(InvoiceLine.id).join(Item,Item.id==InvoiceLine.item_id)
        .outerjoin(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id)
        .outerjoin(OperationsOrder,OperationsOrder.id==InvoiceLine.operations_order_id)
        .where(InvoiceLine.invoice_id==Invoice.id,*conditions).correlate(Invoice))
    if current:statement=statement.where(or_(Invoice.status=='CANCELLED',InvoiceLine.effective_qty>0))
    if bounded:statement=statement.limit(1).offset(0)
    return statement.exists()


def active_quantity_exists(*,bounded=False):
    stmt=select(InvoiceLine.id).where(InvoiceLine.invoice_id==Invoice.id,
        InvoiceLine.effective_qty>0).correlate(Invoice)
    if bounded:stmt=stmt.limit(1).offset(0)
    return stmt.exists()


def operation_rows(invoice_ids=None, *, user=None):
    """Only the metadata required for category membership; one row per parent."""
    operation=canonical_operation_expr()
    current=or_(Invoice.status=='CANCELLED',InvoiceLine.effective_qty>0)
    actual_type=canonical_type_expr()
    lines=(select(InvoiceLine.invoice_id.label('invoice_id'),
        func.bool_or(InvoiceLine.effective_qty>0).label('has_quantity'),
        func.count(func.distinct(actual_type)).filter(current).label('type_count'),
        func.count(func.distinct(operation)).filter(current).label('operation_count'),
        func.min(operation).filter(current).label('candidate'),
        func.bool_or(operation=='review').filter(current).label('invalid'),
        func.array_agg(func.distinct(operation)).filter(current).label('operation_types'),
        func.array_agg(func.distinct(canonical_family_expr())).filter(current).label('workflow_families'))
        .join(Invoice,Invoice.id==InvoiceLine.invoice_id)
        .outerjoin(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id))
    if invoice_ids is not None:lines=lines.where(InvoiceLine.invoice_id.in_(invoice_ids))
    lines=lines.group_by(InvoiceLine.invoice_id)
    if user is not None:
        lines=lines.join(Item,Item.id==InvoiceLine.item_id).having(func.bool_and(func.coalesce(invoice_line_scope_predicate(user),False)))
    lines=lines.subquery('invoice_category_lines')
    effective=case((InvoiceWorkflow.resolved_operation_type=='direct_customers','direct_customers'),
        (and_(lines.c.type_count>1,not_(lines.c.invalid)),'mixed'),
        (InvoiceWorkflow.resolved_operation_type.is_not(None),InvoiceWorkflow.resolved_operation_type),
        (and_(lines.c.operation_count==1,lines.c.candidate!='review'),lines.c.candidate),else_='review')
    return (select(Invoice.id.label('id'),Invoice.invoice_date,Invoice.created_at,Invoice.status,
        Invoice.asn_number,Invoice.gr_number,Invoice.gr_status,InvoiceWorkflow.nupco_gr_number,InvoiceWorkflow.nupco_invoice_number,
        case((lines.c.has_quantity,1),else_=0).label('total_qty'),
        effective.label('operation_type'),lines.c.operation_types,lines.c.workflow_families)
        .join(lines,lines.c.invoice_id==Invoice.id)
        .outerjoin(InvoiceWorkflow,InvoiceWorkflow.invoice_id==Invoice.id)).subquery('invoice_category_metadata')


def _membership(rows,key):
    return or_(rows.c.operation_type==key,cast(rows.c.operation_types,ARRAY(Text())).any(key))


def requires_projection(filters, *, include_queue=True):
    if any(filters.get(key) for key in ('workflow_status','delivery_status','next_action','next_action_key')):return True
    queue=str(filters.get('queue') or 'all') if include_queue else 'all'
    if queue not in ('all','no_gr_pod','pod_received','gr_received','partial','cancelled','paid','unpaid','partially_paid'):return True
    return str(filters.get('sort') or 'newest')=='oldest_pending'


def _cross_source_pattern(value):
    # Existing ILIKE filters deliberately accept wildcard characters. A
    # wildcard can span the separator between two real source values.
    return any(char in str(value or '') for char in (',','%','_'))


def _exact_text_query(candidates,filters, *, include_sort=False):
    """Canonical visible search text, without financial or delivery aggregates.

    Multi-line PO/facility values and historical Marketplace overrides must
    match their displayed values. Only these text columns are aggregated.
    """
    candidates=candidates.cte('invoice_text_candidates').prefix_with('MATERIALIZED')
    current=or_(Invoice.status=='CANCELLED',InvoiceLine.effective_qty>0)
    lines=(select(InvoiceLine.invoice_id,
        func.string_agg(func.distinct(OperationsOrder.external_po_number),', ').filter(current).label('po_number'),
        func.string_agg(func.distinct(line_facility()),', ').filter(current).label('facility'),
        func.string_agg(func.distinct(OperationsOrderLine.area),', ').filter(current).label('area'),
        func.bool_and(InvoiceLine.delivery_classification=='HISTORICAL').label('historical'))
        .join(Invoice,Invoice.id==InvoiceLine.invoice_id)
        .outerjoin(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id)
        .outerjoin(OperationsOrder,OperationsOrder.id==InvoiceLine.operations_order_id)
        .where(InvoiceLine.invoice_id==candidates.c.id).group_by(InvoiceLine.invoice_id)
        .correlate(candidates).lateral('invoice_search_text'))
    columns=[Invoice.id,*([Invoice.invoice_date,Invoice.created_at] if include_sort else [])]
    stmt=(select(*columns).select_from(candidates).join(Invoice,Invoice.id==candidates.c.id)
        .join(lines,literal(True)))
    facility=func.coalesce(func.nullif(func.btrim(Invoice.customer_name),''),lines.c.facility)
    area=func.coalesce(lines.c.area,Invoice.city)
    for key,column in (('facility',facility),('po_number',lines.c.po_number)):
        value=str(filters.get(key) or '').strip()[:200]
        if value:stmt=stmt.where(column.ilike('%'+value+'%'))
    query=str(filters.get('q') or '').strip()[:160]
    if query:
        from .historical_upload import EVIDENCE_ACTIONS
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_transfer_reference_predicate
        evidence=(select(InvoiceHistory.new_values).where(InvoiceHistory.invoice_id==Invoice.id,
            InvoiceHistory.action.in_(EVIDENCE_ACTIONS)).order_by(InvoiceHistory.created_at.desc(),InvoiceHistory.id.desc())
            .limit(1).correlate(Invoice).lateral('invoice_search_evidence'))
        historical=and_(lines.c.historical,evidence.c.new_values['classification'].astext=='HISTORICAL')
        override=and_(historical,func.coalesce(evidence.c.new_values['manual_overrides'].op('?')('marketplace_reference'),False))
        marketplace=case((override,InvoiceWorkflow.marketplace_reference),else_=func.coalesce(
            InvoiceWorkflow.marketplace_reference,MarketplaceSubmission.external_reference,
            case((historical,evidence.c.new_values['values']['marketplace_reference'].astext),else_=None)))
        stmt=(stmt.outerjoin(InvoiceWorkflow,InvoiceWorkflow.invoice_id==Invoice.id)
            .outerjoin(InvoiceMarketplaceLink,InvoiceMarketplaceLink.invoice_id==Invoice.id)
            .outerjoin(MarketplaceSubmission,MarketplaceSubmission.id==InvoiceMarketplaceLink.submission_id)
            .outerjoin(evidence,literal(True)))
        pattern='%'+query+'%'
        item_match=_line_exists(or_(InvoiceLine.effective_qty>0,literal(str(filters.get('sublist') or '').strip().lower()=='cancelled')),
            or_(Item.item_code.ilike(pattern),(Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)),Item.item_name.ilike(pattern),
                InvoiceLine.line_ref.ilike(pattern),OperationsOrderLine.line_number.ilike(pattern),
                InvoiceLine.sales_rep_name_snapshot.ilike(pattern),InvoiceLine.tender_snapshot.ilike(pattern),
                InvoiceLine.hospital_store_snapshot.ilike(pattern)),current=False,bounded=True)
        fields=(Invoice.invoice_number,Invoice.e_inv_number,InvoiceWorkflow.asn_sources['verified_numbers'].astext,lines.c.po_number,facility,area,Invoice.asn_number,
            InvoiceWorkflow.proforma_number,InvoiceWorkflow.rgr_number,marketplace,Invoice.gr_number,
            InvoiceWorkflow.nupco_gr_number,InvoiceWorkflow.nupco_invoice_number,Invoice.sus_number,
            Invoice.city,Invoice.customer_reference)
        stmt=stmt.where(or_(*[field.ilike(pattern) for field in fields],item_match,invoice_transfer_reference_predicate(Invoice.id,pattern)))
    return stmt


def candidate_ids(user,filters, *, include_queue=True, include_categories=True, include_sort=False, invoice_ids=None, authorize=True, bounded=False):
    """Lightweight, permission-aware candidates; never an ORM record collection."""
    from .operations_services import normalize_sublist, _parse_date
    sublist=normalize_sublist(filters.get('sublist'))
    active=active_quantity_exists(bounded=bounded)
    cancelled=or_(Invoice.status=='CANCELLED',not_(active))
    stmt=(authorized_ids(user,bounded=bounded) if authorize else select(Invoice.id)).outerjoin(InvoiceWorkflow,InvoiceWorkflow.invoice_id==Invoice.id)
    if invoice_ids is not None:stmt=stmt.where(Invoice.id.in_(invoice_ids))
    if include_sort:stmt=stmt.add_columns(Invoice.invoice_date,Invoice.created_at)
    stmt=stmt.where(cancelled if sublist=='cancelled' else not_(cancelled))
    status=str(filters.get('cancelled_status') or filters.get('status') or '').upper()
    if status=='DELETED':stmt=stmt.where(Invoice.is_deleted.is_(True))
    elif status=='CANCELLED':stmt=stmt.where(Invoice.status=='CANCELLED',Invoice.is_deleted.is_(False))
    elif status=='ACTIVE':stmt=stmt.where(Invoice.status=='ACTIVE',Invoice.is_deleted.is_(False))
    elif status not in ('','ALL'):
        from .services import InvoiceValidationError
        raise InvoiceValidationError('Choose All, Cancelled or Deleted invoices.')
    currency=str(filters.get('currency') or '').upper()
    if currency:stmt=stmt.where(Invoice.currency==currency)
    if any(filters.get(key) for key in ('cancelled_from','cancelled_to','cancelled_by')):
        from SIERRA_HEALTHCARE.app.core.models import User
        from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz,utcnow
        cancellation=(select(InvoiceCancellation.created_at,InvoiceCancellation.actor_name)
            .where(InvoiceCancellation.invoice_id==Invoice.id).order_by(InvoiceCancellation.id.desc())
            .limit(1).correlate(Invoice).lateral('invoice_cancelled_search'))
        stmt=stmt.outerjoin(cancellation,literal(True)).outerjoin(User,User.id==Invoice.cancelled_by_user_id)
        cancelled_at=func.coalesce(Invoice.cancelled_at,cancellation.c.created_at)
        for key,end in (('cancelled_from',False),('cancelled_to',True)):
            if filters.get(key):
                day=_parse_date(filters[key],'Cancellation Date')
                boundary=datetime.combine(day+timedelta(days=1 if end else 0),datetime.min.time(),
                    tzinfo=to_business_tz(utcnow()).tzinfo).astimezone(timezone.utc)
                stmt=stmt.where(cancelled_at<boundary if end else cancelled_at>=boundary)
        cancelled_by=str(filters.get('cancelled_by') or '').strip()[:200]
        if cancelled_by:stmt=stmt.where(func.coalesce(cancellation.c.actor_name,User.username).ilike('%'+cancelled_by+'%'))
    for key,end in (('date_from',False),('date_to',True)):
        if filters.get(key):
            day=_parse_date(filters[key],'Invoice Date')
            stmt=stmt.where(Invoice.invoice_date<=day if end else Invoice.invoice_date>=day)
    receipt=str(filters.get('receipt') or '').lower()
    if receipt in ('yes','no'):stmt=stmt.where(Invoice.gr_status=='GR' if receipt=='yes' else Invoice.gr_status!='GR')
    if filters.get('gr_status'):stmt=stmt.where(Invoice.gr_status==str(filters['gr_status']).strip().upper())
    paid=or_(Invoice.paid,func.coalesce(InvoiceWorkflow.payment_status=='PAID',False))
    payment=str(filters.get('payment_status') or '').strip().upper()
    if payment in ('PAID','UNPAID'):stmt=stmt.where(paid.is_(payment=='PAID'))
    elif payment=='PENDING':stmt=stmt.where(paid.is_(False),func.coalesce(InvoiceWorkflow.payment_status,'PENDING')=='PENDING')
    elif payment:stmt=stmt.where(InvoiceWorkflow.payment_status==payment)
    cancelled_lines=select(InvoiceLine.id).where(InvoiceLine.invoice_id==Invoice.id,
        InvoiceLine.cancelled_qty>0).correlate(Invoice).exists()
    cancellation=str(filters.get('cancellation_status') or '').upper()
    if cancellation=='FULL':stmt=stmt.where(not_(active))
    elif cancellation=='PARTIAL':stmt=stmt.where(cancelled_lines,active)
    elif cancellation=='NONE':stmt=stmt.where(not_(cancelled_lines))
    elif cancellation:
        from .services import InvoiceValidationError
        raise InvoiceValidationError('Choose a valid cancellation status.')
    queue=str(filters.get('queue') or 'all') if include_queue else 'all'
    if queue in ('no_gr_pod','pod_received','gr_received'):
        stmt=stmt.where(active,Invoice.gr_status=={'no_gr_pod':'NO','pod_received':'POD','gr_received':'GR'}[queue])
    elif queue=='partial':stmt=stmt.where(cancelled_lines,active)
    elif queue=='cancelled':stmt=stmt.where(cancelled)
    elif queue=='paid':stmt=stmt.where(active,paid.is_(True))
    elif queue=='unpaid':stmt=stmt.where(active,paid.is_(False))
    elif queue=='partially_paid':stmt=stmt.where(active,paid.is_(False),InvoiceWorkflow.payment_status=='PARTIAL')
    if filters.get('facility_name') or filters.get('area'):
        stmt=stmt.where(Invoice.id.in_(facility_matches(filters)))
    source_facility=line_facility()
    customer=func.nullif(func.btrim(Invoice.customer_name),'')
    for key in ('facility','po_number'):
        value=str(filters.get(key) or '').strip()[:200]
        if not value or _cross_source_pattern(value):continue
        pattern='%'+value+'%'
        if key=='po_number':condition=_line_exists(OperationsOrder.external_po_number.ilike(pattern))
        else:condition=or_(customer.ilike(pattern),and_(customer.is_(None),_line_exists(source_facility.ilike(pattern))))
        stmt=stmt.where(condition)
    query=str(filters.get('q') or '').strip()[:160]
    if query and not _cross_source_pattern(query):
        pattern='%'+query+'%'
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_transfer_reference_predicate
        fields=(Invoice.invoice_number,Invoice.e_inv_number,InvoiceWorkflow.asn_sources['verified_numbers'].astext,Invoice.asn_number,Invoice.gr_number,Invoice.sus_number,
            Invoice.customer_name,Invoice.city,Invoice.customer_reference,
            InvoiceWorkflow.proforma_number,InvoiceWorkflow.rgr_number,InvoiceWorkflow.marketplace_reference,
            InvoiceWorkflow.nupco_gr_number,InvoiceWorkflow.nupco_invoice_number)
        # Search master text once, then follow its indexed permanent IDs. An
        # Item or PO name must not be lowercased/retested for every invoice line
        # that references it across five years of historical documents.
        item_ids=select(Item.id).where(or_(Item.item_code.ilike(pattern),(Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)),Item.item_name.ilike(pattern))).correlate(None)
        order_ids=select(OperationsOrder.id).where(OperationsOrder.external_po_number.ilike(pattern)).correlate(None)
        line_ids=select(OperationsOrderLine.id).where(or_(OperationsOrderLine.line_number.ilike(pattern),
            OperationsOrderLine.area.ilike(pattern),OperationsOrderLine.facility_name.ilike(pattern),OperationsOrderLine.hospital.ilike(pattern))).correlate(None)
        source_ids=select(InvoiceLine.invoice_id).where(or_(InvoiceLine.item_id.in_(item_ids),
            InvoiceLine.operations_order_id.in_(order_ids),InvoiceLine.operations_order_line_id.in_(line_ids),
            InvoiceLine.line_ref.ilike(pattern),InvoiceLine.sales_rep_name_snapshot.ilike(pattern),
            InvoiceLine.tender_snapshot.ilike(pattern),InvoiceLine.hospital_store_snapshot.ilike(pattern)))
        if sublist!='cancelled':source_ids=source_ids.where(InvoiceLine.effective_qty>0)
        source_match=Invoice.id.in_(source_ids.correlate(None))
        marketplace=select(InvoiceMarketplaceLink.invoice_id).join(MarketplaceSubmission,
            MarketplaceSubmission.id==InvoiceMarketplaceLink.submission_id).where(
                MarketplaceSubmission.external_reference.ilike(pattern)).correlate(None)
        # Retained import evidence may hold an explicitly cleared/overridden
        # legacy reference. The exact projection rejects obsolete matches later.
        from .historical_upload import EVIDENCE_ACTIONS
        historical=select(InvoiceHistory.invoice_id).where(InvoiceHistory.action.in_(EVIDENCE_ACTIONS),
            InvoiceHistory.new_values['values']['marketplace_reference'].astext.ilike(pattern)).correlate(None)
        stmt=stmt.where(or_(*[field.ilike(pattern) for field in fields],source_match,Invoice.id.in_(marketplace),Invoice.id.in_(historical),
            invoice_transfer_reference_predicate(Invoice.id,pattern)))
    if query or any(_cross_source_pattern(filters.get(key)) for key in ('facility','po_number')):
        stmt=_exact_text_query(stmt,filters,include_sort=include_sort)
    operation=str(filters.get('operation_type') or '')
    if operation:
        operation=normalize_sublist(operation)
        if operation=='cancelled':
            from .services import InvoiceValidationError
            raise InvoiceValidationError('Choose an actual invoice type.')
    categories=[key for key in (sublist,operation) if key and key not in ('all','cancelled')]
    missing=str(filters.get('missing') or '')
    if (include_categories and categories) or missing in ('asn','gr','sus'):
        candidates=stmt.cte('invoice_category_candidates')
        rows=operation_rows(select(candidates.c.id))
        columns=[rows.c.id,*([rows.c.invoice_date,rows.c.created_at] if include_sort else [])]
        stmt=select(*columns).where(*[_membership(rows,key) for key in categories] if include_categories else [])
        family=lambda key:cast(rows.c.workflow_families,ARRAY(Text())).any(key)
        if missing=='asn':stmt=stmt.where(family('asn'),rows.c.asn_number.is_(None))
        elif missing=='gr':stmt=stmt.where(or_(
            and_(family('asn'),rows.c.gr_number.is_(None)),
            and_(or_(family('rgr'),family('marketplace')),rows.c.nupco_gr_number.is_(None)),
            and_(family('hospital'),rows.c.gr_status!='GR')))
        elif missing=='sus':stmt=stmt.where(or_(family('asn'),family('rgr'),family('marketplace')),rows.c.nupco_invoice_number.is_(None))
    return stmt
