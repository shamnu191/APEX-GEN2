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
    # PDF callers may use a lightweight scoped object containing only request
    # and lines. Header metadata belongs to its canonical parent; visible line
    # lineage must still come exclusively from the scoped wrapper.
    parent = getattr(request_row, 'request', request_row)
    rows = context_for_entries(line.operations_entry_id for line in request_row.lines)
    # Reuse actual canonical header assignment when a request has no hydrated
    # entry rows. PO identity must not fall back to hospital/type display text.
    from .presentation import canonical_po_references
    references = canonical_po_references(request_row)
    explicit_location = str(getattr(parent, 'delivery_location', None) or '').strip() or None
    if parent.request_type == 'CELIAC':
        for row in rows:
            row['destination'] = parent.hospital_name
        if not rows:
            rows = [{'po_number': references[0]['number'] if references else None, 'po_type': 'Celiac Delivery', 'delivery_type': None,
                'delivery_location': None, 'area': parent.celiac_area_name,
                'destination': parent.hospital_name, 'schedule_date': None}]
    elif not rows:
        rows = [{'po_number': references[0]['number'] if references else None, 'po_type': parent.request_type_label, 'delivery_type': None,
            'delivery_location': None, 'area': None, 'destination': None, 'schedule_date': None}]
    for row in rows:
        if explicit_location:
            row['delivery_location'] = explicit_location
        elif parent.request_type != 'PO_DELIVERY':
            # Assigned Celiac PO stock does not establish its requested delivery
            # site. Unrecorded Celiac/Private destinations remain unknown.
            row['delivery_location'] = None
    return rows
