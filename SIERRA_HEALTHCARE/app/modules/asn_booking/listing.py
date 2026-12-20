"""Current-page ASN card projections, separate from allocation/detail history."""
from sqlalchemy import case, func, select

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.side_cards import configuration, definition
from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsBooking as Booking, OperationsBatchAllocation as Allocation,
    OperationsBatchAllocationLine as AllocationLine, OperationsOrderLine as Line,
    OperationsOrder as Order,
)
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.facility_types.models import FacilityType
from .access import line_visibility_predicate
from .models import RELEASED_STATES
from .status import statuses_by_ids


def card_payloads(user, headers, *, fields=None, line_filters=None):
    headers = list(headers)
    ids = [header.id for header in headers]
    if not ids:
        return []
    if fields is None:
        fields = configuration(user, definition(user, 'asn_booking.index'))['fields']
    fields = set(fields)
    visible = (select(Booking.id).join(Line, Line.id == Booking.operations_entry_id)
               .where(Booking.booking_header_id.in_(ids)))
    if line_filters:
        from .services import line_terms
        terms = line_terms(**line_filters)
        if terms:
            visible = visible.join(Order, Order.id == Line.operations_order_id).where(*terms)
    scope = line_visibility_predicate(user)
    if scope is not None:
        visible = visible.where(scope)
    visible = visible.cte('asn_page_visible_bookings')
    quantities = [func.count(Booking.id).label('line_count'),
                  func.count(func.distinct(Booking.item_id)).label('item_count'),
                  func.sum(Booking.booked_qty).label('asn_qty')]
    statement = select(Booking.booking_header_id.label('id'), *quantities).where(Booking.id.in_(select(visible.c.id)))
    allocations_needed = bool(fields & {'booked', 'allocated', 'unallocated', 'allocation_status'})
    if allocations_needed:
        from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import booking_positions_statement
        positions = booking_positions_statement(booking_ids=select(visible.c.id)).subquery('asn_page_positions')
        allocated = (select(positions.c.booking_id, func.sum(positions.c.quantity).label('qty'))
                     .group_by(positions.c.booking_id).subquery('asn_page_allocated'))
        issued = (select(Allocation.operations_booking_id.label('booking_id'),
            func.sum(AllocationLine.issued_qty).label('qty'))
            .join(AllocationLine, AllocationLine.allocation_id == Allocation.id)
            .where(Allocation.operations_booking_id.in_(select(visible.c.id)))
            .group_by(Allocation.operations_booking_id).subquery('asn_page_issued'))
        outstanding = case(((Booking.fulfillment_owner_booking_id.is_not(None) | Booking.status.in_(('DELIVERED', 'RETURNED'))), 0),
            else_=func.greatest(0, func.coalesce(Booking.actual_fulfillment_qty, Booking.booked_qty)-func.coalesce(issued.c.qty, 0)))
        free = func.greatest(0, outstanding-func.coalesce(allocated.c.qty, 0))
        statement = (statement.outerjoin(allocated, allocated.c.booking_id == Booking.id)
                     .outerjoin(issued, issued.c.booking_id == Booking.id)
                     .add_columns(func.sum(func.coalesce(allocated.c.qty, 0)).label('allocated'),
                                  func.sum(free).label('unallocated')))
    quantities = {int(row['id']): dict(row) for row in db.session.execute(
        statement.group_by(Booking.booking_header_id)).mappings()}
    # The first visible booking supplies the same metadata as the existing card,
    # but only one metadata row is transferred for each page parent.
    first = (select(Booking.booking_header_id.label('id'), Booking.delivery_date,
        Booking.booking_ref, Line.schedule_date, Order.external_po_number.label('po_number'),
        Line.line_number, Item.item_name, Item.item_code, Item.nupco_code.label('nupco'),
        Line.area, Line.facility_name, FacilityType.name.label('facility_type'))
        .join(Line, Line.id == Booking.operations_entry_id).join(Order, Order.id == Line.operations_order_id)
        .join(Item, Item.id == Line.item_id).outerjoin(FacilityType, FacilityType.id == Line.facility_type_id)
        .where(Booking.id.in_(select(visible.c.id)))
        .distinct(Booking.booking_header_id).order_by(Booking.booking_header_id, Booking.id))
    first_rows = {int(row['id']): dict(row) for row in db.session.execute(first).mappings()}
    references = {}
    if 'po_references' in fields:
        values = (select(Booking.booking_header_id, func.array_agg(func.distinct(Order.external_po_number)))
            .join(Line, Line.id == Booking.operations_entry_id).join(Order, Order.id == Line.operations_order_id)
            .where(Booking.id.in_(select(visible.c.id))).group_by(Booking.booking_header_id))
        references = {int(identity): sorted(names) for identity, names in db.session.execute(values)}
    invoice_refs = {}
    if 'invoice_number' in fields:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import invoice_reference_summaries
        invoice_refs = invoice_reference_summaries(user, header_ids=ids)['headers']
    authors = {}
    if fields & {'created_by', 'creation_method', 'uploaded_by'}:
        from .authorship import asn_authorship_by_ids
        authors = asn_authorship_by_ids(ids)
    states = statuses_by_ids(ids)
    cards = []
    for header in headers:
        values = quantities.get(header.id, {})
        metadata = first_rows.get(header.id, {})
        state = states.get(header.id, header.status)
        count = int(values.get('line_count') or 0)
        allocation_status = ('Closed' if state in RELEASED_STATES+('Returned',) else 'Delivered' if state == 'Delivered'
            else 'Fully Allocated' if count and int(values.get('unallocated') or 0) == 0 else 'Allocation Required')
        card = {key: (value.isoformat() if hasattr(value, 'isoformat') else value) or '—'
                for key, value in metadata.items() if key not in ('id', 'delivery_date')}
        card.update(proforma_number=header.proforma_number or '—',
                    created_date=to_business_tz(header.header.created_at).date().isoformat(),
                    allocation_status=allocation_status,
                    **{key: authors.get(header.id, {}).get(key) or '—' for key in ('created_by', 'creation_method', 'uploaded_by')},
                    invoice_number=invoice_refs.get(header.id, {}).get('invoice_number', 'Pending Invoicing'))
        when = metadata.get('delivery_date')
        allocated = int(values.get('allocated') or 0)
        cards.append({'id': str(header.id), 'asn_number': header.asn_number,
            'proforma_number': header.proforma_number, 'status': state, 'card_metadata': card,
            'delivery_date': when.isoformat() if when else None,
            'item_count': int(values.get('item_count') or 0), 'line_count': count,
            'asn_qty': int(values.get('asn_qty') or 0), 'allocated': allocated, 'booked': allocated,
            'unallocated': int(values.get('unallocated') or 0), 'po_references': references.get(header.id, [])})
    return cards
