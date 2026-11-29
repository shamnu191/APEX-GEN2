from io import BytesIO
from zipfile import ZipFile
from datetime import date,datetime
import re
from apex_runtime.date_formats import EXCEL_DATE_FORMAT, DATE_INPUT_HELP
from openpyxl.comments import Comment
from openpyxl import Workbook,load_workbook
from openpyxl.worksheet.datavalidation import DataValidation
HEADERS=('PO Number','Line Number','Booked Quantity','ASN Number','Delivery Date','ASN Status')

def template():
    wb=Workbook();ws=wb.active;ws.title='ASN Booking';ws.append(HEADERS);ws.freeze_panes='A2';ws.auto_filter.ref='A1:F5001'
    for col,width in zip('ABCDEF',[25,20,22,28,20,22]):ws.column_dimensions[col].width=width
    for row in ws.iter_rows(min_row=2,max_row=5001):
        for c in row:c.number_format='@'
        row[2].number_format='0';row[4].number_format=EXCEL_DATE_FORMAT
    ws['E1'].comment=Comment('Optional for New. Approved requires a date strictly after today (Saudi time). ' + DATE_INPUT_HELP, 'APEX')
    ws.column_dimensions['E'].number_format=EXCEL_DATE_FORMAT
    dv=DataValidation(type='list',formula1='"New,Approved"',allow_blank=False);ws.add_data_validation(dv);dv.add('F2:F5001')
    from openpyxl.styles import Font,PatternFill
    for c in ws[1]:c.font=Font(bold=True,color='FFFFFF');c.fill=PatternFill('solid',fgColor='245677')
    out=BytesIO();wb.save(out);return out.getvalue()

def parse(content):
    if len(content)>5*1024*1024:raise ValueError('Upload an XLSX workbook no larger than 5 MB.')
    try:
        with ZipFile(BytesIO(content)) as archive:
            if len(archive.infolist())>500 or sum(x.file_size for x in archive.infolist())>32*1024*1024:raise ValueError('Workbook expands beyond the supported size.')
        wb=load_workbook(BytesIO(content),read_only=True,data_only=False)
    except Exception as exc:raise ValueError('The uploaded file is not a supported XLSX workbook.') from exc
    try:
        if 'ASN Booking' not in wb.sheetnames:raise ValueError('The worksheet must be named ASN Booking.')
        ws=wb['ASN Booking'];iterator=ws.iter_rows()
        if tuple(str(c.value or '').strip() for c in next(iterator))!=HEADERS:raise ValueError('Use the exact six-column ASN Booking template.')
        result=[]
        for row in iterator:
            if all(c.value is None for c in row):continue
            if len(result)>=5000:raise ValueError('Maximum 5,000 data rows per import.')
            if any(c.data_type=='f' for c in row):raise ValueError(f'Row {row[0].row}: formulas are not supported. Paste values.')
            values=[]
            for i,c in enumerate(row):
                value=c.value
                if i in (0,1,3) and isinstance(value,(int,float)):
                    if int(value)!=value:raise ValueError(f'Row {c.row}: reference fields must be text or whole numbers.')
                    value=str(int(value)).zfill(len(c.number_format)) if re.fullmatch('0+',c.number_format) else str(int(value))
                if isinstance(value,(date,datetime)):value=value.date().isoformat() if isinstance(value,datetime) else value.isoformat()
                values.append(value)
            result.append({**dict(zip(('po_number','line_number','quantity','asn_number','delivery_date','status'),values)), '_excel_row': row[0].row})
        return result
    finally:wb.close()
