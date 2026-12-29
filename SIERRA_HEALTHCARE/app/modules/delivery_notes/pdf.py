"""Read-only Delivery Notes on the existing approved Healthcare artwork."""
from io import BytesIO
from datetime import date
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import BaseDocTemplate,Frame,LongTable,PageTemplate,Paragraph,Spacer,Table,TableStyle
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from .models import DeliveryNote
from .services import authorize_notes,load_note


class DeliveryNotePDFError(ValueError):
    pass


def load_document(user,note_id):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import note_line_coverage,note_physical_rows
    from .models import DeliveryNotePOLink
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder
    authorize_notes(user,export=True)
    with db.session.no_autoflush:
        note,lines = load_note(user,note_id); version = note.version
        coverage = note_line_coverage(line.id for line in lines)
        physical = note_physical_rows(user,[note.id])
        from .queries import po_references
        po_refs = [row['reference'] for row in po_references(note.id)]
        data = {'id':str(note.id),'reference':note.note_ref,'date':note.note_date.isoformat(),'status':note.status,'po_mode':note.po_mode,
            'customer_name':note.customer_name,'area':note.area,'destination':note.destination,'remarks':note.remarks or '',
            'po_references':', '.join(po_refs),'lines':[{'id':str(line.id),'reference':line.line_ref,'item_code':line.item_code_snapshot,
                'item_name':line.item_name_snapshot,'issued_qty':str(line.issued_qty),'effective_qty':str(line.effective_qty),
                'delivered_qty':str(min(line.effective_qty,coverage.get(line.id,0))),'pending_qty':str(max(0,line.effective_qty-coverage.get(line.id,0)))} for line in lines],
            'physical_rows':physical}
        if db.session.scalar(select(DeliveryNote.version).where(DeliveryNote.id == note.id)) != version:
            raise DeliveryNotePDFError('The Delivery Note changed during download. Download its current PDF again.')
    return data


def filename(data):
    return 'Delivery_Note_'+data['reference']+'.pdf'


def render(data,config):
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.guarantee_pdf import GuaranteeLetterError,REFERENCE_COMPANY,_font,_official_background
    from SIERRA_HEALTHCARE.app.modules.invoices.invoice_pdf import _validate_fonts,InvoicePDFError
    from pypdf import PdfReader,PdfWriter
    try:
        normal = _font(config,'GUARANTEE_FONT_PATH','Helvetica')
        bold = _font(config,'GUARANTEE_BOLD_FONT_PATH',normal if normal != 'Helvetica' else 'Helvetica-Bold')
        company = config.get('GUARANTEE_COMPANY_NAME') or REFERENCE_COMPANY
        strings = [company,*[str(data.get(key) or '') for key in ('reference','customer_name','area','destination','remarks','po_references')]]
        strings += [str(row.get(key) or '') for row in data['lines'] for key in ('item_name','item_code')]
        strings += [str(row.get(key) or '') for row in data['physical_rows'] for key in ('item_name','item_code','batch','transfer_ref')]
        _validate_fonts((normal,bold),strings)
        green=colors.HexColor('#34594D'); ink=colors.HexColor('#243F38'); muted=colors.HexColor('#59685F'); border=colors.HexColor('#CBD4CE')
        styles = {
            'title':ParagraphStyle('DNTitle',fontName=bold,fontSize=19,leading=23,textColor=green),
            'heading':ParagraphStyle('DNHeading',fontName=bold,fontSize=10,leading=14,textColor=green,spaceAfter=6),
            'label':ParagraphStyle('DNLabel',fontName=bold,fontSize=7.5,leading=10,textColor=muted),
            'value':ParagraphStyle('DNValue',fontName=normal,fontSize=9,leading=12,textColor=ink),
            'head':ParagraphStyle('DNHead',fontName=bold,fontSize=7.5,leading=10,textColor=ink),
            'cell':ParagraphStyle('DNCell',fontName=normal,fontSize=8,leading=10.5,textColor=ink,splitLongWords=True),
            'number':ParagraphStyle('DNNumber',fontName=normal,fontSize=8,leading=10.5,textColor=ink,alignment=TA_RIGHT,splitLongWords=True),
            'note':ParagraphStyle('DNNote',fontName=normal,fontSize=7.5,leading=10,textColor=muted),
        }
        def p(value,kind='cell'): return Paragraph(escape(str(value or '')).replace('\n','<br/>'),styles[kind])
        def qty(value): return f'{int(value or 0):,}'
        def day(value):
            if not value:return '-'
            try:return date.fromisoformat(str(value)[:10]).strftime('%d-%m-%Y')
            except ValueError:return str(value)
        buffer=BytesIO(); margin=16*mm
        doc=BaseDocTemplate(buffer,pagesize=A4,leftMargin=margin,rightMargin=margin,topMargin=37.5*mm,bottomMargin=110*mm,
            title='Delivery Note '+data['reference'],author=company)
        width=doc.width
        class NoteCanvas(Canvas):
            def __init__(self,*args,**kwargs):super().__init__(*args,**kwargs);self.saved_pages=[]
            def showPage(self):self.saved_pages.append(dict(self.__dict__));self._startPage()
            def save(self):
                count=len(self.saved_pages)
                for state in self.saved_pages:
                    self.__dict__.update(state);self.saveState();self.setFont(normal,7.5);self.setFillColor(muted)
                    self.drawRightString(A4[0]-margin,105*mm,f'Page {self._pageNumber} of {count}');self.restoreState();super().showPage()
                super().save()
        def page_marks(canvas,document):
            canvas.saveState();canvas.setFont(normal,7.5);canvas.setFillColor(muted)
            canvas.drawString(margin,105*mm,'Delivery Note '+data['reference']);canvas.restoreState()
        def table(headers,rows,widths,*,handwritten=False):
            contents=[[p(h,'head') for h in headers]]+rows
            result=LongTable(contents,colWidths=widths,repeatRows=1,hAlign='LEFT',splitByRow=1,splitInRow=int(not handwritten),
                minRowHeights=[0]+[11*mm]*len(rows) if handwritten else None)
            result.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#EAF0EB')),
                ('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#FAFCFA')]),('GRID',(0,0),(-1,-1),.35,border),
                ('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),4),('RIGHTPADDING',(0,0),(-1,-1),4),
                ('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5)]))
            return result
        story=[p('DELIVERY NOTE','title'),Spacer(1,2.5*mm)]
        if data['status']=='CANCELLED':story += [p('CANCELLED - historical document','heading'),Spacer(1,2*mm)]
        meta=[('DELIVERY NOTE NUMBER',data['reference']),('DELIVERY NOTE DATE',day(data['date'])),
            ('CUSTOMER / FACILITY',data['customer_name']),('AREA',data['area']),('DELIVERY TO',data['destination']),
            ('SALES PO',data['po_references'] or 'Not yet available')]
        details=Table([[p(label,'label'),p(value,'value')] for label,value in meta],colWidths=[42*mm,width-42*mm],hAlign='LEFT')
        details.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),8),('TOPPADDING',(0,0),(-1,-1),1),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
        story += [details,Spacer(1,3*mm),p('Delivery items','heading')]
        rows=[]
        for n,line in enumerate(data['lines'],1):
            rows.append([p(n),p(line['item_code']),p(line['item_name']),p(qty(line['issued_qty']),'number'),p(qty(line['effective_qty']),'number'),p(qty(line['delivered_qty']),'number'),''])
        story += [table(('S.No.','Item Code','Item Description','Issued Qty','Current Qty','Delivered Coverage','Delivered Qty'),rows,
            [10*mm,23*mm,width-119*mm,18*mm,18*mm,24*mm,26*mm],handwritten=True),Spacer(1,2*mm),
            p('Total current quantity: '+qty(sum(int(line['effective_qty']) for line in data['lines'])),'heading')]
        if data['remarks']:story += [Spacer(1,2*mm),p('Remarks','heading'),p(data['remarks'],'value')]
        if data['physical_rows']:
            physical_heading = p('Recorded physical deliveries','heading')
            physical_heading.keepWithNext = True
            story += [Spacer(1,4*mm),physical_heading]
            physical_rows=[]
            for row in data['physical_rows']:
                physical_rows.append([p(row['transfer_ref']+'\n'+day(row['transfer_date'])),p(row['item_code']+'\n'+row['item_name']),
                    p(row.get('batch') or '-'),p(day(row.get('mfg_date'))+'\n'+day(row.get('exp_date'))),p(qty(row['net_qty']),'number')])
            story += [table(('Transfer / Date','Actual Delivered Item','Batch','MFG / EXP','Net Delivered Qty'),physical_rows,[32*mm,width-112*mm,27*mm,29*mm,24*mm]),
                Spacer(1,2*mm),p('Batch information comes from confirmed Transfer Outs. Net quantities reflect recorded returns. Replacement delivery quantities and document coverage are recorded separately.','note')]
        else:story += [Spacer(1,2*mm),p('Physical delivery and batch details will appear after a Transfer Out is confirmed.','note')]
        frame=Frame(doc.leftMargin,doc.bottomMargin,doc.width,doc.height,leftPadding=0,rightPadding=0,topPadding=0,bottomPadding=0)
        doc.addPageTemplates(PageTemplate(id='OfficialDeliveryNote',frames=[frame],onPage=page_marks));doc.build(story,canvasmaker=NoteCanvas)
        composed=_official_background(buffer.getvalue());writer=PdfWriter();writer.clone_document_from_reader(PdfReader(BytesIO(composed)))
        writer.add_metadata({'/Title':'Delivery Note '+data['reference'],'/Author':company,'/Subject':'Delivery Note - saved delivery items and confirmed physical batches'})
        output=BytesIO();writer.write(output);return output.getvalue()
    except DeliveryNotePDFError:raise
    except (InvoicePDFError,GuaranteeLetterError) as exc:
        raise DeliveryNotePDFError(str(exc).replace('invoice','Delivery Note').replace('Invoice','Delivery Note').replace('Guarantee Letter','Delivery Note PDF')) from exc
    except Exception as exc:
        raise DeliveryNotePDFError('The Delivery Note could not be formatted inside the approved letterhead. Review its saved content and PDF font configuration.') from exc
