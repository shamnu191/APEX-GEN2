"""Read-only Procurement report projections. No readiness/stock lifecycle writes.

Amounts use ready_details_statement's canonical FIFO/cancellation/dispatch gates.
Valid cumulative Ready = effective dispatched + currently dispatchable Ready.
Original staged and released amounts remain separately visible in the breakdown.
"""
from collections import defaultdict
from decimal import Decimal
from itertools import islice
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from .comments import comment_report_records
from .ready_queries import ready_details_statement

SUMMARY_HEADERS = [
    'PO Number', 'PO Line', 'Supplier', 'Item Code', 'NUPCO Code', 'Item Name', 'Ordered Quantity',
    'Ready Status', 'Ready Quantity', 'Total Ready Quantity', 'Ready to Dispatch Quantity',
    'Dispatched Quantity', 'In Transit Quantity', 'Already Received Quantity', 'Remaining PO Quantity',
    'Quantity Reconciliation', 'Remaining PO Quantity Basis',
]
REPORT_TEXT_COLUMNS = {
    'PO ID', 'PO Number', 'PO Line', 'Item Code', 'NUPCO', 'NUPCO Code',
    'Ready Reference', 'Order Request Number', 'Related PO Number', 'Related PO Line',
}
REPORT_WRAP_COLUMNS = {
    'General PO Comments', 'PO Line Comments', 'Ready Quantity', 'Quantity Reconciliation',
    'Remaining PO Quantity Basis', 'Item Name', 'Item', 'Request Remarks', 'Remarks', 'Supplier Remarks',
}
REPORT_WIDTHS = {
    'PO Number': 23, 'PO Line': 12, 'NUPCO Code': 23, 'Item Name': 40,
    'General PO Comments': 48, 'PO Line Comments': 48, 'Ready Quantity': 46,
    'Quantity Reconciliation': 46, 'Remaining PO Quantity Basis': 40,
}


def readiness_projection(rows):
    """Aggregate exact Ready identities, never multiplied shipment/batch joins."""
    details, groups, seen = [], defaultdict(list), set()
    for raw in rows:
        row = dict(raw)
        key = int(row['ready_line_id'])
        if key in seen:
            continue
        seen.add(key)
        staged = Decimal(str(row['staged_qty'] or 0))
        released = Decimal(str(row['released_qty'] or 0))
        dispatched = Decimal(str(row['dispatched_qty'] or 0))
        raw_qty = Decimal(str(row['raw_ready_qty'] or 0))
        active = Decimal(str(row['active_ready_qty'] or 0))
        if min(staged, released, dispatched, raw_qty, active) < 0 or active > raw_qty or released + dispatched > staged:
            raise ValueError('Ready record balances are inconsistent; review the canonical readiness record before exporting.')
        valid = dispatched + active
        status = ('Review Required' if raw_qty > active else 'Partially Dispatched' if active and dispatched
                  else 'Ready' if active else 'Dispatched' if dispatched else 'Released' if released else 'Not Eligible')
        row.update(ready_qty=staged, valid_ready_qty=valid, ready_to_dispatch_qty=active,
                   effective_dispatched_qty=dispatched, unavailable_qty=max(staged-released-valid, Decimal(0)),
                   ready_status=status)
        details.append(row)
        groups[int(row['line_id'])].append(row)
    summaries = {}
    for key, entries in groups.items():
        total = sum((r['valid_ready_qty'] for r in entries), Decimal(0))
        active = sum((r['ready_to_dispatch_qty'] for r in entries), Decimal(0))
        dispatched = sum((r['effective_dispatched_qty'] for r in entries), Decimal(0))
        status = ('Review Required' if any(r['ready_status'] == 'Review Required' for r in entries)
                  else 'Partially Dispatched' if active and dispatched else 'Ready' if active
                  else 'Dispatched' if dispatched else 'Released')
        latest = max(entries, key=lambda r: int(r['ready_line_id']))
        summaries[key] = {'status': status, 'latest_ready_qty': latest['ready_qty'],
            'total_ready_qty': total, 'ready_to_dispatch_qty': active, 'dispatched_qty': dispatched}
    return summaries, details


def readiness_by_identity(po_ids, *, line_ids=()):
    po_ids = {int(v) for v in po_ids if v is not None}
    line_ids = {int(v) for v in line_ids if v is not None}
    if not po_ids or not line_ids:
        return {}, []
    source = ready_details_statement(po_line_ids=tuple(sorted(line_ids))).subquery('proc_report_ready')
    stmt = select(source).where(source.c.po_id.in_(po_ids)).order_by(source.c.po_id, source.c.line_id, source.c.ready_line_id)
    return readiness_projection(db.session.execute(stmt).mappings())


def summary_values(summaries, line_id):
    """One consistent set of current canonical values for every report entry."""
    row = summaries.get(int(line_id)) if line_id is not None else None
    if not row:
        return tuple('' for _ in SUMMARY_HEADERS)
    return (
        row['po_ref'], str(row.get('line_number') or ''), row.get('supplier_name') or '',
        str(row.get('item_code') or ''), str(row.get('nupco_code') or ''), row.get('item_name') or '',
        row['ordered_qty'], row.get('status', 'Not Ready'), row.get('ready_details', ''),
        row.get('total_ready_qty', 0), row.get('ready_to_dispatch_qty', 0),
        row['dispatched_qty'], row['in_transit_qty'], row['already_received_qty'],
        row['remaining_po_qty'], row['reconciliation_notes'], row['remaining_basis'],
    )


def _quantity_text(value):
    return format(Decimal(str(value)), 'f').rstrip('0').rstrip('.') if Decimal(str(value)) % 1 else str(int(value))


def _ready_text(entries):
    """Original distinct readiness references, not a misleading latest-entry total."""
    lines = []
    for row in sorted(entries, key=lambda r: int(r['ready_line_id'])):
        day = row['ready_date'].strftime('%d %b %Y') if row.get('ready_date') else ''
        text = (f"{row['ready_ref']}: {_quantity_text(row['ready_qty'])}"
                f" | {day} | {row['ready_status']}"
                f" | Dispatched {_quantity_text(row['effective_dispatched_qty'])}"
                f" | To dispatch {_quantity_text(row['ready_to_dispatch_qty'])}")
        if row['released_qty']:
            text += f" | Released {_quantity_text(row['released_qty'])}"
        if row['unavailable_qty']:
            text += f" | Review {_quantity_text(row['unavailable_qty'])}"
        lines.append(text)
    return '\n'.join(lines)


class UnifiedReportRow(list):
    """Optional formatting metadata consumed by the existing Excel writer."""
    excel_is_continuation = False
    excel_row_height = 30


def _wrapped_chunks(text, width, *, max_lines=24):
    # Excel cannot show an arbitrarily large cell in a row (409 pt maximum).
    # Keep every character using explicitly marked SAME-SHEET continuation rows.
    # No PO quantities are repeated on a continuation row.
    text = str(text or '')
    if not text:
        return [''], [1]
    width = max(12, int(width) - 4)
    pieces, line_counts, start, used, column = [], [], 0, 1, 0
    for index, char in enumerate(text):
        cost = 2 if ord(char) > 0x2fff else 1
        if char == '\n':
            used += 1; column = 0
        else:
            column += cost
            if column > width:
                used += 1; column = cost
        # Stay well below the Excel cell character limit as well as row height.
        if used > max_lines or index - start >= 12000:
            pieces.append(text[start:index]); line_counts.append(max_lines)
            start = index; used = 1; column = 0
    pieces.append(text[start:]); line_counts.append(used)
    return pieces, line_counts


def unified_rows(headers, rows, indexes):
    from SIERRA_HEALTHCARE.app.core.excel import _column_width, _is_long_text_header
    text_indexes = {i for i,h in enumerate(headers) if h in REPORT_WRAP_COLUMNS or 'comment' in h.lower() or _is_long_text_header(h)}
    identity_indexes = {i for i,h in enumerate(headers) if h in REPORT_TEXT_COLUMNS}
    for raw in rows:
        values = list(raw)
        if len(values) <= max(indexes, default=-1):
            raise ValueError('Procurement report row does not match its column definition.')
        values = [values[i] for i in indexes]
        chunks, lengths = {}, {}
        for i in text_indexes:
            chunks[i], lengths[i] = _wrapped_chunks(values[i], REPORT_WIDTHS.get(headers[i], _column_width(headers[i])))
        parts = max([len(v) for v in chunks.values()] or [1])
        for part in range(parts):
            data = values.copy() if part == 0 else [values[i] if i in identity_indexes else None for i in range(len(values))]
            lines = 1
            for i, pieces in chunks.items():
                data[i] = pieces[part] if part < len(pieces) else ''
                if part < len(pieces):
                    lines = max(lines, lengths[i][part])
            label = 'Data' if part == 0 else f'Text continuation {part + 1}/{parts} (no quantities)'
            row = UnifiedReportRow([*data, label])
            row.excel_is_continuation = part > 0
            row.excel_row_height = min(390, max(30, 16 + lines * 14))
            yield row


class ProcurementReportSupplement:
    """Fresh batch projections. All requested information stays in the main sheet.

    Existing callers retain the same collect/xlsx API; no new comment storage,
    inventory writes, cross-workspace queries, or auxiliary report sheets.
    """
    def collect(self, po_ids, *, line_ids=()):
        from .reporting_flow import fulfilment_by_identity
        po_ids = tuple(sorted({int(v) for v in po_ids if v is not None}))
        line_ids = tuple(sorted({int(v) for v in line_ids if v is not None}))
        records = comment_report_records(po_ids, line_ids=line_ids)
        po_map, line_map = defaultdict(list), defaultdict(list)
        seen = set()
        for row in records:
            if row['id'] in seen:
                continue
            seen.add(row['id'])
            value = f"{row['created']} — {row['author']}: {row['text']}"
            if row.get('edited'):
                value += f" [Edited {row['edited']}]"
            (po_map if row['line_id'] is None else line_map)[row['po_id'] if row['line_id'] is None else row['line_id']].append(value)
        summaries, ready = readiness_by_identity(po_ids, line_ids=line_ids)
        flows = fulfilment_by_identity(po_ids, line_ids=line_ids)
        by_line = defaultdict(list)
        for row in ready:
            by_line[int(row['line_id'])].append(row)
        for line_id, row in flows.items():
            ready_summary = summaries.get(line_id, {})
            # Ready-linked dispatch is not necessarily ALL dispatch for a line.
            row.update({k: v for k,v in ready_summary.items() if k != 'dispatched_qty'})
            row['ready_dispatched_qty'] = ready_summary.get('dispatched_qty', 0)
            row['ready_details'] = _ready_text(by_line.get(line_id, []))
        return ({k: '\n'.join(v) for k,v in po_map.items()},
                {k: '\n'.join(v) for k,v in line_map.items()}, flows)

    def sheets(self):
        return []

    def append_to(self, workbook):
        # Existing analytics retain their own sheets. Never append comment or
        # flow sheets: their PO-backed rows are enriched in place below.
        return None

    def xlsx(self, headers, rows, **kwargs):
        from SIERRA_HEALTHCARE.app.core.excel import xlsx_response_bytes
        aliases = {'PO Comments': 'General PO Comments', 'Line Comments': 'PO Line Comments'}
        normalized = [aliases.get(h, h) for h in headers]
        # Canonical appended fields replace same-name values without moving the
        # original columns or duplicating Dispatched/Ordered/identifier headers.
        unique = list(dict.fromkeys(normalized))
        indexes = [len(normalized) - 1 - normalized[::-1].index(h) for h in unique]
        filters = dict(kwargs.pop('filters', {}) or {})
        filters['Quantity basis'] = 'Cumulative per PO line; not additive across repeated Ready/Shipment/Receipt rows.'
        filters['Remaining PO Quantity'] = 'Canonical ordered less effective cancellations; separate from dispatch/receipt balances.'
        kwargs.pop('extra_sheets', None)
        return xlsx_response_bytes(
            [*unique, 'Report Row'], unified_rows(unique, rows, indexes), filters=filters,
            text_columns=REPORT_TEXT_COLUMNS, wrap_columns=REPORT_WRAP_COLUMNS | {'Report Row'},
            column_widths={**REPORT_WIDTHS, 'Report Row': 29}, **kwargs)

    def close(self):
        pass


def enrich_analytics_rows(rows, supplement):
    """Annotate existing PO-backed analytics rows via canonical IDs, not PO text.

    Item-only aggregate sheets intentionally stay unchanged: they do not identify
    one PO/line. The caller supplies only the rows its analytics scope authorized.
    """
    from .models import PurchaseOrderLine
    from SIERRA_HEALTHCARE.app.modules.shipments.models import ShipmentLine
    cursor = iter(rows)
    while True:
        batch = [dict(row) for row in islice(cursor, 350)]
        if not batch:
            return
        po_line_ids = {int(row['PO LINE ID']) for row in batch if row.get('PO LINE ID') is not None}
        shipment_ids = {int(row['SHIPMENT LINE ID']) for row in batch if row.get('SHIPMENT LINE ID') is not None}
        shipments = {}
        if shipment_ids:
            shipments = {int(row.id): row.purchase_order_line_id for row in db.session.execute(
                select(ShipmentLine.id, ShipmentLine.purchase_order_line_id).where(ShipmentLine.id.in_(shipment_ids)))}
            po_line_ids.update(int(v) for v in shipments.values() if v is not None)
        identities = {int(row.id): (int(row.purchase_order_id), row.line_number) for row in db.session.execute(
            select(PurchaseOrderLine.id, PurchaseOrderLine.purchase_order_id, PurchaseOrderLine.line_number)
            .where(PurchaseOrderLine.id.in_(po_line_ids)))} if po_line_ids else {}
        po_comments, line_comments, ready = supplement.collect([v[0] for v in identities.values()], line_ids=identities)
        for row in batch:
            line_id = row.get('PO LINE ID')
            if line_id is None:
                line_id = shipments.get(int(row['SHIPMENT LINE ID'])) if row.get('SHIPMENT LINE ID') is not None else None
            pair = identities.get(int(line_id)) if line_id is not None else None
            row['PO Line'] = str(pair[1] or '') if pair else ''
            row['General PO Comments'] = po_comments.get(pair[0], '') if pair else ''
            row['PO Line Comments'] = line_comments.get(int(line_id), '') if pair else ''
            row.update(zip(SUMMARY_HEADERS, summary_values(ready, line_id)))
            yield row
