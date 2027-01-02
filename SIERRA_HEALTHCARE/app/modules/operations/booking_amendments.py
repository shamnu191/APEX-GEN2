"""Quantity amendments for ASN and PO Delivery Request bookings.

Only the canonical Booking holds stock or PO demand. A requester decision is
non-binding until the same live checks and locks succeed at acceptance.
"""
from hmac import compare_digest
import json

from sqlalchemy import select, or_, and_
from sqlalchemy.orm import joinedload, selectinload

from ...extensions import db
from ...core.audit import add_audit_event
from ...core.models import User
from ...core.security import module_permissions
from ...core.timezone import utcnow, business_today
from ...core.workflow_actions import authorize, action_digest, begin_action
from ...core.delivery_cost_access import item_cost_visibility_predicate
from ..asn_booking import editor, services as asn_service
from ..asn_booking.access import require_action
from ..asn_booking.models import ASNBooking
from ..customer_delivery.queries import booking_invoiced_subquery
from ..delivery_requests import offer_services, schedule_lifecycle
from ..delivery_requests.approval_services import (assert_warehouse_approved, full_request_scope_predicate,
    warehouse_approved_predicate)
from ..delivery_requests.models import (DeliveryRequest, DeliveryRequestLine,
    DeliveryRequestOfferAllocationLine, current_cycle_offer)
from ..delivery_requests.request_quantities import response_requested_quantity
from ..delivery_requests.quantity_eligibility import preparation_quantity_snapshots_by_line_ids
from ..delivery_requests.revisions import record_revision
from ..inventory.models import InventoryReceipt, InventoryReceiptLocation
from ..invoices.booking_locks import lock_booking_sources
from ..items.models import Item
from ..locations.models import Location
from ..operations_stock_holdings.queries import eligible_sources, source_order, serialize_source, lock_fefo_sources
from ..operations_stock_holdings.rules import validate_fefo
from . import booking_services as canonical
from .models import (OperationsBooking as Booking, OperationsBookingHeader as Header,
    OperationsBatchAllocation as Group, OperationsBatchAllocationLine as Position,
    OperationsOrderLine as Line, BookingQuantityReview as Review)
from .delivery_progress import remaining_allocation
from .sales_scope import operations_line_scope_predicate, can_access_operations_line
from .stock_lifecycle import lifecycle


def _positive(value, label):
    raw = str(value).strip()
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 19 or int(raw) > 9223372036854775807:
        raise ValueError(f'{label} must be a positive whole number.')
    return canonical._positive_int(raw, label)


def _normal(b):
    return (b.status == 'AWAITING_DELIVERY' and b.fulfillment_mode == 'NORMAL'
        and not b.replacement_group_id and not b.fulfillment_owner_booking_id
        and not b.replacement_item_id and int(b.actual_fulfillment_qty) == int(b.booked_qty)
        and b.booked_qty > b.delivered_coverage_qty)


def available_lines(user, bookings, *, asn=None, parent=None):
    """Bounded eligibility hints. Every write rechecks scope and lifecycle."""
    if not bookings or not user.is_active or user.access_status != 'ACTIVE' or user.must_change_password:
        return set()
    if asn:
        if (asn.status not in editor.OPEN or not module_permissions(user,'operations_asn').view
                or not module_permissions(user,'asn_create').edit):
            return set()
    elif not (parent and parent.is_po_delivery and parent.status == 'ACCEPTED'
            and module_permissions(user,'operations_booked_qty').edit
            and schedule_lifecycle.can_manage_schedule(user, parent)):
        return set()
    today = business_today()
    candidates = [b.id for b in bookings if _normal(b) and b.booking_header_id
                  and (not b.delivery_date or b.delivery_date >= today)]
    if not candidates:
        return set()
    from .closure import open_po_predicate
    stmt = (select(Booking.id).join(Line, Line.id == Booking.operations_entry_id)
        .join(Item, Item.id == Booking.item_id)
        .where(Booking.id.in_(candidates), Line.item_id == Booking.item_id,
               Line.is_active, open_po_predicate(), Item.is_active, item_cost_visibility_predicate(user)))
    if asn and not module_permissions(user,'asn_allocate').edit:
        stmt = stmt.where(~Booking.id.in_(select(Group.operations_booking_id).where(Group.status=='ACTIVE')))
    # Standalone ASNs use the ASN creator's scope. Linked lines must *also*
    # belong to a current approved PO request covered by the editor.
    stmt = stmt.join(Header, Header.id == Booking.booking_header_id)
    standalone = and_(Booking.source_delivery_request_line_id.is_(None),
                      Header.source_delivery_request_id.is_(None)) if asn else False
    eligible = standalone
    if any(b.source_delivery_request_line_id for b in bookings) and module_permissions(user,'operations_booked_qty').edit:
        valid = (select(DeliveryRequestLine.id)
            .join(DeliveryRequest, DeliveryRequest.id == DeliveryRequestLine.delivery_request_id)
            .where(DeliveryRequestLine.id == Booking.source_delivery_request_line_id,
                   DeliveryRequestLine.operations_entry_id == Booking.operations_entry_id,
                   DeliveryRequest.request_type == 'PO_DELIVERY', DeliveryRequest.status == 'ACCEPTED',
                   DeliveryRequest.workflow_cycle == Booking.source_workflow_cycle,
                   or_(Header.source_delivery_request_id.is_(None), Header.source_delivery_request_id == DeliveryRequest.id),
                   warehouse_approved_predicate(), full_request_scope_predicate(user))
            .correlate(Booking, Header))
        if parent:
            valid = valid.where(DeliveryRequest.id == parent.id)
        scope = operations_line_scope_predicate(user)
        eligible = or_(standalone, and_(valid.exists(), scope if scope is not None else True))
    stmt = stmt.where(eligible)
    return set(db.session.scalars(stmt))


def _graph(user, booking_id, lock):
    identity = db.session.execute(select(Booking.booking_header_id, DeliveryRequestLine.delivery_request_id,
        Booking.operations_entry_id).outerjoin(DeliveryRequestLine,
            DeliveryRequestLine.id == Booking.source_delivery_request_line_id)
        .where(Booking.id == booking_id)).first()
    if not identity or not identity.booking_header_id:
        raise PermissionError('This booking is unavailable.')
    hid, rid, entry_id = identity
    asn = db.session.get(ASNBooking, hid)
    if asn:
        require_action(user, 'create')
    if rid:
        authorize(user, 'operations_booked_qty', True)
    if not rid and not asn:
        raise PermissionError('Choose a current ASN or PO Delivery Request booking.')
    parent = offer = None
    if lock:
        locks = [('booking', hid)]
        if rid:
            locks.append(('request', rid))
        lock_booking_sources(locks)
        from ..delivery_requests.locking import lock_request_po_scope
        lock_request_po_scope([rid] if rid else [], extra_line_ids=db.session.scalars(
            select(Booking.operations_entry_id).where(Booking.booking_header_id == hid)))
        if rid:
            parent, offer, _ = schedule_lifecycle.locked_request(rid)
            if offer:
                offer = offer_services._lock_offer_graph(offer.id)
        db.session.execute(select(Header.id).where(Header.id==hid).with_for_update())
        if asn:
            asn = asn_service.get_header(user,hid,lock=True)
        db.session.execute(select(Booking.id).where(Booking.id == booking_id).with_for_update())
        groups = list(db.session.scalars(select(Group.id).where(Group.operations_booking_id == booking_id)
            .order_by(Group.id).with_for_update()))
        if groups:
            db.session.execute(select(Position.id).where(Position.allocation_id.in_(groups))
                               .order_by(Position.id).with_for_update())
    elif rid:
        parent = db.session.get(DeliveryRequest, rid)
        offer = current_cycle_offer(parent)
    stmt = (select(Booking).where(Booking.id == booking_id)
        .options(joinedload(Booking.operations_entry).joinedload(Line.order),
                 joinedload(Booking.operations_entry).joinedload(Line.item),
                 selectinload(Booking.batch_allocations).selectinload(Group.lines)
                    .joinedload(Position.location).joinedload(Location.warehouse),
                 selectinload(Booking.batch_allocations).selectinload(Group.lines)
                    .joinedload(Position.inventory_receipt).options(
                       joinedload(InventoryReceipt.item),joinedload(InventoryReceipt.flavour)))
        .execution_options(populate_existing=True))
    b = db.session.scalar(stmt)
    if not b or (b.booking_header_id,b.operations_entry_id) != (hid,entry_id):
        raise ValueError('The booking changed. Reopen the quantity dialog.')
    if b.id not in available_lines(user,[b],asn=asn,parent=parent):
        raise PermissionError('This line is closed, protected or outside your edit access.')
    line = b.operations_entry
    if asn:
        asn_service.validate_asn_line(line)
        lifecycle.guard_asn(asn)
    else:
        canonical.validate_booking_line(line)
        asn_service.guard_booking_action(b,user,'edit')
    lifecycle.guard_booking(b)
    if b.delivery_date and b.delivery_date < business_today():
        raise ValueError('The delivery date has passed. Use the schedule correction workflow first.')
    if db.session.scalar(select(Booking.id).where(Booking.fulfillment_owner_booking_id == b.id).limit(1)):
        raise ValueError('Shared replacement coverage must be revised together through the request.')
    response = None
    if rid:
        if (not parent or not parent.is_po_delivery or parent.status != 'ACCEPTED'
                or not schedule_lifecycle.can_manage_schedule(user, parent)
                or not can_access_operations_line(user, line)
                or b.source_workflow_cycle != parent.workflow_cycle
                or not offer or offer.status not in ('ACCEPTED','CONVERTED_TO_BOOKING')
                or offer.inventory_removal_run_id):
            raise PermissionError('The current approved PO request and its full scope are required.')
        assert_warehouse_approved(parent)
        lifecycle.guard_request(parent)
        response = next((v for v in offer.lines if v.delivery_request_line_id == b.source_delivery_request_line_id), None)
        if (not response or response.disposition != 'STOCK_PROPOSED'
                or response.replacement_group_id or response.fulfillment_owner_line_id
                or response.original_qty_consumed != b.booked_qty or response.actual_fulfillment_qty != b.booked_qty
                or response.actual_item_id != b.item_id or response.request_line.operations_entry_id != line.id):
            raise ValueError('The original request and its physical response must agree before editing.')
    if canonical.inventory_removal_reallocation_groups(b):
        raise ValueError('Reallocate stock removed by Inventory before editing quantities.')
    return b, asn, parent, offer, response


def _limits(b, asn, response):
    line = b.operations_entry
    snap = preparation_quantity_snapshots_by_line_ids([line.id])[line.id]
    invoice = booking_invoiced_subquery('correction_invoice', booking_ids=[b.id])
    pending = booking_invoiced_subquery('correction_pending', booking_ids=[b.id],pending=True)
    invoiced = int(db.session.scalar(select(invoice.c.invoiced_qty).where(invoice.c.booking_id == b.id)) or 0)
    protected = int(db.session.scalar(select(pending.c.invoiced_qty).where(pending.c.booking_id == b.id)) or 0)
    delivered = int(b.delivered_coverage_qty)
    issued = sum(s.issued_qty for g in b.batch_allocations for s in g.lines)
    if issued != delivered or sum(x.quantity for x in lifecycle.booking_lines([b])) != issued:
        raise ValueError('The issued positions and delivery history need reconciliation before editing.')
    # The old active contribution is net of issued and invoice-covered units.
    # The revised gross ceiling restores those protected units exactly once.
    net = max(0,b.booked_qty-delivered-protected)
    other = canonical.pending_celiac_by_entry([line.id]).get(line.id,0)
    ceiling = snap.bookable_qty - other + net + delivered + protected
    ceiling = min(ceiling, line.quantity-(line.on_hold or 0)-max(0,(line.booked or 0)-(b.booked_qty-delivered))+delivered)
    minimum = max(1,invoiced,delivered+protected,delivered+1)
    if asn and asn.status == 'New' and asn.batch_instructions:
        instructions = json.loads(asn.batch_instructions)
        minimum = max(minimum,sum(p['qty'] for p in instructions if p['line']==line.id))
    request_limit = None
    if response:
        request_limit = response_requested_quantity(response.request_line)
        ceiling = min(ceiling, request_limit)
        minimum = max(minimum, response.delivered_coverage_qty)
    result = dict(minimum=str(minimum),maximum=str(max(0,ceiling)),issued=str(issued),
                  invoiced=str(invoiced),request_limit=str(request_limit) if response else None)
    if asn:
        # Actual Sales PO remaining already deducts this booking. Only the
        # amendment ceiling above credits its own contribution back once.
        result['po_remaining'] = str(snap.canonical.remaining_qty)
    return result


def _asn_reservations(user, b, lock):
    """Validate every active group without searching for replacement stock.

    An ASN can have several incremental allocations. Preserve every source
    identity, including any historical issue from the same receipt position.
    """
    from .booking_services import require_source_access
    require_source_access(user,[b.id])
    active = b.active_batch_allocations
    if not active:
        return 0
    require_action(user, 'allocate')
    for group in active:
        if group.item_id != b.item_id or group.operations_entry_id != b.operations_entry_id:
            raise ValueError('Revise mixed or replacement stock through the original request.')
        if group.allocated_qty != sum(p.allocated_qty for p in group.lines):
            raise ValueError('The stock positions need reconciliation before editing.')
    positions = [p for group in active for p in group.lines if remaining_allocation(p)]
    if not positions:
        return 0
    if lock:
        # Only the held receipts can be affected. Take the canonical receipt
        # and position locks, in order, before reading the final identities.
        from ..inventory.internal_movements import lock_inventory_receipts
        receipts, sources = lock_inventory_receipts(p.inventory_receipt_id for p in positions)
    else:
        receipts = {p.inventory_receipt_id: p.inventory_receipt for p in positions}
        ids = {p.inventory_allocation_id for p in positions}
        sources = {row.id: row for row in db.session.scalars(select(InventoryReceiptLocation)
                   .where(InventoryReceiptLocation.id.in_(ids)))}
    allowed = getattr(user, 'warehouse_ids', None)
    for p in positions:
        src = sources.get(p.inventory_allocation_id)
        if (src is None or src.receipt_id != p.inventory_receipt_id or src.location_id != p.location_id
                or p.inventory_receipt_id not in receipts):
            raise ValueError('A reserved position changed. Review the exact receipt and location.')
        if allowed is not None and p.location.warehouse_id not in allowed:
            raise PermissionError('Your access must cover every currently reserved warehouse.')
    return sum(remaining_allocation(p) for p in positions)


def _stock(user, b, lock, extra):
    from .booking_services import require_source_access
    require_source_access(user,[b.id])
    active = [g for g in b.batch_allocations if g.status=='ACTIVE']
    if len(active)>1 or any(g.item_id!=b.item_id for g in active):
        raise ValueError('Revise mixed or replacement stock through the original request.')
    if not active:
        return [], None
    group=active[0]
    if group.allocated_qty != sum(s.allocated_qty for s in group.lines):
        raise ValueError('The stock positions need reconciliation before editing.')
    current = {s.inventory_allocation_id:s for s in group.lines if remaining_allocation(s)}
    if not current:
        return [],group
    if lock:
        ids=sorted(set(current)|set(extra))
        from ..operations_stock_holdings.queries import lock_matching_sources
        lock_matching_sources(None,[b.item_id],ids)
        db.session.execute(select(InventoryReceiptLocation.id).where(InventoryReceiptLocation.id.in_(ids))
                           .order_by(InventoryReceiptLocation.id).with_for_update())
    allowed = getattr(user,'warehouse_ids',None)
    from ..operations_stock_holdings.queries import matching_source_rows
    rows = {}
    source_rows = matching_source_rows(None,[b.item_id],exclude_booking_ids=(b.id,),actor=user,
                                       allocation_ids=ids if lock else None)
    for record in source_rows:
        aid = int(record['allocation_id'])
        if b.delivery_date and record['exp_date'] < b.delivery_date:
            continue
        old = remaining_allocation(current[aid]) if aid in current else 0
        stock = serialize_source(record)
        capacity = int(record['available_qty'])
        rows[aid] = dict(allocation_id=str(aid), inventory_id=str(record['inventory_id']),
            location_id=str(record['location_id']), warehouse_id=str(record['warehouse_id']),
            warehouse=record['warehouse_code'], location=stock['location'], batch=record['batch'],
            source_item_id=str(record['source_item_id']),item_code=record['item_code'],uom=stock['uom'],
            mfg=stock['mfg_date'], exp=stock['exp_date'],reserved=str(old),
            available=str(max(0,capacity-old)), capacity=str(capacity))
    for aid, p in current.items():
        if allowed is not None and p.location.warehouse_id not in allowed:
            raise PermissionError('Your access must cover every currently reserved warehouse.')
        if aid not in rows:
            rows[aid] = dict(allocation_id=str(aid), inventory_id=str(p.inventory_receipt_id),
                location_id=str(p.location_id), warehouse_id=str(p.location.warehouse_id),
                warehouse=p.location.warehouse_code, location=p.location.display_name, batch=p.inventory_receipt.batch,
                source_item_id=str(p.inventory_receipt.item_id),item_code=p.inventory_receipt.stock_code,
                uom='PCS' if p.inventory_receipt.stock_uom=='H87' else p.inventory_receipt.stock_uom,
                mfg=str(p.inventory_receipt.mfg_date or ''), exp=str(p.inventory_receipt.exp_date or ''),
                reserved=str(remaining_allocation(p)),available='0',capacity='0')
        if (p.inventory_receipt_id, p.location_id)!=(int(rows[aid]['inventory_id']),int(rows[aid]['location_id'])):
            raise ValueError('A reserved position changed. Review the exact receipt and location.')
    return sorted(rows.values(),key=lambda r: int(r['reserved'])==0), group


def _load(user, booking_id, *, lock=False, extra=()):
    b, asn, parent, offer, response = _graph(user, booking_id, lock)
    limits = _limits(b,asn,response)
    if asn:
        stock, group = [], None
        allocated = _asn_reservations(user, b, lock)
    else:
        stock, group = _stock(user,b,lock,extra)
        allocated = sum(int(r['reserved']) for r in stock)
    required = int(b.booked_qty) - int(limits['issued'])
    if allocated > required:
        raise ValueError('Existing reservations exceed outstanding demand. Review the allocation first.')
    # Do not invalidate a review because some unrelated batch was received.
    # Position identity and availability for each changed row are checked separately.
    version = action_digest('booking_quantity', {
        'id':b.id,'qty':b.booked_qty,'updated':b.updated_at,'date':b.delivery_date,
        'asn':editor.snapshot(asn,[b]) if asn else None,
        'sources':editor.sources(b),'offer':offer and (offer.id,offer.version),
        'limits':limits, 'item':b.item_id, 'line':b.operations_entry_id,
        'uom':b.operations_entry.item.stock_uom,
    })
    direct=bool(parent and not asn)
    requester=bool(direct and offer_services.can_respond_to_warehouse_request(user,parent))
    result = dict(booking_id=str(b.id), booking_ref=b.booking_ref,
        asn=asn.asn_number if asn else None, request_ref=parent.request_ref if parent else None,
        po=b.operations_entry.order.external_po_number, line=b.operations_entry.line_number,
        item=b.operations_entry.item.item_name, code=b.operations_entry.item.item_code,
        unit=b.operations_entry.item.stock_uom or 'H87', qty=str(b.booked_qty),
        allocated=str(allocated), full=allocated==required, stock=stock, snapshot=version,
        direct=direct, requester=requester, **limits)
    return result, b, asn, parent, offer, response, group


def preview(user, booking_id):
    return _load(user,booking_id)[0]


def _changes(rows):
    if not isinstance(rows,list) or len(rows)>500:
        raise ValueError('Select up to 500 stock positions per correction.')
    result={}
    for change in rows:
        if not isinstance(change,dict):
            raise ValueError('Invalid stock change.')
        identity=_positive(change.get('allocation_id'),'Stock position')
        if identity in result:
            raise ValueError('Submit each position only once.')
        result[identity]=change
    return result


def _validate(stock, quantity, changes):
    token = str(changes['snapshot'])
    if not token.isascii() or not compare_digest(stock['snapshot'], token):
        raise ValueError('The booking, request or PO limits changed. Reopen this dialog to review them.')
    old=int(stock['qty'])
    if quantity==old:
        raise ValueError('Enter a different Booked Qty.')
    if not int(stock['minimum']) <= quantity <= int(stock['maximum']):
        raise ValueError(f"Booked Qty must be between {stock['minimum']} and {stock['maximum']}.")
    if stock['asn'] is not None:
        # The server resolves ASN ownership from the booking header. Never
        # apply an old client's batch deltas or retain a partial reservation.
        if changes['rows']:
            raise ValueError('Reopen this ASN correction. Batch changes require a new allocation after confirming.')
        return {}, 0
    reserved=int(stock['allocated'])
    positions={int(row['allocation_id']):row for row in stock['stock']}
    updates={}
    fresh=[]
    adds={}
    for aid, row in changes['rows'].items():
        source=positions.get(aid)
        if not source or any(str(row.get(k)) != str(source[k]) for k in
              ('inventory_id','location_id','warehouse_id','reserved','available','batch','mfg','exp')):
            raise ValueError('A stock position or its balance changed. Reopen and check the batches.')
        qty=_positive(row.get('quantity'),'Position change')
        before=int(source['reserved'])
        increase=quantity>old
        after=before+qty if increase else before-qty
        if after<0 or after>int(source['capacity']):
            raise ValueError(f"{source['batch']} · {source['location']} has {before:,} reserved and {source['available']} free.")
        if increase:
            # Validate the resulting reservation at this position, crediting
            # only this booking, exactly like the native ASN replacement path.
            adds[aid]=dict(item_id=changes['item_id'],inventory_id=int(source['inventory_id']),
                           location_id=int(source['location_id']),quantity=after)
            fresh.append(dict(allocation_id=aid,item_id=changes['item_id'],
                inventory_id=int(source['inventory_id']),location_id=int(source['location_id']),
                available_qty=int(source['capacity'])))
        reserved+=after-before
        updates[aid]={**source,'after':str(after)}
    if adds:
        validate_fefo({changes['item_id']:fresh},{changes['item_id']:sum(a['quantity'] for a in adds.values())},
                      adds,complete=True)
    remaining=quantity-int(stock['issued'])
    if reserved > remaining:
        raise ValueError('Release the excess reservation from the selected locations.')
    if stock['full'] and reserved!=remaining:
        raise ValueError('Keep this fully allocated booking covered at the new quantity.')
    if any(int(updates.get(i,r).get('after',r['reserved'])) > int(r['capacity']) for i,r in positions.items()):
        raise ValueError('Release unavailable, expired or ineligible reserved stock before editing this line.')
    return updates,reserved


def _post_positions(group, updates, now, response=None):
    if not group or not updates:
        return
    owned={p.inventory_allocation_id:p for p in group.lines}
    for aid,row in updates.items():
        current=owned.get(aid)
        if current:
            current.allocated_qty=current.issued_qty+int(row['after'])
        else:
            group.lines.append(Position(inventory_receipt_id=int(row['inventory_id']),
                inventory_allocation_id=aid,location_id=int(row['location_id']),
                allocated_qty=int(row['after']),issued_qty=0,created_at=now))
    group.allocated_qty=sum(s.allocated_qty for s in group.lines)
    if response is not None:
        # Converted Direct offers retain their proposal source identities.
        # They are not an additional reservation after conversion.
        saved={p.inventory_allocation_id:p for p in response.allocation_lines}
        for aid,row in updates.items():
            desired=next(s.allocated_qty for s in group.lines if s.inventory_allocation_id==aid)
            if aid in saved:
                if desired<saved[aid].issued_qty:
                    raise ValueError('The request source is already issued.')
                saved[aid].allocated_qty=desired
            else:
                response.allocation_lines.append(DeliveryRequestOfferAllocationLine(
                    inventory_receipt_id=int(row['inventory_id']),inventory_allocation_id=aid,
                    location_id=int(row['location_id']),allocated_qty=desired,issued_qty=0,created_at=now))


def _pending_for(booking_id):
    return db.session.scalar(select(Review).where(Review.booking_id==booking_id, Review.status=='PENDING')
                             .with_for_update().execution_options(populate_existing=True))


def _finish(review, user, status):
    from apex_runtime.notification_changes import touch_sources
    touch_sources(db.session, drq=[review.request_id])
    review.pending_booking_id=None
    review.status=status
    review.decided_by=user.id
    review.decided_at=utcnow()
    db.session.flush()


def _audit(user, b, metadata, action):
    add_audit_event(module='operations', action=action,
        summary=f'{b.booking_ref} · Booked Qty {metadata["before"]} → {metadata["after"]}',
        entity_type='operations_booking', entity_id=b.id, reference=b.booking_ref,
        actor_id=user.id, metadata=metadata)


def _notify_requester(parent, review):
    from ..delivery_requests.workflow_notifications import emit_event
    emit_event(event_code='DELIVERY_REQUEST_REVISED',user_ids=(parent.requested_by_user_id,),
        permission_key='operations_delivery_request', source_type='DELIVERY_REQUEST',source_id=parent.id,
        message=f'{parent.request_ref} · Review Booked Qty {review.before_qty:,} → {review.after_qty:,}.',
        target_action='DELIVERY_REQUESTER_REVIEW',event_key=f'booking-quantity:{review.id}',
        reference=parent.request_ref)


def _apply(user, booking_id, body, *, reviewer=None, review_id=None):
    if not isinstance(body.get('reason'),str):
        raise ValueError('Enter an edit reason.')
    reason=canonical._remarks(body['reason'],label='Edit reason')
    quantity=_positive(body.get('quantity'),'Booked Qty')
    changes=_changes(body.get('changes',[]))
    stock,b,asn,parent,offer,response,group=_load(user,booking_id,lock=True,extra=changes)
    prior=_pending_for(b.id) if parent else None
    if review_id and (not prior or prior.id!=review_id or prior.actor_id!=user.id or prior.request_id!=parent.id):
        raise ValueError('This revision is no longer pending.')
    updates,allocated=_validate(stock,quantity,dict(rows=changes, snapshot=body.get('snapshot',''),item_id=b.item_id))
    audit=dict(booking_id=str(b.id),po_line_id=str(b.operations_entry_id),before=b.booked_qty,after=quantity,
        allocated_before=int(stock['allocated']),allocated_after=allocated,reason=reason,
        positions=list(updates.values()),editor_id=str(user.id),request_id=str(parent.id) if parent else None)
    if asn:
        audit.update(asn_id=str(asn.id), issued=int(stock['issued']), released_qty=int(stock['allocated']),
            positions=[dict(source, reserved=str(source['quantity']), after='0', released_qty=source['quantity'])
                       for source in editor.sources(b) if source['status']=='ACTIVE'])
    if prior and not review_id:
        _finish(prior,user,'SUPERSEDED')
    if stock['direct']:
        # Direct responses changing original supply require the original
        # requester. ASN replies continue to follow the ASN reply policy.
        if reviewer:
            if not offer_services.can_respond_to_warehouse_request(reviewer,parent):
                raise PermissionError('Only the original requester may approve this revision.')
            offer_services._require_full_request_scope(reviewer,parent)
        elif quantity != int(stock['request_limit']):
            if stock['requester'] and body.get('confirm_revision') is True:
                offer_services._require_full_request_scope(user,parent)
                reviewer=user
            else:
                proposal=Review(booking_id=b.id,pending_booking_id=b.id,request_id=parent.id,actor_id=user.id,
                    before_qty=b.booked_qty,after_qty=quantity,status='PENDING',
                    payload=dict(snapshot=stock['snapshot'],quantity=str(quantity),changes=list(changes.values()),
                                 reason=reason,positions=list(updates.values()),offer_id=str(offer.id)))
                db.session.add(proposal)
                db.session.flush()
                _audit(user,b,{**audit,'review_id':str(proposal.id)},'booking_quantity_proposed')
                _notify_requester(parent,proposal)
                return dict(pending=True,message='Sent to the original requester for approval. Current booking and stock are unchanged.')
    now=utcnow()
    actor=reviewer or user
    audit['approved_by']=str(reviewer.id) if reviewer else None
    if review_id:
        _finish(prior,reviewer,'APPROVED')
        audit['review_id']=str(review_id)
    line=b.operations_entry
    original_date=line.updated_at
    old=b.booked_qty
    # Keep the existing denormalized balance in sync using the original
    # outstanding amount only. Protected and invoiced stock is never reissued.
    if asn and (line.booked or 0) < old - b.delivered_coverage_qty:
        raise ValueError('The Sales PO commitment changed. Review this booking before editing.')
    line.booked=max(0,(line.booked or 0)-(old-b.delivered_coverage_qty))+quantity-b.delivered_coverage_qty
    canonical.sync_operations_quantities(line)
    line.updated_at=original_date
    if response:
        record_revision(offer,'BEFORE_QTY_EDIT',actor.id,'Before booking quantity correction',
                        asn_header_id=asn.id if asn else None)
    if asn:
        # The status change releases only outstanding holds. Never zero
        # allocation lines or change issued quantities and Transfer Out links.
        if b.active_batch_allocations:
            canonical.release_active_booking_allocation(booking=b, reason=reason, actor_id=actor.id)
    elif group and updates and not allocated and not int(stock['issued']):
        # A partial booking can lose its final reservation. Preserve the old
        # allocation group for history instead of leaving a zero active group.
        canonical.release_active_booking_allocation(booking=b,reason=reason,actor_id=user.id)
        if response and not asn:
            for row in response.allocation_lines:
                row.allocated_qty=0
    else:
        _post_positions(group,updates,now,response if not asn else None)
    b.booked_qty=b.actual_fulfillment_qty=quantity
    b.updated_at=now
    if response:
        response.proposed_qty=response.original_qty_consumed=response.actual_fulfillment_qty=quantity
        parent.updated_at=offer.updated_at=now
        offer.version+=1
        db.session.flush()
        record_revision(offer,'BOOKED_QTY_EDIT',actor.id,reason,asn_header_id=asn.id if asn else None)
    db.session.flush()
    if asn:
        asn_service.audit(actor,asn,'booking_quantity_updated',{'booking_id':str(b.id),'qty':old},audit)
    _audit(actor,b,audit,'operations_booking_updated')
    if asn:
        return dict(pending=False, booking_id=str(b.id), asn_id=str(asn.id), qty=str(quantity),
                    allocated='0', remaining=str(quantity-int(stock['issued'])), released=stock['allocated'],
                    message='Booked Qty updated. Allocate the revised quantity before delivery.')
    return dict(pending=False,message='Booked Qty and reservations updated.')


def save(user, booking_id, data):
    action,replay=begin_action(user,'booking_quantity_edit',{**data,'booking_id':str(booking_id)})
    if replay:
        _graph(user,booking_id,False)
        return action.result
    action.result=_apply(user,booking_id,data)
    return action.result


def pending_reviews(user,parent):
    if not parent.is_po_delivery or parent.status!='ACCEPTED' or parent.requested_by_user_id!=user.id:
        return []
    if not offer_services.can_respond_to_warehouse_request(user,parent):
        return []
    return db.session.execute(select(Review,Item.item_name,Booking.booking_ref)
        .join(Booking,Booking.id==Review.booking_id).join(Item,Item.id==Booking.item_id)
        .where(Review.request_id==parent.id,Review.status=='PENDING',Booking.status=='AWAITING_DELIVERY',
               Booking.source_workflow_cycle==parent.workflow_cycle).order_by(Review.id)).all()


def decide(user,review_id,decision):
    if decision not in ('APPROVE','REJECT'):
        raise ValueError('Choose Approve or Reject.')
    review=db.session.get(Review,review_id)
    if not review:
        raise PermissionError('This review is unavailable.')
    parent=db.session.get(DeliveryRequest,review.request_id)
    if not offer_services.can_respond_to_warehouse_request(user,parent):
        raise PermissionError('Only the authorized requester can decide this change.')
    if decision=='APPROVE':
        editor_user=db.session.get(User,review.actor_id,populate_existing=True)
        if not editor_user:
            raise PermissionError('The editing account no longer exists.')
        return _apply(editor_user,review.booking_id,review.payload,reviewer=user,review_id=review_id)
    active=_pending_for(review.booking_id)
    if not active or active.id!=review.id:
        raise ValueError('This decision has already been saved.')
    _finish(active,user,'REJECTED')
    _audit(user,db.session.get(Booking,review.booking_id),
        dict(before=active.before_qty,after=active.after_qty,review_id=str(review.id)), 'booking_quantity_rejected')
    return dict(message='Revision rejected. Booking and stock remain unchanged.')

