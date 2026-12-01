"""Read-only, line-identity based Open Orders progress and ETD review.

Independent one-to-many ledgers are aggregated before joining. Receipt/dispatch
matching and cancellation authority remain owned by their canonical services.
Nothing here advances a workflow or persists a display status.
"""
from decimal import Decimal

from sqlalchemy import and_, case, func, or_, select

from SIERRA_LIFE.app.core.timezone import business_today
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.modules.suppliers.models import Supplier
from .confirmation_queries import confirmation_lines_statement
from .local_routing import sierra_supplier_condition
from .models import PurchaseOrder, PurchaseOrderLine, PurchaseOrderDispatch, SupplierResponse, SupplierResponseLine
from .ready_models import ReadyToShip
from .ready_queries import ready_line_balances
from .receiving_balance import commitment_projection_by_po_line
from SIERRA_LIFE.app.modules.shipments.models import (Shipment, SHIPMENT_IN_TRANSIT,
    SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE,
    SHIPMENT_RECEIVED_WAREHOUSE)


STAGES = ('under_production', 'ready', 'dispatched', 'in_transit', 'received')
QUANTITIES = ('confirmed', *STAGES, 'remaining')
STAGE_LABELS = dict(zip(STAGES, ('Under Production', 'Ready to Dispatch', 'Dispatched', 'In Transit', 'Received')))
STATUS_LABELS = {
    'REVIEW': 'Review', 'UNDER_PRODUCTION': 'Under Production',
    'READY_TO_DISPATCH': 'Ready to Dispatch', 'DISPATCHED': 'Dispatched',
    'IN_TRANSIT': 'In Transit', 'RECEIVED': 'Received', 'MIXED_PROGRESS': 'Mixed Progress',
    'FULLY_RECEIVED': 'Fully Received',
}
CLOSED = ('CANCELLED', 'CLOSED')


def confirmation_stage_lines_statement(po_ids=None):
    """Life accepted answers, excluding its own unresolved line proposals."""
    from SIERRA_LIFE.app.modules.factory.proposal_models import FactoryQuantityProposal, FactoryQuantityProposalLine
    rows = confirmation_lines_statement(po_ids).subquery('progress_life_answers')
    unresolved = select(FactoryQuantityProposalLine.id).join(FactoryQuantityProposal,
        FactoryQuantityProposal.id == FactoryQuantityProposalLine.proposal_id).where(
        FactoryQuantityProposalLine.purchase_order_line_id == rows.c.line_id,
        FactoryQuantityProposalLine.is_current.is_(True),
        FactoryQuantityProposal.status.in_(('PENDING', 'REJECTED', 'CHANGES_REQUESTED'))).exists()
    return select(rows, and_(rows.c.responded, rows.c.confirmed > 0,
                            rows.c.ordered > 0, ~unresolved).label('accepted'))


def dispatch_positions(committed, capacity):
    """Split canonical outstanding obligations using each Dispatch's lifecycle.

    Explicit receipts have already reduced their own Dispatch capacity. Apply
    the canonical chronological direct-receipt match to the remaining FIFO
    capacities, without persisting an invented receipt/Dispatch relationship.
    Shipment is unique by Dispatch ID: batches and receipt rows cannot multiply
    this projection. Local transport enters transit at committed dispatch.
    """
    prior = func.coalesce(func.sum(capacity.c.quantity).over(
        partition_by=capacity.c.line_id,
        order_by=(capacity.c.occurred_at, capacity.c.dispatch_id), rows=(None, -1)), 0)
    queued = select(capacity, prior.label('prior_capacity')).subquery('progress_dispatch_queue')
    matched = committed.c.direct_local_received - committed.c.unpaired_local
    outstanding = func.greatest(queued.c.quantity - func.greatest(matched - queued.c.prior_capacity, 0), 0)
    transit = or_(PurchaseOrderDispatch.transport_mode == 'LOCAL',
        and_(Shipment.is_active.is_(True), Shipment.status.in_(
            (SHIPMENT_IN_TRANSIT, SHIPMENT_ARRIVED, SHIPMENT_CLEARED_PORT,
             SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE))))
    return (select(queued.c.line_id,
        func.sum(case((transit, outstanding), else_=0)).label('in_transit'),
        func.sum(case((transit, 0), else_=outstanding)).label('dispatched'),
        func.sum(case((and_(Shipment.id.is_not(None), Shipment.is_active.is_(False)), 1), else_=0)).label('errors'))
        .join(committed, committed.c.line_id == queued.c.line_id)
        .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == queued.c.dispatch_id)
        .outerjoin(Shipment, Shipment.dispatch_id == queued.c.dispatch_id)
        .group_by(queued.c.line_id).subquery('progress_dispatch_positions'))


def progress_lines_statement(po_ids=None, *, today=None, cte_prefix='progress_'):
    from SIERRA_LIFE.app.modules.factory.dispatch import factory_dispatch_authority
    from .ready_receipt_scope import resolved_receipt_scope

    ids = tuple(int(v) for v in po_ids) if po_ids is not None else None
    selected = select(PurchaseOrderLine.id)
    if ids is not None:
        selected = selected.where(PurchaseOrderLine.purchase_order_id.in_(ids))
    answers = confirmation_stage_lines_statement(ids).subquery('progress_answers')
    committed, capacity = commitment_projection_by_po_line(selected, ids, cte_prefix=cte_prefix)
    positions = dispatch_positions(committed, capacity)
    balances = ready_line_balances(po_line_ids=selected).subquery('progress_ready_balances')
    # Preserve raw ledger discrepancies rather than silently clamping them away.
    raw = balances.c.staged_qty - balances.c.released_qty - balances.c.dispatched_qty
    correct_lineage = and_(ReadyToShip.purchase_order_id == PurchaseOrderLine.purchase_order_id,
                          balances.c.item_id == PurchaseOrderLine.item_id,
                          ReadyToShip.supplier_id == PurchaseOrder.supplier_id)
    ready = (select(balances.c.line_id,
        func.sum(case((correct_lineage, raw), else_=0)).label('quantity'),
        func.sum(case((or_(~correct_lineage, raw < 0), 1), else_=0)).label('errors'))
        .join(ReadyToShip, ReadyToShip.id == balances.c.ready_id)
        .join(PurchaseOrderLine, PurchaseOrderLine.id == balances.c.line_id)
        .join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id)
        .group_by(balances.c.line_id).subquery('progress_ready'))
    authority = case((sierra_supplier_condition(Supplier.name),
        factory_dispatch_authority(answers.c.ordered, answers.c.confirmed,
                                   SupplierResponseLine.ordered_qty, answers.c.accepted)),
        else_=func.greatest(func.least(answers.c.ordered, answers.c.confirmed), 0))
    commitment = func.coalesce(committed.c.committed, 0)
    received = func.coalesce(committed.c.physical_received, 0)
    remaining = authority - commitment
    dispatched = func.coalesce(positions.c.dispatched, 0)
    in_transit = func.coalesce(positions.c.in_transit, 0)
    # Active staging is bounded by the existing accepted/cancelled/received
    # capacity. Historical ready entries themselves are never changed.
    active_ready = func.least(func.greatest(func.coalesce(ready.c.quantity, 0), 0),
                             func.greatest(remaining, 0))
    values = (select(answers.c.po_id, answers.c.line_id,
        PurchaseOrderLine.item_id, PurchaseOrderLine.line_number,
        answers.c.confirmed.label('response_confirmed'), authority.label('confirmed'),
        (remaining - active_ready).label('under_production'), active_ready.label('ready'),
        dispatched.label('dispatched'), in_transit.label('in_transit'), received.label('received'), remaining.label('remaining'),
        func.coalesce(PurchaseOrder.planned_etd, SupplierResponse.etd).label('etd'),
        PurchaseOrder.status.label('stored_status'),
        or_(remaining < 0, commitment < received, func.coalesce(ready.c.errors, 0) > 0,
            func.coalesce(positions.c.errors, 0) > 0, dispatched + in_transit != commitment - received,
            ~resolved_receipt_scope(PurchaseOrder.id)).label('discrepancy'))
        .select_from(answers).join(PurchaseOrderLine, PurchaseOrderLine.id == answers.c.line_id)
        .join(PurchaseOrder, PurchaseOrder.id == answers.c.po_id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .join(SupplierResponse, SupplierResponse.purchase_order_id == answers.c.po_id)
        .join(SupplierResponseLine, and_(SupplierResponseLine.supplier_response_id == SupplierResponse.id,
                                        SupplierResponseLine.purchase_order_line_id == answers.c.line_id))
        .outerjoin(committed, committed.c.line_id == answers.c.line_id)
        .outerjoin(positions, positions.c.line_id == answers.c.line_id)
        .outerjoin(ready, ready.c.line_id == answers.c.line_id)
        .where(answers.c.accepted.is_(True), authority > 0).subquery('progress_values'))
    review = and_(values.c.etd.is_not(None), values.c.etd <= (today or business_today()),
                  values.c.under_production > 0, ~values.c.stored_status.in_(CLOSED))
    return select(values, review.label('review'))


def progress_totals_statement(po_ids=None, *, today=None, lines=None, cte_prefix='progress_'):
    rows = lines if lines is not None else progress_lines_statement(po_ids, today=today, cte_prefix=cte_prefix).subquery('progress_lines')
    totals = (select(rows.c.po_id, *[func.sum(rows.c[k]).label(k) for k in QUANTITIES],
        func.count().label('line_count'),
        func.sum(case((rows.c.review, 1), else_=0)).label('review_lines'),
        func.sum(case((rows.c.review, rows.c.under_production), else_=0)).label('unready_review_qty'),
        func.sum(case((rows.c.discrepancy, 1), else_=0)).label('discrepancies'),
        func.min(rows.c.stored_status).label('stored_status'))
        .group_by(rows.c.po_id).subquery('progress_totals'))
    stage_count = sum(case((totals.c[k] > 0, 1), else_=0) for k in STAGES)
    fully_received = and_(totals.c.confirmed > 0, totals.c.received == totals.c.confirmed,
        totals.c.under_production == 0, totals.c.ready == 0, totals.c.dispatched == 0, totals.c.in_transit == 0,
        totals.c.discrepancies == 0)
    status = case((totals.c.stored_status.in_(CLOSED), totals.c.stored_status),
        (totals.c.review_lines > 0, 'REVIEW'),
        (or_(stage_count > 1, totals.c.discrepancies > 0), 'MIXED_PROGRESS'),
        *[(totals.c[k] == totals.c.confirmed, code) for k, code in
          (('under_production', 'UNDER_PRODUCTION'), ('ready', 'READY_TO_DISPATCH'),
           ('dispatched', 'DISPATCHED'), ('in_transit', 'IN_TRANSIT'), ('received', 'RECEIVED'))], else_='MIXED_PROGRESS')
    return select(totals, stage_count.label('stage_count'),
                  fully_received.label('fully_received'), status.label('status'))


def outstanding_dispatch_orders():
    """Keep dispatched and transporting goods visible until physical receipt."""
    rows = progress_lines_statement(cte_prefix='progress_queue_').subquery('open_receiving_positions')
    return select(rows.c.po_id).where(or_(rows.c.dispatched > 0, rows.c.in_transit > 0))


def filter_progress(stmt, status):
    rows = progress_totals_statement(cte_prefix='progress_filter_').subquery('open_progress_filter')
    condition = {
        'REVIEW': rows.c.review_lines > 0, 'UNDER_PRODUCTION': rows.c.under_production > 0,
        'READY_TO_DISPATCH': rows.c.ready > 0, 'DISPATCHED': rows.c.dispatched > 0,
        'IN_TRANSIT': rows.c.in_transit > 0, 'RECEIVED': rows.c.received > 0, 'MIXED_PROGRESS': rows.c.stage_count > 1,
        'FULLY_RECEIVED': rows.c.fully_received,
    }.get(status)
    if condition is None:
        return stmt
    return stmt.where(PurchaseOrder.id.in_(select(rows.c.po_id).where(condition)))


def progress_totals(po_ids):
    ids = tuple(po_ids)
    if not ids:
        return {}
    return {int(row['po_id']): {**{key: str(row[key]) for key in QUANTITIES},
        'line_count': int(row['line_count']), 'status': row['status'],
        'status_label': STATUS_LABELS.get(row['status'], str(row['status']).title()),
        'review': row['status'] == 'REVIEW'}
        for row in db.session.execute(progress_totals_statement(ids)).mappings()}


def line_payload(row):
    confirmed = int(row['confirmed'])
    valid = confirmed > 0 and not row['discrepancy']
    segments = []
    for key in STAGES:
        ratio = Decimal(row[key]) * 100 / Decimal(confirmed) if valid else Decimal(0)
        segments.append({'key': key, 'label': STAGE_LABELS[key], 'quantity': str(row[key]),
                         'percent': str(ratio), 'percent_label': f'{ratio:.1f}%'})
    return {**{key: str(row[key]) for key in QUANTITIES},
        'line_id': str(row['line_id']), 'item_id': str(row['item_id']), 'po_line': row['line_number'],
        'response_confirmed': str(row['response_confirmed']),
        'etd': row['etd'].isoformat() if row['etd'] else None,
        'etd_display': row['etd'].strftime('%d-%m-%Y') if row['etd'] else 'Not Set',
        'review': bool(row['review']), 'discrepancy': bool(row['discrepancy']),
        'segments': segments, 'received_percent': segments[-1]['percent_label'],
        'progress_valid': valid}
