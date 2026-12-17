"""Two reconciled ASN worksheets from one PostgreSQL statement snapshot."""
from datetime import date, datetime
from io import BytesIO
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import select, func
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import booking_positions_statement
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.locations.display import format_location_display
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking as B, OperationsOrderLine as L, OperationsOrder as O
from .models import ASNBooking
from .services import line_visibility_predicate

HEADERS = ['ASN','Proforma Number','Invoice Number','Status','PO','PO Line','Area','Facility Name','Item','Schedule Date','Booked Qty','Allocation Status','Delivery Date']
BATCH_HEADERS = HEADERS + ['Batch Number','MFG Date','EXP Date','Warehouse Location']
WIDTHS = [22,28,34,18,23,14,22,34,45,17,17,20,17,24,17,17,42]
BOOKED_COLUMN = HEADERS.index('Booked Qty')
ALLOCATION_COLUMN = HEADERS.index('Allocation Status')


def rows_statement(user, listing, *, po_number='', po_line=''):
    from .services import exact_po_terms
    ids=listing.with_only_columns(ASNBooking.id).order_by(None)
    positions=booking_positions_statement(user, booking_ids=select(B.id).where(B.booking_header_id.in_(ids))).subquery('asn_export_positions')
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.booking_connections import source_invoice_rows_subquery
    invoices=source_invoice_rows_subquery('asn_export_invoice_sources',header_ids=ids,user=user)
    invoice_numbers=(select(invoices.c.booking_id,func.string_agg(func.distinct(invoices.c.invoice_number),', ').label('invoice_numbers'))
        .group_by(invoices.c.booking_id).subquery('asn_export_invoices'))
    stmt=(select(B.id.label('booking_id'), ASNBooking.asn_number,ASNBooking.proforma_number,ASNBooking.status,O.external_po_number,L.line_number,
        L.area,L.facility_name,Item.item_name,L.schedule_date,B.delivery_date,
        func.coalesce(positions.c.quantity,0).label('quantity'),positions.c.position_id,
        InventoryReceipt.batch,InventoryReceipt.mfg_date,InventoryReceipt.exp_date,
        Warehouse.warehouse_code,Location.main_location,Location.rack,Location.level,Location.location_kind,Location.aisle_name,
        func.coalesce(invoice_numbers.c.invoice_numbers,'Pending Invoicing').label('invoice_numbers'))
        .select_from(ASNBooking).join(B,B.booking_header_id==ASNBooking.id)
        .join(L,L.id==B.operations_entry_id).join(O,O.id==L.operations_order_id).join(Item,Item.id==B.item_id)
        .outerjoin(invoice_numbers,invoice_numbers.c.booking_id==B.id)
        .outerjoin(positions,positions.c.booking_id==B.id)
        .outerjoin(InventoryReceipt,InventoryReceipt.id==positions.c.receipt_id)
        .outerjoin(Location,Location.id==positions.c.location_id).outerjoin(Warehouse,Warehouse.id==Location.warehouse_id)
        .where(ASNBooking.id.in_(ids), *exact_po_terms(po_number, po_line)))
    scope=line_visibility_predicate(user)
    if scope is not None:stmt=stmt.where(scope)
    # Preserve header order from the list, then exact canonical line/source identity.
    return stmt.order_by(*listing._order_by_clauses,B.id,positions.c.position_id)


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
            elif index==BOOKED_COLUMN:cell.number_format='#,##0'
            cell.alignment=Alignment(vertical='center',horizontal='right' if index==BOOKED_COLUMN and not header else 'left',wrap_text=index in (1,2,7,8,16))
            if header:
                cell.font=Font(bold=True,color='FFFFFF');cell.fill=header_fill
            elif index==ALLOCATION_COLUMN:
                cell.fill=PatternFill('solid',fgColor='E0F3EB' if value=='Allocated' else 'F2F4F7')
                cell.font=Font(color='1B6B50' if value=='Allocated' else '667085')
            cells.append(cell)
        sheet.append(cells)
    for sheet,headers in zip(sheets,[HEADERS,BATCH_HEADERS]):
        sheet.freeze_panes='A2'
        for index,width in enumerate(WIDTHS[:len(headers)],1):
            from openpyxl.utils import get_column_letter
            sheet.column_dimensions[get_column_letter(index)].width=width
        append(sheet,headers,True)
    previous=None;summary=None;total=0
    # One server cursor / statement snapshot: no second read can race allocation edits.
    for row in db.session.execute(rows_statement(user,listing,**filters).execution_options(yield_per=1000)).mappings():
        if row['booking_id']!=previous:
            if summary is not None:
                summary[BOOKED_COLUMN]=total;summary[ALLOCATION_COLUMN]='Allocated' if total else 'Not Allocated'
                append(sheets[0],summary);counts[0]+=1
            previous=row['booking_id'];total=0
            summary=[row['asn_number'],row['proforma_number'],row['invoice_numbers'],row['status'],row['external_po_number'],str(row['line_number']),row['area'],row['facility_name'],row['item_name'],row['schedule_date'],0,'Not Allocated',row['delivery_date']]
        quantity=int(row['quantity']);total+=quantity
        location=format_location_display(row['warehouse_code'] or row['main_location'],row['rack'],row['level'],location_kind=row['location_kind'],aisle_name=row['aisle_name']) if row['position_id'] is not None else None
        details=list(summary);details[BOOKED_COLUMN]=quantity;details[ALLOCATION_COLUMN]='Allocated' if quantity else 'Not Allocated'
        details.extend([row['batch'] if row['position_id'] is not None else 'Batch Not Allocated',row['mfg_date'],row['exp_date'],location])
        append(sheets[1],details);counts[1]+=1
    if summary is not None:
        summary[BOOKED_COLUMN]=total;summary[ALLOCATION_COLUMN]='Allocated' if total else 'Not Allocated'
        append(sheets[0],summary);counts[0]+=1
    from openpyxl.utils import get_column_letter
    sheets[0].auto_filter.ref=f'A1:{get_column_letter(len(HEADERS))}{counts[0]}'
    sheets[1].auto_filter.ref=f'A1:{get_column_letter(len(BATCH_HEADERS))}{counts[1]}'
    output=BytesIO();book.save(output);output.seek(0);return output
