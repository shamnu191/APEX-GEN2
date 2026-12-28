from io import BytesIO
from zipfile import ZipFile
from datetime import date,datetime
import re
from pathlib import Path
from openpyxl import load_workbook
HEADERS=('PO Number','Line Number','Booked Quantity','ASN Number','Proforma Number','Delivery Date','ASN Status','Batch Number','MFG','EXP','Status Change Reason')

def template():
    return (Path(__file__).with_name('assets')/'ASN_Booking_Template_0386.xlsx').read_bytes()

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
        if supplied not in (HEADERS,HEADERS[:10],HEADERS[:7],legacy):raise ValueError('Use the ASN Booking template columns in their original order; Proforma Number is optional.')
        keys={'PO Number':'po_number','Line Number':'line_number','Booked Quantity':'quantity','ASN Number':'asn_number','Proforma Number':'proforma_number','Delivery Date':'delivery_date','ASN Status':'status','Batch Number':'batch','MFG':'mfg','EXP':'exp','Status Change Reason':'reason'}
        reference_columns={i for i,h in enumerate(supplied) if h in ('PO Number','Line Number','ASN Number','Proforma Number','Batch Number')}
        result=[]
        for number,row in enumerate(iterator,2):
            if all(c.value is None or not str(c.value).strip() for c in row):continue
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
