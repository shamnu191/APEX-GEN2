"""Bounded invoice pages and independently requested register summaries."""
from collections import defaultdict
import math

from sqlalchemy import BigInteger, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by

from apex_runtime.action_registry import destination as action_destination
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from .models import Invoice, InvoiceLine, InvoiceRemark
from . import operations_services as rules
from . import register_queries as queries


def matching_query(user,filters, *, include_queue=True, invoice_ids=None, bounded=False):
    """Select IDs only; an explicitly derived filter precedes the page limit."""
    candidates=queries.candidate_ids(user,filters,include_queue=include_queue,include_sort=True,invoice_ids=invoice_ids,bounded=bounded)
    if queries.requires_projection(filters,include_queue=include_queue):
        candidates=candidates.cte('invoice_candidate_ids')
        register=rules._base_register(user,invoice_ids=select(candidates.c.id),
            include_delivery=bool(filters.get('delivery_status')),include_transfer_refs=False)
        columns=[register.c.id,register.c.invoice_date,register.c.created_at]
        if str(filters.get('sort') or '')=='oldest_pending':columns.append(register.c.action_pending_since)
        return rules._filters_query(register,filters,include_queue=include_queue).with_only_columns(*columns)
    matches=candidates.subquery('invoice_matching_parents')
    return action_destination(select(matches),'invoice',matches.c.id)


def card_configuration(user,sublist):
    from SIERRA_HEALTHCARE.app.core.side_cards import configuration,definition
    key='invoices.list_invoices' if sublist in ('all','mixed') else 'invoices.'+sublist
    return configuration(user,definition(user,key))


def listing_states(user,invoice_ids,filters):
    """Refresh visible shared-submission cards in one bounded projection."""
    identities=tuple(sorted(set(int(identity) for identity in invoice_ids)))
    if not identities:return {}
    if len(identities)>500:
        raise rules.InvoiceValidationError('At most 500 visible invoice records may be refreshed.')
    register=select(rules._base_register(user,invoice_ids=identities)).cte('invoice_changed_cards').prefix_with('MATERIALIZED')
    matched=rules._filters_query(register,filters).with_only_columns(register.c.id).cte('invoice_changed_card_matches')
    rows=db.session.execute(select(register,matched.c.id.is_not(None).label('matches_current_filters'))
        .outerjoin(matched,matched.c.id==register.c.id)).mappings()
    money=not rules.permissions(user)['money_hidden']
    result={int(row['id']):{'matches':bool(row['matches_current_filters']),'summary':[],
                          'card':rules._card(row,money=money)} for row in rows}
    if len(result)!=len(identities):
        raise PermissionError('Invoice was not found in your authorized workspace and scope.')
    if str(filters.get('view') or '')=='full':
        remarks=defaultdict(list)
        for identity,value in db.session.execute(select(InvoiceRemark.invoice_id,InvoiceRemark.text)
                .where(InvoiceRemark.invoice_id.in_(identities),InvoiceRemark.removed_at.is_(None))
                .order_by(InvoiceRemark.created_at.desc().nulls_last(),InvoiceRemark.id.desc())):
            remarks[identity].append(value)
        for identity,item in result.items():item['card']['remarks']='\n\n'.join(remarks[identity])
    return result


def _page_cards(user,identities,filters,configuration):
    if not identities:return []
    fields=set(configuration.get('fields') or ())
    full=str(filters.get('view') or '').lower()=='full'
    register=rules._base_register(user,invoice_ids=identities,
        include_delivery=full or 'physical_delivery_status' in fields,
        include_transfer_refs=full or 'transfer_out_reference' in fields)
    money=not rules.permissions(user)['money_hidden']
    records={int(row['id']):rules._card(row,money=money)
        for row in db.session.execute(select(register)).mappings()}
    items=[records[identity] for identity in identities if identity in records]
    if full or 'remarks' in fields:
        # Remarks are optional and are fetched once for this page only.
        remarks=defaultdict(list)
        for iid,value in db.session.execute(select(InvoiceRemark.invoice_id,InvoiceRemark.text)
                .where(InvoiceRemark.invoice_id.in_(identities),InvoiceRemark.removed_at.is_(None))
                .order_by(InvoiceRemark.created_at.desc().nulls_last(),InvoiceRemark.id.desc())):
            remarks[iid].append(value)
        for item in items:item['remarks']='\n\n'.join(remarks[int(item['id'])])
    return items


def _order_columns(rows,sort):
    if sort=='oldest':return (rows.c.invoice_date.asc().nulls_last(),rows.c.created_at.asc(),rows.c.id.asc())
    if sort=='oldest_pending':return (rows.c.action_pending_since.asc().nulls_last(),rows.c.id.asc())
    return (rows.c.invoice_date.desc().nulls_last(),rows.c.created_at.desc(),rows.c.id.desc())


def _shared_filtered_page(user,filters,page,size,sort):
    """Run an explicitly expensive matching query once for count and page.

    Only compact identity/sort columns are materialized in PostgreSQL. The
    response is one count and at most ``size`` IDs, never all matching records.
    """
    matches=matching_query(user,filters).cte('invoice_filtered_ids').prefix_with('MATERIALIZED')
    total=select(func.count().label('total')).select_from(matches).cte('invoice_filtered_count')
    pages=func.greatest(1,cast(func.ceil(total.c.total/size),BigInteger))
    current=func.least(page,pages)
    offset=select((current-1)*size).select_from(total).scalar_subquery()
    selected_page=select(matches).order_by(*_order_columns(matches,sort)).offset(offset).limit(size).cte('invoice_filtered_page')
    ids=select(func.array_agg(aggregate_order_by(selected_page.c.id,*_order_columns(selected_page,sort)))).select_from(selected_page).scalar_subquery()
    columns=[total.c.total,pages.label('pages'),current.label('page'),ids.label('ids')]
    selected=filters.get('selected')
    if selected not in (None,''):
        selected=rules.integer(selected,'Selected invoice ID')
        columns.append(select(matches.c.id).where(matches.c.id==selected).exists().label('selected_in_view'))
    row=db.session.execute(select(*columns).select_from(total)).mappings().one()
    return int(row['total']),int(row['pages']),int(row['page']),list(row['ids'] or []),row.get('selected_in_view')


def list_data(user,filters,configuration=None):
    rules.require_permission(user,'view')
    sublist=rules.normalize_sublist(filters.get('sublist'))
    page=rules.integer(filters.get('page') or 1,'Page')
    size=rules.integer(filters.get('per_page') or 10,'Page size')
    if size>500:raise rules.InvoiceValidationError('Page size must be between 1 and 500 invoices.')
    sort=str(filters.get('sort') or 'newest')
    if sort not in ('newest','oldest','oldest_pending'):
        raise rules.InvoiceValidationError('Choose a valid invoice sort order.')
    shared=(bool(filters.get('q')) or queries.requires_projection(filters) or
        sublist not in ('all','cancelled') or bool(filters.get('operation_type')))
    if shared:
        total,pages,page,identities,selected_in_view=_shared_filtered_page(user,filters,page,size,sort)
    else:
        matches=matching_query(user,filters).subquery('invoice_matched_ids')
        total=int(db.session.scalar(select(func.count()).select_from(matches)) or 0)
        pages=max(1,math.ceil(total/size));page=min(page,pages)
        offset=(page-1)*size
        # Measured PostgreSQL plans favor indexed probes on early pages. Large
        # offsets retain the set-based scan used by the dedicated exact count.
        simple=(sublist=='all' and sort=='newest' and offset<=10000 and
            not any(filters.get(key) for key in ('operation_type','area','facility','po_number','missing',
                'cancelled_from','cancelled_to','cancelled_by','action_required')))
        if simple:matches=matching_query(user,filters,bounded=True).subquery('invoice_ordered_page_ids')
        page_ids=select(matches.c.id).order_by(*_order_columns(matches,sort))
        identities=list(db.session.scalars(page_ids.offset(offset).limit(size))) if total else []
        selected_in_view=None
        if filters.get('selected') not in (None,''):
            selected=rules.integer(filters['selected'],'Selected invoice ID')
            selected_in_view=selected in identities or bool(db.session.scalar(
                select(select(matches.c.id).where(matches.c.id==selected).exists())))
    configuration=configuration if configuration is not None else card_configuration(user,sublist)
    items=_page_cards(user,identities,filters,configuration)
    return {'ok':True,'items':items,'preferences':configuration,'selected_in_view':selected_in_view,
        'pagination':{'page':page,'per_page':size,'total':total,'pages':pages}}


def summary_data(user,filters):
    rules.require_permission(user,'view')
    sublist=rules.normalize_sublist(filters.get('sublist'))
    # Summary has no page, selected-record or ordering dependency. Candidate
    # selection narrows header/source filters before the requested aggregates.
    summary_filters={**filters,'sort':'newest','selected':''}
    # The calculated register itself checks every line's permission. Applying
    # the same anti-join before it gives PostgreSQL an erroneous one-row
    # estimate and can choose quadratic nested loops on a large summary.
    candidates=queries.candidate_ids(user,summary_filters,include_queue=False,authorize=False).cte('invoice_summary_candidates')
    register=rules._base_register(user,invoice_ids=select(candidates.c.id),
        include_delivery=bool(filters.get('delivery_status')),include_transfer_refs=False)
    keys=rules.QUEUE_SETS[rules.view_family(sublist)]
    money=not rules.permissions(user)['money_hidden']
    names=('currency','status','operation_type','total_qty','cancelled_qty','gr_status',
        'workflow_status','reference_status','paid_complete','payment_status','uploaded_complete')
    if money:names+=('pre_cancellation_value' if sublist=='cancelled' else 'invoice_value',)
    # Compute each canonical status once per matching invoice, then reuse the
    # narrow result for all requested counts and currency totals. PostgreSQL's
    # normal CTE spill limit bounds memory for a large explicitly opened panel.
    summary=(rules._filters_query(register,summary_filters,include_queue=False)
        .with_only_columns(*[getattr(register.c,name) for name in names])
        .cte('invoice_summary_requested').prefix_with('MATERIALIZED'))
    value=(summary.c.pre_cancellation_value if sublist=='cancelled' else summary.c.invoice_value) if money else None
    # Counts and currency totals share one aggregate execution. No parallel
    # count-only, value-only and per-currency reruns of the calculated register.
    columns=[summary.c.currency]
    for index,key in enumerate(keys):
        pred=rules.queue_predicate(summary,key)
        columns.append(func.count().filter(pred).label('count_'+str(index)))
        if money:columns.append(func.sum(value).filter(pred).label('value_'+str(index)))
    rows=db.session.execute(select(*columns).select_from(summary).group_by(summary.c.currency)).mappings()
    summaries=[{'key':key,'label':rules.workflow_label(sublist,key),'count':0,'value':None,'values_by_currency':{}} for key in keys]
    for row in rows:
        for index,item in enumerate(summaries):
            item['count']+=int(row['count_'+str(index)] or 0)
            amount=row.get('value_'+str(index))
            if money and amount is not None:item['values_by_currency'][row['currency'] or 'UNRECORDED']=rules._money(amount)
    if money:
        for item in summaries:
            if len(item['values_by_currency'])==1:item['currency'],item['value']=next(iter(item['values_by_currency'].items()))
            elif not item['values_by_currency']:item.update(value='0.000',currency=None)
    categories=queries.operation_rows(user=user)
    return {'ok':True,'summaries':summaries,'counts_by_operation':rules._operation_counts(categories)}


def filter_options_data(user,filters):
    rules.require_permission(user,'view')
    sublist=rules.normalize_sublist(filters.get('sublist'));family=rules.view_family(sublist)
    # Suggestions are optional, bounded, and searchable. Arbitrary text remains
    # a valid server-side filter; the suggestion limit never restricts history.
    kind=str(filters.get('option_kind') or '')
    if kind not in ('','area','facility','areas','facilities'):
        raise rules.InvoiceValidationError('Choose a valid invoice filter field.')
    query=str(filters.get('option_q') or '').strip()[:200]
    cheap={key:filters.get(key) for key in ('operation_type','date_from','date_to') if filters.get(key)}
    candidates=queries.candidate_ids(user,{'sublist':sublist,**cheap}).cte('invoice_option_candidates')
    relevant=(select(InvoiceLine.invoice_id,OperationsOrderLine.area.label('area'),
        func.nullif(func.btrim(Invoice.customer_name),'').label('parent_customer'),
        func.coalesce(InvoiceLine.hospital_store_snapshot,OperationsOrderLine.facility_name,OperationsOrderLine.hospital).label('facility'))
        .join(Invoice,Invoice.id==InvoiceLine.invoice_id)
        .outerjoin(OperationsOrderLine,OperationsOrderLine.id==InvoiceLine.operations_order_line_id)
        .where(InvoiceLine.invoice_id.in_(select(candidates.c.id)),or_(Invoice.status=='CANCELLED',InvoiceLine.effective_qty>0)).subquery('invoice_option_sources'))
    options={};more={};selected_valid={}
    for key in ('areas','facilities'):
        singular='area' if key=='areas' else 'facility'
        if kind and kind not in (key,singular):continue
        source=relevant.c.area if key=='areas' else relevant.c.facility
        parent=Invoice.city if key=='areas' else func.nullif(func.btrim(Invoice.customer_name),'')
        source_values=select(source.label('value'))
        parent_values=select(parent.label('value')).where(Invoice.id.in_(select(candidates.c.id)))
        if key=='areas':
            parent_values=parent_values.where(~select(relevant.c.invoice_id).where(
                relevant.c.invoice_id==Invoice.id,relevant.c.area.is_not(None)).correlate(Invoice).exists())
        else:source_values=source_values.where(relevant.c.parent_customer.is_(None))
        if key=='facilities' and str(filters.get('area') or '').strip():
            area='%'+str(filters['area']).strip()[:200]+'%'
            source_values=source_values.where(relevant.c.area.ilike(area))
            parent_values=parent_values.where(Invoice.city.ilike(area))
        values=source_values.union(parent_values).subquery('invoice_'+key+'_values')
        stmt=select(values.c.value).where(values.c.value.is_not(None),values.c.value!='')
        selected=str(filters.get(singular) or '').strip()[:200]
        if selected:selected_valid[singular]=db.session.scalar(stmt.where(values.c.value==selected).limit(1)) is not None
        if query:stmt=stmt.where(values.c.value.ilike('%'+query+'%'))
        found=list(db.session.scalars(stmt.order_by(func.lower(values.c.value),values.c.value).limit(51)))
        options[key]=found[:50];more[key]=len(found)>50
    next_actions=rules.next_action_options(sublist)
    options.update(workflow_statuses=next_actions,next_actions=next_actions,
        main_stage_for_detail=rules.reference_rules.MAIN_STAGE_FOR_DETAIL,
        operations=list(rules.OPERATION_BY_KEY.values()))
    return {'ok':True,'filter_options':options,'more':more,'selected_valid':selected_valid}
