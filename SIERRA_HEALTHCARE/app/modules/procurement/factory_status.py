"""Read-only local Dispatch summaries for an already-authorized canonical PO."""
from sqlalchemy import func, select
from flask import request, url_for

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.factory.dispatch import local_dispatch_receipt_values
from SIERRA_HEALTHCARE.app.modules.factory.dispatch_models import FactoryDispatchSubmission
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from .models import PurchaseOrderLine


def local_dispatch_status(po_id, *, page=1, limit=10):
    """Count and page-bounded canonical queries; no Factory or stock writes."""
    limit = min(max(int(limit), 1), 10)
    page = max(1, int(page))
    values = local_dispatch_receipt_values(po_ids=(int(po_id),)).subquery('po_local_dispatch_status')
    total = int(db.session.execute(select(func.count(func.distinct(values.c.dispatch_id)))).scalar_one())
    pages = max(1, (total + limit - 1) // limit)
    page = min(page, pages)
    pagination = {'page': page, 'per_page': limit, 'total': total, 'pages': pages,
                  'has_prev': page > 1, 'has_next': page < pages}
    headers = list(db.session.execute(
        select(values.c.dispatch_id, values.c.dispatch_ref, values.c.dispatch_date,
               func.sum(values.c.dispatched).label('quantity'),
               func.sum(values.c.received).label('received_qty'),
               func.sum(values.c.good).label('good_qty'),
               func.sum(values.c.remaining).label('remaining_qty'),
               func.count(values.c.line_id).label('line_count'))
        .group_by(values.c.dispatch_id, values.c.dispatch_ref, values.c.dispatch_date)
        .order_by(values.c.dispatch_date.desc(), values.c.dispatch_id.desc())
        .offset((page - 1) * limit).limit(limit)
    ))
    if not headers:
        return {'rows': [], 'has_more': False, 'pagination': pagination}
    identifiers = tuple(int(row.dispatch_id) for row in headers)
    lines = db.session.execute(
        select(values, PurchaseOrderLine.line_number, Item.item_code, Item.item_name, Item.nupco_code)
        .join(PurchaseOrderLine, PurchaseOrderLine.id == values.c.line_id)
        .join(Item, Item.id == values.c.item_id)
        .where(values.c.dispatch_id.in_(identifiers))
        .order_by(values.c.dispatch_id, values.c.line_id)
    )
    grouped = {}
    for row in lines:
        grouped.setdefault(int(row.dispatch_id), []).append({
            'dispatch_line_id': str(row.dispatch_line_id), 'purchase_order_line_id': str(row.line_id),
            'po_line': row.line_number, 'item_code': row.item_code,
            'item_name': row.item_name, 'nupco_code': row.nupco_code,
            'quantity': int(row.dispatched), 'received_qty': int(row.received),
            'remaining_qty': int(row.remaining),
            'quantity_exact': str(int(row.dispatched)), 'received_qty_exact': str(int(row.received)),
            'remaining_qty_exact': str(int(row.remaining)),
        })
    remarks = dict(db.session.execute(select(FactoryDispatchSubmission.dispatch_id,
        FactoryDispatchSubmission.remarks).where(FactoryDispatchSubmission.dispatch_id.in_(identifiers))).all())
    return {'has_more': pagination['has_next'], 'pagination': pagination, 'rows': [{
        'id': str(row.dispatch_id), 'dispatch_ref': row.dispatch_ref,
        'dispatch_date': row.dispatch_date.isoformat(),
        'quantity': int(row.quantity), 'received_qty': int(row.received_qty),
        'good_qty': int(row.good_qty), 'remaining_qty': int(row.remaining_qty),
        'quantity_exact': str(int(row.quantity)), 'received_qty_exact': str(int(row.received_qty)),
        'good_qty_exact': str(int(row.good_qty)), 'remaining_qty_exact': str(int(row.remaining_qty)),
        'line_count': int(row.line_count), 'remarks': remarks.get(row.dispatch_id) or '',
        'status_label': ('Received' if int(row.remaining_qty) == 0 else
                         'Partially Received' if int(row.received_qty) > 0 else 'Dispatched'),
        'lines': grouped.get(int(row.dispatch_id), []),
    } for row in headers]}


def enrich_internal_status(po, actor, payload):
    from SIERRA_HEALTHCARE.app.modules.factory.documents import internal_factory_actions
    from SIERRA_HEALTHCARE.app.modules.factory.current_status import current_po_status
    from SIERRA_HEALTHCARE.app.modules.factory.proposals import proposal_review_summary, current_proposals_for_lines
    from SIERRA_HEALTHCARE.app.modules.procurement.returned_editor import returned_editor_actions
    payload.update(id_exact=str(po.id), po_id_exact=str(po.id),
                   document_version=int(po.document_version), issued_version=int(po.issued_version))
    for line in payload.get('lines', ()):
        for key, value in tuple(line.items()):
            if (key.endswith('_qty') or key == 'remaining_dispatch') and isinstance(value, int) and not isinstance(value, bool):
                line[key + '_exact'] = str(value)
    payload.update(internal_factory_actions(po, actor))
    local = local_dispatch_status(po.id, page=request.args.get('dispatch_page', 1, type=int))
    payload['local_dispatches'] = local['rows']
    payload['local_dispatches_has_more'] = local['has_more']
    payload['local_dispatch_pagination'] = local['pagination']
    payload['local_dispatch_status_url'] = (
        url_for('procurement.order_status', po_id=po.id)
        if request.endpoint in {'procurement.order_status', 'procurement.request_cancellation_page'}
        else url_for('procurement.po_details', po_id=po.id, context=request.args.get('context', ''))
    )
    payload['supplier_name'] = po.supplier.name if po.supplier else po.supplier_name_snapshot
    current = current_po_status(po)
    payload['current_status'] = current
    payload['status_code'] = current['status']
    payload['status_label'] = current['status_label']
    payload['open_order_status_label'] = current['status_label']
    payload['status'] = current['status_label'] if 'po_id' in payload else current['status']
    from SIERRA_HEALTHCARE.app.modules.procurement.local_routing import is_sierra_supplier
    from SIERRA_HEALTHCARE.app.modules.procurement.confirmation_queries import accepted_confirmed_summary_statement
    payload['is_sierra_local'] = is_sierra_supplier(po.supplier)
    accepted = db.session.execute(accepted_confirmed_summary_statement((po.id,))).first()
    amount = accepted.display_confirmed_qty if accepted else None
    payload['display_confirmed_qty'] = int(amount) if amount is not None else None
    payload['display_confirmed_qty_exact'] = str(amount) if amount is not None else None
    if payload.get('internal_factory'):
        payload.update(returned_editor_actions(po, actor))
        if current['status'] == 'RETURNED_FOR_EDIT':
            payload['can_resend_internal'] = False
        payload['factory_proposal_review'] = proposal_review_summary(po, actor)
        review = payload.get('supplier_review')
        if review is not None:
            review.update(can_record=False, can_correct=False, can_confirm=False,
                          read_only=True, hide_status_badge=True)
            proposed = current_proposals_for_lines(row['purchase_order_line_id'] for row in review.get('lines', ()))
            pending_unanswered = 0
            for row in review.get('lines', ()):
                pair = proposed.get(int(row['purchase_order_line_id']))
                if not pair or pair[1].status != 'PENDING':
                    continue
                proposal_line, proposal = pair
                row.update(factory_proposed_qty=int(proposal_line.proposed_qty),
                    factory_proposed_qty_exact=str(proposal_line.proposed_qty),
                    factory_proposed_eta=proposal_line.proposed_eta.isoformat() if proposal_line.proposed_eta else None,
                    awaiting_requester_approval=True, proposal_id=str(proposal.id),
                    waiting_qty='0', confirmation_status='AWAITING_REQUESTER_CONFIRMATION',
                    confirmation_status_label='Awaiting Requester Confirmation')
                if not row.get('response_recorded'):
                    pending_unanswered += 1
            review['has_proposals'] = any(row.get('awaiting_requester_approval') for row in review.get('lines', ()))
            review['awaiting_requester_lines'] = sum(bool(row.get('awaiting_requester_approval')) for row in review.get('lines', ()))
            if review.get('confirmation_summary'):
                summary = dict(review['confirmation_summary'])
                summary['waiting_lines'] = max(0, int(summary.get('waiting_lines', 0)) - pending_unanswered)
                summary['awaiting_requester_lines'] = review['awaiting_requester_lines']
                review['confirmation_summary'] = summary
            by_line = {int(row['purchase_order_line_id']): row for row in review.get('lines', ())}
            for row in payload.get('lines', ()):
                source = by_line.get(int(row['id']), {})
                if source.get('awaiting_requester_approval'):
                    for key in ('factory_proposed_qty', 'factory_proposed_qty_exact', 'factory_proposed_eta',
                                'awaiting_requester_approval', 'proposal_id', 'confirmation_status', 'confirmation_status_label'):
                        row[key] = source[key]
                    row['waiting_qty'] = 0
                    row['waiting_qty_exact'] = '0'
        # The legacy combined Qty/Confirmation popup changes Factory-owned
        # response data. Sierra corrections use the actual returned PO editor.
        payload['can_qty_adjust'] = False
        payload['can_line_adjust'] = False
        payload['can_prepare_email'] = False
        payload['can_send'] = False
        payload['can_dispatch'] = False  # Factory owns local Dispatch actions.
    return payload
