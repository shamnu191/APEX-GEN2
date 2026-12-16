"""Streaming Open Orders export from the same line/stage/filter projection."""
from flask import request, send_file
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.excel import xlsx_response_bytes, excel_report_filename
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from .models import PurchaseOrder
from .queries import open_purchase_orders_statement
from .open_progress import (QUANTITIES, STATUS_LABELS, progress_lines_statement,
                            progress_totals_statement)


def export_open_orders():
    query = request.args.get('q', '').strip()
    supplier = request.args.get('supplier', '').strip()
    status = request.args.get('status', '').strip().upper()
    from apex_runtime.report_filters import validate, queue_order
    from ...core.queue_sort import preference
    validate(ids=('open',), choices={'status': tuple(STATUS_LABELS)})
    visible = open_purchase_orders_statement(query, status=status, supplier=supplier,
        sort=request.args.get('sort', '')).with_only_columns(PurchaseOrder.id).order_by(None)
    if request.args.get('open'):
        visible = visible.where(PurchaseOrder.id == int(request.args['open']))
    lines = progress_lines_statement().subquery('export_progress_lines')
    totals = progress_totals_statement(lines=lines).subquery('export_progress_parent')
    oldest = queue_order(preference, 'procurement.open_orders') == 'oldest'
    statement = (select(lines, PurchaseOrder.po_ref, Supplier.name.label('supplier_name'),
        Item.item_name, Item.item_code, Item.nupco_code, totals.c.status.label('parent_status'))
        .join(PurchaseOrder, PurchaseOrder.id == lines.c.po_id)
        .join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .join(Item, Item.id == lines.c.item_id)
        .join(totals, totals.c.po_id == lines.c.po_id)
        .where(lines.c.po_id.in_(visible))
        .order_by(PurchaseOrder.created_at.asc() if oldest else PurchaseOrder.created_at.desc(),
                  PurchaseOrder.id.asc() if oldest else PurchaseOrder.id.desc(), lines.c.line_id))
    def values():
        for row in db.session.execute(statement.execution_options(stream_results=True, max_row_buffer=350)).mappings().yield_per(350):
            yield (row['po_ref'], row['line_number'], row['supplier_name'], row['item_name'],
                row['item_code'], row['nupco_code'], *[int(row[key]) for key in QUANTITIES],
                STATUS_LABELS.get(row['parent_status'], row['parent_status']), row['etd'],
                'Yes' if row['review'] else 'No', int(row['under_production']) if row['review'] else 0,
                int(row['response_confirmed']),
                'Reconciliation required' if row['discrepancy'] else '',
                str(row['po_id']), str(row['line_id']))
    headers = ['PO Number', 'PO Line', 'Supplier', 'Item Name', 'Item Code', 'NUPCO Code',
        'Supplier Confirmed', 'Under Production', 'Ready to Dispatch', 'Dispatched', 'In Transit',
        'Received', 'Remaining to Dispatch', 'Status', 'ETD', 'ETD Review', 'Unready Review Qty',
        'Recorded Supplier Response', 'Reconciliation', 'PO ID', 'PO Line ID']
    output = xlsx_response_bytes(headers, values(), report_name='Open Orders Progress',
        sheet_name='Open Orders', filters={'Status': STATUS_LABELS.get(status, 'All Statuses'),
            'Supplier': supplier or None, 'Search': query or None},
        text_columns=('PO Number', 'PO Line', 'Item Code', 'NUPCO Code', 'PO ID', 'PO Line ID'),
        total_columns=headers[6:13], column_widths={'Item Name': 36, 'Supplier': 28})
    response = send_file(output, as_attachment=True, download_name=excel_report_filename('Open_Orders'),
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
    response.headers['Cache-Control'] = 'private, no-store'
    return response
