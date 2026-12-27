"""Quality-gated extension of APEX Ready to Dispatch for customer production.

Only extra data (pick provenance, transport, exceptions and customer replies)
is local to Flow. Canonical Ready, dispatch and receipt rows retain ownership.
"""
from collections import defaultdict
from apex_runtime.documents.service import load_proof, dispatch_document_required, delivery_requirements
import os
from uuid import uuid4

from flask import abort, flash, g, has_request_context, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import joinedload, selectinload, aliased, with_expression

from apex_runtime.business_dates import actual, planned
from ...core.references import next_serial_reference
from ...core.timezone import business_today, utcnow, to_business_tz
from ...extensions import db
from ...independent.models import LifeReceiptAcknowledgement as Ack, LifeCustomerOrder
from ..factory.dispatch import dispatch_line_payloads
from ..factory.dispatch_models import FactoryDispatchSubmission
from ..items.models import Item, MeasurementUnit
from ..inventory.models import InventoryReceiptLocation
from ..locations.models import Location
from ..locations.selection import approved_aisle_clause
from ..warehouses.models import Warehouse
from ..procurement.confirmation_rules import exact_qty, idempotency_key, MAX_BIGINT
from ..procurement.dispatch_batches import persist_dispatch_batch_groups
from ..procurement.models import (PurchaseOrder, PurchaseOrderLine, PurchaseOrderDispatch as Dispatch,
                                  PurchaseOrderDispatchLine as DispatchLine)
from ..procurement.ready_models import (ReadyToShip as Ready, ReadyToShipLine as ReadyLine,
    ReadyToShipRelease as Release, ReadyDispatchAllocation, ReadyDispatchBatch)
from ..procurement.ready_queries import ready_line_balances
from ..procurement.ready_service import _digest, _note
from ..procurement.receiving_balance import require_resolved_receipt_lineage
from . import bp
from .common import audit, can, files, page, require, tr, warehouse_work_scope as work_scope
from .models import Work, Schedule
from .production_models import Batch, BatchAllocation as Alloc, QualityCheck
from .shipping_models import Load, LoadLine, LoadPick, LoadPickPosition


# Manufacturing setup can change after an approved batch has been produced.
# It does not revoke that batch's quality release or confirmed order. Identity,
# UOM, order revision and schedule reconciliation errors remain blocking.
PRODUCTION_SETUP_ERRORS = ('Production Line Missing', 'BOM Configuration Required',
                           'BOM Invalid or Not Approved')


def dispatch_work_clause():
    return db.and_(Work.status == 'CONFIRMED', or_(Work.error.is_(None), Work.error == '',
                                                 Work.error.in_(PRODUCTION_SETUP_ERRORS)))


def managed_many(po_ids):
    return bool(db.session.scalar(select(Work.id).where(Work.po_id.in_(po_ids)).limit(1)))


def managed(po_id):
    return bool(db.session.scalar(select(Work.id).where(Work.po_id == po_id).limit(1)))


def _flag(name, default):
    return os.environ.get(name, default).lower().strip() not in ('0', 'false', 'no', 'off')


def load_visible(load_id):
    legal = select(Work.id).where(work_scope()).correlate(None)
    return bool(db.session.scalar(select(Load.id).where(Load.id == load_id, Load.work_id.in_(legal),
        ~Load.lines.any(~LoadLine.work_id.in_(legal)))))


def _loads():
    return select(Load).options(joinedload(Load.ready), joinedload(Load.dispatch),
        selectinload(Load.lines).joinedload(LoadLine.ready_line), selectinload(Load.lines).selectinload(LoadLine.picks).selectinload(LoadPick.positions))


def _receipts(dispatch_ids):
    """Only confirmed physical receipts received through APEX's signed inbox."""
    if not dispatch_ids:
        return {}
    rows = db.session.execute(select(Ack.dispatch_id, Ack.purchase_order_line_id,
        func.sum(Ack.received), func.sum(Ack.good), func.sum(Ack.damage),
        func.sum(Ack.accounted - Ack.received), func.max(Ack.occurred_at))
        .where(Ack.dispatch_id.in_(dispatch_ids), Ack.dispatch_line_id.is_not(None))
        .group_by(Ack.dispatch_id, Ack.purchase_order_line_id))
    return {(d, l): (int(r), int(g), int(b), int(m), t.isoformat()) for d, l, r, g, b, m, t in rows}


def _balance(load, line, receipts):
    return receipts.get((load.dispatch_id, line.ready_line.purchase_order_line_id), (0, 0, 0, 0, None))


def _stamp(load, receipts):
    return _digest([[line.id, *_balance(load, line, receipts)] for line in load.lines])


def _lot_map(ids):
    if not ids:
        return {}
    return {row.id: row for row in db.session.execute(select(Alloc.id, Alloc.work_id, Batch.id.label('batch_id'), Batch.batch_number,
        Batch.item_id, Batch.mfg_date, Batch.exp_date, Batch.held).join_from(Alloc, Batch, Batch.id == Alloc.batch_id)
        .where(Alloc.id.in_(ids)))}


LABELS = {
    'PENDING': ('Awaiting buyer approval','بانتظار موافقة العميل'),
    'APPROVED': ('Ready to dispatch','جاهز للإرسال'),
    'REJECTED': ('Declined · cancel pick','مرفوض · ألغ التجهيز'),
    'CANCELLED': ('Cancelled','ملغى'),
    'DISPATCHED': ('Dispatched','مرسل'),
    'IN_TRANSIT': ('In transit','في الطريق'),
    'PARTIAL_RECEIPT': ('Partially received','مستلم جزئيًا'),
    'RECEIVED': ('Received','مستلم'),
    'DISCREPANCY': ('Discrepancy','فروقات'),
    'SETTLEMENT_PENDING': ('Settlement pending','بانتظار التسوية'),
    'RESOLVED': ('Resolved','تمت التسوية'),
}


def _label(status):
    return tr(*LABELS[status])


def _status(load, receipts):
    if load.dispatch_id and not load.dispatch.is_active:
        return 'CANCELLED'
    if not load.dispatch_id:
        return load.approval
    if load.settlement in ('PENDING', 'ACCEPTED'):
        if load.receipt_digest != _stamp(load, receipts):
            return 'DISCREPANCY'
        return 'RESOLVED' if load.settlement == 'ACCEPTED' else 'SETTLEMENT_PENDING'
    received, expected = 0, 0
    for line in load.lines:
        qty, _, damage, short, _ = _balance(load, line, receipts)
        if damage or short or line.issue:
            return 'DISCREPANCY'
        received += qty
        expected += line.current_qty
    if received:
        return 'RECEIVED' if received == expected else 'PARTIAL_RECEIPT'
    return 'IN_TRANSIT' if load.transit_at else 'DISPATCHED'


def _line_view(load, line, receipts, lots, stamp=None):
    received, good, damage, short, last = _balance(load, line, receipts)
    qty = int(line.current_qty)
    missing = max(short, line.missing)
    unresolved = bool(damage or missing or line.disputed or line.rejected or line.issue)
    status = load.approval
    if load.dispatch_id:
        status = 'IN_TRANSIT' if load.transit_at else 'DISPATCHED'
        if received:
            status = 'RECEIVED' if received == qty else 'PARTIAL_RECEIPT'
        if unresolved:
            status = 'DISCREPANCY'
        if load.settlement in ('ACCEPTED', 'PENDING'):
            if load.receipt_digest != (stamp or _stamp(load, receipts)):
                status = 'DISCREPANCY'
                unresolved = True
            elif load.settlement == 'PENDING':
                status = 'SETTLEMENT_PENDING'
            else:
                status, unresolved = 'RESOLVED', False
    if load.dispatch_id and not load.dispatch.is_active:
        status = 'CANCELLED'
    pieces = []
    for pick in line.picks:
        if not pick.current_qty:
            continue
        lot = lots[pick.allocation_id]
        pieces.append(f'{lot.batch_number} × {pick.current_qty} · MFG {lot.mfg_date} · EXP {lot.exp_date}')
    return dict(id=str(load.id), status=status, qty=str(qty), destination=load.destination,
        driver=load.driver or '', carrier=load.carrier or '', vehicle=load.vehicle or '',
        planned=load.planned.isoformat(), eta=load.eta.isoformat(),
        delivered_at=to_business_tz(load.delivered_at).isoformat() if load.delivered_at else '',
        dispatched=load.dispatch.dispatch_date.isoformat() if load.dispatch_id else '',
        warehouse_id=str(load.destination_warehouse_id) if load.destination_warehouse_id else '',
        ref=load.dispatch.dispatch_ref if load.dispatch_id else load.ready.ready_ref,
        reason=line.issue or load.response or load.ready.remarks or '', partial=load.partial,
        received=str(received), good=str(good), discrepancy=unresolved,
        batches=' / '.join(pieces), missing=str(missing), damage=str(damage),
        disputed=str(line.disputed), rejected=str(line.rejected), resolution=load.resolution or '')


def progress(work_ids):
    """Batch projection used by orders, reports and the customer sharing allowlist."""
    result = {int(i): dict(loads=[], received=0, good=0, ready=0, dispatched=0,
                           discrepancy=False, resolved=0) for i in work_ids}
    if not result:
        return result
    loads = list(db.session.scalars(_loads().where(Load.id.in_(select(LoadLine.load_id)
        .where(LoadLine.work_id.in_(tuple(result))))).order_by(Load.id.desc())))
    receipts = _receipts([l.dispatch_id for l in loads if l.dispatch_id])
    lots = _lot_map([p.allocation_id for l in loads for line in l.lines for p in line.picks])
    for load in loads:
        stamp = _stamp(load, receipts) if load.receipt_digest else None
        for line in load.lines:
            entry = result.get(line.work_id)
            if entry is None:
                continue
            record = _line_view(load, line, receipts, lots, stamp)
            entry['loads'].append(record)
            qty = line.current_qty
            if load.dispatch_id and load.dispatch.is_active:
                entry['dispatched'] += qty
                entry['received'] += int(record['received'])
                entry['good'] += int(record['good'])
                entry['discrepancy'] |= record['discrepancy']
                if record['status'] == 'RESOLVED':
                    entry['resolved'] += max(qty - int(record['received']), 0)
            elif not load.dispatch_id and load.approval == 'APPROVED':
                entry['ready'] += qty
    return result


def _log(load, action, previous=None, reason=None):
    db.session.flush()
    audit(action, load, previous, _snapshot(load), reason, work_id=load.work_id)


def _snapshot(load):
    return dict(ready=load.ready.ready_ref, dispatch_id=load.dispatch_id, approval=load.approval,
        lines=[dict(work_id=str(line.work_id), qty=str(line.ready_line.staged_qty), current_qty=str(line.current_qty), missing=line.missing,
            disputed=line.disputed, rejected=line.rejected, issue=line.issue) for line in load.lines],
        eta=str(load.eta), planned=str(load.planned), destination=load.destination, carrier=load.carrier,
        driver=load.driver, vehicle=load.vehicle, transit=str(load.transit_at or ''), delivered=str(load.delivered_at or ''),
        settlement=load.settlement, resolution=load.resolution, customer=load.responder,
        settlement_customer=load.resolved_by)


def answer(load_id, po_id, accepted, reason, actor_ref=None):
    """Apply a signed buyer decision within the caller's inbox transaction."""
    load = db.session.scalar(_loads().join(Ready, Ready.id == Load.ready_id)
        .where(Load.id == int(load_id), Ready.purchase_order_id == int(po_id))
        .with_for_update(of=Load).execution_options(populate_existing=True))
    if not load or type(accepted) is not bool:
        return False
    old = _snapshot(load)
    if load.approval == 'PENDING' and not load.dispatch_id:
        load.approval = 'APPROVED' if accepted else 'REJECTED'
        load.response = _note(reason)
        load.responder = str(actor_ref or '')[:128]
        load.answered_at = utcnow()
    elif load.settlement == 'PENDING' and load.dispatch_id:
        if load.receipt_digest != _stamp(load, _receipts([load.dispatch_id])):
            accepted = False
            reason = 'Receipt changed during review. Check the current balance.'
        load.settlement = 'ACCEPTED' if accepted else 'REJECTED'
        load.resolution_response = _note(reason)
        load.resolved_by = str(actor_ref or '')[:128]
        load.resolved_at = utcnow()
    else:
        return False
    _log(load, 'Shipping proposal approved' if accepted else 'Shipping proposal rejected', old, reason)
    return True


def _field(data, key, limit=180, required=False):
    value = str(data.get(key) or '').strip()
    if len(value) > limit or (required and not value):
        raise ValueError(f'Check {key} (up to {limit} characters).')
    return value


def _lock_po(po_id):
    po = db.session.scalar(select(PurchaseOrder).where(PurchaseOrder.id == po_id,
        PurchaseOrder.id.in_(select(Work.po_id).where(work_scope())))
        .with_for_update(of=PurchaseOrder).execution_options(populate_existing=True))
    if po is None:
        abort(403)
    return po


def _works(po, work_ids):
    works = {w.id: w for w in db.session.scalars(select(Work).where(Work.id.in_(work_ids),
        Work.po_id == po.id, work_scope()).order_by(Work.id).with_for_update(of=Work)
        .execution_options(populate_existing=True))}
    if not works or set(works) != set(work_ids):
        abort(403)
    return works


def _validate(po, works, totals, *, staged=False):
    from ..procurement.services import _pending_cancellation_count
    if (not po.issued_version or po.issued_version != po.document_version or not po.supplier.is_active
            or po.status in ('CANCELLED','CANCELLATION_REQUESTED') or _pending_cancellation_count(po.id)):
        raise ValueError('Review this PO revision and any pending cancellation before dispatch.')
    require_resolved_receipt_lineage((po.id,))
    ids = [w.po_line_id for w in works.values()]
    lines = {l.id: l for l in db.session.scalars(select(PurchaseOrderLine)
        .join(Item, Item.id == PurchaseOrderLine.item_id).where(PurchaseOrderLine.id.in_(ids),
        PurchaseOrderLine.purchase_order_id == po.id, Item.is_active.is_(True))
        .order_by(PurchaseOrderLine.id).with_for_update(of=PurchaseOrderLine))}
    balances = dispatch_line_payloads(po.id, ids)
    for w in works.values():
        b = balances.get(w.po_line_id)
        if not b or w.po_line_id not in lines or lines[w.po_line_id].item_id != w.item_id:
            raise ValueError('Confirm the finished product and PO line before dispatch.')
        capacity = min(int(b['permitted_confirmed_qty']), w.ordered, w.confirmed)
        reserved = int(b['ready_reserved_qty'])
        required = reserved + (0 if staged else totals[w.id])
        if (w.status != 'CONFIRMED' or (w.error and w.error not in PRODUCTION_SETUP_ERRORS)
                or required + int(b['committed_qty']) > capacity
                or (staged and reserved < totals[w.id])):
            raise ValueError(f'Check confirmed quantity, changes and current Ready commitments for line {lines[w.po_line_id].line_number}.')


def _stage(po, data, *, releasing_positions=None, releasing_legacy=None, prepared_positions=None):
    from .production import bulk_stock_change
    key = idempotency_key(data.get('request_key'))
    selections = {}
    for k in data:
        if k.startswith('pick_'):
            allocation_id = exact_qty(k[5:], 'Allocation', positive=True)
            n = exact_qty(data.get(k), blank_zero=True)
            if n:
                selections[allocation_id] = n
    if not selections or len(selections) > 200 or sum(selections.values()) > MAX_BIGINT:
        raise ValueError('Choose 1–200 released lots with positive quantities.')
    from .shipping_positions import submitted, choose
    manual_sources = submitted(data, selections)
    today = business_today()
    day = planned(data.get('planned'), 'Planned dispatch', optional=False)
    eta = planned(data.get('eta'), 'ETA', optional=False)
    if eta < day:
        raise ValueError('ETA cannot precede planned dispatch.')
    from .delivery import validate_stage
    from ...independent.return_orders import customer_order
    healthcare = customer_order(db.session.connection(), po.id) is not None
    # Destination workspace is authenticated by the PO mapping. Healthcare's
    # receiving user chooses its physical warehouse upon actual receipt.
    warehouse_id = None
    destination_label = 'Sierra Healthcare' if healthcare else _field(data, 'destination', 255, True)
    details = dict(destination=destination_label, carrier=_field(data,'carrier'),
        driver=_field(data,'driver'), vehicle=_field(data,'vehicle',80))
    remarks = _note(data.get('reason'))
    digest = _digest([po.id, int(current_user.id), sorted(selections.items()), manual_sources, details, str(warehouse_id or ''), str(data.get('delivery_request_id') or ''), str(day), str(eta), remarks])
    prior = db.session.scalar(select(Ready).where(Ready.request_key == key))
    if prior:
        if prior.payload_sha256 != digest:
            raise ValueError('Ready request changed. Refresh before saving.')
        return db.session.scalar(select(Load).where(Load.ready_id == prior.id))
    lots = _lot_map(tuple(selections))
    if set(lots) != set(selections):
        raise ValueError('Refresh the available stock and try again.')
    groups, totals = defaultdict(list), defaultdict(int)
    for aid, qty in sorted(selections.items()):
        groups[lots[aid].work_id].append((aid, qty))
        totals[lots[aid].work_id] += qty
    works = _works(po, tuple(groups))
    _validate(po, works, totals)
    delivery = validate_stage(tuple(works), totals, data.get('delivery_request_id'), selections=selections)
    remaining = int(db.session.scalar(select(func.coalesce(func.sum(Work.ordered),0)).where(
        Work.po_id == po.id, Work.status.not_in(('CANCELLED', 'REJECTED')))))
    already_sent = int(db.session.scalar(select(func.coalesce(func.sum(DispatchLine.dispatched_qty),0))
        .join_from(DispatchLine, Dispatch, Dispatch.id == DispatchLine.dispatch_id)
        .where(DispatchLine.purchase_order_id == po.id, Dispatch.is_active.is_(True))))
    partial = sum(totals.values()) < remaining - already_sent
    if partial and not remarks and not healthcare:
        raise ValueError('Explain the partial shipment and any remaining balances.')
    approval = 'APPROVED' if healthcare else ('PENDING' if partial and _flag('APEX_FACTORY_PARTIAL_APPROVAL', 'true') else 'APPROVED')
    selected_positions = choose(selections, lots, manual_sources,
        releasing_positions=releasing_positions, releasing_legacy=releasing_legacy,
        prepared_positions=prepared_positions)
    ready = Ready(ready_ref=next_serial_reference('RTS'), purchase_order_id=po.id, supplier_id=po.supplier_id,
        created_by_user_id=current_user.id, request_key=key, payload_sha256=digest, remarks=remarks or None)
    load = Load(work_id=min(works), ready=ready, partial=partial, approval=approval, version=po.issued_version,
        destination_warehouse_id=warehouse_id, delivery_request_id=delivery.id if delivery else None,
        planned=day, eta=eta, **details)
    db.session.add(load)
    for wid in sorted(groups):
        w = works[wid]
        source = ReadyLine(ready=ready, purchase_order_line_id=w.po_line_id, item_id=w.item_id,
            staged_qty=totals[wid], ready_date=today)
        line = LoadLine(ready_line=source, work_id=wid)
        load.lines.append(line)
        if len(groups[wid]) > 100:
            raise ValueError('Choose at most 100 batches per PO line.')
        for aid, qty in groups[wid]:
            lot = lots[aid]
            if lot.item_id != w.item_id or lot.held or not lot.exp_date or lot.exp_date <= eta:
                raise ValueError('Select released batches valid through the planned delivery date.')
            pick = LoadPick(allocation_id=aid,qty=qty)
            pick.positions = [LoadPickPosition(position_id=pid,qty=n) for pid,n in selected_positions[aid]]
            line.picks.append(pick)
    db.session.flush()
    bulk_stock_change([(aid, lots[aid].work_id, qty, 0, f'Picked for {ready.ready_ref}')
                       for aid, qty in sorted(selections.items())])
    _log(load, 'Ready to dispatch' if approval == 'APPROVED' else 'Partial shipment proposed', reason=remarks)
    return load


def _ready_source(load, po):
    ids = [line.ready_line_id for line in load.lines]
    list(db.session.scalars(select(ReadyLine).where(ReadyLine.id.in_(ids))
        .order_by(ReadyLine.id).with_for_update().execution_options(populate_existing=True)))
    available = {r.ready_line_id: int(r.raw_ready_qty) for r in db.session.execute(ready_line_balances(ready_line_ids=ids))}
    if (load.ready.purchase_order_id != po.id or not ids or load.dispatch_id or load.approval == 'CANCELLED'
            or not any(line.current_qty for line in load.lines)
            or any(line.current_qty != available.get(line.ready_line_id, 0) for line in load.lines)):
        raise ValueError('The selected Ready balances have changed. Refresh before continuing.')


def _cancel(load, po, reason):
    from .production import bulk_stock_change
    _ready_source(load, po)
    digest = _digest(['cancel', load.id, current_user.id, reason])
    for line in load.lines:
        if not line.current_qty:
            continue
        db.session.add(Release(ready_line_id=line.ready_line_id, actor_id=current_user.id,
            released_qty=line.current_qty, request_key=digest, payload_sha256=digest, remarks=reason))
    bulk_stock_change([(p.allocation_id, line.work_id, -p.current_qty, 0, f'Return {load.ready.ready_ref}: {reason}'[:2000])
                       for line in load.lines for p in line.picks if p.current_qty])
    load.approval = 'CANCELLED'


def _dispatch(load, po, works, data, reason):
    """One stock issue per pick and one shared local dispatch, in a single transaction."""
    from .production import bulk_stock_change
    from ..procurement.services import refresh_po_status
    _ready_source(load, po)
    active_lines = [line for line in load.lines if line.current_qty]
    if load.version != po.issued_version or load.approval != 'APPROVED' or load.ready.supplier_id != po.supplier_id:
        raise ValueError('Only an approved shipment on the current PO revision may leave.')
    # Do not perform a remote warehouse lookup while holding Life stock locks.
    # Existing destination metadata stays as historical routing information.
    day = actual(data.get('dispatch_date'), 'Actual dispatch date')
    if day < min(l.ready_line.ready_date for l in active_lines) or day > load.eta:
        raise ValueError('Dispatch date must be between the Ready date and ETA.')
    if day != load.planned and not reason:
        raise ValueError('Explain the change from the planned dispatch date.')
    load_proof(load.id, load.created_at, delivering=False)
    totals = {l.work_id: l.current_qty for l in active_lines}
    works = {wid: works[wid] for wid in totals}
    _validate(po, works, totals, staged=True)
    lots = _lot_map([pick.allocation_id for l in active_lines for pick in l.picks if pick.current_qty])
    from .shipping_positions import choose
    selection = {pick.allocation_id:pick.current_qty for line in active_lines for pick in line.picks if pick.current_qty}
    manual = {pick.allocation_id:{source.position_id:source.current_qty for source in pick.positions if source.current_qty}
              for line in active_lines for pick in line.picks if pick.positions and pick.current_qty}
    exact_positions = choose(selection,lots,manual,exclude_load=load.id)
    # Earlier prepared loads keep their original quantities. Their exact
    # current source selection is saved only when this real dispatch occurs.
    for line in active_lines:
        for pick in line.picks:
            if pick.current_qty and not pick.positions:
                pick.positions=[LoadPickPosition(position_id=pid,qty=n) for pid,n in exact_positions[pick.allocation_id]]
    digest = _digest(['dispatch', load.id, str(day), current_user.id, reason])
    actor_id = current_user.id
    dispatch = Dispatch(dispatch_ref=next_serial_reference('DSP', pad=6),
        purchase_order_id=po.id, purchase_order_line_id=active_lines[0].ready_line.purchase_order_line_id,
        dispatched_qty=sum(totals.values()), transport_mode='LOCAL', dispatch_date=day,
        created_by=actor_id, updated_by=actor_id)
    source = ReadyDispatchBatch(batch_ref=next_serial_reference('RTD'), actor_id=actor_id,
        supplier_id=po.supplier_id, workflow='LOCAL', request_key=digest, payload_sha256=digest, remarks=reason or None)
    db.session.add_all([dispatch, source])
    db.session.flush()
    rows, groups, movements = {}, [], []
    for line in active_lines:
        w = works[line.work_id]
        if w.item_id != line.ready_line.item_id or w.po_line_id != line.ready_line.purchase_order_line_id:
            raise ValueError('The selected PO line changed after staging.')
        row = DispatchLine(dispatch_id=dispatch.id, purchase_order_id=po.id,
            purchase_order_line_id=w.po_line_id, item_id=w.item_id, dispatched_qty=totals[w.id])
        db.session.add(row)
        rows[w.id] = row
    db.session.flush()
    for line in active_lines:
        row = rows[line.work_id]
        assignment = ReadyDispatchAllocation(batch_id=source.id, ready_line_id=line.ready_line_id,
            dispatch_line_id=row.id, quantity=row.dispatched_qty)
        db.session.add(assignment)
        batches = []
        for pick in line.picks:
            if not pick.current_qty:
                continue
            lot = lots[pick.allocation_id]
            if (lot.work_id != line.work_id or lot.item_id != row.item_id or lot.held
                    or lot.exp_date <= load.eta or lot.mfg_date > day):
                raise ValueError('Recheck batch identity, Quality holds, MFG and EXP before dispatch.')
            movements.append((pick.allocation_id, line.work_id, -pick.current_qty, pick.current_qty,
                              f'Dispatched {dispatch.dispatch_ref} from {load.ready.ready_ref}'))
            batches.append(dict(batch_number=lot.batch_number, mfg_date=str(lot.mfg_date),
                                exp_date=str(lot.exp_date), qty=str(pick.current_qty)))
        groups.append(dict(dispatch_line=row, ready_allocation=assignment, batches=batches))
    db.session.flush()
    bulk_stock_change(movements,position_selections=exact_positions)
    persist_dispatch_batch_groups(groups, released_production=True)
    db.session.add(FactoryDispatchSubmission(purchase_order_id=po.id, dispatch_id=dispatch.id,
        actor_id=actor_id, request_key=digest, payload_sha256=digest, remarks=reason or None))
    load.dispatch = dispatch
    po.updated_by, po.updated_at = actor_id, utcnow()
    db.session.flush()
    refresh_po_status(po)
    from .sales import sync_sales_quantities
    sync_sales_quantities(list(works))
    from .delivery import fulfill_dispatch
    fulfill_dispatch(load, po, rows)


def _exception(load, data, reason, receipts):
    if not load.dispatch_id or (load.settlement in ('ACCEPTED','PENDING') and load.receipt_digest == _stamp(load,receipts)):
        raise ValueError('Only dispatched goods with no decision pending may be investigated.')
    any_issue = False
    for line in load.lines:
        received, good, damage, short, _ = _balance(load, line, receipts)
        qty = line.current_qty
        missing, rejected, disputed = [exact_qty(data.get(f'{field}_{line.id}'), blank_zero=True)
                                        for field in ('missing', 'rejected', 'disputed')]
        if missing > qty - received or missing + rejected + disputed + damage > qty:
            raise ValueError('Check missing, rejected and disputed quantities against the dispatch and recorded receipt.')
        line.missing, line.rejected, line.disputed = missing, rejected, disputed
        line.issue = reason if damage or short or missing or rejected or disputed else None
        any_issue |= bool(line.issue)
    if not any_issue:
        raise ValueError('Record at least one delivery discrepancy.')
    load.settlement = 'OPEN'
    load.receipt_digest = None


def _update(load, po, works, data):
    action = data.get('action')
    reason = _note(data.get('reason'), required=action in ('cancel', 'exception', 'settle', 'eta'))
    before = _snapshot(load)
    if action == 'cancel':
        _cancel(load, po, reason)
        label = 'Shipping reservation cancelled'
    elif action == 'dispatch':
        _dispatch(load, po, works, data, reason)
        label = 'Shipment dispatched'
    elif not load.dispatch_id or not load.dispatch.is_active:
        raise ValueError('Dispatch the goods before updating delivery.')
    else:
        receipts = _receipts([load.dispatch_id])
        complete = all(_balance(load, l, receipts)[0] >= l.current_qty for l in load.lines)
        if action == 'transit' and not (load.transit_at or load.delivered_at or complete):
            load.transit_at = utcnow()
            label = 'In transit'
        elif action == 'delivered' and not load.delivered_at:
            load_proof(load.id, load.created_at, delivering=True)
            load.delivered_at = utcnow()
            label = 'Proof of delivery recorded'
        elif action == 'eta' and not (load.delivered_at or complete or load.settlement in ('PENDING','ACCEPTED')):
            eta = planned(data.get('eta'), 'New ETA', optional=False)
            if eta < load.planned or eta == load.eta:
                raise ValueError('Enter a different ETA on or after planned dispatch.')
            load.eta = eta
            label = 'Carrier ETA revised'
        elif action == 'exception':
            _exception(load, data, reason, receipts)
            label = 'Delivery discrepancy reported'
        elif action == 'settle' and (load.settlement in ('OPEN','REJECTED') or
                                     load.receipt_digest != _stamp(load, receipts)):
            if any(_balance(load, l, receipts)[0] + max(_balance(load, l, receipts)[3],l.missing)
                    + l.rejected + l.disputed < l.current_qty for l in load.lines):
                raise ValueError('Account for every outstanding unit before requesting settlement.')
            if not any(l.issue or any(_balance(load, l, receipts)[2:4]) for l in load.lines):
                raise ValueError('Record the discrepancy before proposing resolution.')
            load.settlement, load.resolution = 'PENDING', reason
            load.receipt_digest = _stamp(load, receipts)
            label = 'Delivery resolution proposed'
        else:
            raise ValueError('This shipping action is unavailable. Refresh to see the current status.')
    _log(load, label, before, reason)
    return label


def _physical_pool(batch_ids, name):
    """Canonical allocated stock for explicit batch identities; no shadow balance."""
    from apex_runtime.sql_cte import materialized_cte
    from ..inventory.balances import inventory_location_balance_subquery
    from ..inventory.models import InventoryReceipt
    from .material_inventory import physical_clause
    source, placed = aliased(InventoryReceiptLocation), aliased(InventoryReceiptLocation)
    candidates = (select(placed.id).select_from(Batch)
        .join(source, source.id == Batch.inventory_position_id)
        .join(InventoryReceipt, InventoryReceipt.id == source.receipt_id)
        .join(Item,Item.id==Batch.item_id)
        .join(placed, placed.receipt_id == source.receipt_id)
        .join(Location, Location.id == placed.location_id).join(Warehouse)
        .where(Batch.id.in_(batch_ids), Batch.status=='COMPLETED',Batch.released_qty>0,
            physical_clause(),Item.is_active,InventoryReceipt.stock_issue_is_control,
            InventoryReceipt.stock_issue_status=='ACTIVE',InventoryReceipt.sfda_status=='CLEARED',
            Batch.mfg_date <= business_today(),~InventoryReceipt.stock_removal.has(),
            or_(~Batch.managed_quarantine, placed.id != source.id)).correlate(None))
    balances = inventory_location_balance_subquery(name+'_positions', allocation_ids=candidates)
    amount = func.greatest(balances.c.remaining_qty-balances.c.allocated_qty-balances.c.warehouse_held_qty,0)
    pool = (select(Batch.id.label('batch_id'),func.sum(amount).label('qty')).select_from(Batch)
        .join(source,source.id==Batch.inventory_position_id).join(placed,placed.receipt_id==source.receipt_id)
        .join(balances,balances.c.allocation_id==placed.id).group_by(Batch.id))
    return materialized_cte(pool.cte(name))


def _physical_stock(batch_ids=None, name='dispatch_physical_pool'):
    """One bounded canonical position projection for authorized FG batches."""
    cached = getattr(g, 'flow_dispatch_physical', None) if batch_ids is None and has_request_context() else None
    if cached is None:
        from .production import visible_batches
        if batch_ids is None:
            cached = _physical_pool(select(Batch.id).where(visible_batches('shipping')), name)
            if has_request_context():g.flow_dispatch_physical=cached
        else:
            visible = select(Batch.id).where(Batch.id.in_(batch_ids), visible_batches('shipping')).correlate(None)
            cached = _physical_pool(visible, name)
    physical=select(cached.c.qty).where(cached.c.batch_id==Batch.id).correlate(Batch).scalar_subquery()
    return func.coalesce(physical, 0)


def _batch_staged():
    staged = aliased(Alloc)
    return select(func.coalesce(func.sum(staged.ready_qty), 0)).where(
        staged.batch_id == Batch.id).correlate(Batch).scalar_subquery()


def _physical_free_stock(physical=None):
    return func.greatest((_physical_stock() if physical is None else physical) - _batch_staged(), 0)


def available_by_work(work_ids):
    """Trusted signed projection for explicit Work IDs, using placed stock only.

    The caller supplies its authorized local Work identities. A shared batch's
    pool is capped once per Work; final multi-line dispatch revalidates the one
    physical pool under lock before crediting any customer schedule.
    """
    ids=tuple({int(value) for value in work_ids})
    if not ids:return {}
    batch_ids=select(Alloc.batch_id).where(Alloc.work_id.in_(ids))
    physical=_physical_pool(batch_ids,'projected_dispatch_physical')
    ready=(select(Alloc.batch_id.label('batch_id'),func.sum(Alloc.ready_qty).label('qty'))
        .where(Alloc.batch_id.in_(batch_ids)).group_by(Alloc.batch_id).subquery())
    entitlement=func.sum(Alloc.released_qty-Alloc.ready_qty-Alloc.dispatched_qty)
    eligible=(select(Alloc.work_id.label('work_id'),Alloc.batch_id.label('batch_id'),
        func.least(entitlement,func.greatest(func.max(physical.c.qty)-func.coalesce(func.max(ready.c.qty),0),0)).label('qty'))
        .join(Batch,Batch.id==Alloc.batch_id).join(Work,Work.id==Alloc.work_id)
        .join(physical,physical.c.batch_id==Batch.id).outerjoin(ready,ready.c.batch_id==Batch.id)
        .where(Alloc.work_id.in_(ids),dispatch_work_clause(),Batch.item_id==Work.item_id,
            ~Batch.held,Batch.exp_date>business_today(),~Batch.checks.any(QualityCheck.status!='PASSED'))
        .group_by(Alloc.work_id,Alloc.batch_id).subquery())
    return {wid:int(qty) for wid,qty in db.session.execute(select(eligible.c.work_id,
        func.sum(eligible.c.qty)).group_by(eligible.c.work_id))}


def _available_stock(physical=None):
    entitlement = Alloc.released_qty - Alloc.ready_qty - Alloc.dispatched_qty
    return func.least(entitlement, _physical_free_stock(physical))


def _stock_header_summary(po_ids, stock=None):
    """Count a shared batch's physical pool once per PO and selling unit."""
    unit = func.coalesce(MeasurementUnit.display_label, Item.uom_legacy_value, '')
    entitlement = func.sum(Alloc.released_qty - Alloc.ready_qty - Alloc.dispatched_qty)
    quantity = func.least(entitlement, func.max(_physical_free_stock()))
    per_batch = ((stock if stock is not None else _stock_query()).outerjoin(MeasurementUnit, MeasurementUnit.id == Item.uom_id)
        .with_only_columns(Work.po_id.label('po_id'), Batch.id.label('batch_id'),
            Item.uom_id.label('uom_id'), unit.label('unit'),
            func.count(Alloc.id).label('lines'), quantity.label('qty'))
        .where(Work.po_id.in_(po_ids))
        .group_by(Work.po_id, Batch.id, Batch.managed_quarantine, Item.uom_id, unit).subquery())
    return (select(per_batch.c.po_id, func.sum(per_batch.c.lines), func.sum(per_batch.c.qty), per_batch.c.unit)
        .group_by(per_batch.c.po_id, per_batch.c.uom_id, per_batch.c.unit)
        .order_by(per_batch.c.po_id, per_batch.c.uom_id))


def _stock_query(*, include_prepared=False):
    from .production import visible_batches
    source = aliased(InventoryReceiptLocation)
    from ..inventory.models import InventoryReceipt
    controlled = select(InventoryReceipt.id).join(source, source.receipt_id == InventoryReceipt.id).where(
        source.id == Batch.inventory_position_id, InventoryReceipt.stock_issue_is_control.is_(True),
        InventoryReceipt.stock_issue_status == 'ACTIVE', InventoryReceipt.sfda_status == 'CLEARED',
        ~InventoryReceipt.stock_removal.has()).exists()
    return (select(Alloc).join(Work, Work.id == Alloc.work_id).join(Batch, Batch.id == Alloc.batch_id)
        .join(Item, Item.id == Batch.item_id)
        .join(Location, Location.id == Batch.location_id)
        .join(Warehouse, Warehouse.id == Location.warehouse_id)
        .where(visible_batches('shipping'), dispatch_work_clause(), Batch.item_id == Work.item_id,
            Batch.status == 'COMPLETED', controlled,
            Item.is_active, Location.is_active, Warehouse.is_active,
            or_(Batch.managed_quarantine, db.and_(Warehouse.warehouse_code != 'SL-QUARANTINE',
                or_(Location.location_kind == 'PHYSICAL', approved_aisle_clause()))),
            ~Batch.checks.any(QualityCheck.status != 'PASSED'),
            Batch.held.is_(False), Batch.mfg_date <= business_today(), Batch.exp_date > business_today(),
            True if include_prepared else _available_stock() > 0))


def _unassigned_stock_query():
    """Eligible placed opening stock awaits an explicit customer commitment."""
    from .production import visible_batches
    allocated=aliased(Alloc)
    assigned=select(func.coalesce(func.sum(allocated.released_qty),0)).where(
        allocated.batch_id==Batch.id).correlate(Batch).scalar_subquery()
    free=func.least(Batch.released_qty-assigned,_physical_free_stock())
    statement=(select(Batch).join(Item,Item.id==Batch.item_id).where(visible_batches('shipping'),
        Batch.production_order_id.is_(None),Batch.slot_id.is_(None),~Batch.direct_output.has(),Batch.status=='COMPLETED',
        Item.is_active,~Batch.held,Batch.exp_date>business_today(),
        ~Batch.checks.any(QualityCheck.status!='PASSED'),free>0))
    return statement,free


@bp.get('/shipping')
def shipping():
    require('shipping')
    q = request.args.get('q', '').strip()[:120]
    term = '%' + q + '%'
    stock = _stock_query()
    po_id, work_id = request.args.get('po_id', type=int), request.args.get('work_id', type=int)
    batch_id = request.args.get('batch_id', type=int)
    if work_id:
        po_id = db.session.scalar(select(Work.po_id).where(Work.id == work_id, work_scope()))
        if not po_id:abort(404)
    can_edit = can('shipping', edit=True)
    stage = request.args.get('stage', 'ready')
    statuses = {}
    if po_id:
        stage = 'ready'
    unassigned, unassigned_free = _unassigned_stock_query()
    if stage == 'unassigned':
        if q:
            unassigned=unassigned.where(or_(Item.item_name.icontains(q,autoescape=True),
                Item.item_code.icontains(q,autoescape=True),Batch.batch_number.icontains(q,autoescape=True)))
        rows=page(unassigned.options(joinedload(Batch.item).joinedload(Item.uom)).order_by(Batch.exp_date,Batch.id))
        free_by_batch=dict(db.session.execute(unassigned.with_only_columns(Batch.id,unassigned_free)
            .where(Batch.id.in_([b.id for b in rows.items]))).all()) if rows.items else {}
        return render_template('flow/shipping.html',title=tr('Ready to Dispatch','جاهز للإرسال'),
            mode=stage,rows=rows,q=q,can_edit=can_edit,free_by_batch=free_by_batch)
    if stage == 'ready' and request.args.get('legacy') != '1':
        from .dispatch_selection import ready_page
        return ready_page(q,po_id=po_id,work_id=work_id,batch_id=batch_id)
    if stage == 'ready':
        if q:
            po_matches=select(PurchaseOrder.id).where(or_(PurchaseOrder.po_ref.icontains(q,autoescape=True),
                PurchaseOrder.life_customer_order.has(LifeCustomerOrder.customer_order_reference.icontains(q,autoescape=True))))
            stock = stock.where(or_(Work.item_line_reference.icontains(q,autoescape=True),Item.item_name.icontains(q, autoescape=True), Item.item_code.icontains(q, autoescape=True),
                Batch.batch_number.icontains(q, autoescape=True),
                Work.po_id.in_(po_matches)))
        rows = page(select(PurchaseOrder).options(joinedload(PurchaseOrder.life_customer_order))
                    .where(PurchaseOrder.id.in_(stock.with_only_columns(Work.po_id)))
                    .order_by(PurchaseOrder.id.desc()))
        ids = [p.id for p in rows.items]
        details = {key: [0, []] for key in ids}
        if ids:
            for key, count, qty, label in db.session.execute(_stock_header_summary(ids, stock)):
                details[key][0] += int(count)
                details[key][1].append(f'{int(qty):,} {label}'.strip())
        po = None
        selected = po_id or (ids[0] if ids else None)
        if selected:
            po = next((p for p in rows.items if p.id == selected), None) or db.session.scalar(
                select(PurchaseOrder).options(joinedload(PurchaseOrder.life_customer_order))
                .where(PurchaseOrder.id == selected, PurchaseOrder.id.in_(select(Work.po_id).where(work_scope()))))
            if po is None:
                abort(404)
        pick_rows = None
        lots, schedules, deliveries = {}, {}, []
        healthcare = False
        if po:
            preview = stock.where(Work.po_id == po.id)
            if work_id:
                preview = preview.where(Alloc.work_id == work_id)
            if batch_id:
                preview = preview.where(Alloc.batch_id == batch_id)
            pick_rows = db.paginate(preview.options(with_expression(Alloc.placeable_qty, _available_stock()),
                joinedload(Alloc.work).joinedload(Work.item).joinedload(Item.uom),
                joinedload(Alloc.work).joinedload(Work.po_line), joinedload(Alloc.work).joinedload(Work.child))
                .order_by(Batch.exp_date, Alloc.id),
                page=max(1, request.args.get('batch_page',1,type=int)),
                per_page=max(1,min(100,request.args.get('batch_size',10,type=int))),error_out=False)
            lots = {b.id:b for b in db.session.scalars(select(Batch).where(Batch.id.in_([r.batch_id for r in pick_rows.items])))}
            schedule_ids = [r.schedule_id for r in pick_rows.items if r.schedule_id]
            schedules = {r.id:r for r in db.session.scalars(select(Schedule).where(Schedule.id.in_(schedule_ids)))} if schedule_ids else {}
            from .delivery import requests as delivery_requests
            deliveries = delivery_requests([r.work_id for r in pick_rows.items], limit=100,
                preferred_id=request.args.get('delivery_request_id',type=int))
            from ...independent.return_orders import customer_order
            healthcare = customer_order(db.session.connection(), po.id) is not None
        def batch_url(number):
            args = request.args.to_dict()
            args.update(po_id=str(selected), batch_page=str(number))
            return url_for('flow.shipping', **args)
        return render_template('flow/shipping.html', title=tr('Ready to Dispatch','جاهز للإرسال'),
            mode='ready', po=po, rows=rows, pick_rows=pick_rows, details=details, lots=lots, schedules=schedules,
            delivery_requests=deliveries, healthcare=healthcare, q=q, can_edit=can_edit,
            today=business_today(), request_key=uuid4().hex, batch_url=batch_url,
            has_unassigned=bool(db.session.scalar(unassigned.with_only_columns(Batch.id).limit(1))))
    else:
        stmt = select(Load).join(Work, Work.id == Load.work_id).join(Ready, Ready.id == Load.ready_id).join(
            PurchaseOrder, PurchaseOrder.id == Work.po_id).outerjoin(Dispatch, Dispatch.id == Load.dispatch_id)
        if q:
            stmt = stmt.where(or_(PurchaseOrder.po_ref.ilike(term), Ready.ready_ref.ilike(term),
                                   Dispatch.dispatch_ref.ilike(term), Load.destination.ilike(term)))
        if stage == 'prepared':
            from .shipping_positions import pick_remaining_expression
            stmt = stmt.where(Load.dispatch_id.is_(None), Load.approval != 'CANCELLED',
                Load.lines.any(LoadLine.picks.any(pick_remaining_expression() > 0)))
        elif stage == 'sent':
            stmt = stmt.where(Load.dispatch_id.is_not(None))
        elif stage == 'review':
            stmt = stmt.where(or_(Load.approval == 'PENDING',Load.settlement == 'PENDING'))
        elif stage == 'issues':
            stmt = stmt.where(or_(Load.id.in_(select(LoadLine.load_id).where(LoadLine.issue.is_not(None))),
                Load.dispatch_id.in_(select(Ack.dispatch_id).where(or_(Ack.damage>0, Ack.accounted>Ack.received)))))
        stmt = stmt.where(~Load.lines.any(~LoadLine.work_id.in_(select(Work.id).where(work_scope()).correlate(None))))
        rows = page(stmt.where(work_scope()).options(joinedload(Load.ready),joinedload(Load.dispatch),
            selectinload(Load.lines).joinedload(LoadLine.ready_line)).order_by(Load.id.desc()))
        receipts = _receipts([l.dispatch_id for l in rows.items if l.dispatch_id])
        statuses = {l.id: _status(l,receipts) for l in rows.items}
        details = {r.id:r.po_ref for r in db.session.scalars(select(PurchaseOrder).where(
            PurchaseOrder.id.in_([l.ready.purchase_order_id for l in rows.items])))}
    return render_template('flow/shipping.html', title=tr('Ready to Dispatch','جاهز للإرسال'),
        mode=stage, rows=rows, details=details, q=q, can_edit=can_edit, statuses=statuses, label=_label)


@bp.route('/shipping/unassigned/<int:batch_id>',methods=['GET','POST'])
def shipping_connect(batch_id):
    """Connect placed opening goods to one approved customer schedule."""
    require('shipping',edit=True)
    from . import production as ops
    batch=ops.read_batch(batch_id,'shipping',request.method=='POST',revision=request.form.get('revision'))
    statement,free=_unassigned_stock_query()
    amount=db.session.scalar(statement.with_only_columns(free).where(Batch.id==batch.id))
    if amount is None:abort(404)
    if request.method=='POST':
        qty=ops._whole(request.form.get('qty'),int(amount),minimum=1)
        values=request.form.to_dict();values['qty']=str(qty)
        work=ops.assign_opening(batch,values,for_dispatch=True)
        po_id=work.po_id
        db.session.commit()
        return redirect(url_for('flow.shipping',po_id=po_id),303)
    term=request.args.get('q','').strip()[:120]
    targets=(select(Schedule).join(Work,Work.id==Schedule.work_id)
        .join(PurchaseOrder,PurchaseOrder.id==Work.po_id).where(work_scope(),Work.item_id==batch.item_id,
            Work.line_id==batch.line_id,Work.status=='CONFIRMED',or_(Work.error.is_(None),Work.error==''),
            Schedule.status=='APPROVED',Work.confirmed>Work.produced))
    if batch.allocations:
        targets=targets.where(Work.po_id==batch.allocations[0].work.po_id)
    if term:targets=targets.where(or_(PurchaseOrder.po_ref.icontains(term,autoescape=True),
        PurchaseOrder.life_customer_order.has(LifeCustomerOrder.customer_order_reference.icontains(term,autoescape=True))))
    rows=page(targets.order_by(Schedule.due_date,Schedule.id))
    works={w.id:w for w in db.session.scalars(select(Work).where(Work.id.in_([s.work_id for s in rows.items]))
        .options(joinedload(Work.po_line),joinedload(Work.po)))} if rows.items else {}
    return render_template('flow/shipping_connect.html',title=tr('Connect customer schedule','ربط جدول العميل'),
        batch=batch,available=int(amount),rows=rows,q=term,works=works)


@bp.post('/shipping/<int:po_id>/prepare')
def shipping_prepare(po_id):
    require('shipping',edit=True)
    po = _lock_po(po_id)
    load = _stage(po,request.form)
    immediate = request.form.get('action') == 'dispatch'
    if immediate and not load.dispatch_id and dispatch_document_required(load.created_at):
        # This path creates the load and issues it in one submit. Expose
        # the real staged load for evidence first when its policy requires it.
        immediate = False
        flash('Prepared for upload. Attach the required dispatch document and confirm dispatch.', 'info')
    if immediate and not load.dispatch_id:
        if load.approval != 'APPROVED':
            raise ValueError('This customer shipment requires its existing approval before dispatch.')
        _dispatch(load,po,_works(po,[line.work_id for line in load.lines]),
                  {'dispatch_date':request.form.get('dispatch_date') or request.form.get('planned')},
                  _note(request.form.get('reason')))
        _log(load,'Shipment dispatched',reason=_note(request.form.get('reason')))
    identifier = load.id
    db.session.commit()
    if request.accept_mimetypes.best == 'application/json':
        return jsonify(ok=True, url=url_for('flow.shipping_detail', load_id=identifier),
                       message=tr('Shipment dispatched.' if immediate else 'Ready quantities reserved.', 'تم تأكيد الإرسال.' if immediate else 'تم حجز الكميات الجاهزة.'))
    flash(tr('Shipment dispatched.' if immediate else 'Ready quantities reserved.','تم تأكيد الإرسال.' if immediate else 'تم حجز الكميات الجاهزة.'),'success')
    return redirect(url_for('flow.shipping_detail',load_id=identifier))


@bp.route('/shipping/load/<int:load_id>', methods=['GET','POST'])
def shipping_detail(load_id):
    write = request.method == 'POST'
    require('shipping' if write else ('shipping','dispatched'), edit=write)
    po_id = db.session.scalar(select(Work.po_id).join_from(Work,Load,Load.work_id == Work.id)
        .where(Load.id == load_id, work_scope()))
    if not po_id or not load_visible(load_id):
        abort(404)
    po = _lock_po(po_id) if write else db.session.get(PurchaseOrder,po_id)
    stmt = _loads().where(Load.id == load_id)
    if write:
        stmt = stmt.with_for_update(of=Load).execution_options(populate_existing=True)
    load = db.session.scalar(stmt)
    if not write and not can('shipping') and not load.dispatch_id:abort(404)
    if write:
        works = _works(po, [l.work_id for l in load.lines])
        if (request.form.get('action')=='dispatch' and load.dispatch_id and load.dispatch.is_active
                and str(load.dispatch.dispatch_date)==request.form.get('dispatch_date')):
            return jsonify(ok=True,url=url_for('flow.shipping_detail',load_id=load.id),message='Shipment already dispatched.')
        if request.form.get('version') != load.updated_at.isoformat():
            raise ValueError('Shipment changed. Review the current details before continuing.')
        label = _update(load,po,works,request.form)
        db.session.commit()
        if request.accept_mimetypes.best == 'application/json':
            return jsonify(ok=True, url=url_for('flow.shipping_detail', load_id=load_id), message=label)
        flash(label,'success')
        return redirect(url_for('flow.shipping_detail',load_id=load_id))
    works = {w.id:w for w in db.session.scalars(select(Work).where(Work.id.in_([l.work_id for l in load.lines]),
        Work.po_id == po_id, work_scope()).options(joinedload(Work.po_line),joinedload(Work.item).joinedload(Item.uom),joinedload(Work.child)))}
    if len(works) != len(load.lines):
        abort(403)
    receipts = _receipts([load.dispatch_id] if load.dispatch_id else [])
    lots = _lot_map([p.allocation_id for l in load.lines for p in l.picks])
    stamp = _stamp(load, receipts) if load.receipt_digest else None
    views = {l.id:_line_view(load,l,receipts,lots,stamp) for l in load.lines}
    if request.args.get('format') == 'json':
        return jsonify(ok=True, lines=list(views.values()))
    return render_template('flow/load.html', title=tr('Shipment details','تفاصيل الشحنة'),
        load=load, po=po, works=works, views=views, dispatch_required=not load.dispatch_id and dispatch_document_required(load.created_at),
        delivery_required=delivery_requirements(load.created_at) if load.dispatch_id and not load.delivered_at else [], today=business_today(), can_edit=can('shipping',edit=True),
        status=_status(load,receipts), label=_label,
        stale=load.receipt_digest and load.receipt_digest != _stamp(load,receipts),
        received=all(int(v['received'])==int(v['qty']) for v in views.values()))


@bp.get('/shipping/stock/<int:allocation_id>/positions')
def shipping_positions(allocation_id):
    require('shipping',edit=True)
    alloc=db.session.scalar(_stock_query().where(Alloc.id==allocation_id))
    if not alloc:abort(404)
    batch=db.session.get(Batch,alloc.batch_id)
    from .shipping_positions import preview
    number=max(1,request.args.get('page',1,type=int))
    size=max(1,min(100,request.args.get('size',10,type=int)))
    rows,total=preview(batch,page=number,size=size,term=request.args.get('q','').strip()[:120])
    response=jsonify(ok=True,allocationId=str(alloc.id),batch=batch.batch_number,rows=rows,
        pagination=dict(page=number,size=size,total=total,pages=(total+size-1)//size))
    response.headers['Cache-Control']='private, no-store'
    return response


def _dispatch_status_expression(dispatch_ids):
    """Filter history by persisted canonical receipts; sending never means received."""
    acknowledgements = (select(Ack.dispatch_id.label('dispatch_id'),
        func.sum(Ack.received).label('received'),func.sum(Ack.damage).label('damage'),
        func.sum(Ack.accounted-Ack.received).label('missing'))
        .where(Ack.dispatch_line_id.is_not(None), Ack.dispatch_id.in_(dispatch_ids))
        .group_by(Ack.dispatch_id).subquery())
    received=func.coalesce(acknowledgements.c.received,0)
    problem=or_(func.coalesce(acknowledgements.c.damage,0)>0,func.coalesce(acknowledgements.c.missing,0)>0,
        Load.lines.any(or_(LoadLine.issue.is_not(None),LoadLine.missing>0,LoadLine.disputed>0,LoadLine.rejected>0)))
    status=case((~Dispatch.is_active,'CANCELLED'),(problem,'DISCREPANCY'),
        (received>=Dispatch.dispatched_qty,'RECEIVED'),(received>0,'PARTIAL_RECEIPT'),
        (Load.transit_at.is_not(None),'IN_TRANSIT'),else_='DISPATCHED')
    return acknowledgements,status


def dispatch_summaries(loads, receipts=None):
    """Page-batched arrival, exact source-request and transport acknowledgement."""
    from ...independent.models import IntercompanyMapping, IntercompanyOutbox
    from .delivery import DeliveryFulfillment, FactoryDeliveryRequest
    unique={load.id:load for load in loads if load and load.dispatch_id}
    if not unique:return {}
    dispatch_ids={load.dispatch_id for load in unique.values()}
    receipts=receipts if receipts is not None else _receipts(dispatch_ids)
    refs=defaultdict(list)
    for did,reference in db.session.execute(select(Ack.dispatch_id,Ack.source_receipt_reference)
        .where(Ack.dispatch_id.in_(dispatch_ids),Ack.source_receipt_reference.is_not(None))
        .distinct().order_by(Ack.dispatch_id,Ack.source_receipt_reference)):
        refs[did].append(reference)
    request_refs=defaultdict(list)
    for did,reference in db.session.execute(select(DispatchLine.dispatch_id,FactoryDeliveryRequest.source_id)
        .join(DeliveryFulfillment,DeliveryFulfillment.dispatch_line_id==DispatchLine.id)
        .join(FactoryDeliveryRequest,FactoryDeliveryRequest.id==DeliveryFulfillment.request_id)
        .where(DispatchLine.dispatch_id.in_(dispatch_ids),DeliveryFulfillment.reversed_at.is_(None))
        .distinct().order_by(DispatchLine.dispatch_id,FactoryDeliveryRequest.source_id)):
        request_refs[did].append(f'#{reference}')
    po_ids={load.ready.purchase_order_id for load in unique.values()}
    mappings={pid:(peer,external) for pid,peer,external in db.session.execute(
        select(IntercompanyMapping.local_id,IntercompanyMapping.origin_instance,IntercompanyMapping.external_id)
        .join(LifeCustomerOrder,LifeCustomerOrder.purchase_order_id==IntercompanyMapping.local_id)
        .where(IntercompanyMapping.table_name=='purchase_orders',IntercompanyMapping.local_id.in_(po_ids),
            IntercompanyMapping.origin_instance==LifeCustomerOrder.source_instance))}
    streams={pid:f'{peer}:po:{external}' for pid,(peer,external) in mappings.items()}
    # Every canonical PO event contains its complete dispatch graph. The latest
    # acknowledged graph proves delivery of each earlier dispatch separately;
    # a later pending PO edit must not make an already delivered dispatch
    # appear unsynchronized again. Use only the indexed PO stream, not flow
    # status events or a decoded JSON history for each visible load.
    events={row.stream:row for row in db.session.execute(select(IntercompanyOutbox.stream,
        IntercompanyOutbox.created_at)
        .where(IntercompanyOutbox.stream.in_(streams.values()),IntercompanyOutbox.acknowledged_at.is_not(None))
        .distinct(IntercompanyOutbox.stream).order_by(IntercompanyOutbox.stream,IntercompanyOutbox.revision.desc()))} if streams else {}
    result={}
    for identifier,load in unique.items():
        qty=int(load.dispatch.dispatched_qty)
        received=sum(_balance(load,line,receipts)[0] for line in load.lines)
        stream=streams.get(load.ready.purchase_order_id)
        event=events.get(stream)
        pending=bool(stream and (not event or event.created_at<load.dispatch.created_at))
        result[identifier]=dict(item_count=len({line.ready_line.item_id for line in load.lines if line.current_qty}),
            total_qty=qty,received_qty=received,outstanding_qty=max(0,qty-received),
            receipt_refs=refs[load.dispatch_id],request_refs=request_refs[load.dispatch_id],sync_pending=pending,
            sync_state='PENDING' if pending else 'ACKNOWLEDGED' if stream else 'LOCAL',healthcare=bool(stream))
    return result


@bp.get('/dispatched')
def dispatched():
    require('dispatched')
    term=request.args.get('q','').strip()[:120]
    state=request.args.get('state','').upper()
    if state not in ('','PENDING_ARRIVAL','DISPATCHED','IN_TRANSIT','PARTIAL_RECEIPT','RECEIVED','DISCREPANCY','CANCELLED'):
        state=''
    legal=select(Work.id).where(work_scope()).correlate(None)
    q=(select(Load).join(Work,Work.id==Load.work_id).join(Ready,Ready.id==Load.ready_id)
        .join(PurchaseOrder,PurchaseOrder.id==Work.po_id).join(Dispatch,Dispatch.id==Load.dispatch_id)
        .where(work_scope(),~Load.lines.any(~LoadLine.work_id.in_(legal))))
    if term:
        detail=(select(LoadLine.load_id).join(Work,Work.id==LoadLine.work_id)
            .join(Item,Item.id==Work.item_id).where(or_(Work.item_line_reference.icontains(term,autoescape=True),Item.item_code.icontains(term,autoescape=True),
                Item.item_name.icontains(term,autoescape=True))))
        batch=(select(LoadLine.load_id).join(LoadPick,LoadPick.load_line_id==LoadLine.id)
            .join(Alloc,Alloc.id==LoadPick.allocation_id).join(Batch,Batch.id==Alloc.batch_id)
            .where(Batch.batch_number.icontains(term,autoescape=True)))
        q=q.where(or_(PurchaseOrder.po_ref.icontains(term,autoescape=True),
            PurchaseOrder.life_customer_order.has(LifeCustomerOrder.customer_order_reference.icontains(term,autoescape=True)),
            Dispatch.dispatch_ref.icontains(term,autoescape=True),
            Load.destination.icontains(term,autoescape=True),Load.id.in_(detail),Load.id.in_(batch)))
    if state:
        # Status filtering only aggregates receipts for the already authorized,
        # searched dispatch set. The default page fetches its receipts by page IDs.
        ack,status_expr=_dispatch_status_expression(q.with_only_columns(Dispatch.id).correlate(None))
        q=q.outerjoin(ack,ack.c.dispatch_id==Dispatch.id).where(
            status_expr.in_(('DISPATCHED','IN_TRANSIT')) if state=='PENDING_ARRIVAL' else status_expr==state)
    rows=page(q.options(joinedload(Load.ready),joinedload(Load.dispatch),
        selectinload(Load.lines).joinedload(LoadLine.ready_line)).order_by(Dispatch.dispatch_date.desc(),Load.id.desc()))
    selected_id=request.args.get('selected',type=int) or (rows.items[0].id if rows.items else None)
    selected=None
    if selected_id:
        selected=db.session.scalar(_loads().where(Load.id==selected_id,Load.dispatch_id.is_not(None)))
        if not selected or not load_visible(selected_id):abort(404)
    ids={l.ready.purchase_order_id for l in rows.items}
    if selected:ids.add(selected.ready.purchase_order_id)
    pos={p.id:p for p in db.session.scalars(select(PurchaseOrder).where(PurchaseOrder.id.in_(ids))
        .options(joinedload(PurchaseOrder.life_customer_order)))} if ids else {}
    receipts=_receipts([l.dispatch_id for l in rows.items]+([selected.dispatch_id] if selected else []))
    statuses={l.id:_status(l,receipts) for l in rows.items}
    views,works={},{}
    if selected:
        works={w.id:w for w in db.session.scalars(select(Work).where(Work.id.in_([l.work_id for l in selected.lines]),work_scope())
            .options(joinedload(Work.po_line),joinedload(Work.item).joinedload(Item.uom),joinedload(Work.child)))}
        if len(works)!=len(selected.lines):abort(404)
        lots=_lot_map([p.allocation_id for line in selected.lines for p in line.picks])
        stamp=_stamp(selected,receipts) if selected.receipt_digest else None
        views={line.id:_line_view(selected,line,receipts,lots,stamp) for line in selected.lines}
        statuses[selected.id]=_status(selected,receipts)
    summaries=dispatch_summaries([*rows.items,selected],receipts)
    return render_template('flow/dispatched.html',title=tr('Dispatched','المرسل'),rows=rows,
        selected=selected,pos=pos,works=works,views=views,statuses=statuses,label=_label,q=term,state=state,
        dispatch_summaries=summaries)
