"""Physical destination presentation from preserved source evidence.

New confirmations capture these values in their existing permanent AuditEvent.
Historical fallbacks follow original physical lineage, never current reassigned
invoice coverage. This module performs no business writes or master updates.
"""
from sqlalchemy import or_, select
from sqlalchemy.orm import joinedload, selectinload

from SIERRA_HEALTHCARE.app.core.models import AuditEvent
from SIERRA_HEALTHCARE.app.extensions import db


def _text(*values):
    return next((value.strip() for value in values if isinstance(value, str) and value.strip()), '')


def _entry(*, area='', facility_name='', delivery_mode='', **identity):
    return {**{key: str(value) if value is not None else None for key, value in identity.items()},
        'area': _text(area), 'facility_name': _text(facility_name), 'delivery_mode': _text(delivery_mode)}


def delivery_details_snapshot(groups, context):
    """Capture exact confirmed sources inside the existing physical transaction."""
    bookings = {int(row.id): row for row in context.get('bookings', [])}
    request = context.get('request')
    result = []
    for group in groups:
        booking = bookings.get(group.get('booking_id'))
        members = [row for row in bookings.values()
            if booking is not None and (row.fulfillment_owner_booking_id or row.id) == booking.id]
        entries = []
        if members:
            # A shared Replacement owner can cover several independently
            # booked PO lines. Preserve every original member's destination;
            # the owner's line is not a proxy for its sibling members.
            for member in members:
                matches = [covered['source'] for covered in group['coverage']
                    if covered['source'].get('operations_line_id') == member.operations_entry_id]
                if not matches:
                    matches = [{'kind': 'BOOKING', 'document_id': member.booking_header_id,
                        'line_id': member.id, 'line': None}]
                entries.extend((source, member) for source in matches)
        else:
            entries = [(covered['source'], None) for covered in group['coverage']]
        for source, member in entries:
            line = source.get('line')
            ops = member.operations_entry if member is not None else (getattr(line, 'operations_line', None) if line is not None else None)
            direct_note = source['kind'] == 'DELIVERY_NOTE' and member is None
            result.append(_entry(source_kind=source['kind'], source_document_id=source['document_id'],
                source_line_id=source['line_id'], booking_id=member.id if member is not None else None,
                operations_order_line_id=getattr(ops, 'id', None),
                area=_text(source.get('area') if direct_note else None, getattr(ops, 'area', None), source.get('area'), source.get('city'),
                    getattr(getattr(request, 'celiac_area', None), 'name', None)),
                facility_name=_text(getattr(request, 'hospital_name', None), source.get('customer_name') if direct_note else None, getattr(ops, 'facility_name', None),
                    source.get('facility_name'), getattr(line, 'hospital_store_snapshot', None), source.get('customer_name')),
                delivery_mode=_text(getattr(ops, 'delivery_mode', None), source.get('delivery_mode'))))
    return result


def _display(entries):
    result = {'entries': entries}
    for key in ('area', 'facility_name', 'delivery_mode'):
        values = list(dict.fromkeys(_text(row.get(key)) for row in entries if _text(row.get(key))))
        result[key + '_values'] = values
        result[key] = ' · '.join(values) if values else '—'
    return result


def transfer_delivery_details(transfer):
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryShipment, DeliveryCoverage, DeliveryPhysical
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote, DeliveryNoteLine
    from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine, InvoiceHistory
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
    from .navigation import physical_booking_source_predicate
    events = list(db.session.scalars(select(AuditEvent).where(AuditEvent.entity_type == 'transfer_out',
        AuditEvent.entity_id == transfer.id, AuditEvent.action.in_(('customer_delivery_confirmed', 'transfer_out_confirmed')))
        .order_by(AuditEvent.id)))
    for event in events:
        metadata = event.event_metadata or {}
        snapshot = metadata.get('delivery_details_snapshot')
        if isinstance(snapshot, list):
            return _display(snapshot)

    # Booked PO identities and original request destination are independent of
    # later invoice connection corrections. Include collective member lines.
    bookings = list(db.session.scalars(select(OperationsBooking).where(physical_booking_source_predicate(transfer.id))
        .options(joinedload(OperationsBooking.operations_entry), joinedload(OperationsBooking.source_delivery_request_line))
        .order_by(OperationsBooking.id)))
    request_ids = set(db.session.scalars(select(DeliveryShipment.delivery_request_id).where(
        DeliveryShipment.transfer_out_id == transfer.id, DeliveryShipment.delivery_request_id.is_not(None))))
    if transfer.delivery_request_id:
        request_ids.add(transfer.delivery_request_id)
    request_ids.update(row.source_delivery_request_line.delivery_request_id for row in bookings if row.source_delivery_request_line)
    requests = {row.id: row for row in db.session.scalars(select(DeliveryRequest).where(DeliveryRequest.id.in_(request_ids))
        .options(joinedload(DeliveryRequest.celiac_area)))}
    entries = []
    for booking in bookings:
        line = booking.operations_entry
        request = requests.get(booking.source_delivery_request_line.delivery_request_id) if booking.source_delivery_request_line else None
        entries.append(_entry(booking_id=booking.id, operations_order_line_id=line.id,
            area=_text(line.area, getattr(getattr(request, 'celiac_area', None), 'name', None)),
            facility_name=_text(getattr(request, 'hospital_name', None), line.facility_name, line.hospital),
            delivery_mode=line.delivery_mode))
    if entries:
        return _display(entries)

    # Delivery Note headers preserve their original customer and area even when
    # their later PO/invoice reconciliation changes.
    note_ids = set(db.session.scalars(select(DeliveryPhysical.delivery_note_id).join(DeliveryShipment,
        DeliveryShipment.id == DeliveryPhysical.shipment_id).where(DeliveryShipment.transfer_out_id == transfer.id,
            DeliveryPhysical.delivery_note_id.is_not(None))))
    original_invoice_ids = set()
    for event in events:
        if event.action == 'customer_delivery_confirmed':
            original_invoice_ids.update(int(value) for value in (event.event_metadata or {}).get('invoice_ids', []))
            note_ids.update(int(value) for value in (event.event_metadata or {}).get('delivery_note_ids', []))
    if transfer.source_type == 'Delivery Note' and transfer.source_record_id:
        note_ids.add(transfer.source_record_id)
    covered_note_line_ids = set(db.session.scalars(select(DeliveryCoverage.delivery_note_line_id)
        .join(DeliveryShipment, DeliveryShipment.id == DeliveryCoverage.shipment_id)
        .where(DeliveryShipment.transfer_out_id == transfer.id, DeliveryCoverage.delivery_note_line_id.is_not(None))))
    notes = list(db.session.scalars(select(DeliveryNote).where(DeliveryNote.id.in_(note_ids))
        .options(selectinload(DeliveryNote.lines).joinedload(DeliveryNoteLine.operations_line))))
    for note in notes:
        modes = list(dict.fromkeys(line.operations_line.delivery_mode for line in note.lines
            if line.id in covered_note_line_ids and line.operations_line and line.operations_line.delivery_mode)) or ['']
        for mode in modes:
            entries.append(_entry(delivery_note_id=note.id, area=note.area,
                facility_name=_text(note.customer_name, note.destination), delivery_mode=mode))
    if entries:
        return _display(entries)

    # Original coverage rows are retained when superseded. Bound them to the
    # physical confirmation's original invoice IDs and financial lines that
    # already existed then, so a later invoice/PO reassignment cannot rewrite
    # the historical displayed destination.
    if transfer.source_type == 'Invoice' and transfer.source_record_id:
        original_invoice_ids.add(transfer.source_record_id)
    rows = (select(InvoiceLine).join(DeliveryCoverage, DeliveryCoverage.invoice_line_id == InvoiceLine.id)
        .join(DeliveryShipment, DeliveryShipment.id == DeliveryCoverage.shipment_id)
        .where(DeliveryShipment.transfer_out_id == transfer.id,
            InvoiceLine.created_at <= transfer.confirmed_at))
    if original_invoice_ids:
        rows = rows.where(InvoiceLine.invoice_id.in_(original_invoice_ids))
    lines = list(db.session.scalars(rows.distinct().options(joinedload(InvoiceLine.operations_line)).order_by(InvoiceLine.id)))
    if not lines and transfer.source_type == 'Invoice' and transfer.source_record_id:
        lines = list(db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == transfer.source_record_id,
            InvoiceLine.created_at <= transfer.confirmed_at).options(joinedload(InvoiceLine.operations_line)).order_by(InvoiceLine.id)))
    invoice_ids = {line.invoice_id for line in lines}
    direct_details = {}
    for history in db.session.scalars(select(InvoiceHistory).where(InvoiceHistory.invoice_id.in_(invoice_ids),
        InvoiceHistory.action == 'DIRECT_CUSTOMERS_DETAILS_RECORDED', InvoiceHistory.created_at <= transfer.confirmed_at)
        .order_by(InvoiceHistory.created_at, InvoiceHistory.id)):
        direct_details[history.invoice_id] = history.new_values or {}
    for line in lines:
        ops = line.operations_line
        direct = direct_details.get(line.invoice_id, {})
        entries.append(_entry(invoice_line_id=line.id, operations_order_line_id=line.operations_order_line_id,
            area=_text(getattr(ops, 'area', None), direct.get('city')),
            facility_name=_text(line.hospital_store_snapshot, direct.get('customer_name'),
                getattr(ops, 'facility_name', None), getattr(ops, 'hospital', None)),
            delivery_mode=getattr(ops, 'delivery_mode', None)))
    if not entries:
        for row in requests.values():
            entries.append(_entry(delivery_request_id=row.id,
                area=getattr(getattr(row, 'celiac_area', None), 'name', None), facility_name=row.hospital_name))
    if not entries and transfer.destination_type in ('Customer', 'Hospital') and _text(transfer.destination_name):
        entries.append(_entry(transfer_out_id=transfer.id, facility_name=transfer.destination_name))
    # The preserved Customer/Hospital destination identifies its facility;
    # a generic destination string is never evidence of an Area or a mode.
    return _display(entries)
