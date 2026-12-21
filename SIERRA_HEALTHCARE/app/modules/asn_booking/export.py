"""Two reconciled ASN worksheets from one PostgreSQL statement snapshot."""
from datetime import date, datetime
from io import BytesIO
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select, func, literal
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import booking_positions_statement
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsBooking as B, OperationsBookingHeader, OperationsOrderLine as L, OperationsOrder as O,
    OperationsBatchAllocation as Allocation, OperationsBatchAllocationLine as Source,
)
from .models import ASNBooking, RELEASED_STATES
from .remarks import closure_rows, line_remarks
from .services import line_visibility_predicate

HEADERS = ['ASN','Proforma Number','Invoice Number','Status','PO','PO Line','Area','Facility Name','Item','Schedule Date','Booked Qty','Allocated Qty','Allocation Status','Delivery Date','Remarks']
BATCH_HEADERS = HEADERS + ['Batch Number','MFG Date','EXP Date','Warehouse Location']
WIDTHS = [22,28,34,18,23,14,22,34,45,17,17,17,20,17,52,24,17,17,42]
BOOKED_COLUMN = HEADERS.index('Booked Qty')
ALLOCATED_COLUMN = HEADERS.index('Allocated Qty')
STATUS_COLUMN = HEADERS.index('Allocation Status')
QUANTITY_COLUMNS = (BOOKED_COLUMN, ALLOCATED_COLUMN)
WRAPPED_COLUMNS = {BATCH_HEADERS.index(name) for name in
                   ('Proforma Number', 'Invoice Number', 'Facility Name', 'Item', 'Warehouse Location','Remarks')}


def rows_statement(user, listing, *, status_filter=None, **filters):
    from .services import line_terms
    from .status import filter_value, status_rows
    headers = listing.with_only_columns(ASNBooking.id, ASNBooking.status).order_by(None).cte('asn_export_headers')
    closure = closure_rows(headers)
    ids = select(headers.c.id)
    # A status-filtered listing already proved that state for every result.
    # Otherwise resolve it exactly as the ASN screen does, once per header.
    # Keep the source Status column intact, including older recorded headers.
    states = None if status_filter else status_rows(ids)
    effective = literal(filter_value(status_filter)) if status_filter else states.c.status
    bookings = select(B.id).where(B.booking_header_id.in_(ids)).cte('asn_export_bookings')
    booking_ids = select(bookings.c.id)
    positions = booking_positions_statement(user, booking_ids=booking_ids).subquery('asn_export_positions')
    # The screen compares live allocations with outstanding physical demand,
    # including earlier issues. Aggregate issued history before joining so it
    # cannot multiply active positions. It never contributes to Booked Qty.
    issued = (select(Allocation.operations_booking_id.label('booking_id'),
                     func.sum(Source.issued_qty).label('qty'))
              .join(Source, Source.allocation_id == Allocation.id)
              .where(Allocation.operations_booking_id.in_(booking_ids), Source.issued_qty > 0)
              .group_by(Allocation.operations_booking_id).subquery('asn_export_issued'))
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import source_invoice_rows_subquery
    invoices=source_invoice_rows_subquery('asn_export_invoice_sources',header_ids=ids,user=user)
    invoice_numbers=(select(invoices.c.booking_id,func.string_agg(func.distinct(invoices.c.invoice_number),', ').label('invoice_numbers'))
        .group_by(invoices.c.booking_id).subquery('asn_export_invoices'))
    stmt=(select(B.id.label('booking_id'), ASNBooking.asn_number,ASNBooking.proforma_number,ASNBooking.status,O.external_po_number,L.line_number,
        L.area,L.facility_name,Item.item_name,L.schedule_date,B.delivery_date,
        OperationsBookingHeader.remarks.label('original_remarks'),
        closure.c.reason.label('closure_reason'), B.cancellation_reason,
        effective.label('effective_state'),
        B.booked_qty.label('booked_qty'), B.status.label('line_status'),
        B.fulfillment_owner_booking_id, B.actual_fulfillment_qty,
        func.coalesce(issued.c.qty, 0).label('issued_qty'),
        func.coalesce(positions.c.quantity, 0).label('allocated_qty'), positions.c.position_id,
        func.coalesce(func.sum(positions.c.quantity).over(partition_by=B.id), 0).label('line_allocated_qty'),
        InventoryReceipt.batch,InventoryReceipt.mfg_date,InventoryReceipt.exp_date,
        Warehouse.warehouse_code,Location.main_location,Location.rack,Location.level,Location.location_kind,Location.aisle_name,
        func.coalesce(invoice_numbers.c.invoice_numbers,'Pending Invoicing').label('invoice_numbers'))
        .select_from(ASNBooking).join(B,B.booking_header_id==ASNBooking.id)
        .join(OperationsBookingHeader, OperationsBookingHeader.id==ASNBooking.id)
        .outerjoin(closure, closure.c.asn_id==ASNBooking.id)
        .join(L,L.id==B.operations_entry_id).join(O,O.id==L.operations_order_id).join(Item,Item.id==B.item_id)
        .outerjoin(invoice_numbers,invoice_numbers.c.booking_id==B.id)
        .outerjoin(issued, issued.c.booking_id == B.id)
        .outerjoin(positions,positions.c.booking_id==B.id)
        .outerjoin(InventoryReceipt,InventoryReceipt.id==positions.c.receipt_id)
        .outerjoin(Location,Location.id==positions.c.location_id).outerjoin(Warehouse,Warehouse.id==Location.warehouse_id)
        .where(ASNBooking.id.in_(ids), *line_terms(**filters)))
    if states is not None:
        stmt = stmt.join(states, states.c.id == ASNBooking.id)
    scope=line_visibility_predicate(user)
    if scope is not None:stmt=stmt.where(scope)
    # Preserve header order from the list, then exact canonical line/source identity.
    return stmt.order_by(*listing._order_by_clauses,B.id,positions.c.position_id)


def _allocation_status(row, allocated):
    # Same states as the ASN card, evaluated for this authorized line only.
    # A positive partial allocation still requires the remaining stock.
    if row['effective_state'] in RELEASED_STATES + ('Returned',):
        return 'Closed'
    if row['effective_state'] == 'Delivered':
        return 'Delivered'
    if row['fulfillment_owner_booking_id'] is not None or row['line_status'] in ('DELIVERED', 'RETURNED'):
        return 'Fully Allocated'  # No outstanding physical demand on this line.
    physical = row['actual_fulfillment_qty']
    required = row['booked_qty'] if physical is None else physical
    pending = max(0, required - row['issued_qty'])
    return 'Fully Allocated' if allocated >= pending else 'Allocation Required'


def workbook(user, listing, **filters):
    book=Workbook(write_only=True)
    sheets=[book.create_sheet('ASN Summary'),book.create_sheet('ASN Batch Details')]
    counts=[1,1]
    header_fill=PatternFill('solid',fgColor='183F4A')
    def append(sheet,values,header=False):
        cells=[]
        for index,value in enumerate(values):
            cell=WriteOnlyCell(sheet,value=value)
            if isinstance(value,str):
                # Explicit string cells preserve leading zeros and cannot execute formulas.
                cell.data_type='s';cell.number_format='@'
            elif isinstance(value,(date,datetime)):cell.number_format='dd-mm-yyyy'
            elif index in QUANTITY_COLUMNS:cell.number_format='#,##0'
            cell.alignment=Alignment(vertical='center',horizontal='right' if index in QUANTITY_COLUMNS and not header else 'left',wrap_text=index in WRAPPED_COLUMNS)
            if header:
                cell.font=Font(bold=True,color='FFFFFF');cell.fill=header_fill
            elif index==STATUS_COLUMN:
                cell.fill=PatternFill('solid',fgColor='E0F3EB' if value=='Fully Allocated' else 'F2F4F7')
                cell.font=Font(color='1B6B50' if value=='Fully Allocated' else '667085')
            cells.append(cell)
        sheet.append(cells)
    for sheet,headers in zip(sheets,[HEADERS,BATCH_HEADERS]):
        sheet.freeze_panes='A2'
        for index,width in enumerate(WIDTHS[:len(headers)],1):
            sheet.column_dimensions[get_column_letter(index)].width=width
        append(sheet,headers,True)
    # Ordering by permanent booking ID keeps a line together across fetches.
    # The window total is ready on its first row, even for the last booking.
    previous = None
    statement = rows_statement(user, listing, **filters).execution_options(yield_per=1000)
    for row in db.session.execute(statement).mappings():
        first = row['booking_id'] != previous
        if first:
            previous = row['booking_id']
            total = int(row['line_allocated_qty'])
            summary = [
                row['asn_number'], row['proforma_number'], row['invoice_numbers'], row['status'],
                row['external_po_number'], str(row['line_number']), row['area'], row['facility_name'],
                row['item_name'], row['schedule_date'], int(row['booked_qty']), total,
                _allocation_status(row, total), row['delivery_date'],
                line_remarks(row['original_remarks'], row['status'],
                             {'reason': row['closure_reason'], 'final_status': row['status']},
                             row['cancellation_reason'], row['asn_number']),
            ]
            append(sheets[0], summary)
            counts[0] += 1
        details = summary.copy()
        if not first:
            details[BOOKED_COLUMN] = None
        details[ALLOCATED_COLUMN] = int(row['allocated_qty'])
        location = None
        if row['position_id'] is not None:
            location = format_location_display(
                row['warehouse_code'] or row['main_location'], row['rack'], row['level'],
                location_kind=row['location_kind'], aisle_name=row['aisle_name'])
        details.extend([row['batch'] if row['position_id'] is not None else 'Batch Not Allocated',
                        row['mfg_date'], row['exp_date'], location])
        append(sheets[1], details)
        counts[1] += 1
    for sheet, headers, count in zip(sheets, (HEADERS, BATCH_HEADERS), counts):
        sheet.auto_filter.ref = f'A1:{get_column_letter(len(headers))}{count}'
    output=BytesIO();book.save(output);output.seek(0);return output
