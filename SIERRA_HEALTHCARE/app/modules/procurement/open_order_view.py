"""Read-only Open Orders presentation from canonical fulfillment projections.

This does not grant dispatch authority. Ready staging and dispatch continue to
validate their own confirmed capacity, reservations, approvals and permissions.
"""
from sqlalchemy import case, func, select

from SIERRA_HEALTHCARE.app.extensions import db
from .operational_status import operational_line_statement
from .confirmation_queries import confirmation_stage_lines_statement
from .receiving_balance import commitment_totals_by_po_line
from .models import PurchaseOrderLine


def open_line_statement(po_ids):
    ids = tuple(int(value) for value in po_ids) if po_ids is not None else None
    lines = operational_line_statement(ids).subquery('open_order_fulfillment')
    selected = select(PurchaseOrderLine.id)
    if ids is not None:
        selected = selected.where(PurchaseOrderLine.purchase_order_id.in_(ids))
    commitments = commitment_totals_by_po_line(selected, ids, cte_prefix='open_view_')
    answers = confirmation_stage_lines_statement(ids).subquery('open_accepted_answers')
    # Only finally accepted positive lines belong in the operational Open view.
    # Unanswered, explicit Unable to Supply and unresolved proposals stay in
    # their canonical PO history/decision views; they have no dispatch capacity.
    confirmed = answers.c.confirmed
    committed = func.coalesce(commitments.c.committed, 0)
    return (select(lines.c.po_id, lines.c.line_id, confirmed.label('confirmed'),
        lines.c.dispatched,
        func.greatest(lines.c.authority - committed, 0).label('remaining'),
        func.greatest(committed - lines.c.dispatched, 0).label('receipt_only'))
        .join(answers, answers.c.line_id == lines.c.line_id)
        .outerjoin(commitments, commitments.c.line_id == lines.c.line_id)
        .where(answers.c.accepted.is_(True), answers.c.ordered > 0))


def _quantities(row):
    return {key: str(row[key]) if row[key] is not None else None
            for key in ('confirmed', 'dispatched', 'remaining')}


def open_order_totals(po_ids):
    ids = tuple(int(value) for value in po_ids)
    if not ids:
        return {}
    lines = open_line_statement(ids).subquery('open_order_totals')
    rows = db.session.execute(select(lines.c.po_id,
        *[func.sum(lines.c[key]).label(key) for key in ('confirmed', 'dispatched', 'remaining')],
        func.count().label('line_count'))
        .group_by(lines.c.po_id)).mappings()
    return {int(row['po_id']): dict(_quantities(row), line_count=int(row['line_count'])) for row in rows}


def operational_label(current):
    # Preserve action-required and later fulfillment states. Supplier response
    # detail remains in Purchase Orders, never a competing operational badge.
    code = current.get('status', 'OPEN')
    if code in ('SUPPLIER_CONFIRMED', 'LEGACY_CONFIRMED'):
        return 'Awaiting Dispatch'
    if code == 'SUPPLIER_PARTIALLY_CONFIRMED':
        return 'Partially Confirmed'
    if code == 'SUPPLIER_SHORTFALL':
        return 'Confirmed with Shortfall'
    return current.get('status_label') or 'Open'


def open_order_detail(po, payload):
    values = {int(row['line_id']): row for row in db.session.execute(open_line_statement((po.id,))).mappings()}
    rows = []
    receipt_only = False
    for line in payload.get('lines', ()):
        value = values.get(int(line['id']))
        if value is None:
            continue
        receipt_only = receipt_only or bool(value['receipt_only'])
        rows.append({**{key: line.get(key) for key in ('item_name', 'item_code', 'nupco_code', 'comments_text', 'line_number', 'confirmation_status', 'confirmation_status_label')},
            'line_id': str(line['id']),
            'po_line': line.get('line_number'),
            **_quantities(value)})
    return {'lines': rows, 'totals': {key: (str(sum(int(row[key]) for row in rows if row[key] is not None))
            if any(row[key] is not None for row in rows) else None)
            for key in ('confirmed', 'dispatched', 'remaining')},
        'status_label': operational_label(payload.get('current_status', {})),
        'receipt_note': ('Remaining also accounts for historical receipts without a Dispatch; '
                         'linked receipts are counted once.' if receipt_only else '')}
