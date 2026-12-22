"""Read-only document history for a single, already authorized Sales PO line."""
from collections import defaultdict

from flask import url_for
from sqlalchemy import literal, or_, select

from ...core.security import module_permissions
from ...extensions import db
from ..asn_booking.access import line_visibility_predicate
from ..asn_booking.models import ASNBooking
from ..asn_booking.status import statuses_by_ids
from ..delivery_requests.lifecycle import booking_lifecycle_expression
from ..delivery_requests.models import DeliveryRequest
from ..delivery_requests.queries import _request_access_predicate
from ..invoices.models import Invoice, InvoiceLine, InvoiceLineWorkflow, InvoiceWorkflow
from ..invoices.register_queries import authorized_ids
from .booking_queries import (_booking_cost_scope, booking_delivery_window_expressions,
                              booking_request_id_expression)
from .models import OperationsBooking as Booking, OperationsBookingHeader as Header, OperationsOrderLine as Line
from .sales_scope import apply_operations_scope, scope_for_user
from .schedule_queries import _status_label


def _booking_state(codes):
    # Fold already verified SQL lifecycle states, without loading allocations.
    for state in ('FULFILLMENT_REVIEW', 'RETURNED', 'PARTIALLY_RETURNED', 'PARTIALLY_DELIVERED'):
        if state in codes:
            return state
    if 'DELIVERED' in codes:
        return 'PARTIALLY_DELIVERED' if 'AWAITING_DELIVERY' in codes else 'DELIVERED'
    if 'AWAITING_DELIVERY' in codes:
        return 'AWAITING_DELIVERY'
    return min(codes)


def _bookings(user, line, show_asn, show_bookings, *, links_only=False):
    # Each child contributes its booked quantity once, irrespective of the
    # number of batches, positions, issues, returns or invoices on that child.
    base = (select(Booking.id, Booking.booking_header_id, Booking.item_id, Booking.booked_qty)
            .select_from(Booking).join(Line, Line.id == Booking.operations_entry_id)
            .where(Booking.operations_entry_id == line.id))
    groups = defaultdict(list)
    children = {}
    if show_asn:
        stmt = (base.join(Header, Header.id == Booking.booking_header_id)
                .join(ASNBooking, ASNBooking.id == Booking.booking_header_id)
                .add_columns(ASNBooking.asn_number.label('reference'), Header.booking_ref,
                             Booking.delivery_date.label('scheduled')))
        scope = line_visibility_predicate(user)
        if scope is not None:
            stmt = stmt.where(scope)
        for row in db.session.execute(stmt):
            groups[row.booking_header_id].append(row)
            children[row.id] = (row.booking_header_id, row.item_id)
    if links_only:
        # Derive only the verified link targets. The schedule and status
        # queries belong exclusively to the booking history tab.
        return [], {key: dict(reference=rows[0].reference or rows[0].booking_ref,
                              url=url_for('asn_booking.detail', asn_id=key))
                    for key, rows in groups.items()}, children
    states = statuses_by_ids(groups.keys())
    if show_bookings:
        scheduled, _ = booking_delivery_window_expressions(historical=True)
        stmt = (base.join(Header, Header.id == Booking.booking_header_id)
                .add_columns(Header.booking_ref.label('reference'), scheduled.label('scheduled'),
                             booking_request_id_expression().label('request_id'),
                             booking_lifecycle_expression().label('code'))
                .where(~select(ASNBooking.id).where(ASNBooking.id == Booking.booking_header_id).exists()))
        rows = db.session.execute(_booking_cost_scope(apply_operations_scope(stmt, user), user)).all()
        # Scope only the request parents actually reached from this line.
        # Standalone bookings do not need a request-register scan.
        parents = {row.request_id for row in rows if row.request_id is not None}
        visible = set()
        if parents:
            visible = set(db.session.scalars(select(DeliveryRequest.id).where(
                DeliveryRequest.id.in_(parents), DeliveryRequest.request_type != 'PRIVATE',
                _request_access_predicate(user))))
        for row in rows:
            if row.request_id is None or row.request_id in visible:
                groups[row.booking_header_id].append(row)
    documents, asns = [], {}
    for identity, rows in groups.items():
        child = min(rows, key=lambda row: row.id)
        if child.id in children:
            status = states.get(identity)
            if not status:
                continue
            url = url_for('asn_booking.detail', asn_id=identity)
            asns[identity] = dict(reference=child.reference or child.booking_ref, url=url)
        else:
            status = _status_label(_booking_state({row.code for row in rows}))
            url = url_for('operations.booked_qty', open_booking=child.id)
        day = max((row.scheduled for row in rows if row.scheduled), default=None)
        ref = asns[identity]['reference'] if identity in asns else child.reference
        documents.append(dict(id=str(identity), reference=ref, url=url, status=status,
                              date=day.isoformat() if day else None, qty=sum(row.booked_qty for row in rows)))
    documents.sort(key=lambda doc: (doc['date'] or '', int(doc['id'])), reverse=True)
    return documents, asns, children


def _asn_links(rows, asns, children):
    """Intersect verified line links with the independently scoped ASN set."""
    from ..customer_delivery.booking_connections import source_invoice_rows_subquery

    links = defaultdict(set)
    if not rows or not asns:
        return links
    items = {row.line_id: row.item_id for row in rows}
    eligible = set(children.values())
    # Include posted transfers and retained/corrected invoice associations.
    # Never parse a display reference or join through PO number or product.
    paths = source_invoice_rows_subquery(booking_ids=tuple(children))
    current = (select(paths.c.invoice_line_id, paths.c.booking_id)
               .where(paths.c.invoice_line_id.in_(items), paths.c.booking_id.in_(children)))
    # The shared resolver includes eligible retained allocations. A stale
    # pre-delivery allocation cannot restore a superseded physical link.
    for invoice_line_id, booking_id in db.session.execute(current.distinct()):
        header, item = children[booking_id]
        if header in asns and items[invoice_line_id] == item:
            links[invoice_line_id].add(header)
    for row in rows:
        # The parent reference is useful for single-ASN invoices only where
        # there is no more specific relationship on the selected contribution.
        if links[row.line_id]:
            continue
        header = row.line_asn or row.parent_asn
        if header in asns and (header, row.item_id) in eligible:
            links[row.line_id].add(header)
    return links


def _invoices(user, line, asns, children):
    # The detail page authorizes the whole invoice, including its other lines.
    # These two optional workflow joins are both unique by their parent.
    money = not scope_for_user(user).restricted
    stmt = (authorized_ids(user, bounded=True).select_from(Invoice)
            .join(InvoiceLine, InvoiceLine.invoice_id == Invoice.id)
            .with_only_columns(Invoice.id, Invoice.invoice_number, Invoice.invoice_date, Invoice.gr_status,
                   Invoice.gr_number, InvoiceWorkflow.nupco_gr_number, InvoiceLine.workflow_family_snapshot,
                   InvoiceWorkflow.asn_booking_id.label('parent_asn'),
                   InvoiceLineWorkflow.asn_booking_id.label('line_asn'),
                   InvoiceLine.id.label('line_id'), InvoiceLine.item_id,
                   InvoiceWorkflow.nupco_invoice_number,
                   (Invoice.currency if money else literal(None)).label('currency'),
                   (InvoiceLine.effective_value if money else literal(None)).label('amount'),
                   InvoiceLine.effective_qty.label('qty'))
            .outerjoin(InvoiceWorkflow, InvoiceWorkflow.invoice_id == Invoice.id)
            .outerjoin(InvoiceLineWorkflow, InvoiceLineWorkflow.invoice_line_id == InvoiceLine.id)
            .where(InvoiceLine.operations_order_line_id == line.id,
                   or_(InvoiceLine.operations_order_id.is_(None),
                       InvoiceLine.operations_order_id == line.operations_order_id),
                   Invoice.is_deleted.is_(False))
            .order_by(Invoice.invoice_date.desc().nulls_last(), Invoice.id.desc(), InvoiceLine.id))
    rows = db.session.execute(stmt).all()
    links = _asn_links(rows, asns, children)
    documents, linked = {}, defaultdict(set)
    for row in rows:
        if row.id not in documents:
            number = ((row.gr_number or row.nupco_gr_number) if row.workflow_family_snapshot == 'asn'
                      else (row.nupco_gr_number or row.gr_number))
            documents[row.id] = dict(id=str(row.id), reference=row.invoice_number,
                url=url_for('invoices.invoice_full_detail', invoice_id=row.id),
                date=row.invoice_date.isoformat() if row.invoice_date else None,
                qty=0, gr=row.gr_status, gr_number=number, asns=[],
                sus=row.nupco_invoice_number)
            if money:
                documents[row.id].update(value=0, currency=row.currency or line.order.currency)
        documents[row.id]['qty'] += row.qty
        if money:
            documents[row.id]['value'] += row.amount
        linked[row.id].update(links[row.line_id])
    for identity, doc in documents.items():
        if money:
            doc['value'] = format(doc['value'], ',.3f')
        doc['asns'] = [asns[key] for key in sorted(linked[identity], reverse=True)]
    return list(documents.values())


def documents_for_line(user, line, kind='all'):
    show_invoices = module_permissions(user, 'invoices').view
    show_asn = module_permissions(user, 'operations_asn').view
    show_bookings = module_permissions(user, 'operations_booked_qty').view
    result = {}
    if kind == 'invoices' and not show_invoices:
        return dict(invoices=None, received=0, financial_visible=False)
    bookings, asns, children = _bookings(user, line, show_asn, show_bookings,
                                        links_only=kind == 'invoices')
    if kind != 'bookings':
        invoices = _invoices(user, line, asns, children) if show_invoices else []
        result.update(invoices=invoices if show_invoices else None,
                      financial_visible=show_invoices and not scope_for_user(user).restricted,
                      received=sum(row['gr'] == 'GR' for row in invoices))
    if kind != 'invoices':
        result.update(bookings=bookings if show_asn or show_bookings else None,
                      failed=sum(row['status'] in ('Rejected', 'Not Delivered') for row in bookings))
    return result

