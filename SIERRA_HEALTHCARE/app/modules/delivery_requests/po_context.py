"""Compact canonical PO/destination context shared by request screens and PDFs."""
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType


def context_for_entries(entry_ids):
    ids = sorted({int(value) for value in entry_ids if value is not None})
    if not ids:
        return []
    rows = db.session.execute(select(OperationsOrder.external_po_number.label('po_number'),
        POType.name.label('po_type'), OperationsOrderLine.hospital.label('delivery_type'),
        OperationsOrderLine.delivery_location, OperationsOrderLine.area, OperationsOrderLine.schedule_date)
        .select_from(OperationsOrder)
        .join(OperationsOrderLine, OperationsOrderLine.operations_order_id == OperationsOrder.id)
        .outerjoin(POType, POType.id == OperationsOrderLine.po_type_id)
        .where(OperationsOrderLine.id.in_(ids)).distinct()
        .order_by(OperationsOrder.external_po_number, OperationsOrderLine.delivery_location))
    return [dict(row) for row in rows.mappings()]


def delivery_po_context(request_row):
    rows = context_for_entries(line.operations_entry_id for line in request_row.lines)
    if getattr(request_row, 'is_celiac', False):
        for row in rows:
            row['destination'] = request_row.hospital_name
        if not rows:
            rows = [{'po_number': None, 'po_type': 'Celiac Delivery', 'delivery_type': None,
                'delivery_location': None, 'area': request_row.celiac_area_name,
                'destination': request_row.hospital_name, 'schedule_date': None}]
    elif not rows:
        rows = [{'po_number': None, 'po_type': request_row.request_type_label, 'delivery_type': None,
            'delivery_location': None, 'area': None, 'destination': None, 'schedule_date': None}]
    return rows
