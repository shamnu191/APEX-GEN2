"""Live, whole-invoice projection for Celiac Delivery Notes.

The invoice register owns document visibility. The customer delivery ledger owns
net original coverage, including releases against physical replacements.
"""
from collections import defaultdict
import os

from sqlalchemy import and_, func, literal, or_, select, text
from apex_runtime.stock_units import label
from ...extensions import db
from ..customer_delivery.models import (
    BookingInvoiceAllocation, DeliveryCoverage, DeliveryShipment,
    DeliveryReconciliationCoverage, DeliveryReconciliationPhysical, DeliveryPhysical)
from ..customer_delivery.queries import booking_invoice_allocation_subquery, coverage_rows_subquery
from ..inventory.balances import confirmed_return_qty_by_transfer_line_subquery
from ..invoices.models import Invoice, InvoiceLine as IL
from ..invoices.register_queries import authorized_ids
from ..items.models import Item
from ..operations.models import OperationsOrder as PO, OperationsOrderLine as Line, OperationsBooking
from ..po_types.services import celiac_po_type_ids_statement
from ..transfer_out.models import (TransferOut as Transfer, TransferOutLine, TransferOutReturnLine,
                                   TransferOutReplacementOriginalLine as Replacement)


def _internal():
    return func.btrim(func.coalesce(Line.hospital_internal_po, ''))


def eligible_ids(user, area_id=None):
    """Require complete visibility, one real PO and one internal group.

    A retired line cannot contribute money or quantities. Retired lines still
    participate in the register's whole-document access check. Invoiced PO
    quantities may already exhaust the order's original unbilled balance.
    """
    types = celiac_po_type_ids_statement()
    valid = and_(IL.operation_type_snapshot == 'celiac_tender',
                 IL.operations_order_id == Line.operations_order_id,
                 IL.item_id == Line.item_id, Line.line_type == 'NORMAL',
                 Line.is_active, ~Line.is_cancelled, Line.po_type_id.in_(types),
                 or_(IL.po_type_id_snapshot.is_(None), IL.po_type_id_snapshot.in_(types)),
                 _internal() != '', Line.area_id.is_not(None))
    if area_id is not None:
        valid = and_(valid, Line.area_id == area_id)
    source = (select(IL.invoice_id)
              .outerjoin(Line, Line.id == IL.operations_order_line_id)
              .where(IL.invoice_id == Invoice.id, IL.effective_qty > 0)
              .group_by(IL.invoice_id)
              .having(func.bool_and(func.coalesce(valid, False)),
                      func.count(func.distinct(Line.operations_order_id)) == 1,
                      func.count(func.distinct(Line.area_id)) == 1,
                      func.count(func.distinct(_internal())) == 1).correlate(Invoice))
    return authorized_ids(user).where(Invoice.status == 'ACTIVE', ~Invoice.is_deleted, source.exists())


def search(user, area_id, search='', page=1, *, order_id=None, internal_po=None, exclude_ids=None):
    term = str(search or '').strip()[:180]
    stmt = eligible_ids(user, area_id)
    if exclude_ids is not None:
        stmt = stmt.where(Invoice.id.not_in(exclude_ids))
    if term or order_id or internal_po:
        line = (select(IL.id).join(Line, Line.id == IL.operations_order_line_id)
                .join(PO, PO.id == IL.operations_order_id)
                .where(IL.invoice_id == Invoice.id, IL.effective_qty > 0).correlate(Invoice))
        if order_id:
            line = line.where(PO.id == order_id)
        if internal_po:
            line = line.where(_internal() == str(internal_po).strip())
        if term:
            line = line.where(or_(Invoice.invoice_number.icontains(term, autoescape=True),
                                  PO.external_po_number.icontains(term, autoescape=True),
                                  _internal().icontains(term, autoescape=True)))
        stmt = stmt.where(line.exists())
    total = db.session.scalar(select(func.count()).select_from(stmt.subquery()))
    pages = max(1, (total + 9) // 10)
    page = min(pages, max(1, int(page or 1)))
    ids = list(db.session.scalars(stmt.order_by(Invoice.id.desc()).limit(10).offset((page - 1) * 10)))
    return dict(items=load(user, area_id, ids, summary=True) if ids else [], page=page, pages=pages,
                total=total, has_more=page < pages)


def _lock_documents(ids):
    # Match the Operations and invoice transaction lock order.
    ops = list(db.session.scalars(select(IL.operations_order_line_id).where(
        IL.invoice_id.in_(ids), IL.operations_order_line_id.is_not(None))))
    from ..customer_delivery.services import _lock_po_lines
    _lock_po_lines(ops)
    list(db.session.scalars(select(Invoice.id).where(Invoice.id.in_(ids))
                            .order_by(Invoice.id).with_for_update()))
    after = list(db.session.scalars(select(IL.operations_order_line_id).where(
        IL.invoice_id.in_(ids)).order_by(IL.id).with_for_update()))
    if set(after) - set(ops):
        raise ValueError('An invoice changed during selection. Review the invoice lines again.')


def _booking_rows(ids):
    bookings = select(BookingInvoiceAllocation.booking_id).where(
        BookingInvoiceAllocation.invoice_line_id.in_(ids),
        BookingInvoiceAllocation.revoked_correction_id.is_(None),
        BookingInvoiceAllocation.booking_id.is_not(None))
    # Scope by booking so all of that booking's invoices count toward its limit.
    active = booking_invoice_allocation_subquery('cn_booked', booking_ids=bookings, pending=True)
    stmt = (select(active.c.invoice_line_id, OperationsBooking.id,
                   func.coalesce(OperationsBooking.fulfillment_owner_booking_id, OperationsBooking.id),
                   active.c.effective_qty)
            .join(OperationsBooking, OperationsBooking.id == active.c.booking_id)
            .where(active.c.invoice_line_id.in_(ids), active.c.effective_qty > 0,
                   OperationsBooking.status == 'AWAITING_DELIVERY'))
    return db.session.execute(stmt)


def load(user, area_id, invoice_ids, *, lock=False, event_rows=None, summary=False):
    ids = [int(i) for i in invoice_ids]
    if not ids or len(ids) != len(set(ids)) or any(i <= 0 or i >= 2**63 for i in ids):
        raise ValueError('Select one or more distinct invoices.')
    if lock:
        if set(ids) != set(db.session.scalars(authorized_ids(user).where(Invoice.id.in_(ids)))):
            raise ValueError('An invoice is outside your authorized scope.')
        _lock_documents(ids)
    valid = eligible_ids(user, area_id).where(Invoice.id.in_(ids))
    rows = list(db.session.execute(
        select(Invoice.id, Invoice.invoice_number, Invoice.currency, PO.id, PO.external_po_number,
               _internal(), IL.id, Line.id, Item.id, Item.item_code, Item.item_name, Item.stock_uom,
               IL.effective_qty,IL.effective_value)
        .select_from(Invoice).join(IL, IL.invoice_id == Invoice.id)
        .join(Line, Line.id == IL.operations_order_line_id)
        .join(PO, PO.id == IL.operations_order_id).join(Item, Item.id == IL.item_id)
        .where(Invoice.id.in_(valid), IL.effective_qty > 0).order_by(Invoice.id, IL.id)))
    missing = set(ids) - {row[0] for row in rows}
    if missing:
        number = db.session.scalar(select(Invoice.invoice_number).where(
            Invoice.id.in_(authorized_ids(user).where(Invoice.id.in_(missing)))).limit(1))
        if not number:
            raise ValueError('An invoice is outside your authorized scope.')
        raise ValueError(f'Invoice {number} must have active Celiac items in this area on one Sales PO '
                         'with a single nonblank Internal PO Number. Check cancellations and PO lines.')
    lines = [row[6] for row in rows]
    delivered, booked = defaultdict(int), defaultdict(int)
    if not summary or lock:
        current_events = events(lines)
        if event_rows is not None:
            event_rows.extend(current_events)
        for event in current_events:
            delivered[event['invoice_line_id']] += event['qty']
        for line, _, _, qty in _booking_rows(lines):
            booked[line] += int(qty)
    documents = {}
    for iid, number, cur, oid, po, internal, lid, pid, item, code, name, unit, qty, value in rows:
        doc = documents.setdefault(iid, dict(id=iid, number=number, currency=cur, order_id=oid,
            po_number=po, internal_po=internal, qty=0, lines=[]))
        doc['qty'] += int(qty)
        line = dict(id=lid, po_line_id=pid, item_id=item, code=code, name=name,
                    uom=label(unit or 'H87'), qty=int(qty), total_value=int(value*1000))
        if not summary or lock:
            line.update(delivered=delivered[lid], booked=booked[lid])
        doc['lines'].append(line)
    return [documents[i] for i in ids]


def _legacy(ids):
    """Legacy Invoice TROs had no invoice-line ID. Never match an ambiguous item."""
    candidates = select(Transfer.id).where(
        Transfer.source_type == 'Invoice', Transfer.status == 'Confirmed',
        Transfer.source_record_id.in_(select(IL.invoice_id).where(IL.id.in_(ids))),
        ~select(DeliveryShipment.id).where(DeliveryShipment.transfer_out_id == Transfer.id).exists())
    legacy = dict(db.session.execute(select(Transfer.id, Transfer.source_record_id)
                                     .where(Transfer.id.in_(candidates))).all())
    if not legacy:
        return
    lines = defaultdict(list)
    for lid, iid, item in db.session.execute(select(IL.id, IL.invoice_id, IL.item_id)
            .where(IL.invoice_id.in_(set(legacy.values())), IL.effective_qty > 0)):
        lines[iid, item].append(lid)
    returned = confirmed_return_qty_by_transfer_line_subquery('cn_returned')
    returned = returned.element.where(TransferOutReturnLine.transfer_out_line_id.in_(
        select(TransferOutLine.id).where(TransferOutLine.transfer_out_id.in_(legacy)))).subquery()
    original = (select(Transfer.id, TransferOutLine.item_id,
                       TransferOutLine.quantity - func.coalesce(returned.c.returned_qty, 0))
        .join(TransferOutLine, Transfer.id == TransferOutLine.transfer_out_id)
        .outerjoin(returned, returned.c.transfer_out_line_id == TransferOutLine.id)
        .where(Transfer.id.in_(legacy), ~Transfer.replacement_mode))
    replacement = (select(Transfer.id, Replacement.item_id, Replacement.reference_qty)
        .join(Replacement, Transfer.id == Replacement.transfer_out_id)
        .where(Transfer.id.in_(legacy), Transfer.replacement_mode))
    for tid, item, qty in db.session.execute(original.union_all(replacement)):
        targets = lines[legacy[tid], item]
        if qty and len(targets) != 1:
            raise ValueError('Review the original invoice line links for an ambiguous historical transfer.')
        if qty and targets[0] in ids:
            yield tid, targets[0], int(qty)


def events(invoice_line_ids):
    """One net coverage quantity per confirmed transfer and original invoice line."""
    ids = sorted({int(i) for i in invoice_line_ids})
    if not ids:
        return []
    totals = defaultdict(int)
    q = coverage_rows_subquery('cn_net', invoice_line_ids=ids)
    q = select(q).cte('cn_effective')
    direct = (select(q.c.invoice_line_id, q.c.covered_qty, DeliveryShipment.transfer_out_id)
        .join(DeliveryCoverage, DeliveryCoverage.id == q.c.coverage_id)
        .join(DeliveryShipment, DeliveryShipment.id == DeliveryCoverage.shipment_id))
    reconciled = (select(q.c.invoice_line_id, q.c.covered_qty, DeliveryShipment.transfer_out_id)
        .join(DeliveryReconciliationCoverage, DeliveryReconciliationCoverage.id == q.c.reconciliation_coverage_id)
        .join(DeliveryReconciliationPhysical, DeliveryReconciliationPhysical.reconciliation_id ==
              DeliveryReconciliationCoverage.reconciliation_id)
        .join(DeliveryPhysical, DeliveryPhysical.id == DeliveryReconciliationPhysical.delivery_physical_id)
        .join(DeliveryShipment, DeliveryShipment.id == DeliveryPhysical.shipment_id)
        .group_by(q.c.invoice_line_id, q.c.covered_qty, q.c.reconciliation_coverage_id,
                  DeliveryShipment.transfer_out_id))
    grouped = defaultdict(set)
    paths = direct.add_columns(literal(None)).union_all(reconciled.add_columns(q.c.reconciliation_coverage_id))
    for line, qty, tid, cid in db.session.execute(paths):
        if cid is None:
            totals[tid, line] += int(qty)
        else:
            grouped[line, int(qty), cid].add(tid)
    for (line, qty, _), transfer_ids in grouped.items():
        if len(transfer_ids) > 1:
            raise ValueError('Review this reconciliation across multiple transfers before creating the note.')
        totals[next(iter(transfer_ids)), line] += qty
    for tid, line, qty in _legacy(ids):
        totals[tid, line] += qty
    if not totals:
        return []
    metadata = {row.id: row for row in db.session.execute(select(Transfer.id, Transfer.transfer_ref,
        Transfer.transfer_date, Transfer.confirmed_at, Transfer.confirmed_by, Transfer.created_by)
        .where(Transfer.id.in_({key[0] for key in totals}), Transfer.status == 'Confirmed'))}
    result = []
    for (tid, lid), qty in totals.items():
        transfer = metadata[tid]
        result.append(dict(transfer_id=tid, reference=transfer.transfer_ref, date=transfer.transfer_date,
            created_at=transfer.confirmed_at, actor_id=transfer.confirmed_by or transfer.created_by,
            invoice_line_id=lid, qty=qty))
    return sorted(result, key=lambda row: (row['created_at'], row['transfer_id'], row['invoice_line_id']))


def attached(invoice_ids, *, details=False):
    """Called after canonical invoice locks. The bridge also protects upgraded rows."""
    ids = sorted(set(invoice_ids))
    if not ids:
        return {}
    if os.getenv('APEX_ROLLOUT_STAGE', '').strip().lower() == 'bridge' and not db.session.scalar(
            text("SELECT to_regclass('public.celiac_note_invoices') IS NOT NULL")):
        return {}
    result = db.session.execute(text("""
        SELECT a.invoice_id, n.id, n.reference, n.hospital, n.area, n.internal_po FROM celiac_note_invoices a
        JOIN celiac_notes n ON n.id = a.note_id
        WHERE a.active AND n.status = 'ACTIVE' AND a.invoice_id = ANY(:ids)
    """), {'ids': ids})
    return {row.invoice_id: (row if details else row.id) for row in result}


def check_unbooked(invoice_ids):
    """An awaiting external offer must finish or release its invoice first."""
    from ..delivery_requests.models import DeliveryRequest as R, DeliveryRequestOffer as O, DeliveryRequestOfferLine as L
    statement = (select(Invoice.invoice_number).select_from(BookingInvoiceAllocation)
        .join(IL, IL.id == BookingInvoiceAllocation.invoice_line_id)
        .join(Invoice, Invoice.id == IL.invoice_id)
        .join(L, L.id == BookingInvoiceAllocation.delivery_request_offer_line_id)
        .join(O, O.id == L.offer_id)
        .join(R, R.id == O.delivery_request_id)
        .where(IL.invoice_id.in_(invoice_ids), BookingInvoiceAllocation.revoked_correction_id.is_(None),
               O.workflow_cycle == R.workflow_cycle, O.status == 'AWAITING_RESPONSE',
               or_(O.expires_at.is_(None), O.expires_at > func.current_timestamp())).limit(1))
    number = db.session.scalar(statement)
    if number:
        raise ValueError(f'Invoice {number} has a pending Warehouse proposal. Complete or release that proposal first.')


def require_independent(invoice_ids):
    """Changing the document behind a reviewed note requires releasing it first."""
    from ..invoices.services import InvoiceValidationError
    if attached(invoice_ids):
        raise InvoiceValidationError('This invoice belongs to an active Celiac Delivery Note. '
                                     'Review and release the invoice there before changing its coverage.')


def validate_transfer(groups):
    """Only permit original quantities promised by this precise live booking.

    The warehouse may supply replacement stock and may split a shipment. The
    limit stays in original units at the invoice-line and fulfillment-owner pair.
    """
    source_ids = {row['source']['document_id'] for group in groups for row in group['coverage']
                  if row['source']['kind'] == 'INVOICE'}
    protected = attached(source_ids)
    if not protected:
        return False
    from ..invoices.services import InvoiceValidationError
    requested = defaultdict(int)
    for group in groups:
        for row in group['coverage']:
            source = row['source']
            if source['kind'] == 'INVOICE' and source['document_id'] in protected:
                requested[source['line_id'], group.get('booking_id')] += row['qty']
    available = defaultdict(int)
    for line_id, _, owner, qty in _booking_rows({key[0] for key in requested}):
        available[line_id, owner] += int(qty)
    if any(not owner or qty > available[line, owner] for (line, owner), qty in requested.items()):
        raise InvoiceValidationError('Use the confirmed booking linked to this Celiac Delivery Note. '
                                     'Only its outstanding invoice lines and quantities can be delivered.')
    return True
