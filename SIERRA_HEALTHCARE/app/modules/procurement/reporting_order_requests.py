"""Procurement requester-workspace Excel. Not Sierra Life Factory requests."""
from itertools import islice
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.timezone import to_business_tz
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.factory.current_status import current_status_statement
from .models import PurchaseOrder, PurchaseOrderLine, SupplierResponse, SupplierResponseLine
from .queries import accessible_requester_orders_statement
from .reporting import ProcurementReportSupplement, SUMMARY_HEADERS, summary_values


def order_request_export_statement(actor, search='', *, status='', cancellation='', factory=''):
    # Same Admin/requester/Supervisor hierarchy as the actual Order Request page.
    # No page/limit/offset is inherited. Full export simply passes empty filters;
    # it still cannot escape this authorized canonical PurchaseOrder selector.
    from .factory_progress import filter_orders
    visible = accessible_requester_orders_statement(actor, search, status=status,
        cancellation=cancellation, summary_only=True)
    authorized_ids = filter_orders(visible, factory).with_only_columns(PurchaseOrder.id).order_by(None)
    lifecycle = current_status_statement().subquery('order_request_report_status')
    return (select(
        PurchaseOrder.id.label('canonical_po_id'), PurchaseOrderLine.id.label('canonical_line_id'),
        PurchaseOrder.po_ref, PurchaseOrder.created_at, User.username.label('requester'),
        Supplier.name.label('supplier'), Item.item_code, Item.nupco_code, Item.item_name,
        PurchaseOrderLine.line_number, PurchaseOrderLine.ordered_qty.label('requested_qty'),
        SupplierResponseLine.approved_qty, SupplierResponseLine.response_recorded,
        SupplierResponseLine.eta, SupplierResponseLine.remarks.label('supplier_remarks'),
        PurchaseOrder.remarks.label('request_remarks'), PurchaseOrder.planned_etd,
        lifecycle.c.status_label.label('request_status'))
        .select_from(PurchaseOrder)
        .outerjoin(PurchaseOrderLine, PurchaseOrderLine.purchase_order_id == PurchaseOrder.id)
        .outerjoin(Item, Item.id == PurchaseOrderLine.item_id)
        .outerjoin(User, User.id == PurchaseOrder.requester_id)
        .outerjoin(Supplier, Supplier.id == PurchaseOrder.supplier_id)
        .outerjoin(SupplierResponse, SupplierResponse.purchase_order_id == PurchaseOrder.id)
        .outerjoin(SupplierResponseLine, (SupplierResponseLine.supplier_response_id == SupplierResponse.id)
            & (SupplierResponseLine.purchase_order_line_id == PurchaseOrderLine.id))
        .outerjoin(lifecycle, lifecycle.c.po_id == PurchaseOrder.id)
        .where(PurchaseOrder.id.in_(authorized_ids))
        .order_by(PurchaseOrder.created_at.desc(), PurchaseOrder.id.desc(), PurchaseOrderLine.id))


def order_request_workbook(actor, search='', *, status='', cancellation='', factory=''):
    supplement = ProcurementReportSupplement()
    from ...core.queue_sort import preference
    from apex_runtime.report_filters import ordered
    statement = ordered(order_request_export_statement(actor, search, status=status, cancellation=cancellation, factory=factory),
        PurchaseOrder, preference, 'procurement.my_orders', suffix=(PurchaseOrderLine.id,))
    def rows():
        cursor = iter(db.session.execute(statement.execution_options(stream_results=True,
            max_row_buffer=350)).yield_per(350))
        while True:
            batch = list(islice(cursor, 350))
            if not batch:
                return
            po_comments, line_comments, flows = supplement.collect(
                (row.canonical_po_id for row in batch),
                line_ids=(row.canonical_line_id for row in batch))
            for row in batch:
                stamp = to_business_tz(row.created_at)
                yield (
                    row.po_ref, stamp.replace(tzinfo=None) if stamp else None,
                    row.requester or 'System / former user', row.supplier or '',
                    row.item_code or '', row.nupco_code or '', row.item_name or '',
                    row.requested_qty, row.approved_qty if row.response_recorded else None,
                    row.request_status or '', row.po_ref, str(row.line_number or ''),
                    row.planned_etd, row.eta, row.request_remarks or '', row.supplier_remarks or '',
                    po_comments.get(row.canonical_po_id, ''), line_comments.get(row.canonical_line_id, ''),
                    *summary_values(flows, row.canonical_line_id),
                )
    # New Order Request creates the canonical Procurement PO in this source.
    # There is no separate pre-PO request table to match by number or product.
    return supplement.xlsx([
        'Order Request Number', 'Request Date/Time', 'Requester', 'Supplier',
        'Item Code', 'NUPCO Code', 'Item Name', 'Requested Quantity', 'Confirmed/Approved Quantity',
        'Request Status', 'Related PO Number', 'Related PO Line', 'Planned ETD', 'Supplier ETA',
        'Request Remarks', 'Supplier Remarks', 'General PO Comments', 'PO Line Comments', *SUMMARY_HEADERS,
    ], rows(), report_name='Procurement Order Request', sheet_name='Order Requests',
       filters={'Search': search or None, 'Factory': factory or None, 'Status': status or None, 'Cancellation': cancellation or None,
                'Dates': 'ERP business timezone', 'Scope': 'All authorized matching requests; not current page'})
