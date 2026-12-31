"""Physical staging of existing booking allocations.

The allocation children remain the only reservation owners. A BOOKED Holding
records where their stock was moved and what subsequently left that location;
it never contributes another Held Stock quantity or posts a financial entry.
All mutations share the caller's Healthcare transaction and canonical stock
locks. No location or booking is manufactured by this workflow.
"""
from collections import defaultdict
from math import ceil
from uuid import NAMESPACE_URL, uuid5

from flask import url_for
from ..transfer_out.stock_labels import FLAVOUR_ON, STOCK_NAME, STOCK_CODE, ItemFlavour
from sqlalchemy import and_, func, literal, or_, select, union_all
from sqlalchemy.orm import joinedload

from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import business_today, format_business_date, utcnow
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import (
    invoice_reference_summaries, source_invoice_search_query,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine,
    DeliveryRequestOfferAllocationLine as OfferAllocation,
)
from SIERRA_HEALTHCARE.app.modules.delivery_requests.queries import _request_access_predicate
from SIERRA_HEALTHCARE.app.modules.inventory.balances import inventory_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.inventory.eligibility import ensure_receipt_eligible
from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import (
    lock_inventory_receipts, post_internal_movement, validate_return_location,
)
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation, InventoryStockRemoval
from SIERRA_HEALTHCARE.app.modules.inventory.sfda import SFDA_CLEARED
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name
from SIERRA_HEALTHCARE.app.modules.locations.models import Location, LOCATION_KIND_HOLDING
from SIERRA_HEALTHCARE.app.modules.locations.selection import approved_aisle_clause
from SIERRA_HEALTHCARE.app.modules.operations.booking_queries import booking_delivery_window_expressions, booking_request_id_expression
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsBooking, OperationsBookingHeader, OperationsOrder, OperationsOrderLine,
    OperationsBatchAllocation, OperationsBatchAllocationLine as BookingAllocation,
)
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOutLine
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from .accounting import HoldingError, required_text, whole
from .models import (
    ACTIVE_STATUSES, WarehouseStockHolding as Holding, WarehouseStockHoldingLine as Line,
    WarehouseStockHoldingPosition as Position, WarehouseStockHoldingTransfer as TransferLink,
    WarehouseBookingStagingOrigin as Origin, WarehouseHoldingAction as Action, WarehouseHoldingActionLine as ActionLine,
)
from .services import _authorize, _audit, _finish, _new_action, _request, _validate_reconciliation

PAGE_SIZE = 10


def _read_authorized(user):
    if not getattr(user, 'is_active', False) or not module_permissions(user, 'warehouse_stock_holdings').view:
        raise PermissionError('Warehouse Holding permission is required.')


def _source(kind, identity):
    kind = str(kind or '').strip().upper()
    if kind not in {'BOOKING', 'REQUEST'}:
        raise HoldingError('Select an active booking before preparing Warehouse Holding.')
    return kind, whole(identity, 'Booking')


def _page(value):
    try:
        return max(1, int(value or 1))
    except (TypeError, ValueError):
        raise HoldingError('Invalid page number.')


def _remaining(row):
    return int(row.allocated_qty or 0) - int(row.issued_qty or 0)


def _current_cycle_predicate():
    return or_(DeliveryRequest.id.is_(None), and_(DeliveryRequest.status == 'ACCEPTED',
        OperationsBooking.source_workflow_cycle == DeliveryRequest.workflow_cycle))


def _stock_statement(user, kind, *, identity=None, warehouse_id=None):
    """Only outstanding, physically allocated, eligible stock; no global fetch."""
    if kind == 'BOOKING':
        qty = BookingAllocation.allocated_qty - BookingAllocation.issued_qty
        _, deadline = booking_delivery_window_expressions()
        stmt = (select(literal('BOOKING').label('kind'), OperationsBookingHeader.id.label('source_id'),
            BookingAllocation.id.label('allocation_line_id'), OperationsBooking.id.label('booking_line_id'),
            literal(None).label('offer_line_id'), OperationsBatchAllocation.id.label('allocation_parent_id'),
            BookingAllocation.inventory_allocation_id.label('allocation_id'),
            BookingAllocation.inventory_receipt_id.label('receipt_id'), BookingAllocation.location_id,
            qty.label('allocated_qty'), OperationsBookingHeader.booking_ref.label('booking_reference'),
            ASNBooking.asn_number, DeliveryRequest.request_ref.label('request_reference'),
            OperationsOrder.external_po_number.label('po_number'),
            func.coalesce(DeliveryRequest.hospital_name, OperationsOrderLine.facility_name,
                          OperationsOrderLine.hospital, OperationsOrderLine.delivery_location, '').label('customer'),
            deadline.label('scheduled_date'), Item.id.label('item_id'), STOCK_NAME, STOCK_CODE,
            Item.nupco_code, InventoryReceipt.batch, InventoryReceipt.mfg_date, InventoryReceipt.exp_date,
            Location.warehouse_id)
            .select_from(BookingAllocation)
            .join(OperationsBatchAllocation, OperationsBatchAllocation.id == BookingAllocation.allocation_id)
            .join(OperationsBooking, OperationsBooking.id == OperationsBatchAllocation.operations_booking_id)
            .join(OperationsBookingHeader, OperationsBookingHeader.id == OperationsBooking.booking_header_id)
            .join(OperationsOrderLine, OperationsOrderLine.id == OperationsBooking.operations_entry_id)
            .join(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
            .outerjoin(ASNBooking, ASNBooking.id == OperationsBookingHeader.id)
            .outerjoin(DeliveryRequest, DeliveryRequest.id == booking_request_id_expression())
            .join(InventoryReceipt, InventoryReceipt.id == BookingAllocation.inventory_receipt_id)
            .outerjoin(ItemFlavour, FLAVOUR_ON)
            .join(InventoryReceiptLocation, InventoryReceiptLocation.id == BookingAllocation.inventory_allocation_id)
            .join(Location, Location.id == BookingAllocation.location_id)
            .join(Warehouse, Warehouse.id == Location.warehouse_id)
            .join(Item, Item.id == InventoryReceipt.item_id)
            .where(OperationsBatchAllocation.status == 'ACTIVE', OperationsBooking.status == 'AWAITING_DELIVERY',
                _current_cycle_predicate(), or_(ASNBooking.id.is_(None), ASNBooking.status == 'Approved'),
                or_(DeliveryRequest.id.is_(None), _request_access_predicate(user)),
                or_(deadline.is_(None), deadline >= business_today()), qty > 0,
                InventoryReceiptLocation.receipt_id == BookingAllocation.inventory_receipt_id,
                InventoryReceiptLocation.location_id == BookingAllocation.location_id))
        scope = operations_line_scope_predicate(user)
        if scope is not None:
            stmt = stmt.where(scope)
        if identity is not None:
            stmt = stmt.where(OperationsBookingHeader.id == identity)
    else:
        qty = OfferAllocation.allocated_qty - OfferAllocation.issued_qty
        stmt = (select(literal('REQUEST').label('kind'), DeliveryRequest.id.label('source_id'),
            OfferAllocation.id.label('allocation_line_id'), literal(None).label('booking_line_id'),
            DeliveryRequestOfferLine.id.label('offer_line_id'), DeliveryRequestOffer.id.label('allocation_parent_id'),
            OfferAllocation.inventory_allocation_id.label('allocation_id'),
            OfferAllocation.inventory_receipt_id.label('receipt_id'), OfferAllocation.location_id,
            qty.label('allocated_qty'), DeliveryRequestOffer.offer_ref.label('booking_reference'),
            literal(None).label('asn_number'), DeliveryRequest.request_ref.label('request_reference'),
            literal(None).label('po_number'),
            func.coalesce(DeliveryRequest.hospital_name, DeliveryRequest.delivery_location, '').label('customer'),
            DeliveryRequestOffer.confirmed_delivery_to.label('scheduled_date'), Item.id.label('item_id'),
            STOCK_NAME, STOCK_CODE, Item.nupco_code, InventoryReceipt.batch,
            InventoryReceipt.mfg_date, InventoryReceipt.exp_date, Location.warehouse_id)
            .select_from(OfferAllocation)
            .join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.id == OfferAllocation.offer_line_id)
            .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
            .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id)
            .join(InventoryReceipt, InventoryReceipt.id == OfferAllocation.inventory_receipt_id)
            .outerjoin(ItemFlavour, FLAVOUR_ON)
            .join(InventoryReceiptLocation, InventoryReceiptLocation.id == OfferAllocation.inventory_allocation_id)
            .join(Location, Location.id == OfferAllocation.location_id)
            .join(Warehouse, Warehouse.id == Location.warehouse_id)
            .join(Item, Item.id == InventoryReceipt.item_id)
            .where(DeliveryRequest.request_type == 'PRIVATE', DeliveryRequest.status == 'ACCEPTED',
                DeliveryRequestOffer.status == 'ACCEPTED', DeliveryRequestOffer.requires_delivery_confirmation.is_(True),
                DeliveryRequestOffer.workflow_cycle == DeliveryRequest.workflow_cycle,
                DeliveryRequestOfferLine.disposition == 'STOCK_PROPOSED',
                DeliveryRequestOffer.confirmed_delivery_to >= business_today(),
                OfferAllocation.inventory_removal_run_id.is_(None), qty > 0,
                InventoryReceiptLocation.receipt_id == OfferAllocation.inventory_receipt_id,
                InventoryReceiptLocation.location_id == OfferAllocation.location_id,
                _request_access_predicate(user)))
        if identity is not None:
            stmt = stmt.where(DeliveryRequest.id == identity)
    stmt = stmt.where(InventoryReceipt.inventory_reset_run_id.is_(None),
        ~select(InventoryStockRemoval.id).where(InventoryStockRemoval.inventory_receipt_id == InventoryReceipt.id).exists(),
        Item.is_active.is_(True), item_cost_visibility_predicate(user), InventoryReceipt.sfda_status == SFDA_CLEARED,
        InventoryReceipt.stock_issue_status != 'ACTIVE', InventoryReceipt.exp_date >= business_today(),
        Warehouse.is_active.is_(True), Location.is_active.is_(True),
        or_(and_(Location.location_kind == 'PHYSICAL', Location.is_system.is_(False),
            or_(Warehouse.is_rack_based.is_(False), and_(Location.rack.is_not(None), Location.level.is_not(None)))),
            approved_aisle_clause()))
    if warehouse_id is not None:
        stmt = stmt.where(Location.warehouse_id == whole(warehouse_id, 'Warehouse'))
    return stmt


def _search_clause(rows, query, user, *, invoices=True):
    term = str(query or '').strip()[:200]
    if not term:
        return None
    pattern = '%' + term.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
    matches = [rows.c[name].ilike(pattern, escape='\\') for name in (
        'asn_number', 'request_reference', 'booking_reference', 'po_number', 'customer',
        'item_name', 'item_code', 'nupco_code', 'batch')]
    if invoices:
        refs = source_invoice_search_query(user, pattern)
        matches.extend((and_(rows.c.kind == 'BOOKING', rows.c.source_id.in_(select(refs.c.header_id))),
            and_(rows.c.kind == 'REQUEST', rows.c.source_id.in_(select(refs.c.request_id)))))
    return or_(*matches)


def _choice_payload(row, refs):
    kind, identity = str(row['kind']), int(row['source_id'])
    summary = refs['headers' if kind == 'BOOKING' else 'requests'].get(identity, {})
    return {'kind': kind, 'source_kind': kind, 'id': str(identity), 'source_id': str(identity),
        'reference': row.get('asn_number') or row.get('request_reference') or row.get('booking_reference'),
        'asn_number': row.get('asn_number') or '', 'request_reference': row.get('request_reference') or '',
        'booking_reference': row.get('booking_reference') or '', 'po_number': row.get('po_number') or '',
        'customer': row.get('customer') or '', 'scheduled_date': format_business_date(row.get('scheduled_date')),
        'item_count': int(row.get('item_count') or 0), 'allocated_qty': str(row.get('allocated_qty') or 0),
        **summary, 'invoice_number': summary.get('invoice_number', 'Pending Invoicing')}


def booking_choices(user, q='', page=1, warehouse_id=None):
    _read_authorized(user)
    page = _page(page)
    statements = [_stock_statement(user, kind, warehouse_id=warehouse_id or None) for kind in ('BOOKING', 'REQUEST')]
    rows = union_all(*statements).subquery('holding_eligible_booked_sources')
    selected = select(rows)
    condition = _search_clause(rows, q, user)
    if condition is not None:
        matching = select(rows.c.kind, rows.c.source_id).where(condition).distinct().subquery('holding_source_search')
        selected = selected.where(select(matching.c.source_id).where(matching.c.kind == rows.c.kind,
            matching.c.source_id == rows.c.source_id).exists())
    rows = selected.subquery('holding_source_matches')
    grouped = (select(rows.c.kind, rows.c.source_id,
        *[func.min(rows.c[key]).label(key) for key in ('asn_number', 'request_reference', 'booking_reference',
            'po_number', 'customer', 'scheduled_date')],
        func.count(func.distinct(rows.c.item_id)).label('item_count'),
        func.sum(rows.c.allocated_qty).label('allocated_qty'))
        .group_by(rows.c.kind, rows.c.source_id)).subquery('holding_booking_page')
    total = int(db.session.scalar(select(func.count()).select_from(grouped)) or 0)
    page = min(page, max(1, ceil(total / PAGE_SIZE)))
    result = list(db.session.execute(select(grouped).order_by(grouped.c.scheduled_date.asc().nullslast(),
        grouped.c.kind, grouped.c.source_id).offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).mappings())
    refs = invoice_reference_summaries(user,
        header_ids=[r['source_id'] for r in result if r['kind'] == 'BOOKING'],
        request_ids=[r['source_id'] for r in result if r['kind'] == 'REQUEST'])
    return {'ok': True, 'rows': [_choice_payload(r, refs) for r in result], 'page': page,
            'pages': max(1, ceil(total / PAGE_SIZE)), 'total': total, 'per_page': PAGE_SIZE}


def _source_context(user, kind, identity, *, lock=False, allow_closed=False):
    """Authorization and ordered source locks, before inventory or Holding rows."""
    kind, identity = _source(kind, identity)
    request = None
    if kind == 'BOOKING':
        header = db.session.get(OperationsBookingHeader, identity)
        if header is None:
            raise HoldingError('The selected booking does not exist.')
        source_request_ids = set(db.session.scalars(select(DeliveryRequestLine.delivery_request_id)
            .join(OperationsBooking, OperationsBooking.source_delivery_request_line_id == DeliveryRequestLine.id)
            .where(OperationsBooking.booking_header_id == identity)))
        if header.source_delivery_request_id:
            source_request_ids.add(int(header.source_delivery_request_id))
        if len(source_request_ids) > 1:
            raise HoldingError('This booking has conflicting Delivery Request identities. Resolve its source relationships before staging stock.')
        source_request_id = next(iter(source_request_ids), None)
        if source_request_id:
            if lock:
                from SIERRA_HEALTHCARE.app.modules.delivery_requests.schedule_lifecycle import locked_request
                request, _, _ = locked_request(source_request_id)
            else:
                request = db.session.get(DeliveryRequest, source_request_id)
        elif lock:
            from SIERRA_HEALTHCARE.app.modules.invoices.booking_locks import lock_booking_sources
            lock_booking_sources((('booking', identity),))
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import _booking_header
        header, bookings = _booking_header(user, identity, lock=lock)
        if request is not None and not db.session.scalar(select(DeliveryRequest.id).where(
                DeliveryRequest.id == request.id, _request_access_predicate(user))):
            raise PermissionError('The booked Delivery Request is outside your authorized scope.')
        asn_stmt = select(ASNBooking).where(ASNBooking.id == identity)
        if lock:
            asn_stmt = asn_stmt.with_for_update().execution_options(populate_existing=True)
        asn = db.session.scalar(asn_stmt)
        pending = [b for b in bookings if b.status == 'AWAITING_DELIVERY' and (request is None or
            int(b.source_workflow_cycle) == int(request.workflow_cycle))]
        offer = request.offer if request else None
        deadline = offer.confirmed_delivery_to if offer else max((b.delivery_date for b in pending if b.delivery_date), default=None)
        active = bool(pending) and (asn is None or asn.status == 'Approved') and (
            request is None or request.status == 'ACCEPTED') and (deadline is None or deadline >= business_today())
        context = {'kind': kind, 'id': identity, 'header': header, 'bookings': bookings, 'request': request,
                   'offer': offer, 'asn': asn, 'active': active, 'deadline': deadline}
    else:
        if lock:
            from SIERRA_HEALTHCARE.app.modules.delivery_requests.schedule_lifecycle import locked_request
            request, _, _ = locked_request(identity)
        else:
            request = db.session.scalar(select(DeliveryRequest).where(DeliveryRequest.id == identity,
                DeliveryRequest.request_type == 'PRIVATE', _request_access_predicate(user)))
        if request is None or not request.is_private or not db.session.scalar(select(DeliveryRequest.id).where(
                DeliveryRequest.id == identity, _request_access_predicate(user))):
            raise PermissionError('The Private / Cash booking is outside your authorized scope.')
        offer = request.offer
        deadline = offer.confirmed_delivery_to if offer else None
        active = bool(offer and offer.status == 'ACCEPTED' and offer.requires_delivery_confirmation
            and request.status == 'ACCEPTED' and int(offer.workflow_cycle) == int(request.workflow_cycle)
            and deadline and deadline >= business_today())
        context = {'kind': kind, 'id': identity, 'header': None, 'bookings': [], 'request': request,
                   'offer': offer, 'asn': None, 'active': active, 'deadline': deadline}
    if not active and not allow_closed:
        raise HoldingError('This booking is no longer active with outstanding stock. Expired, cancelled and completed bookings cannot be staged.')
    return context


def _context_payload(user, context, refs=None):
    kind, identity = context['kind'], context['id']
    header, request, asn, offer = (context[key] for key in ('header', 'request', 'asn', 'offer'))
    bookings = context['bookings']
    if refs is None:
        refs = invoice_reference_summaries(user, header_ids=[identity] if kind == 'BOOKING' else [],
            request_ids=[identity] if kind == 'REQUEST' else [])
    summary = refs['headers' if kind == 'BOOKING' else 'requests'].get(identity, {})
    request_ref = request.request_ref if request else ''
    asn_number = asn.asn_number if asn else ''
    booking_ref = header.booking_ref if header else offer.offer_ref if offer else request_ref
    return {'kind': kind, 'id': str(identity), 'source_kind': kind, 'source_id': str(identity),
        'reference': asn_number or request_ref or booking_ref, 'asn_number': asn_number,
        'request_reference': request_ref, 'booking_reference': booking_ref,
        'po_number': ', '.join(dict.fromkeys(b.operations_entry.order.external_po_number for b in bookings)),
        'customer': (request.hospital_name or request.delivery_location if request else None) or
            ', '.join(dict.fromkeys((b.operations_entry.facility_name or b.operations_entry.hospital or
                b.operations_entry.delivery_location or '') for b in bookings)),
        'scheduled_date': format_business_date(context['deadline']), 'booking_active': bool(context['active']),
        'reservation_released': bool(context.get('reservation_released', False)),
        'booking_status': context.get('booking_status') or ('Active' if context['active'] else
            (request.status.replace('_', ' ').title() if request else asn.status if asn else 'Closed')),
        'booking_line_ids': [str(b.id) for b in bookings],
        **summary, 'invoice_number': summary.get('invoice_number', 'Pending Invoicing'),
        'transfer_url': url_for('customer_delivery.prepare', **({'booking_header_id': identity} if kind == 'BOOKING' else {'request_id': identity}))}


def booking_stock(user, source_kind, source_id, warehouse_id=None, q='', page=1):
    _read_authorized(user)
    kind, identity = _source(source_kind, source_id)
    context = _source_context(user, kind, identity)
    unfiltered = _stock_statement(user, kind, identity=identity).subquery('holding_booking_stock_scope')
    warehouse_ids = list(db.session.scalars(select(unfiltered.c.warehouse_id).distinct()))
    warehouses = list(db.session.scalars(select(Warehouse).where(Warehouse.id.in_(warehouse_ids),
        Warehouse.is_active.is_(True)).order_by(Warehouse.warehouse_code, Warehouse.id)))
    locations = list(db.session.scalars(select(Location).where(Location.warehouse_id.in_(warehouse_ids),
        Location.location_kind == LOCATION_KIND_HOLDING, Location.is_active.is_(True), Location.is_system.is_(True))
        .options(joinedload(Location.warehouse)).order_by(Location.warehouse_id, Location.location_ref, Location.id)))
    rows = _stock_statement(user, kind, identity=identity, warehouse_id=warehouse_id or None).subquery('holding_booking_stock')
    stmt = select(rows)
    condition = _search_clause(rows, q, user, invoices=False)
    if condition is not None:
        stmt = stmt.where(condition)
    total = int(db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    page = min(_page(page), max(1, ceil(total / PAGE_SIZE)))
    result = list(db.session.execute(stmt.order_by(rows.c.item_name, rows.c.receipt_id, rows.c.allocation_line_id)
        .offset((page - 1) * PAGE_SIZE).limit(PAGE_SIZE)).mappings())
    source_locations = {row.id: row for row in db.session.scalars(select(Location)
        .where(Location.id.in_([r['location_id'] for r in result])).options(joinedload(Location.warehouse)))}
    output = []
    for row in result:
        out = dict(row)
        for key in ('source_id', 'allocation_line_id', 'booking_line_id', 'offer_line_id', 'allocation_parent_id',
                    'allocation_id', 'receipt_id', 'location_id', 'item_id', 'warehouse_id'):
            out[key] = str(out[key]) if out[key] is not None else None
        out['key'] = ('BOOKING' if kind == 'BOOKING' else 'OFFER') + ':' + out['allocation_line_id']
        out['allocated_qty'] = str(out['allocated_qty'])
        out['location'] = location_display_name(source_locations[int(row['location_id'])])
        out['current_location'] = out['location']
        for key in ('mfg_date', 'exp_date', 'scheduled_date'):
            out[key] = format_business_date(row[key])
        output.append(out)
    return {'ok': True, 'booking': _context_payload(user, context), 'rows': output,
        'warehouses': [{'id': str(w.id), 'label': w.warehouse_code} for w in warehouses],
        'holding_locations': [{'id': str(l.id), 'label': location_display_name(l),
            'warehouse_id': str(l.warehouse_id)} for l in locations],
        'page': page, 'pages': max(1, ceil(total / PAGE_SIZE)), 'total': total, 'per_page': PAGE_SIZE,
        'pagination': {'page': page, 'pages': max(1, ceil(total / PAGE_SIZE)), 'total': total, 'per_page': PAGE_SIZE}}


def _owner_rows(context, *, child_ids=None, source_ids=None, holding_lines=None, lock=False, active_only=True):
    if context['kind'] == 'BOOKING':
        stmt = (select(BookingAllocation).join(OperationsBatchAllocation,
            OperationsBatchAllocation.id == BookingAllocation.allocation_id)
            .where(OperationsBatchAllocation.operations_booking_id.in_([b.id for b in context['bookings']])))
        if active_only:
            stmt = stmt.where(OperationsBatchAllocation.status == 'ACTIVE')
        if holding_lines is not None:
            stmt = stmt.where(OperationsBatchAllocation.operations_booking_id.in_([l.operations_booking_id for l in holding_lines]))
        model = BookingAllocation
    else:
        stmt = (select(OfferAllocation).join(DeliveryRequestOfferLine,
            DeliveryRequestOfferLine.id == OfferAllocation.offer_line_id)
            .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
            .where(DeliveryRequestOffer.delivery_request_id == context['id']))
        if active_only:
            stmt = stmt.where(DeliveryRequestOffer.status == 'ACCEPTED',
                DeliveryRequestOffer.workflow_cycle == context['request'].workflow_cycle,
                OfferAllocation.inventory_removal_run_id.is_(None))
        if holding_lines is not None:
            stmt = stmt.where(OfferAllocation.offer_line_id.in_([l.delivery_request_offer_line_id for l in holding_lines]))
        model = OfferAllocation
    if child_ids is not None:
        stmt = stmt.where(model.id.in_(child_ids))
    if source_ids is not None:
        stmt = stmt.where(model.inventory_allocation_id.in_(source_ids))
    stmt = stmt.order_by(model.id).execution_options(populate_existing=True)
    if lock:
        stmt = stmt.with_for_update(of=model)
    return list(db.session.scalars(stmt))


def _move_owner(row, destination, quantity):
    """Move unissued allocation only; retain every original child identity."""
    if quantity <= 0 or quantity > _remaining(row):
        raise HoldingError('Move Quantity exceeds this booking allocation\'s current outstanding quantity.')
    model = type(row)
    if isinstance(row, BookingAllocation):
        owner = {'allocation_id': row.allocation_id}
    else:
        owner = {'offer_line_id': row.offer_line_id}
    target = db.session.scalar(select(model).where(*(getattr(model, k) == v for k, v in owner.items()),
        model.inventory_allocation_id == destination.id).with_for_update().execution_options(populate_existing=True))
    if target is row:
        raise HoldingError('The selected stock is already at this destination.')
    before = {'allocation_line_id': int(row.id), 'inventory_allocation_id': int(row.inventory_allocation_id),
        'location_id': int(row.location_id), 'allocated_qty': int(row.allocated_qty), 'issued_qty': int(row.issued_qty)}
    row.allocated_qty = int(row.allocated_qty) - quantity
    if target is None:
        target = model(**owner, inventory_receipt_id=destination.receipt_id,
            inventory_allocation_id=destination.id, location_id=destination.location_id,
            allocated_qty=quantity, issued_qty=0)
        db.session.add(target)
    else:
        if target.inventory_receipt_id != destination.receipt_id or target.location_id != destination.location_id:
            raise HoldingError('The destination allocation has inconsistent batch/location lineage.')
        target.allocated_qty = int(target.allocated_qty) + quantity
    db.session.flush()
    return target, {'previous': before, 'current': {'allocation_line_id': int(target.id),
        'inventory_allocation_id': int(target.inventory_allocation_id), 'location_id': int(target.location_id),
        'allocated_qty': int(target.allocated_qty), 'issued_qty': int(target.issued_qty)}, 'moved_qty': quantity}


def _stock_balances(ids):
    balances = inventory_location_balance_subquery('holding_booked_move_balance')
    return {int(row.allocation_id): row for row in db.session.execute(select(balances)
        .where(balances.c.allocation_id.in_(ids)))}


def _assert_position_committed(source, qty, balances, *, allow_expired=False):
    ensure_receipt_eligible(source.receipt, source.location, allow_expired=allow_expired, error_type=HoldingError)
    balance = balances.get(int(source.id))
    if balance is None or int(balance.raw_remaining_qty or 0) < qty:
        raise HoldingError('The selected physical batch/location no longer contains the proposed quantity.')
    if int(balance.raw_remaining_qty or 0) < int(balance.allocated_qty or 0) + int(balance.warehouse_held_qty or 0):
        raise HoldingError('Physical stock is below its existing commitments. Resolve the allocation discrepancy first.')


def create_booked_holding(*, actor_id, source_kind, source_id, warehouse_id, holding_location_id,
        remarks, lines, idempotency_key, commit=True):
    try:
        actor = _authorize(actor_id, 'CREATE')
        user = db.session.get(User, actor)
        kind, identity = _source(source_kind, source_id)
        wid, lid = whole(warehouse_id, 'Warehouse'), whole(holding_location_id, 'Holding Area')
        reason = required_text(remarks, 'Remarks')
        if not isinstance(lines, list) or not 1 <= len(lines) <= 500:
            raise HoldingError('Select between 1 and 500 allocated booking stock rows.')
        canonical, seen = [], set()
        prefix = 'BOOKING' if kind == 'BOOKING' else 'OFFER'
        for raw in lines:
            child = whole(raw.get('allocation_line_id'), 'Booking allocation line')
            key = str(raw.get('key') or f'{prefix}:{child}')
            if key != f'{prefix}:{child}' or child in seen:
                raise HoldingError('Each exact booking allocation may be selected only once.')
            seen.add(child)
            canonical.append({'allocation_line_id': child, 'allocation_id': whole(raw.get('allocation_id'), 'Stock position'),
                'quantity': whole(raw.get('quantity'), 'Move Quantity')})
        canonical.sort(key=lambda row: row['allocation_line_id'])
        token, digest, previous = _request(actor, idempotency_key, 'CREATE', {'source_kind': kind, 'source_id': identity,
            'warehouse_id': wid, 'holding_location_id': lid, 'reason': reason, 'lines': canonical})
        if previous:
            return _finish(previous, commit, replay=True)
        context = _source_context(user, kind, identity, lock=True)
        selected = _owner_rows(context, child_ids=seen)
        if {r.id for r in selected} != seen:
            raise HoldingError('A selected stock row does not belong to this active booking.')
        _, inventory = lock_inventory_receipts(r.inventory_receipt_id for r in selected)
        selected = _owner_rows(context, child_ids=seen, lock=True)
        by_id = {r.id: r for r in selected}
        eligibility = _stock_statement(user, kind, identity=identity, warehouse_id=wid)
        eligibility = eligibility.where((BookingAllocation.id if kind == 'BOOKING' else OfferAllocation.id).in_(seen))
        eligible = {int(r.allocation_line_id) for r in db.session.execute(eligibility)}
        if not seen.issubset(eligible):
            raise HoldingError('Selected stock is no longer an eligible active booking allocation.')
        destination = db.session.scalar(select(Location).where(Location.id == lid)
            .options(joinedload(Location.warehouse)).with_for_update(of=Location))
        if not destination or destination.location_kind != LOCATION_KIND_HOLDING or not destination.is_active \
                or destination.warehouse_id != wid or not destination.warehouse.is_active or not destination.is_system:
            raise HoldingError('Select an existing active Holding Area in the selected Warehouse.')
        balances = _stock_balances([r['allocation_id'] for r in canonical])
        for spec in canonical:
            row = by_id[spec['allocation_line_id']]
            source = inventory.get(spec['allocation_id'])
            if source is None or row.inventory_allocation_id != source.id or row.location_id != source.location_id:
                raise HoldingError('The allocated stock location changed. Reload the booking stock before confirming.')
            if source.location.warehouse_id != wid:
                raise HoldingError('Every selected stock position must belong to the selected Warehouse.')
            if source.location.location_kind == LOCATION_KIND_HOLDING:
                raise HoldingError('This stock is already staged. Return it through its existing Holding before moving it to another Holding Area.')
            validate_return_location(source.location, wid)
            _assert_position_committed(source, spec['quantity'], balances)
            if spec['quantity'] > _remaining(row):
                raise HoldingError('Move Quantity exceeds this booking allocation\'s current outstanding quantity.')
        payload = _context_payload(user, context)
        holding = Holding(holding_ref=next_serial_reference('WHH'), warehouse_id=wid,
            held_for=(payload['customer'] or payload['reference'])[:255], remarks=reason,
            reservation_mode='BOOKED', status='ACTIVE', created_by=actor)
        db.session.add(holding); db.session.flush()
        db.session.add(Origin(holding_id=holding.id, source_kind=kind,
            booking_header_id=identity if kind == 'BOOKING' else None,
            delivery_request_id=identity if kind == 'REQUEST' else None))
        changes = []
        for spec in canonical:
            owner = by_id[spec['allocation_line_id']]
            source = inventory[spec['allocation_id']]
            booking_id = owner.allocation.operations_booking_id if isinstance(owner, BookingAllocation) else None
            offer_line_id = owner.offer_line_id if isinstance(owner, OfferAllocation) else None
            line = Line(holding_id=holding.id, item_id=source.receipt.item_id,
                inventory_receipt_id=source.receipt_id, original_allocation_id=source.id,
                original_location_id=source.location_id, operations_booking_id=booking_id,
                delivery_request_offer_line_id=offer_line_id, held_qty=spec['quantity'], transferred_qty=0)
            db.session.add(line); db.session.flush()
            metadata = {'movement_type': 'BOOKED_WAREHOUSE_HOLDING', 'holding_id': holding.id,
                'holding_ref': holding.holding_ref, 'holding_line_id': line.id,
                'booking_header_id': identity if kind == 'BOOKING' else None,
                'delivery_request_id': context['request'].id if context['request'] else None,
                'booking_line_id': booking_id, 'offer_line_id': offer_line_id,
                'item_id': source.receipt.item_id, 'inventory_receipt_id': source.receipt_id,
                'batch_number': source.receipt.batch,
                'allocation_line_id': owner.id, 'original_allocation_id': source.id,
                'original_location_id': source.location_id, 'holding_area_location_id': lid}
            target, activity = post_internal_movement(source=source, destination=destination,
                quantity=spec['quantity'], actor_id=actor, reason=reason, metadata=metadata)
            _, change = _move_owner(owner, target, spec['quantity'])
            position = Position(holding_line_id=line.id, inventory_receipt_id=source.receipt_id,
                inventory_allocation_id=target.id, location_id=target.location_id,
                allocated_qty=spec['quantity'], physical_moved_at=utcnow(),
                movement_activity_id=activity.id, return_location_id=source.location_id)
            db.session.add(position); db.session.flush()
            changes.append({**metadata, **change, 'holding_position_id': position.id,
                'movement_activity_id': activity.id, 'destination_allocation_id': target.id,
                'quantity': spec['quantity']})
        db.session.flush()
        _validate_reconciliation(holding.id)
        action = _new_action(holding, actor, 'CREATE', token, digest, reason)
        _audit(holding, action, changes)
        return _finish(action, commit)
    except Exception:
        db.session.rollback()
        raise


def _origin(holding_id):
    origin = db.session.get(Origin, whole(holding_id, 'Holding'))
    if origin is None:
        raise HoldingError('This Holding is not an existing booked-stock staging record.')
    return origin


def return_booked_holding(*, actor_id, holding_id, lines, reason, idempotency_key, commit=True):
    try:
        actor = _authorize(actor_id, 'RELEASE', holding_id=holding_id)
        user = db.session.get(User, actor)
        hid = whole(holding_id, 'Holding')
        reason = required_text(reason, 'Return to Storage reason')
        if not isinstance(lines, list) or not 1 <= len(lines) <= 1000:
            raise HoldingError('Select staged stock to return to normal storage.')
        canonical, seen = [], set()
        for raw in lines:
            quantity = whole(raw.get('quantity'), 'Return Quantity', allow_zero=True)
            if not quantity:
                continue
            pid = whole(raw.get('position_id'), 'Holding position')
            if pid in seen:
                raise HoldingError('Select each Holding position only once.')
            seen.add(pid)
            canonical.append({'position_id': pid, 'quantity': quantity,
                'return_location_id': whole(raw.get('return_location_id'), 'Return Location') if raw.get('return_location_id') else None})
        if not canonical:
            raise HoldingError('Enter a positive Return Quantity.')
        canonical.sort(key=lambda r: r['position_id'])
        token, digest, previous = _request(actor, idempotency_key, 'RELEASE',
            {'holding_id': hid, 'reason': reason, 'lines': canonical, 'booked_staging': True})
        if previous:
            return _finish(previous, commit, replay=True)
        origin = _origin(hid)
        context = _source_context(user, origin.source_kind,
            origin.booking_header_id or origin.delivery_request_id, lock=True, allow_closed=True)
        preliminary = list(db.session.scalars(select(Position).join(Line, Line.id == Position.holding_line_id)
            .where(Line.holding_id == hid, Position.id.in_(seen))))
        if {p.id for p in preliminary} != seen:
            raise HoldingError('A selected position does not belong to this Holding.')
        _, inventory = lock_inventory_receipts(p.inventory_receipt_id for p in preliminary)
        holding = db.session.scalar(select(Holding).where(Holding.id == hid, Holding.reservation_mode == 'BOOKED')
            .with_for_update().execution_options(populate_existing=True))
        held_lines = list(db.session.scalars(select(Line).where(Line.holding_id == hid).order_by(Line.id)
            .with_for_update().execution_options(populate_existing=True)))
        by_line = {l.id: l for l in held_lines}
        positions = list(db.session.scalars(select(Position).where(Position.id.in_(seen)).order_by(Position.id)
            .with_for_update().execution_options(populate_existing=True)))
        by_position = {p.id: p for p in positions}
        if not holding or holding.status not in ACTIVE_STATUSES:
            raise HoldingError('This Holding has no remaining staged stock.')
        owner_rows = _owner_rows(context, source_ids=[p.inventory_allocation_id for p in positions],
            holding_lines=held_lines, lock=True)
        owners = defaultdict(list)
        for row in owner_rows:
            owner_id = row.allocation.operations_booking_id if isinstance(row, BookingAllocation) else row.offer_line_id
            owners[(int(owner_id), int(row.inventory_allocation_id))].append(row)
        all_destination_ids = {s['return_location_id'] or by_position[s['position_id']].return_location_id for s in canonical}
        destinations = {l.id: l for l in db.session.scalars(select(Location).where(Location.id.in_(all_destination_ids))
            .options(joinedload(Location.warehouse)).order_by(Location.id).with_for_update(of=Location))}
        balances = _stock_balances([p.inventory_allocation_id for p in positions])
        for spec in canonical:
            position = by_position[spec['position_id']]
            if spec['quantity'] > int(position.allocated_qty):
                raise HoldingError('Return Quantity exceeds the current staged balance.')
            destination = destinations.get(spec['return_location_id'] or position.return_location_id)
            if destination is None:
                raise HoldingError('Select an existing return location.')
            validate_return_location(destination, holding.warehouse_id)
            source = inventory[position.inventory_allocation_id]
            if source.location_id != position.location_id or source.location.location_kind != LOCATION_KIND_HOLDING:
                raise HoldingError('The current Holding location changed. Reload its details.')
            # Returning released/expired stock is a real authorized relocation,
            # not a new delivery allocation. Keep expired stock unavailable.
            _assert_position_committed(source, spec['quantity'], balances, allow_expired=True)
            line = by_line[position.holding_line_id]
            owner_id = line.operations_booking_id or line.delivery_request_offer_line_id
            live = owners.get((int(owner_id), int(position.inventory_allocation_id)), [])
            if live and sum(_remaining(r) for r in live) < spec['quantity']:
                raise HoldingError('The active booking allocation no longer covers this staged quantity.')
        action = _new_action(holding, actor, 'RELEASE', token, digest, reason)
        changes = []
        for spec in canonical:
            position = by_position[spec['position_id']]
            line = by_line[position.holding_line_id]
            owner_id = line.operations_booking_id or line.delivery_request_offer_line_id
            source = inventory[position.inventory_allocation_id]
            destination = destinations[spec['return_location_id'] or position.return_location_id]
            before = int(position.allocated_qty)
            target, activity = post_internal_movement(source=source, destination=destination,
                quantity=spec['quantity'], actor_id=actor, reason=reason,
                metadata={'movement_type': 'BOOKED_HOLDING_RETURN', 'holding_id': hid,
                    'holding_line_id': line.id, 'holding_position_id': position.id,
                    'booking_line_id': line.operations_booking_id, 'offer_line_id': line.delivery_request_offer_line_id,
                    'reservation_active': bool(owners.get((int(owner_id), int(source.id))))})
            to_move = spec['quantity']; moved_owners = []
            for owner in owners.get((int(owner_id), int(source.id)), []):
                quantity = min(to_move, _remaining(owner))
                if quantity:
                    _, moved = _move_owner(owner, target, quantity)
                    moved_owners.append(moved); to_move -= quantity
            position.allocated_qty = before - spec['quantity']
            db.session.add(ActionLine(action_id=action.id, holding_line_id=line.id,
                holding_position_id=position.id, inventory_receipt_id=position.inventory_receipt_id,
                inventory_allocation_id=source.id, location_id=source.location_id,
                quantity=spec['quantity'], held_before_qty=before, held_after_qty=position.allocated_qty,
                movement_activity_id=activity.id, destination_allocation_id=target.id,
                destination_location_id=target.location_id))
            changes.append({'holding_line_id': line.id, 'holding_position_id': position.id,
                'booking_line_id': line.operations_booking_id, 'offer_line_id': line.delivery_request_offer_line_id,
                'source_allocation_id': source.id, 'destination_allocation_id': target.id,
                'destination_location_id': target.location_id, 'quantity': spec['quantity'],
                'movement_activity_id': activity.id, 'allocation_changes': moved_owners,
                'reservation_recreated': False})
        db.session.flush()
        _validate_reconciliation(hid)
        _audit(holding, action, changes)
        return _finish(action, commit)
    except Exception:
        db.session.rollback()
        raise


def consume_staged_transfer(user, transfer, *, booking_ids=(), offer_line_ids=(), owner_quantities=None):
    """Consume staging evidence after the one authoritative physical Transfer Out.

    The caller holds booking and inventory locks and has incremented issued_qty.
    Never calls a physical movement, stock reservation or financial service.
    """
    bids, oids = {int(i) for i in booking_ids}, {int(i) for i in offer_line_ids}
    if db.session.scalar(select(Action.id).join(Holding, Holding.id == Action.holding_id)
            .where(Action.transfer_out_id == transfer.id, Action.kind == 'TRANSFER',
                Holding.reservation_mode == 'BOOKED').limit(1)):
        return []
    transfer_lines = list(db.session.scalars(select(TransferOutLine).where(TransferOutLine.transfer_out_id == transfer.id)
        .order_by(TransferOutLine.id)))
    bids.update(int(l.operations_booking_id) for l in transfer_lines if l.operations_booking_id)
    if not bids and not oids:
        return []
    sources = {int(l.inventory_receipt_location_id) for l in transfer_lines}
    owner_filter = or_(Line.operations_booking_id.in_(bids), Line.delivery_request_offer_line_id.in_(oids))
    candidates = list(db.session.scalars(select(Position).join(Line, Line.id == Position.holding_line_id)
        .join(Holding, Holding.id == Line.holding_id).where(Holding.reservation_mode == 'BOOKED',
            Holding.status.in_(ACTIVE_STATUSES), Position.allocated_qty > 0,
            Position.physical_moved_at <= transfer.confirmed_at,
            Position.inventory_allocation_id.in_(sources), owner_filter).order_by(Line.holding_id, Position.id)
        .with_for_update(of=Position).execution_options(populate_existing=True)))
    if not candidates:
        return []
    owner_limits = defaultdict(int)
    for spec in owner_quantities or []:
        kind = 'BOOKING' if spec.get('booking_id') or spec.get('operations_booking_id') else 'OFFER'
        identity = spec.get('booking_id') or spec.get('operations_booking_id') or spec.get('offer_line_id')
        owner_limits[(kind, int(identity), int(spec['allocation_id']))] += int(spec['quantity'])
    lines = {row.id: row for row in db.session.scalars(select(Line).where(Line.id.in_([p.holding_line_id for p in candidates]))
        .order_by(Line.id).with_for_update().execution_options(populate_existing=True))}
    holdings = {row.id: row for row in db.session.scalars(select(Holding).where(Holding.id.in_([l.holding_id for l in lines.values()]))
        .order_by(Holding.id).with_for_update().execution_options(populate_existing=True))}
    actions, changes, consumed = {}, defaultdict(list), []
    for transfer_line in transfer_lines:
        quantity = int(transfer_line.quantity)
        applicable = [p for p in candidates if p.inventory_allocation_id == transfer_line.inventory_receipt_location_id
            and (not transfer_line.operations_booking_id or lines[p.holding_line_id].operations_booking_id == transfer_line.operations_booking_id)]
        possible_owners = {lines[p.holding_line_id].delivery_request_offer_line_id for p in applicable
            if lines[p.holding_line_id].delivery_request_offer_line_id is not None}
        if len(possible_owners) > 1 and not owner_quantities:
            raise HoldingError('Exact Private booking allocation ownership is required to consume staged stock.')
        for position in applicable:
            if quantity <= 0:
                break
            line = lines[position.holding_line_id]
            prior = db.session.scalar(select(TransferLink).where(TransferLink.holding_line_id == line.id,
                TransferLink.transfer_out_line_id == transfer_line.id))
            if prior:
                quantity -= int(prior.quantity)
                continue
            owner_key = ('BOOKING' if line.operations_booking_id else 'OFFER',
                int(line.operations_booking_id or line.delivery_request_offer_line_id), int(position.inventory_allocation_id))
            limit = owner_limits.get(owner_key, 0) if owner_quantities is not None else quantity
            amount = min(quantity, int(position.allocated_qty), limit)
            if not amount:
                continue
            holding = holdings[line.holding_id]
            if holding.id not in actions:
                token = str(uuid5(NAMESPACE_URL, f'apex-booked-staging:{holding.id}:transfer:{transfer.id}'))
                token, digest, old = _request(int(user.id), token, 'TRANSFER', {'holding_id': holding.id, 'transfer_out_id': transfer.id})
                if old:
                    raise HoldingError('This Transfer Out staging consumption has already been recorded.')
                actions[holding.id] = _new_action(holding, int(user.id), 'TRANSFER', token, digest,
                    f'Physical Transfer Out {transfer.transfer_ref} consumed booked Holding stock.', transfer.id)
            action = actions[holding.id]
            before = int(position.allocated_qty)
            position.allocated_qty = before - amount
            line.transferred_qty = int(line.transferred_qty) + amount
            db.session.add(TransferLink(holding_line_id=line.id, transfer_out_id=transfer.id,
                transfer_out_line_id=transfer_line.id, inventory_allocation_id=position.inventory_allocation_id,
                quantity=amount))
            db.session.add(ActionLine(action_id=action.id, holding_line_id=line.id, holding_position_id=position.id,
                inventory_receipt_id=position.inventory_receipt_id, inventory_allocation_id=position.inventory_allocation_id,
                location_id=position.location_id, quantity=amount, held_before_qty=before,
                held_after_qty=position.allocated_qty))
            changes[holding.id].append({'holding_line_id': line.id, 'holding_position_id': position.id,
                'booking_line_id': line.operations_booking_id, 'offer_line_id': line.delivery_request_offer_line_id,
                'inventory_allocation_id': position.inventory_allocation_id, 'location_id': position.location_id,
                'quantity': amount, 'transfer_out_id': transfer.id, 'transfer_out_line_id': transfer_line.id})
            quantity -= amount
            if owner_quantities is not None:
                owner_limits[owner_key] -= amount
            consumed.append({'holding_id': str(holding.id), 'holding_line_id': str(line.id), 'quantity': amount})
    db.session.flush()
    for hid, action in actions.items():
        remaining = int(db.session.scalar(select(func.sum(Position.allocated_qty)).join(Line, Line.id == Position.holding_line_id)
            .where(Line.holding_id == hid)) or 0)
        holdings[hid].status = 'PARTIALLY TRANSFERRED' if remaining else 'TRANSFERRED OUT'
        _validate_reconciliation(hid)
        _audit(holdings[hid], action, changes[hid])
    db.session.flush()
    return consumed


def holding_context_by_ids(user, ids):
    """Bounded page enrichment from the same canonical booking and invoice IDs."""
    _read_authorized(user)
    identities = sorted({whole(i, 'Holding') for i in ids})
    if not identities:
        return {}
    if len(identities) > 1000:
        raise HoldingError('Read at most 1,000 Holding references at a time.')
    origins = list(db.session.scalars(select(Origin).where(Origin.holding_id.in_(identities))))
    refs = invoice_reference_summaries(user,
        header_ids=[o.booking_header_id for o in origins if o.booking_header_id],
        request_ids=[o.delivery_request_id for o in origins if o.delivery_request_id])
    locations = defaultdict(list)
    booking_owners, offer_owners = defaultdict(list), defaultdict(list)
    for hid, bid, status in db.session.execute(select(Line.holding_id, OperationsBooking.id, OperationsBooking.status)
            .join(OperationsBooking, OperationsBooking.id == Line.operations_booking_id)
            .where(Line.holding_id.in_(identities)).distinct()):
        booking_owners[int(hid)].append((int(bid), status))
    for hid, status, cycle in db.session.execute(select(Line.holding_id,
            DeliveryRequestOffer.status, DeliveryRequestOffer.workflow_cycle)
            .join(DeliveryRequestOfferLine, DeliveryRequestOfferLine.id == Line.delivery_request_offer_line_id)
            .join(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
            .where(Line.holding_id.in_(identities)).distinct()):
        offer_owners[int(hid)].append((status, int(cycle)))
    physically_remaining = set(db.session.scalars(select(Line.holding_id).join(Position,
        Position.holding_line_id == Line.id).where(Line.holding_id.in_(identities), Position.allocated_qty > 0).distinct()))
    for hid, location in db.session.execute(select(Line.holding_id, Location)
            .join(Position, Position.location_id == Location.id).join(Line, Line.id == Position.holding_line_id)
            .where(Line.holding_id.in_(identities)).distinct().options(joinedload(Location.warehouse))):
        locations[int(hid)].append({'id': str(location.id), 'label': location_display_name(location),
                                   'warehouse_id': str(location.warehouse_id)})
    output, source_contexts = {}, {}
    for origin in origins:
        try:
            key = (origin.source_kind, origin.booking_header_id or origin.delivery_request_id)
            if key not in source_contexts:
                source_contexts[key] = _source_context(user, *key, allow_closed=True)
            context = dict(source_contexts[key])
        except PermissionError:
            # Viewing historical Holding stock does not grant access to the
            # source's customer/pricing scope or make the whole page unusable.
            output[int(origin.holding_id)] = {'reservation_mode': 'BOOKED', 'booking_active': False,
                'reservation_released': False, 'booking_status': 'Restricted', 'transfer_url': None,
                'warning': 'Booking details require access to its customer and item scope.',
                'holding_locations': locations[origin.holding_id],
                'holding_areas': ', '.join(dict.fromkeys(l['label'] for l in locations[origin.holding_id]))}
            continue
        active = context['active']
        released = False
        if origin.source_kind == 'REQUEST':
            owner_states = offer_owners[origin.holding_id]
            active = active and all(state == 'ACCEPTED' and cycle == context['request'].workflow_cycle for state, cycle in owner_states)
            released = any(state in {'EXPIRED', 'CANCELLED', 'REJECTED'} for state, _ in owner_states)
        elif context['bookings']:
            active = active and any(status == 'AWAITING_DELIVERY' for _, status in booking_owners[origin.holding_id])
            released = any(status == 'CANCELLED' for _, status in booking_owners[origin.holding_id])
        context['active'] = active
        context['reservation_released'] = released
        context['booking_status'] = 'Cancelled · reservation released' if released else 'Active' if active else 'Closed'
        result = _context_payload(user, context, refs)
        result.update(holding_locations=locations[origin.holding_id],
            holding_areas=', '.join(dict.fromkeys(l['label'] for l in locations[origin.holding_id])),
            warning='This booking is cancelled or expired. Its outstanding reservation has been released; physically remaining stock stays in Holding Area until Return to Storage.'
                if released and origin.holding_id in physically_remaining else '',
            reservation_mode='BOOKED')
        if not active:
            result['transfer_url'] = None
        output[int(origin.holding_id)] = result
    return output


def holding_context(user, holding_id):
    return holding_context_by_ids(user, [holding_id]).get(whole(holding_id, 'Holding'))
