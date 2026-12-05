from io import BytesIO
from zipfile import ZipFile
from datetime import date,datetime
import re
from apex_runtime.date_formats import EXCEL_DATE_FORMAT, DATE_INPUT_HELP
from openpyxl.comments import Comment
from openpyxl import Workbook,load_workbook
from openpyxl.worksheet.datavalidation import DataValidation
HEADERS=('PO Number','Line Number','Booked Quantity','ASN Number','Proforma Number','Delivery Date','ASN Status')

def template():
    wb=Workbook();ws=wb.active;ws.title='ASN Booking';ws.append(HEADERS);ws.freeze_panes='A2';ws.auto_filter.ref='A1:G5001'
    for col,width in zip('ABCDEFG',[25,20,22,28,28,20,22]):ws.column_dimensions[col].width=width
    for row in ws.iter_rows(min_row=2,max_row=5001):
        for c in row:c.number_format='@'
        row[2].number_format='0';row[5].number_format=EXCEL_DATE_FORMAT
    ws['E1'].comment=Comment('Mandatory text reference. Preserve leading zeros. Every row of the same ASN must use the same Proforma Number.', 'APEX')
    ws['F1'].comment=Comment('Optional for New. Approved requires a date strictly after today (Saudi time). ' + DATE_INPUT_HELP, 'APEX')
    ws.column_dimensions['F'].number_format=EXCEL_DATE_FORMAT
    dv=DataValidation(type='list',formula1='"New,Approved"',allow_blank=False);ws.add_data_validation(dv);dv.add('G2:G5001')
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
        supplied=tuple(str(c.value or '').strip() for c in next(iterator,()))
        if 'Proforma Number' not in supplied:raise ValueError('The mandatory Proforma Number column is missing. Download the updated seven-column ASN Booking template.')
        if supplied!=HEADERS:raise ValueError('Download the updated seven-column ASN Booking template. Proforma Number must appear immediately after ASN Number.')
        result=[]
        for row in iterator:
            if all(c.value is None for c in row):continue
            if len(result)>=5000:raise ValueError('Maximum 5,000 data rows per import.')
            if any(c.data_type=='f' for c in row):raise ValueError(f'Row {row[0].row}: formulas are not supported. Paste values.')
            values=[]
            for i,c in enumerate(row):
                value=c.value
                if i in (0,1,3,4) and isinstance(value,bool):raise ValueError(f'Row {c.row}: reference fields must be text or whole numbers.')
                if i in (0,1,3,4) and isinstance(value,(int,float)):
                    if int(value)!=value:raise ValueError(f'Row {c.row}: reference fields must be text or whole numbers.')
                    value=str(int(value)).zfill(len(c.number_format)) if re.fullmatch('0+',c.number_format) else str(int(value))
                if isinstance(value,(date,datetime)):value=value.date().isoformat() if isinstance(value,datetime) else value.isoformat()
                values.append(value)
            result.append({**dict(zip(('po_number','line_number','quantity','asn_number','proforma_number','delivery_date','status'),values)), '_excel_row': row[0].row})
        return result
    finally:wb.close()
