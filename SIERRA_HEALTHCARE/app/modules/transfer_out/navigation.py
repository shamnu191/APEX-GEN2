"""Exact, current document-to-Transfer Out navigation; never moves stock."""
from __future__ import annotations

from flask import url_for
from sqlalchemy import and_, exists, false, func, or_, select, union_all
from sqlalchemy.orm import aliased

from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
from SIERRA_HEALTHCARE.app.extensions import db
from .models import TransferOut, TransferOutLine


def _identity(value):
    if isinstance(value, bool):
        raise ValueError('A valid source record ID is required.')
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ValueError('A valid source record ID is required.') from None
    if not 0 < value <= 9223372036854775807:
        raise ValueError('A valid source record ID is required.')
    return value


def physical_booking_source_predicate(transfer_id):
    """Exact original booking owners and members, including legacy line FKs.

    These are the same permanent physical owner relationships used by the
    stock lifecycle. A source display reference never establishes ownership.
    """
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBatchAllocation
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryShipment
    from .models import TransferOutReplacementOriginalLine
    owner = aliased(OperationsBooking)
    paths = [
        select(owner.id).where(owner.transfer_out_id == transfer_id),
        select(TransferOutLine.operations_booking_id).where(TransferOutLine.transfer_out_id == transfer_id),
        select(TransferOutReplacementOriginalLine.operations_booking_id).where(TransferOutReplacementOriginalLine.transfer_out_id == transfer_id),
        select(DeliveryShipment.operations_booking_id).where(DeliveryShipment.transfer_out_id == transfer_id),
        select(OperationsBatchAllocation.operations_booking_id).where(OperationsBatchAllocation.consumed_transfer_out_id == transfer_id),
    ]
    return or_(*(or_(OperationsBooking.id.in_(path.correlate(TransferOut)),
        OperationsBooking.fulfillment_owner_booking_id.in_(path.correlate(TransferOut))) for path in paths))


def visible_transfer_statement(user, statement, *, transfer_ids=None):
    """Keep exact navigation inside the existing item and document scopes.

    Warehouse View remains the module gate. Related document *scope* does not
    require granting Warehouse users another module merely to view their stock.
    """
    from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate, delivery_cost_allowed
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user, operations_line_scope_predicate
    if not delivery_cost_allowed(user):
        hidden = (select(TransferOutLine.id).join(Item, Item.id == TransferOutLine.item_id)
            .where(TransferOutLine.transfer_out_id == TransferOut.id, ~item_cost_visibility_predicate(user)))
        statement = statement.where(~hidden.exists())
    if not scope_for_user(user).restricted:
        return statement
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsOrderLine, OperationsBatchAllocation
    from SIERRA_HEALTHCARE.app.modules.asn_booking.access import can_manage_asn
    from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryShipment, DeliveryPhysical
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import _transfer_invoice_lines
    from SIERRA_HEALTHCARE.app.modules.invoices.access import invoice_line_scope_predicate
    from SIERRA_HEALTHCARE.app.modules.invoices.models import InvoiceLine
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import operations_delivery_request_statement
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import visible_statement as visible_notes
    physical_bookings = physical_booking_source_predicate(TransferOut.id)
    allowed = operations_line_scope_predicate(user)
    if can_manage_asn(user):
        allowed = or_(allowed, OperationsBooking.booking_header_id.in_(select(ASNBooking.id)))
    hidden_bookings = (select(OperationsBooking.id).join(OperationsOrderLine, OperationsOrderLine.id == OperationsBooking.operations_entry_id)
        .where(physical_bookings, ~func.coalesce(allowed, False)).correlate(TransferOut))
    paths = _transfer_invoice_lines('navigation_scope_invoice_paths', transfer_ids=transfer_ids)
    hidden_invoices = (select(paths.c.transfer_out_id).join(InvoiceLine, InvoiceLine.id == paths.c.invoice_line_id)
        .join(Item, Item.id == InvoiceLine.item_id).outerjoin(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
        .where(paths.c.transfer_out_id == TransferOut.id, ~func.coalesce(invoice_line_scope_predicate(user), False)))
    requests = operations_delivery_request_statement(user=user).with_only_columns(DeliveryRequest.id).order_by(None)
    if transfer_ids is not None:
        connected_requests = select(TransferOut.delivery_request_id).where(TransferOut.id.in_(transfer_ids)).correlate(None).union(
            select(DeliveryShipment.delivery_request_id).where(DeliveryShipment.transfer_out_id.in_(transfer_ids)).correlate(None))
        requests = requests.where(DeliveryRequest.id.in_(connected_requests))
    hidden_requests = select(DeliveryShipment.id).where(DeliveryShipment.transfer_out_id == TransferOut.id,
        DeliveryShipment.delivery_request_id.is_not(None), DeliveryShipment.delivery_request_id.not_in(requests))
    note_ids = visible_notes(user).with_only_columns(DeliveryNote.id).order_by(None)
    if transfer_ids is not None:
        connected_notes = select(DeliveryPhysical.delivery_note_id).join(DeliveryShipment,
            DeliveryShipment.id == DeliveryPhysical.shipment_id).where(DeliveryShipment.transfer_out_id.in_(transfer_ids)).correlate(None).union(
                select(TransferOut.source_record_id).where(TransferOut.id.in_(transfer_ids),TransferOut.source_type == 'Delivery Note').correlate(None))
        note_ids = note_ids.where(DeliveryNote.id.in_(connected_notes))
    hidden_notes = (select(DeliveryPhysical.id).join(DeliveryShipment, DeliveryShipment.id == DeliveryPhysical.shipment_id)
        .where(DeliveryShipment.transfer_out_id == TransferOut.id, DeliveryPhysical.delivery_note_id.is_not(None),
            DeliveryPhysical.delivery_note_id.not_in(note_ids)))
    return statement.where(~hidden_bookings.exists(), ~hidden_invoices.exists(), ~hidden_requests.exists(), ~hidden_notes.exists(),
        or_(TransferOut.delivery_request_id.is_(None), TransferOut.delivery_request_id.in_(requests)),
        or_(TransferOut.source_type != 'Delivery Note', TransferOut.source_record_id.is_(None), TransferOut.source_record_id.in_(note_ids)))


def _booking_transfer_ids(booking_ids):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import _booking_sources
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryShipment
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBatchAllocation
    from .models import TransferOutReplacementOriginalLine
    source = _booking_sources('navigation_booking_sources', booking_ids=booking_ids)
    owners = select(OperationsBooking.id).where(OperationsBooking.id.in_(booking_ids)).union(
        select(OperationsBooking.fulfillment_owner_booking_id).where(OperationsBooking.id.in_(booking_ids),
            OperationsBooking.fulfillment_owner_booking_id.is_not(None)))
    paths = union_all(select(source.c.transfer_out_id),
        select(TransferOutLine.transfer_out_id).where(TransferOutLine.operations_booking_id.in_(owners)),
        select(TransferOutReplacementOriginalLine.transfer_out_id).where(TransferOutReplacementOriginalLine.operations_booking_id.in_(owners)),
        select(DeliveryShipment.transfer_out_id).where(DeliveryShipment.operations_booking_id.in_(owners)),
        select(OperationsBatchAllocation.consumed_transfer_out_id).where(OperationsBatchAllocation.operations_booking_id.in_(owners))).subquery()
    return select(paths.c[0]).where(paths.c[0].is_not(None)).distinct()


def source_transfer_ids(user, kind, source_id, *, loaded=None, transfer_ids=None):
    """Authorize the source and return its exact confirmed physical IDs."""
    kind = str(kind or '').upper()
    identity = _identity(source_id)
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBookingHeader
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import DeliveryRequest, DeliveryRequestLine
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.models import DeliveryShipment
    if kind == 'INVOICE':
        from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import invoice_transfer_refs_subquery
        invoice, _ = loaded if loaded is not None else _load_invoice(user, identity)
        if int(invoice.id) != identity:
            raise ValueError('Invoice navigation scope does not match the requested invoice.')
        if transfer_ids is not None:
            if loaded is None:
                raise ValueError('Reusing invoice Transfer Out IDs requires the authorized invoice context.')
            ids = tuple(_identity(value) for value in transfer_ids)
        else:
            refs = invoice_transfer_refs_subquery('navigation_invoice_transfers', invoice_ids=[identity])
            ids = db.session.scalar(select(refs.c.transfer_ids)) or []
        label = 'Invoice ' + invoice.invoice_number
        query = select(TransferOut.id).where(TransferOut.id.in_(ids))
    elif kind == 'ASN':
        authorize(user, 'operations_asn')
        from SIERRA_HEALTHCARE.app.modules.asn_booking.services import get_header
        from SIERRA_HEALTHCARE.app.modules.asn_booking.access import line_visibility_predicate
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
        source = get_header(user, identity)
        ids = select(OperationsBooking.id).join(OperationsOrderLine,
            OperationsOrderLine.id == OperationsBooking.operations_entry_id).where(OperationsBooking.booking_header_id == identity)
        scope = line_visibility_predicate(user)
        if scope is not None:
            ids = ids.where(scope)
        query = _booking_transfer_ids(ids)
        label = 'ASN ' + source.asn_number
    elif kind == 'BOOKING':
        authorize(user, 'operations_booked_qty')
        from SIERRA_HEALTHCARE.app.modules.operations.booking_queries import booking_by_id_statement
        source = db.session.scalar(booking_by_id_statement(identity, user=user))
        if source is None:
            raise PermissionError('Booking is unavailable in your authorized scope.')
        query = _booking_transfer_ids([identity])
        label = 'Booking ' + source.booking_ref
    elif kind == 'REQUEST':
        authorize(user, 'operations_booked_qty')
        from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import operations_delivery_request_statement
        source = db.session.scalar(operations_delivery_request_statement(user=user).where(DeliveryRequest.id == identity))
        if source is None:
            raise PermissionError('Delivery Request is unavailable in your authorized scope.')
        booking_ids = select(OperationsBooking.id).where(or_(
            OperationsBooking.booking_header_id.in_(select(OperationsBookingHeader.id).where(OperationsBookingHeader.source_delivery_request_id == identity)),
            OperationsBooking.source_delivery_request_line_id.in_(select(DeliveryRequestLine.id).where(DeliveryRequestLine.delivery_request_id == identity))))
        booking_transfers = _booking_transfer_ids(booking_ids)
        query = select(TransferOut.id).where(or_(TransferOut.delivery_request_id == identity,
            TransferOut.id.in_(booking_transfers), TransferOut.id.in_(select(DeliveryShipment.transfer_out_id).where(DeliveryShipment.delivery_request_id == identity))))
        label = 'Delivery Request ' + source.request_ref
    else:
        raise ValueError('Choose an Invoice, ASN, Booking or Delivery Request source.')
    rows = db.session.execute(select(TransferOut.id, TransferOut.transfer_ref)
        .where(TransferOut.id.in_(query), TransferOut.status == 'Confirmed')
        .order_by(TransferOut.transfer_date, TransferOut.id)).all()
    return kind, identity, label, rows


def source_transfer_navigation(user, kind, source_id, *, loaded=None, transfer_ids=None):
    """Reuse an authorized invoice's scoped IDs while retaining every TO gate.

    ``loaded`` and ``transfer_ids`` are internal read results, never request
    input. Other callers continue to authorize and resolve the source normally.
    """
    kind, identity, label, rows = source_transfer_ids(user, kind, source_id, loaded=loaded, transfer_ids=transfer_ids)
    permitted = bool(module_permissions(user, 'transfer_out').view)
    visible = set()
    if permitted and rows:
        identities = [row.id for row in rows]
        visible = set(db.session.scalars(visible_transfer_statement(user,
            select(TransferOut.id).where(TransferOut.id.in_(identities)), transfer_ids=identities)))
    permitted = permitted and all(row.id in visible for row in rows)
    references = [{'id': str(row.id), 'reference': row.transfer_ref,
        'url': url_for('transfer_out.list_transfers', open_transfer=row.id,
            **({'source_kind': kind, 'source_id': identity} if permitted else {}))
            if row.id in visible else None} for row in rows]
    values = {'source_kind': kind, 'source_id': identity}
    if len(rows) == 1:
        values['open_transfer'] = rows[0].id
    show_url = url_for('transfer_out.list_transfers', **values) if rows and permitted else None
    return {'count': len(rows), 'references': references, 'url': show_url, 'show_url': show_url,
        'source_label': label, 'source_kind': kind, 'source_id': str(identity), 'permitted': permitted,
        'summary': (rows[0].transfer_ref + (f' (+{len(rows)-1})' if len(rows) > 1 else '')) if rows else 'Pending'}


navigation_for_source = source_transfer_navigation


def history_source_filter(user, args):
    kind, identity = args.get('source_kind'), args.get('source_id')
    if not kind and not identity:
        return None
    authorize(user, 'transfer_out')
    if not kind or not identity:
        raise ValueError('The source-document filter is incomplete.')
    result = source_transfer_navigation(user, kind, identity)
    if not result['permitted']:
        raise PermissionError('The connected Transfer Out records are unavailable in your authorized scope.')
    result['transfer_ids'] = [int(row['id']) for row in result['references']]
    return result
