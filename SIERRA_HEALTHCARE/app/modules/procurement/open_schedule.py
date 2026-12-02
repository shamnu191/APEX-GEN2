"""Existing ETD/ETA evidence for Open Orders; no dates or quantities are written."""
from collections import defaultdict

from sqlalchemy import case, select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.shipments.models import Shipment
from .models import PurchaseOrderDispatch, PurchaseOrderLine
from .open_progress import in_transit_condition, outstanding_dispatch_capacity
from .planned_etd import ORDER_ETD_SOURCE_LABELS, resolve_order_planned_etd
from .receiving_balance import commitment_projection_by_po_line


def date_summary(label, records):
    """A common date, or an explicit multiple-date summary with exact bounds."""
    units = {record['unit_id']: record for record in records}
    dates = sorted({record['date'] for record in units.values() if record['date'] is not None})
    missing = sum(record['date'] is None for record in units.values())
    display = dates[0].strftime('%d-%m-%Y') if len(dates) == 1 else 'Multiple dates' if dates else '—'
    exact = dates[0].strftime('%d-%m-%Y') if len(dates) == 1 else (
        dates[0].strftime('%d-%m-%Y') + ' – ' + dates[-1].strftime('%d-%m-%Y') if dates else '—')
    tooltip = f'{label}: {exact}.'
    if missing:
        tooltip += f' {missing} applicable source(s) have no recorded {label}.'
    if not units:
        tooltip += ' No outstanding quantity in this stage.'
    else:
        tooltip += ' Open stage details for the actual line and shipment dates.'
    return {'label': label, 'display': display, 'tooltip': tooltip,
            'date_count': len(dates), 'source_count': len(units), 'missing_count': missing}


def open_order_schedule(po, progress):
    """Read schedules only for accepted outstanding production/transit sources.

    Current PO plans are order-level; the existing supplier-response ETD is the
    established fallback. Never relabel supplier line ETA as departure. Each
    line retains its own canonical projected ETD and permanent line identity.
    Shipment dates use the same receipt-adjusted FIFO balances as Open Orders,
    so a completed shipment cannot supply another shipment's arrival estimate.
    """
    production = defaultdict(list)
    production_dates = []
    _, etd_source = resolve_order_planned_etd(po)
    for line_id, row in progress.items():
        if int(row.get('under_production', 0)) <= 0:
            continue
        value = row.get('etd')
        evidence = {
            'unit_id': str(line_id), 'source_id': str(po.id), 'reference': po.po_ref,
            'source': ORDER_ETD_SOURCE_LABELS[etd_source], 'date': value,
            'quantity': str(row['under_production']),
        }
        production_dates.append(evidence)
        production[str(line_id)].append({**evidence, 'date': value.isoformat() if value else None,
                                        'display': value.strftime('%d-%m-%Y') if value else '—'})

    transit = defaultdict(list)
    transit_dates = []
    ids = tuple(int(line_id) for line_id, row in progress.items() if int(row.get('in_transit', 0)) > 0)
    if ids:
        selected = select(PurchaseOrderLine.id).where(PurchaseOrderLine.id.in_(ids),
                                                      PurchaseOrderLine.purchase_order_id == po.id)
        committed, capacity = commitment_projection_by_po_line(selected, (po.id,), cte_prefix='schedule_')
        queued, outstanding = outstanding_dispatch_capacity(committed, capacity)
        statement = (select(queued.c.line_id, queued.c.dispatch_id, PurchaseOrderDispatch.dispatch_ref,
                case((Shipment.is_active.is_(True), Shipment.id), else_=None).label('shipment_id'),
                case((Shipment.is_active.is_(True), Shipment.shipment_ref), else_=None).label('shipment_ref'),
                case((Shipment.is_active.is_(True), Shipment.expected_arrival_date), else_=None).label('eta'),
                outstanding.label('quantity'))
            .join(committed, committed.c.line_id == queued.c.line_id)
            .join(PurchaseOrderDispatch, PurchaseOrderDispatch.id == queued.c.dispatch_id)
            .outerjoin(Shipment, Shipment.dispatch_id == queued.c.dispatch_id)
            .where(in_transit_condition(), outstanding > 0)
            .order_by(queued.c.line_id, queued.c.occurred_at, queued.c.dispatch_id))
        for row in db.session.execute(statement).mappings():
            value = row['eta']
            source_id = row['shipment_id'] or row['dispatch_id']
            evidence = {
                'unit_id': ('shipment:' if row['shipment_id'] else 'dispatch:') + str(source_id),
                'source_id': str(source_id), 'shipment_id': str(row['shipment_id']) if row['shipment_id'] else None,
                'dispatch_id': str(row['dispatch_id']), 'reference': row['shipment_ref'] or row['dispatch_ref'],
                'source': 'Shipment ETA' if row['shipment_id'] else 'No shipment ETA recorded',
                'date': value, 'quantity': str(row['quantity']),
            }
            transit_dates.append(evidence)
            transit[str(row['line_id'])].append({**evidence, 'date': value.isoformat() if value else None,
                                               'display': value.strftime('%d-%m-%Y') if value else '—'})
    return {
        'production': {'summary': date_summary('ETD', production_dates), 'lines': dict(production)},
        'transit': {'summary': date_summary('ETA', transit_dates), 'lines': dict(transit)},
    }
