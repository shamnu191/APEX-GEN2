"""Healthcare CSV datasets, all keyed by the same ordered invoice IDs."""
from collections import defaultdict
import json

from flask import g
from sqlalchemy import case, func, literal, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by

from ...extensions import db
from ...core.models import User
from ..customer_delivery.queries import invoice_reconciliation_evidence
from ..items.models import Item
from ..operations.models import OperationsOrder, OperationsOrderLine
from . import reference_workflow as reference_rules
from .models import (Invoice, InvoiceLine, InvoiceHistory, InvoiceRemark, InvoicePayment,
                     InvoiceCancellation, InvoiceCancellationLine)
from .operations_services import (_date_display, _time_display, _public_history, _card,
                                  _base_register, REFERENCE_LABELS)
from .register_services import matching_query, _order_columns
from . import register_queries
from .services import InvoiceValidationError


EXTRA_FIELDS = (
    ('ASN Added Date', 'asn_added_at', 'date'),
    ('GR Added Date', 'gr_added_at', 'date'),
    ('Proforma Added Date', 'proforma_added_at', 'date'),
    ('GR Received Date/Time', 'gr_received_at', 'time'),
    ('Marketplace Status', 'marketplace_status', 'raw'),
    ('Marketplace Added Date', 'marketplace_added_at', 'date'),
    ('Marketplace Approved Date', 'marketplace_approved_at', 'date'),
    ('Hospital Portal Status', 'hospital_portal_status', 'raw'),
    ('Hospital Portal Reference', 'hospital_portal_reference', 'raw'),
    ('Hospital Portal Added Date', 'hospital_portal_added_at', 'date'),
    ('Hospital Approval Status', 'hospital_effective_status', 'raw'),
    ('Historical Hospital Approval Reference', 'hospital_approval_reference', 'raw'),
    ('Hospital Approval Added Date', 'hospital_approval_added_at', 'date'),
    ('Payment Reference', 'payment_reference', 'raw'),
    ('Payment Added Date', 'payment_added_at', 'date'),
    ('Original Quantity', 'original_qty', 'raw'),
    ('Effective Quantity', 'total_qty', 'raw'),
    ('Review Required', 'review_required', 'raw'),
    ('External Reconciliation Required', 'external_reconciliation_required', 'raw'),
    ('SUS Number — Legacy Reference', 'sus_number', 'raw'),
    ('Derived Workflow Position', 'reference_status', 'reference'),
    ('Next Action', 'next_action_label', 'raw'),
    ('Next Action Code', 'next_action_key', 'raw'),
    ('ASN Status', 'asn_effective_status', 'raw'),
    ('Proforma ASN Status', 'proforma_effective_status', 'raw'),
    ('RGR Status', 'rgr_effective_status', 'raw'),
    ('NUPCO GR Status', 'nupco_gr_effective_status', 'raw'),
    ('NUPCO Invoice Status', 'nupco_invoice_effective_status', 'raw'),
    ('Customer Name', 'customer_name', 'raw'),
    ('City', 'city', 'raw'),
    ('Customer Reference', 'customer_reference', 'raw'),
    ('Cancellation Date', 'cancelled_at', 'time'),
    ('Cancelled By', 'cancelled_by', 'raw'),
    ('Cancellation Reason', 'cancel_reason', 'raw'),
    ('Deleted', 'is_deleted', 'raw'),
    ('Deleted Date', 'deleted_at', 'time'),
    ('Deleted By', 'deleted_by_name', 'raw'),
    ('Deleted By User ID', 'deleted_by_user_id', 'raw'),
    ('Deletion Reason', 'deletion_reason', 'raw'),
    ('Deletion Reference', 'deletion_reference', 'raw'),
    ('Invoice Quantity Including Cancellations', 'pre_cancellation_qty', 'raw'),
    ('Effective Invoice Workflow', 'workflow_families', 'families'),
    ('Marketplace ASN PO', 'marketplace_asn_po', 'raw'),
    ('ASN Number', 'asn_number', 'raw'),
    ('Proforma Invoice Number', 'proforma_number', 'raw'),
)

HEADERS = {
    'register': [
        'PO Number', 'PO Line', 'Invoice Number', 'E-Inv Number', 'Invoice Date', 'Operation Type',
        'Facility', 'Area', 'ASN / Proforma Number', 'ASN Delivery Date', 'GR Status', 'RGR Number',
        'RGR Added Date', 'Marketplace Reference', 'GR Number', 'NUPCO GR Number',
        'NUPCO GR Added Date', 'NUPCO Invoice Number', 'NUPCO Invoice Added Date',
        'Issued Invoice Value Incl VAT', 'Effective Invoice Value Incl VAT', 'Currency',
        'Payment Status', 'Payment Date', 'Current Workflow Status', 'Pending Days',
        'Cancellation Status', 'Remarks'] + [field[0] for field in EXTRA_FIELDS] + [
        'Invoice Value Including Cancellations Incl VAT', 'Invoice ID'],
    'lines': [
        'PO Number', 'PO Line', 'Invoice Number', 'Item Code', 'Item Name', 'Invoice Date',
        'Original Qty', 'Effective Qty', 'Line Reference', 'Unit Price Excl VAT', 'VAT (%)',
        'Issued Value Incl VAT', 'Effective Value Incl VAT', 'Issued Unit Price Incl VAT',
        'Financial Review', 'Invoice ID', 'Invoice Line ID', 'Actual PO Type', 'PO Type ID',
        'Effective Workflow', 'Marketplace ASN PO', 'Sales Order ID', 'Sales Order Line ID',
        'Item ID'],
    'cancellations': [
        'Invoice Number', 'Cancellation Reference', 'Type', 'Cancelled By', 'Date/Time', 'Reason',
        'Item Code', 'Item Name', 'Cancelled Qty', 'Remaining Qty', 'Cancelled Value Incl VAT',
        'External Reconciliation Required', 'Reconciliation Reason', 'Cancellation ID',
        'Cancellation Line ID', 'Invoice ID', 'Invoice Line ID',
        'Cancellation Line Reference', 'Item ID'],
    'remarks': [
        'Invoice Number', 'Remark Reference', 'Remarker', 'Date/Time', 'Remark', 'Legacy',
        'Invoice ID', 'Remark ID'],
    'history': [
        'Invoice Number', 'History Reference', 'Action', 'User', 'Date/Time', 'Previous Values',
        'New Values', 'Reason', 'Invoice ID', 'History ID'],
    'payments': [
        'Invoice Number', 'Payment Reference', 'Status', 'External Reference', 'Amount',
        'Payment Date', 'User', 'Legacy', 'Invoice ID', 'Payment ID', 'Invoice Line ID'],
}


def _extra(row, card, key, kind):
    value = row[key]
    if kind == 'date':
        return _date_display(value)
    if kind == 'time':
        return _time_display(value)
    if kind == 'reference':
        return REFERENCE_LABELS.get(value, value)
    if kind == 'families':
        return ' + '.join(reference_rules.FAMILY_LABELS.get(f, f)
                          for f in reference_rules.families_for(row))
    return card.get(key) if key == 'hospital_portal_status' else value


def _register(user, filters, sort, money):
    # Materialize only the authorized IDs. Derive workflow, amounts and
    # cancellation status once for the entire snapshot, including when
    # filtering on an aggregate. No repeated per-window register plans.
    projected = register_queries.requires_projection(filters)
    candidates = (register_queries.candidate_ids(user, filters) if projected
                  else matching_query(user, filters))
    matches = candidates.cte('csv_candidates').prefix_with('MATERIALIZED')
    ids = select(matches.c.id)
    register = _base_register(user, invoice_ids=ids,
                              include_delivery=bool(filters.get('delivery_status')),
                              include_transfer_refs=False)
    if projected:
        from .operations_services import _filters_query
        register = _filters_query(register, filters).subquery('filtered_csv')

    # These projections each emit at most one record per invoice. Never join
    # raw children into the financial aggregate or collect all details in RAM.
    refs = (select(InvoiceLine.invoice_id.label('id'),
                   func.coalesce(OperationsOrder.external_po_number, '').label('po'),
                   OperationsOrderLine.line_number.label('line'))
            .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
            .join(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
            .outerjoin(OperationsOrder, OperationsOrder.id == InvoiceLine.operations_order_id)
            .where(InvoiceLine.invoice_id.in_(ids), OperationsOrderLine.line_number.is_not(None),
                   or_(Invoice.status == 'CANCELLED', InvoiceLine.effective_qty > 0))
            .distinct().subquery())
    delimiter = aggregate_order_by(literal(', '), refs.c.po, refs.c.line)
    lines = (select(refs.c.id, case(
        (func.count(func.distinct(refs.c.po)) > 1,
         func.string_agg(refs.c.po + ' / ' + refs.c.line, delimiter)),
        else_=func.string_agg(refs.c.line, delimiter)).label('csv_lines'))
        .group_by(refs.c.id).subquery())
    remarks = (select(InvoiceRemark.invoice_id.label('id'), func.string_agg(
        InvoiceRemark.text, aggregate_order_by(literal('\n\n'), InvoiceRemark.id.desc())).label('csv_remarks'))
        .where(InvoiceRemark.invoice_id.in_(ids), InvoiceRemark.removed_at.is_(None))
        .group_by(InvoiceRemark.invoice_id).subquery())
    stmt = (select(register, lines.c.csv_lines, remarks.c.csv_remarks)
            .outerjoin(lines, lines.c.id == register.c.id).outerjoin(remarks, remarks.c.id == register.c.id)
            .order_by(*_order_columns(register, sort)))
    return _register_rows(stmt, money)


def _register_rows(stmt, money):
    with db.session.execute(stmt.execution_options(yield_per=32)) as records:
        for row in records.mappings():
            card = _card(row, money=money)
            yield [
                card['po_number'], row['csv_lines'], card['invoice_number'], card['e_inv_number'],
                card['invoice_date_display'], card['operation_label'], card['facility'], card['area'],
                card['asn_proforma_number'], card.get('asn_schedule') or _date_display(row['asn_delivery_date']), card['gr_status_label'],
                row['rgr_number'], _date_display(row['rgr_added_at']), row['marketplace_reference'],
                row['gr_number'], row['nupco_gr_number'], _date_display(row['nupco_gr_added_at']),
                row['nupco_invoice_number'], _date_display(row['nupco_invoice_added_at']),
                row['issued_value'] if money else None, row['invoice_value'] if money else None,
                card['currency'], card['payment_status'], _date_display(row['payment_date']),
                card['workflow_label'], card['pending_days'], card['cancellation_status'], row['csv_remarks'],
                *(_extra(row, card, key, kind) for _, key, kind in EXTRA_FIELDS),
                row['pre_cancellation_value'] if money else None, row['id'],
            ]


def _history(records, user, money):
    for batch in records.partitions(100):
        by_invoice = defaultdict(list)
        for _, _, h in batch:
            by_invoice[h.invoice_id].append({'id': h.id, 'previous': h.previous_values, 'new': h.new_values})
        evidence = {entry['id']: entry for identity, entries in by_invoice.items()
                    for entry in invoice_reconciliation_evidence(entries, identity, user=user)}
        for number, _, h in batch:
            values = evidence[h.id]
            yield [number, h.history_ref, h.action, h.actor_name, _time_display(h.created_at),
                   json.dumps(_public_history(values['previous'], money), ensure_ascii=False),
                   json.dumps(_public_history(values['new'], money), ensure_ascii=False),
                   h.reason, h.invoice_id, h.id]


def _lines(matches, sort, money):
    # The public hybrid SQL expressions use the same rounded VAT and
    # historical review rules as the authoritative register. No joined
    # object graphs, expired relationships or client-side parent ranking.
    line = InvoiceLine
    amounts = ((line.net_unit_price, line.vat_rate, line.line_value, line.effective_value, line.unit_price)
               if money else (literal(None),) * 5)
    statement = (select(
        OperationsOrder.external_po_number, OperationsOrderLine.line_number,
        Invoice.invoice_number, Item.item_code, Item.item_name, Invoice.invoice_date,
        line.invoice_qty, line.effective_qty, line.line_ref, *amounts,
        line.financial_review_required, line.invoice_id, line.id, line.po_type_name_snapshot,
        line.po_type_id_snapshot, line.workflow_family_snapshot, line.operation_type_snapshot,
        line.operations_order_id, line.operations_order_line_id, line.item_id)
        .select_from(matches)
        .join(Invoice, Invoice.id == matches.c.id)
        .join(line, line.invoice_id == matches.c.id)
        .join(Item, Item.id == line.item_id)
        .outerjoin(OperationsOrder, OperationsOrder.id == line.operations_order_id)
        .outerjoin(OperationsOrderLine, OperationsOrderLine.id == line.operations_order_line_id)
        .order_by(*_order_columns(matches, sort), line.id))
    with db.session.execute(statement.execution_options(yield_per=512)) as result:
        for record in result:
            row = list(record)
            row[5] = _date_display(row[5])
            if money and row[14]:
                row[9] = row[10] = 'Requires Review'
            family = row[19]
            row[19] = reference_rules.FAMILY_LABELS.get(family, family)
            row[20] = row[20] == 'marketplace' and family == 'asn'
            yield row


def _details(dataset, user, ids, rank, money):
    model = {'cancellations': InvoiceCancellation, 'remarks': InvoiceRemark,
             'history': InvoiceHistory, 'payments': InvoicePayment}[dataset]
    stmt = (select(Invoice.invoice_number, Invoice.invoice_date, model).select_from(Invoice)
            .join(model, model.invoice_id == Invoice.id).where(Invoice.id.in_(ids))
            .order_by(case(rank, value=Invoice.id), model.id))
    if dataset == 'cancellations':
        stmt = (stmt.add_columns(InvoiceCancellationLine, Item)
                .join(InvoiceCancellationLine, InvoiceCancellationLine.cancellation_id == model.id)
                .join(InvoiceLine, InvoiceLine.id == InvoiceCancellationLine.invoice_line_id)
                .join(Item, Item.id == InvoiceLine.item_id)
                .where(InvoiceLine.invoice_id == Invoice.id).order_by(InvoiceCancellationLine.id))
    elif dataset == 'remarks':
        stmt = stmt.where(InvoiceRemark.removed_at.is_(None))
    # A single invoice can itself have many thousands of lines or history
    # entries. Its child cursor must be batched independently of the parents.
    with db.session.execute(stmt.execution_options(yield_per=200)) as result:
        if dataset == 'history':
            yield from _history(result, user, money)
            return
        for number, day, record, *details in result:
            if dataset == 'cancellations':
                line, item = details
                yield [number, record.cancellation_ref, record.mode, record.actor_name,
                       _time_display(record.created_at), record.reason, item.item_code, item.item_name,
                       line.cancelled_qty, line.remaining_qty, line.amount if money else None,
                       record.external_reconciliation_required, record.reconciliation_reason, record.id,
                       line.id, record.invoice_id, line.invoice_line_id, line.cancellation_line_ref, item.id]
            elif dataset == 'remarks':
                yield [number, record.remark_ref, 'Legacy author unconfirmed' if record.legacy else record.actor_name,
                       _time_display(record.created_at) or 'Date not recorded', record.text, record.legacy,
                       record.invoice_id, record.id]
            else:
                yield [number, record.payment_ref, record.status, record.external_reference,
                       record.amount if money else None, _date_display(record.payment_date),
                       'Legacy author unconfirmed' if record.legacy else record.actor_name, record.legacy,
                       record.invoice_id, record.id, record.invoice_line_id]


def export_rows(user, filters, dataset, money):
    """Validate filters before sending headers. Page size never truncates a CSV."""
    if dataset not in HEADERS:
        raise InvoiceValidationError('Choose a valid invoice CSV report.')
    sort = filters.get('sort') or 'newest'
    if sort not in ('newest', 'oldest', 'oldest_pending'):
        raise InvoiceValidationError('Choose a valid invoice sort order.')
    if dataset == 'register':
        return _register(user, filters, sort, money)
    matches = matching_query(user, filters).subquery('csv_matches')
    if dataset == 'lines':
        return _lines(matches, sort, money)
    ordered = select(matches.c.id).order_by(*_order_columns(matches, sort))

    actor_id = int(user.id)

    def batches():
        # The authenticated request has ended. Do not keep expired ORM instances
        # or a Sales profile from the audit transaction across that boundary.
        g.pop(f'sales_profile_{actor_id}', None)
        actor = db.session.get(User, actor_id)
        with db.session.execute(ordered.execution_options(yield_per=200)) as result:
            for ids in result.scalars().partitions(200):
                rank = {identity: i for i, identity in enumerate(ids)}
                yield from _details(dataset, actor, ids, rank, money)

    return batches()
