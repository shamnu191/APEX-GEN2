from io import BytesIO
from zipfile import ZipFile
from datetime import date,datetime
import re
from apex_runtime.date_formats import EXCEL_DATE_FORMAT, DATE_INPUT_HELP
from openpyxl.comments import Comment
from openpyxl import Workbook,load_workbook
from openpyxl.worksheet.datavalidation import DataValidation
HEADERS=('PO Number','Line Number','Booked Quantity','ASN Number','Proforma Number','Delivery Date','ASN Status','Batch Number','MFG','EXP')

def template():
    wb=Workbook();ws=wb.active;ws.title='ASN Booking';ws.append(HEADERS);ws.freeze_panes='A2';ws.auto_filter.ref='A1:J5001'
    for col,width in zip('ABCDEFGHIJ',[25,20,22,28,28,20,22,26,19,19]):ws.column_dimensions[col].width=width
    for row in ws.iter_rows(min_row=2,max_row=5001):
        for c in row:c.number_format='@'
        row[2].number_format='0';row[5].number_format=row[8].number_format=row[9].number_format=EXCEL_DATE_FORMAT
    ws['H1'].comment=Comment('Optional. Repeat the ASN and line for each split. Enter only that batch quantity, for example B01 60 and B02 40.','APEX')
    for key in ('I','J'):
        ws[key+'1'].comment=Comment('Optional for an unambiguous lot. Supply the batch first. '+DATE_INPUT_HELP,'APEX')
    ws['E1'].comment=Comment('Optional text reference. Preserve leading zeros. Nonblank values for the same ASN must agree. Blank updates preserve the saved reference.', 'APEX')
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
        legacy=tuple(h for h in HEADERS[:7] if h!='Proforma Number')
        if supplied not in (HEADERS,HEADERS[:7],legacy):raise ValueError('Use the ASN Booking template columns in their original order; Proforma Number is optional.')
        keys={'PO Number':'po_number','Line Number':'line_number','Booked Quantity':'quantity','ASN Number':'asn_number','Proforma Number':'proforma_number','Delivery Date':'delivery_date','ASN Status':'status','Batch Number':'batch','MFG':'mfg','EXP':'exp'}
        reference_columns={i for i,h in enumerate(supplied) if h in ('PO Number','Line Number','ASN Number','Proforma Number','Batch Number')}
        result=[]
        for number,row in enumerate(iterator,2):
            if all(c.value is None for c in row):continue
            if len(result)>=5000:raise ValueError('Maximum 5,000 data rows per import.')
            if any(c.data_type=='f' for c in row):raise ValueError(f'Row {number}: formulas are not supported. Paste values.')
            values=[]
            for i,c in enumerate(row):
                value=c.value
                if i in reference_columns and isinstance(value,bool):raise ValueError(f'Row {c.row}: reference fields must be text or whole numbers.')
                if i in reference_columns and isinstance(value,(int,float)):
                    if int(value)!=value:raise ValueError(f'Row {c.row}: reference fields must be text or whole numbers.')
                    value=str(int(value)).zfill(len(c.number_format)) if re.fullmatch('0+',c.number_format) else str(int(value))
                if isinstance(value,(date,datetime)):value=value.date().isoformat() if isinstance(value,datetime) else value.isoformat()
                values.append(value)
            result.append({**dict(zip((keys[h] for h in supplied),values)), '_excel_row': number})
        return result
    finally:wb.close()
