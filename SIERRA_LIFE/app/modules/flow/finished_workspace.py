"""Read-only finished production tracking from canonical stock and dispatch rows.

This view does not reserve, release, allocate, dispatch or synchronize records.
Warehouse owns those operations. Every projection is limited to the authorized
batch page (or one selected batch), and identifiers stay decimal strings.
"""
from collections import defaultdict

from flask import abort, render_template, request, url_for
from sqlalchemy import and_, case, cast, func, or_, select, String
from sqlalchemy.orm import joinedload

from ...extensions import db
from ...independent.models import LifeCustomerOrder, LifeReceiptAcknowledgement as Ack
from ..inventory.balances import inventory_location_balance_subquery
from ..inventory.models import InventoryReceiptLocation as Position
from ..items.models import Item
from ..locations.models import Location
from ..operations.models import OperationsOrder, OperationsOrderLine
from ..procurement.models import PurchaseOrder, PurchaseOrderDispatch as Dispatch, PurchaseOrderDispatchLine as DispatchLine
from . import production as ops
from .common import page, require, scope, tr, work_scope
from .master_models import ProductionLine
from .models import Child, Work
from .production_models import Batch, BatchAllocation as Allocation, ProductionEvent
from .direct_models import DirectOutput
from .shipping_models import Load, LoadLine, LoadPick
from .shipping_positions import pick_remaining_expression


def _references(batch_ids):
    """Compact reference summaries; detail allocation rows are independently paged."""
    statement = (select(Allocation.batch_id,
        func.min(Work.item_line_reference).label('item_ref'),
        func.count(func.distinct(Work.item_line_reference)).label('item_ref_count'),
        func.min(OperationsOrder.operations_ref).label('sales_order_ref'),
        func.count(func.distinct(OperationsOrder.id)).label('sales_orders'),
        func.min(OperationsOrder.external_po_number).label('sales_po_ref'),
        func.min(PurchaseOrder.po_ref).label('factory_po_ref'),
        func.count(func.distinct(Work.po_id)).label('po_count'))
        .join(Work, Work.id == Allocation.work_id)
        .join(PurchaseOrder, PurchaseOrder.id == Work.po_id)
        .outerjoin(OperationsOrderLine, OperationsOrderLine.id == Work.sales_line_id)
        .outerjoin(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .where(Allocation.batch_id.in_(batch_ids)).group_by(Allocation.batch_id))
    return {row.batch_id: row for row in db.session.execute(statement)}


def _physical(batch_ids):
    """Current unallocated and shelf quantities on each batch's original receipt."""
    source = Position.__table__.alias('finished_source_position')
    selected = select(source.c.receipt_id).join(Batch, Batch.inventory_position_id == source.c.id).where(Batch.id.in_(batch_ids))
    balance = inventory_location_balance_subquery('finished_tracking_physical', receipt_ids=selected,
                                                 include_reservations=False)
    physical = or_(Location.location_kind == 'PHYSICAL',
                   and_(Location.location_kind == 'AISLE', Location.allocation_eligible))
    statement = (select(Batch.id,
        func.sum(case((Location.location_kind == 'UNALLOCATED', balance.c.remaining_qty), else_=0)).label('pending'),
        func.sum(case((physical, balance.c.remaining_qty), else_=0)).label('placed'))
        .join(source, source.c.id == Batch.inventory_position_id)
        .join(balance, balance.c.receipt_id == source.c.receipt_id)
        .join(Location, Location.id == balance.c.location_id)
        .where(Batch.id.in_(batch_ids),
               or_(~Batch.managed_quarantine, balance.c.allocation_id != Batch.inventory_position_id))
        .group_by(Batch.id))
    return {row.id: (int(row.pending or 0), int(row.placed or 0)) for row in db.session.execute(statement)}


def _shipments(batch_ids):
    """Retain exact load/PO-line/batch provenance before aggregating receipt ACKs."""
    amount = pick_remaining_expression()
    return (select(Allocation.batch_id.label('batch_id'), Batch.batch_number.label('batch_number'),
        Batch.mfg_date.label('mfg_date'), Batch.exp_date.label('exp_date'),
        Load.id.label('load_id'), LoadLine.id.label('load_line_id'),
        Dispatch.id.label('dispatch_id'), Dispatch.dispatch_ref.label('reference'),
        Dispatch.dispatch_date.label('dispatch_date'), DispatchLine.id.label('dispatch_line_id'),
        Work.po_line_id.label('po_line_id'), func.sum(amount).label('qty'))
        .select_from(LoadPick).join(Allocation, Allocation.id == LoadPick.allocation_id)
        .join(Batch, Batch.id == Allocation.batch_id)
        .join(LoadLine, LoadLine.id == LoadPick.load_line_id)
        .join(Load, Load.id == LoadLine.load_id)
        .join(Work, Work.id == LoadLine.work_id)
        .join(Dispatch, Dispatch.id == Load.dispatch_id)
        .join(DispatchLine, and_(DispatchLine.dispatch_id == Dispatch.id,
                                DispatchLine.purchase_order_line_id == Work.po_line_id))
        .where(Allocation.batch_id.in_(batch_ids), Dispatch.is_active, amount > 0)
        .group_by(Allocation.batch_id, Batch.batch_number, Batch.mfg_date, Batch.exp_date,
            Load.id, LoadLine.id, Dispatch.id, Dispatch.dispatch_ref, Dispatch.dispatch_date,
            DispatchLine.id, Work.po_line_id).subquery('finished_batch_dispatches'))


def _received(shipments):
    """A line receipt is never repeated into every batch on that dispatch line.

    Signed batch/date fields identify one of the exact immutable dispatch picks.
    A historical receipt without a batch can be attributed only when that load
    line contains exactly one positive batch; otherwise its attribution is shown
    for review while the known received quantity remains unchanged.
    """
    amount = pick_remaining_expression()
    choices = (select(LoadPick.load_line_id.label('line_id'), Allocation.batch_id.label('batch_id'),
        Batch.batch_number.label('batch_number'), Batch.mfg_date.label('mfg_date'), Batch.exp_date.label('exp_date'))
        .join(Allocation, Allocation.id == LoadPick.allocation_id)
        .join(Batch, Batch.id == Allocation.batch_id)
        .where(LoadPick.load_line_id.in_(select(shipments.c.load_line_id)), amount > 0)
        .distinct().subquery('finished_receipt_batch_choices'))
    counts = (select(choices.c.line_id.label('id'), func.count().label('batches'))
        .group_by(choices.c.line_id).subquery('finished_dispatch_batch_counts'))
    no_batch = or_(Ack.batch_number.is_(None), Ack.batch_number == '')
    known_target = (select(choices.c.batch_id).where(choices.c.line_id == shipments.c.load_line_id,
        choices.c.batch_number == Ack.batch_number,
        or_(Ack.mfg_date.is_(None), choices.c.mfg_date == Ack.mfg_date),
        or_(Ack.exp_date.is_(None), choices.c.exp_date == Ack.exp_date)).correlate(Ack, shipments).exists())
    matched = or_(
        and_(Ack.batch_number == shipments.c.batch_number,
             or_(Ack.mfg_date.is_(None), Ack.mfg_date == shipments.c.mfg_date),
             or_(Ack.exp_date.is_(None), Ack.exp_date == shipments.c.exp_date)),
        and_(no_batch, counts.c.batches == 1),
    )
    unattributed = and_(Ack.id.is_not(None), Ack.received > 0,
        or_(and_(no_batch, counts.c.batches != 1), and_(~no_batch, ~known_target)))
    statement = (select(shipments.c.batch_id, shipments.c.dispatch_id, shipments.c.load_id,
        shipments.c.load_line_id, shipments.c.dispatch_line_id,
        shipments.c.reference, shipments.c.dispatch_date, shipments.c.qty,
        func.coalesce(func.sum(case((matched, Ack.received), else_=0)), 0).label('received'),
        func.coalesce(func.sum(case((matched, Ack.damage), else_=0)), 0).label('damage'),
        func.max(case((unattributed, 1), else_=0)).label('unattributed'),
        func.string_agg(func.distinct(case((matched, Ack.source_receipt_reference), else_=None)), ' · ').label('receipt_refs'))
        .select_from(shipments).join(counts, counts.c.id == shipments.c.load_line_id)
        .outerjoin(Ack, and_(Ack.dispatch_id == shipments.c.dispatch_id,
            Ack.dispatch_line_id == shipments.c.dispatch_line_id,
            Ack.purchase_order_line_id == shipments.c.po_line_id))
        .group_by(shipments.c.batch_id, shipments.c.dispatch_id, shipments.c.load_id,
            shipments.c.load_line_id, shipments.c.dispatch_line_id,
            shipments.c.reference, shipments.c.dispatch_date, shipments.c.qty))
    return statement


def _state(batch, *, pending, placed, ready, dispatched, received, review):
    if review:
        return 'REVIEW', tr('Receipt attribution review', 'مراجعة ربط الاستلام'), 'ff-warn'
    if batch.held:
        return 'HELD', tr('Quality hold', 'حجز الجودة'), 'ff-error'
    remaining = max(0, int(batch.released_qty) - dispatched)
    if batch.exp_date and batch.exp_date <= ops.today() and (batch.quarantine_qty or remaining):
        return 'EXPIRED', tr('Expired', 'منتهي الصلاحية'), 'ff-error'
    if received >= dispatched > 0 and remaining == 0 and not batch.quarantine_qty:
        return 'RECEIVED', tr('Received at Healthcare', 'مستلم لدى سييرا هيلثكير'), 'ff-ok'
    if received > 0:
        return 'PARTIAL_RECEIPT', tr('Partially received', 'مستلم جزئيًا'), 'ff-warn'
    if dispatched > 0:
        return 'PARTIAL_DISPATCH' if remaining or batch.quarantine_qty else 'DISPATCHED', tr(
            'Partially dispatched' if remaining or batch.quarantine_qty else 'Pending Arrival',
            'مرسل جزئيًا' if remaining or batch.quarantine_qty else 'بانتظار الوصول'), 'ff-warn'
    if ready:
        return 'READY', tr('Ready to Dispatch', 'جاهز للإرسال'), 'ff-ok'
    if pending:
        return 'PENDING_ALLOCATION', tr('Pending Allocation', 'بانتظار التخصيص'), 'ff-warn'
    if batch.quarantine_qty:
        return 'QUARANTINE', tr('Partially released' if batch.released_qty else 'In Quarantine',
            'مفرج جزئيًا' if batch.released_qty else 'في الحجر'), 'ff-warn'
    if remaining or placed:
        return 'RELEASED', tr('Released · eligibility pending', 'مفرج · بانتظار الأهلية'), 'ff-warn'
    if batch.rejected_qty:
        return 'REJECTED', tr('Quality rejected', 'مرفوض من الجودة'), 'ff-error'
    return 'COMPLETED', tr('Production completed', 'الإنتاج مكتمل'), 'ff-ok'


def batch_summaries(batches):
    """One bounded, immutable read projection shared by list and selected detail."""
    batches = list(batches)
    ids = [batch.id for batch in batches]
    if not ids:
        return {}
    references, physical = _references(ids), _physical(ids)
    from .dispatch_selection import source_statement
    sources = source_statement(batch_ids=ids, work_ids=select(Work.id).where(work_scope()))
    source_rows = list(db.session.execute(select(sources.c.batch_id, sources.c.work_id, sources.c.po_id,
        sources.c.po_line_id, func.sum(sources.c.available).label('available'))
        .group_by(sources.c.batch_id, sources.c.work_id, sources.c.po_id, sources.c.po_line_id)))
    from ..factory.dispatch import dispatch_line_payloads_many
    authority = dispatch_line_payloads_many({row.po_id for row in source_rows},
                                           {row.po_line_id for row in source_rows})
    works = {row.id: row for row in db.session.execute(select(Work.id, Work.ordered, Work.confirmed)
        .where(Work.id.in_({row.work_id for row in source_rows}), work_scope()))} if source_rows else {}
    ready = defaultdict(int)
    for row in source_rows:
        canonical, work = authority.get(row.po_line_id), works.get(row.work_id)
        if canonical and work:
            capacity = max(0, min(int(work.ordered), int(work.confirmed), int(canonical['permitted_confirmed_qty']))
                           - int(canonical['committed_qty']))
            ready[row.batch_id] += min(int(row.available), capacity)
    dispatched, received, damaged, review = defaultdict(int), defaultdict(int), defaultdict(int), defaultdict(bool)
    for row in db.session.execute(_received(_shipments(ids))):
        dispatched[row.batch_id] += int(row.qty)
        received[row.batch_id] += min(int(row.qty), int(row.received))
        damaged[row.batch_id] += int(row.damage)
        review[row.batch_id] |= bool(row.unattributed or int(row.received) > int(row.qty))
    result = {}
    for batch in batches:
        ref = references.get(batch.id)
        left = max(0, int(batch.released_qty) - dispatched[batch.id])
        pending = min(left, physical.get(batch.id, (0, 0))[0])
        placed = min(max(0, left - pending), physical.get(batch.id, (0, 0))[1])
        available = min(placed, max(0, int(ready.get(batch.id, 0))))
        code, label, color = _state(batch, pending=pending, placed=placed, ready=available,
            dispatched=dispatched[batch.id], received=received[batch.id], review=review[batch.id])
        result[batch.id] = dict(id=str(batch.id), item_id=str(batch.item_id),
            item=batch.item.item_name, item_code=batch.item.item_code, unit=batch.item.uom_display,
            line=batch.line.name, batch=batch.batch_number, mfg=batch.mfg_date, exp=batch.exp_date,
            production_ref=('PRD-D'+str(batch.direct_output.order_id)+' · Direct Production') if batch.direct_output else
                'PRD-' + str(batch.production_order_id) if batch.production_order_id else
                ('BATCH-' + str(batch.id) if batch.slot_id else tr('Opening stock', 'رصيد افتتاحي')),
            item_ref=ref.item_ref if ref else '', item_ref_count=int(ref.item_ref_count) if ref else 0,
            sales_order_ref=(ref.sales_order_ref or '—') if ref else '—',
            sales_po_ref=(ref.sales_po_ref or ref.factory_po_ref or '—') if ref else '—',
            order_count=int(ref.sales_orders or 0) if ref else 0, po_count=int(ref.po_count or 0) if ref else 0,
            produced=int(batch.produced_qty), quarantine=int(batch.quarantine_qty), released=int(batch.released_qty),
            pending=pending, placed=placed, ready=available, dispatched=dispatched[batch.id],
            received=received[batch.id], damage=damaged[batch.id], rejected=int(batch.rejected_qty),
            receipt_review=review[batch.id], status=label, status_code=code, color=color)
    return result


def _query():
    return (select(Batch).join(Item, Item.id == Batch.item_id)
        .where(ops.visible_batches('finished'), ~Batch.is_run, Batch.status == 'COMPLETED', Batch.produced_qty > 0)
        .options(joinedload(Batch.direct_output),joinedload(Batch.item).joinedload(Item.uom), joinedload(Batch.line)))


def _detail_allocations(batch_id):
    statement = (select(Allocation, Work.item_line_reference, OperationsOrder.operations_ref,
        OperationsOrder.external_po_number, PurchaseOrder.po_ref, LifeCustomerOrder.customer_order_reference)
        .join(Work, Work.id == Allocation.work_id).join(PurchaseOrder, PurchaseOrder.id == Work.po_id)
        .outerjoin(Child, Child.id == Work.child_id)
        .outerjoin(LifeCustomerOrder, LifeCustomerOrder.purchase_order_id == Work.po_id)
        .outerjoin(OperationsOrderLine, OperationsOrderLine.id == Work.sales_line_id)
        .outerjoin(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
        .where(Allocation.batch_id == batch_id, work_scope()).order_by(Allocation.id))
    current = max(1, request.args.get('source_page', 1, type=int))
    size = max(1, min(100, request.args.get('source_size', 10, type=int)))
    # The source pane has its own pagination; normal batch pagination is unchanged.
    total = int(db.session.scalar(select(func.count()).select_from(statement.order_by(None).subquery())))
    rows = []
    for allocation, child, order, sales_po, factory_po, customer_po in db.session.execute(statement.offset((current - 1) * size).limit(size)):
        rows.append(dict(id=str(allocation.id), work_id=str(allocation.work_id), child=child or '—',
            sales_order=order or '—', sales_po=sales_po or factory_po or '—', customer_po=customer_po or '—',
            produced=int(allocation.produced_qty), released=int(allocation.released_qty)))
    return dict(rows=rows, page=current, size=size, total=total, pages=(total + size - 1) // size)


def workspace():
    require('finished')
    q = request.args.get('q', '').strip()[:120]
    line = request.args.get('line_id', type=int)
    state = request.args.get('state', '')
    states = {'': tr('All completed batches', 'جميع الدفعات المكتملة'),
        'QUARANTINE': tr('In Quarantine', 'في الحجر'), 'RELEASED': tr('Released', 'مفرج'),
        'HELD': tr('Quality hold', 'حجز الجودة'), 'EXPIRED': tr('Expired', 'منتهي'),
        'OPENING': tr('Opening stock', 'رصيد افتتاحي')}
    if state not in states:
        state = ''
    criteria = {'QUARANTINE': Batch.produced_qty > Batch.released_qty + Batch.rejected_qty,
        'RELEASED': Batch.released_qty > 0, 'HELD': Batch.held,
        'EXPIRED': Batch.exp_date <= ops.today(),
        'OPENING': Batch.production_order_id.is_(None) & Batch.slot_id.is_(None) & ~Batch.direct_output.has()}
    statement = _query()
    if line:
        statement = statement.where(Batch.line_id == line)
    if state:
        statement = statement.where(criteria[state])
    if q:
        reference_batches = (select(Allocation.batch_id).join(Work, Work.id == Allocation.work_id)
            .join(PurchaseOrder, PurchaseOrder.id == Work.po_id).outerjoin(Child, Child.id == Work.child_id)
            .outerjoin(OperationsOrderLine, OperationsOrderLine.id == Work.sales_line_id)
            .outerjoin(OperationsOrder, OperationsOrder.id == OperationsOrderLine.operations_order_id)
            .where(or_(PurchaseOrder.po_ref.icontains(q, autoescape=True), Work.item_line_reference.icontains(q, autoescape=True),
                OperationsOrder.operations_ref.icontains(q, autoescape=True), OperationsOrder.external_po_number.icontains(q, autoescape=True))))
        statement = statement.where(or_(Item.item_name.icontains(q, autoescape=True),
            Item.item_code.icontains(q, autoescape=True), Batch.batch_number.icontains(q, autoescape=True),
            (('PRD-' + cast(Batch.production_order_id, String))).icontains(q, autoescape=True), Batch.id.in_(reference_batches),
            Batch.direct_output.has(('PRD-D' + cast(DirectOutput.order_id,String) + ' Direct Production').icontains(q,autoescape=True))))
    rows = page(statement.order_by(Batch.id.asc() if request.args.get('sort') == 'oldest' else Batch.id.desc()))
    selected_id = request.args.get('batch_id', type=int)
    selected = None
    all_batches = list(rows.items)
    if selected_id:
        selected = next((batch for batch in all_batches if batch.id == selected_id), None)
        if selected is None:
            selected = db.session.scalar(_query().where(Batch.id == selected_id))
            if selected is None:
                abort(404)
            all_batches.append(selected)
    summary = batch_summaries(all_batches)
    sources = _detail_allocations(selected.id) if selected else None
    history = []
    dispatches = []
    if selected:
        history = list(db.session.scalars(select(ProductionEvent).where(ProductionEvent.batch_id == selected.id)
            .order_by(ProductionEvent.id.desc()).limit(20)))
        dispatch_history = _received(_shipments([selected.id])).subquery('finished_dispatch_history')
        dispatch_rows = (select(dispatch_history.c.dispatch_id, dispatch_history.c.reference,
            dispatch_history.c.dispatch_date, func.sum(dispatch_history.c.qty).label('qty'),
            func.sum(func.least(dispatch_history.c.qty, dispatch_history.c.received)).label('received'),
            func.sum(dispatch_history.c.damage).label('damage'),
            func.max(case((or_(dispatch_history.c.unattributed > 0,
                dispatch_history.c.received > dispatch_history.c.qty), 1), else_=0)).label('unattributed'),
            func.string_agg(func.distinct(dispatch_history.c.receipt_refs), ' · ').label('receipt_refs'))
            .group_by(dispatch_history.c.dispatch_id, dispatch_history.c.reference, dispatch_history.c.dispatch_date)
            .order_by(dispatch_history.c.dispatch_id.desc()).limit(20))
        dispatches = [dict(id=str(row.dispatch_id), reference=row.reference, date=row.dispatch_date,
            qty=int(row.qty), received=min(int(row.received), int(row.qty)), damage=int(row.damage),
            receipt_refs=row.receipt_refs or '—', receipt_review=bool(row.unattributed))
            for row in db.session.execute(dispatch_rows)]
    lines = list(db.session.scalars(select(ProductionLine).where(scope(ProductionLine.id)).order_by(ProductionLine.name)))
    def link(**changes):
        args = request.args.to_dict()
        for key, value in changes.items():
            if value is None:
                args.pop(key, None)
            else:
                args[key] = value
        return url_for('flow.finished', **args)
    return render_template('flow/finished.html', title=tr('Finished Products', 'المنتجات النهائية'),
        mode='finished', rows=rows, selected=summary.get(selected.id) if selected else None,
        summaries=summary, sources=sources, history=history, dispatches=dispatches,
        q=q, line=line, lines=lines, state=state, states=states, link=link)
