"""Versioned A4 GL using the exact approved Allocation logo, header and seal.

Only PDF artwork regions from the bundled authorized letterhead are reused.
The sample letter is never installed or used as a background.
"""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from xml.sax.saxutils import escape
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER,TA_LEFT,TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import BaseDocTemplate, Frame, PageTemplate, Paragraph, Spacer, LongTable, TableStyle, KeepTogether, Flowable
from reportlab.pdfbase import pdfmetrics
from SIERRA_HEALTHCARE.app.modules.auto_allocation.guarantee_pdf import OFFICIAL_LETTERHEAD, OFFICIAL_LETTERHEAD_SHA256, GuaranteeLetterError, _font

VERSION='HC-GL-0321-1'
GREEN=colors.HexColor('#40544A')
INK=colors.HexColor('#29312E')
GOLD=colors.HexColor('#B69D70')
BORDER=colors.HexColor('#CDD5D0')


def validate_assets():
    try:original=OFFICIAL_LETTERHEAD.read_bytes()
    except OSError:raise GuaranteeLetterError('The approved Allocation GL letterhead is missing. Restore the configured company asset before issuance.') from None
    if sha256(original).hexdigest()!=OFFICIAL_LETTERHEAD_SHA256:
        raise GuaranteeLetterError('The approved Allocation GL letterhead changed. Restore the authorized company asset before issuance.')
    from pypdf import PdfReader
    source=PdfReader(BytesIO(original))
    if len(source.pages)!=1:raise GuaranteeLetterError('The approved Allocation GL letterhead must contain one page.')
    seals=[a.get_object() for a in source.pages[0].get('/Annots',[]) if a.get_object().get('/Subtype')=='/Stamp']
    if len(seals)!=1 or not seals[0].get('/AP',{}).get('/N'):
        raise GuaranteeLetterError('The approved company stamp is missing. Restore the original Allocation GL asset.')
    return OFFICIAL_LETTERHEAD_SHA256


class Signatory(Flowable):
    """Reserve the actual seal's complete box and capture its final PDF position."""
    def __init__(self,positions,font,bold):
        Flowable.__init__(self);self.width=495;self.height=171;self.positions=positions;self.font=font;self.bold=bold
    def draw(self):
        c=self.canv;c.setFillColor(INK);c.setFont(self.font,10.5)
        c.drawString(0,155,'Yours faithfully,');c.setFont(self.bold,10.5);c.drawString(0,134,'For Alasgmary Trading Company')
        c.setStrokeColor(GREEN);c.setLineWidth(.5);c.line(0,20,180,20)
        c.setFillColor(GREEN);c.setFont(self.font,9);c.drawString(0,4,'Authorized Signatory / Company Stamp')
        x,y=c.absolutePosition(17,28)
        self.positions.append((c.getPageNumber(),x,y,119,97))


def _merge_assets(content,seal_positions):
    from pypdf import PdfReader,PdfWriter,Transformation
    from pypdf.generic import RectangleObject,NameObject,DictionaryObject,DecodedStreamObject
    validate_assets();source=PdfReader(BytesIO(OFFICIAL_LETTERHEAD.read_bytes()));art=source.pages[0]
    seal=next(a.get_object() for a in art.get('/Annots',[]) if a.get_object().get('/Subtype')=='/Stamp')
    appearance=seal['/AP']['/N'].get_object()
    if list(appearance.get('/Matrix',[1,0,0,1,0,0]))!=[1,0,0,1,0,0]:raise GuaranteeLetterError('The approved seal uses an unsupported transform.')
    if '/Annots' in art:del art['/Annots']
    pages=PdfReader(BytesIO(content));writer=PdfWriter()
    for index,page in enumerate(pages.pages,1):
        out=writer.add_page(page)
        # Crop just the real identity artwork, preserving original resources.
        for box,x,y,scale in (((20,759,90,829),64,746,.86),((380,762,584,821),335,746,.98)):
            band=deepcopy(art);band.cropbox=RectangleObject(box)
            out.merge_transformed_page(band,Transformation().translate(-box[0],-box[1]).scale(scale).translate(x,y))
        for pno,x,y,w,h in seal_positions:
            if pno!=index:continue
            bx0,by0,bx1,by1=map(float,appearance['/BBox']);sx,sy=w/(bx1-bx0),h/(by1-by0)
            # The exact annotation appearance is painted once. No tracing,
            # simulated signature, raster substitute or invented mark.
            resource=out['/Resources'].get_object();objects=resource.get('/XObject')
            if objects is None:objects=DictionaryObject();resource[NameObject('/XObject')]=objects
            else:objects=objects.get_object()
            name=NameObject('/APEXApprovedGLSeal');objects[name]=writer._add_object(appearance.clone(writer))
            stream=DecodedStreamObject();stream.set_data(out.get_contents().get_data()+
                f'\nq {sx:.12f} 0 0 {sy:.12f} {x-bx0*sx:.12f} {y-by0*sy:.12f} cm {name} Do Q\n'.encode('ascii'))
            out[NameObject('/Contents')]=writer._add_object(stream)
        out.compress_content_streams()
    writer.add_metadata({'/Title':'Guarantee Letter','/Author':'Alasgmary Trading Company','/Subject':'Immutable issued GL scope / '+VERSION})
    output=BytesIO();writer.write(output);return output.getvalue()


def render(letter,config=None):
    config=config or {}
    if letter.template_version!=VERSION:raise GuaranteeLetterError('The saved GL template version is not installed. Restore it to reproduce this letter.')
    if letter.asset_digest!=validate_assets():raise GuaranteeLetterError('The saved GL requires its original approved company asset.')
    normal=_font(config,'GUARANTEE_FONT_PATH','Helvetica');bold=_font(config,'GUARANTEE_BOLD_FONT_PATH',normal if normal!='Helvetica' else 'Helvetica-Bold')
    # All data are saved server snapshots. Do not fetch live Item/stock/PO data.
    values=[letter.po_number,letter.recipient,letter.attention,letter.wording,letter.closing_wording]
    values.extend(value for row in letter.lines for value in (row.item_name,row.batch,row.line_number))
    for name in {normal,bold}:
        font=pdfmetrics.getFont(name)
        for value in values:
            for char in value:
                if char in '\n\t':continue
                if hasattr(font.face,'charToGlyph'):valid=ord(char) in font.face.charToGlyph
                else:
                    try:char.encode('cp1252');valid=True
                    except UnicodeEncodeError:valid=False
                if not valid:raise GuaranteeLetterError('This saved letter needs an approved Unicode PDF font. Configure GUARANTEE_FONT_PATH and retry Print; the GL and any booking remain saved.')
    styles={
        'body':ParagraphStyle('GLBody0321',fontName=normal,fontSize=10.5,leading=16.8,textColor=INK),
        'heading':ParagraphStyle('GLHeading0321',fontName=bold,fontSize=19,leading=23,textColor=GREEN),
        'subtitle':ParagraphStyle('GLSubtitle0321',fontName=normal,fontSize=11,leading=16,textColor=GREEN),
        'section':ParagraphStyle('GLSection0321',fontName=bold,fontSize=10.2,leading=14,textColor=GREEN),
        'cell':ParagraphStyle('GLCell0321',fontName=normal,fontSize=8.3,leading=12.4,textColor=INK,alignment=TA_CENTER,wordWrap='CJK'),
        'item':ParagraphStyle('GLItem0321',fontName=bold,fontSize=8.4,leading=13,textColor=INK,wordWrap='CJK'),
        'th':ParagraphStyle('GLTH0321',fontName=bold,fontSize=8.3,leading=10.5,textColor=colors.white,alignment=TA_CENTER),
    }
    def para(value,style='body'):return Paragraph(escape(str(value)).replace('\n','<br/>'),styles[style])
    out=BytesIO();w,h=A4;left=50;right=50;seal_positions=[]
    doc=BaseDocTemplate(out,pagesize=A4,leftMargin=left,rightMargin=right,topMargin=160,bottomMargin=55,
        title='Guarantee Letter',author='Alasgmary Trading Company',pageCompression=1)
    def frame(canvas,document):
        canvas.saveState();canvas.setStrokeColor(GOLD);canvas.setLineWidth(.55)
        canvas.line(left,h-109,w-right,h-109);canvas.line(left,47,w-right,47)
        canvas.setFont(normal,8.3);canvas.setFillColor(GREEN);canvas.drawCentredString(w/2,34,'Riyadh | sierra-healthcare.com')
        canvas.setFillColor(INK);canvas.setFont(normal,10.5)
        day=f'{letter.issue_date.day} {letter.issue_date.strftime("%B %Y")}'
        canvas.drawRightString(w-right,h-137,'Date: '+day)
        if document.page>1:
            canvas.setFont(normal,8);canvas.setFillColor(GREEN);canvas.drawString(left,h-151,'GUARANTEE LETTER - continued')
            canvas.drawRightString(w-right,34,str(document.page))
        canvas.restoreState()
    doc.addPageTemplates(PageTemplate(id='gl0321',frames=[Frame(left,60,w-left-right,h-220,id='body',leftPadding=0,rightPadding=0,topPadding=0,bottomPadding=0)],onPage=frame))
    story=[Spacer(1,10),para('GUARANTEE LETTER','heading'),Spacer(1,10),para('Replacement of Slow-Moving or Expired Products','subtitle'),Spacer(1,25),
        Paragraph('<b>To:</b> '+escape(letter.recipient),styles['body']),
        Paragraph('<b>Attention:</b> '+escape(letter.attention),styles['body']),Spacer(1,22),para('Dear Sir,'),Spacer(1,10),
        para(letter.wording),Spacer(1,13),para('Product and Purchase Order Details','section'),Spacer(1,10)]
    titles=['Item description','MFG date','EXP date','Batch no.','Qty','PO line','PO number']
    columns=[145,68,68,62,44,41,w-left-right-428]
    table_rows=[[para(t,'th') for t in titles]]
    for row in letter.lines:
        table_rows.append([para(row.item_name,'item'),para(row.mfg_date.strftime('%d.%m.%Y'),'cell'),
            para(row.exp_date.strftime('%d.%m.%Y'),'cell'),para(row.batch,'cell'),para(f'{row.quantity:,}','cell'),
            para(row.line_number,'cell'),para(letter.po_number,'cell')])
    last_data=len(table_rows)-1
    closing=[Spacer(1,16),para(letter.closing_wording),Spacer(1,11),Signatory(seal_positions,normal,bold)]
    table_rows.append([closing,'','','','','',''])
    table=LongTable(table_rows,colWidths=columns,repeatRows=1,hAlign='LEFT',splitByRow=1)
    table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),GREEN),('BACKGROUND',(0,1),(-1,last_data),colors.HexColor('#F4F6F4')),
        ('GRID',(0,0),(-1,last_data),.35,BORDER),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('LEFTPADDING',(0,0),(-1,-1),5),
        ('RIGHTPADDING',(0,0),(-1,-1),5),('TOPPADDING',(0,0),(-1,0),7),('BOTTOMPADDING',(0,0),(-1,0),7),
        ('TOPPADDING',(0,1),(-1,last_data),9),('BOTTOMPADDING',(0,1),(-1,last_data),9),
        ('SPAN',(0,last_data+1),(-1,last_data+1)),('NOSPLIT',(0,last_data),(-1,last_data+1)),
        ('LEFTPADDING',(0,last_data+1),(-1,last_data+1),0),('RIGHTPADDING',(0,last_data+1),(-1,last_data+1),0),
        ('TOPPADDING',(0,last_data+1),(-1,last_data+1),0),('BOTTOMPADDING',(0,last_data+1),(-1,last_data+1),0)]))
    story.append(table)
    doc.build(story)
    return _merge_assets(out.getvalue(),seal_positions)
