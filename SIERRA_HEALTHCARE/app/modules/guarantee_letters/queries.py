"""Bounded, scoped GL reads using canonical Sales PO and Inventory sources."""
from collections import defaultdict
from datetime import date
from sqlalchemy import select, func, or_, exists
from sqlalchemy.orm import joinedload, selectinload, load_only
from werkzeug.exceptions import NotFound
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.delivery_cost_access import item_cost_visibility_predicate
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.po_types.models import POType
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine, OperationsBooking
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import apply_operations_scope
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
from SIERRA_HEALTHCARE.app.modules.operations_stock_holdings.queries import eligible_sources, source_order
from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
from .models import GuaranteeLetter, GuaranteeLetterLine, GuaranteeLetterASN
from .access import require

MAX_LINES=100
MAX_BATCHES=500


def identity(value,label='Identity'):
    raw=str(value or '')
    if isinstance(value,bool) or not raw.isascii() or not raw.isdigit() or not 0<int(raw)<=9223372036854775807:
        raise ValueError(f'{label} must be a valid permanent identity.')
    return int(raw)


def pattern(value):
    return '%'+str(value or '').strip()[:160].replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'


def page_info(stmt,page=1,per_page=10,*,maximum=100):
    try:page=max(1,int(page or 1)); per_page=min(maximum,max(1,int(per_page or 10)))
    except (ValueError,TypeError):raise ValueError('Choose a valid page and page size.') from None
    total=int(db.session.scalar(select(func.count()).select_from(stmt.order_by(None).subquery())) or 0)
    pages=max(1,(total+per_page-1)//per_page);page=min(page,pages)
    return stmt.limit(per_page).offset((page-1)*per_page),dict(page=page,pages=pages,per_page=per_page,total=total)


def line_statement(user):
    return apply_operations_scope(select(OperationsOrderLine).join(OperationsOrder)
        .join(Item,Item.id==OperationsOrderLine.item_id)
        .where(item_cost_visibility_predicate(user)), user)


def open_lines(stmt):
    return stmt.where(OperationsOrderLine.is_active.is_(True),OperationsOrderLine.is_cancelled.is_(False),
        OperationsOrderLine.line_type=='NORMAL',OperationsOrder.is_closed.is_(False),OperationsOrder.po_status=='Active',Item.is_active.is_(True))


def authorized_lines(user,ids,*,lock=False):
    ids=sorted({identity(i,'PO Line') for i in ids})
    if not 1<=len(ids)<=MAX_LINES:raise ValueError('Select between 1 and 100 PO lines.')
    if lock:
        from SIERRA_HEALTHCARE.app.modules.customer_delivery.services import _lock_po_lines
        _lock_po_lines(ids)
    stmt=line_statement(user).where(OperationsOrderLine.id.in_(ids)).options(
        joinedload(OperationsOrderLine.order),joinedload(OperationsOrderLine.item),
        joinedload(OperationsOrderLine.po_type).joinedload(POType.canonical_type))
    rows=list(db.session.scalars(stmt.execution_options(populate_existing=True)))
    if {r.id for r in rows}!=set(ids):raise PermissionError('One or more selected PO lines are outside your authorized scope.')
    return {r.id:r for r in rows}


def capacity(ids):
    from SIERRA_HEALTHCARE.app.modules.customer_delivery.queries import additional_note_delivery_commitments_by_line_ids
    ids=sorted(set(ids)); snapshots=tracking_quantity_snapshots_by_line_ids(ids)
    commitments=additional_note_delivery_commitments_by_line_ids(ids)
    return {i:max(0,int(snapshots[i].bookable_qty if i in snapshots else 0)-commitments.get(i,0)) for i in ids}


def po_page(user,args):
    require(user,'create')
    candidates=open_lines(line_statement(user)).with_only_columns(OperationsOrderLine.operations_order_id)
    stmt=select(OperationsOrder.id,OperationsOrder.external_po_number).where(OperationsOrder.id.in_(candidates))
    q=str(args.get('q') or '').strip()
    if q:stmt=stmt.where(OperationsOrder.external_po_number.ilike(pattern(q),escape='\\'))
    stmt,info=page_info(stmt.order_by(OperationsOrder.external_po_number,OperationsOrder.id),args.get('page'),args.get('per_page'))
    return {'rows':[{'id':str(r.id),'po_number':r.external_po_number} for r in db.session.execute(stmt)],**info}


def po_lines(user,po_id,args):
    require(user,'create');po_id=identity(po_id,'Sales PO')
    stmt=open_lines(line_statement(user)).where(OperationsOrderLine.operations_order_id==po_id)
    if args.get('q'):
        p=pattern(args['q']);stmt=stmt.where(or_(OperationsOrderLine.line_number.ilike(p,escape='\\'),Item.item_name.ilike(p,escape='\\'),Item.item_code.ilike(p,escape='\\')))
    stmt,info=page_info(stmt.order_by(OperationsOrderLine.line_number,OperationsOrderLine.id),args.get('page'),args.get('per_page'))
    rows=list(db.session.scalars(stmt.options(joinedload(OperationsOrderLine.item))))
    limits=capacity([r.id for r in rows])
    return {'rows':[{'id':str(r.id),'po_id':str(r.operations_order_id),'line_number':r.line_number,
        'item_id':str(r.item_id),'item_name':r.item.item_name,'item_code':r.item.item_code,'quantity':str(r.quantity or 0),
        'available_to_book':str(limits[r.id])} for r in rows],**info}


def batch_page(user,line_id,args):
    require(user,'create');line=authorized_lines(user,[line_id])[identity(line_id)]
    from SIERRA_HEALTHCARE.app.modules.asn_booking.services import validate_asn_line
    validate_asn_line(line)
    # Item filtering reaches the canonical balance query before aggregation.
    from ..items.stock_match import expand
    from ..transfer_out.queries import product_source_scope
    from ..items.models import Item
    ids=expand([line.item_id])
    active=product_source_scope(eligible_sources(item_ids=sorted(ids)),user).add_columns(
        Item.stock_uom.label('source_unit')).subquery('gl_item_stock')
    # One printable batch row per date identity. Each position is retained
    # separately in the selected evidence and decremented at most once.
    cols=(active.c.batch,active.c.mfg_date,active.c.exp_date)
    stmt=select(*cols,func.min(active.c.inventory_id).label('anchor_id'),func.sum(active.c.available_qty).label('quantity'),
        func.array_agg(func.distinct(active.c.item_code)).label('codes'),func.min(active.c.source_unit).label('unit'),
        func.count(func.distinct(active.c.allocation_id)).label('positions')).group_by(*cols)
    if args.get('q'):stmt=stmt.where(active.c.batch.ilike(pattern(args['q']),escape='\\'))
    stmt,info=page_info(stmt.order_by(active.c.exp_date,active.c.batch,active.c.mfg_date),args.get('page'),args.get('per_page'))
    return {'rows':[{'id':str(r.anchor_id),'item_id':str(line.item_id),'source_codes':sorted(filter(None,r.codes)),'batch':r.batch,'mfg_date':r.mfg_date.isoformat(),
        'exp_date':r.exp_date.isoformat(),'available_qty':str(r.quantity),'position_count':r.positions,'uom':'PCS' if r.unit=='H87' else r.unit} for r in db.session.execute(stmt)],**info}


def source_positions(item_ids,identities=None,*,limit=10000,actor=None):
    from ..transfer_out.queries import product_source_scope
    stmt=product_source_scope(eligible_sources(item_ids=sorted(set(item_ids))),actor)
    if identities:
        # Exact canonical batch attributes; text alone never selects a batch.
        stmt=stmt.where(or_(*( (InventoryReceipt.item_id==i)&(InventoryReceipt.batch==b)&(InventoryReceipt.mfg_date==m)&(InventoryReceipt.exp_date==e) for i,b,m,e in identities)))
    active=stmt.subquery('gl_exact_stock')
    rows=list(db.session.execute(select(active).order_by(*source_order(active.c)).limit(limit+1)).mappings())
    if len(rows)>limit:raise ValueError('The selected batches have too many stock positions. Narrow this GL before continuing.')
    return [dict(r) for r in rows]


def visible_letters(user):
    # Every printed line must remain in this viewer's Sales scope; a partially
    # authorized letter cannot leak another line through its PDF or preview.
    # Correlate to each printed line. This lets PostgreSQL probe the PO-line
    # primary key instead of materializing every authorized operation for one GL.
    permitted = (line_statement(user).with_only_columns(OperationsOrderLine.id)
                 .where(OperationsOrderLine.id == GuaranteeLetterLine.operations_entry_id)
                 .correlate(GuaranteeLetterLine))
    hidden=exists(select(GuaranteeLetterLine.id).where(GuaranteeLetterLine.letter_id==GuaranteeLetter.id,
        ~exists(permitted)))
    return select(GuaranteeLetter).where(~hidden)


def get_letter(user,letter_id,*,lock=False,details=True,display=False):
    require(user)
    stmt=visible_letters(user).where(GuaranteeLetter.id==identity(letter_id,'GL'))
    if lock:stmt=stmt.with_for_update(of=GuaranteeLetter)
    if display:
        stmt = stmt.options(selectinload(GuaranteeLetter.lines))
    elif details:
        stmt = stmt.options(selectinload(GuaranteeLetter.lines),selectinload(GuaranteeLetter.asn_link))
    row=db.session.scalar(stmt.execution_options(populate_existing=lock))
    if row is None:
        if display and not db.session.scalar(select(exists().where(GuaranteeLetter.id == letter_id))):
            raise NotFound()
        raise PermissionError('This GL is unavailable in your authorized Healthcare scope.')
    return row


def cards(headers, *, with_lines=False):
    headers=list(headers);ids=[h.id for h in headers]
    if not ids:return []
    counts={} if with_lines else {r.letter_id:r for r in db.session.execute(select(GuaranteeLetterLine.letter_id,
        func.count(func.distinct(GuaranteeLetterLine.operations_entry_id)).label('line_count'),
        func.count(func.distinct(GuaranteeLetterLine.item_id)).label('item_count'),func.count().label('batch_count'))
        .where(GuaranteeLetterLine.letter_id.in_(ids)).group_by(GuaranteeLetterLine.letter_id))}
    links={r.letter_id:r for r in db.session.execute(select(GuaranteeLetterASN.letter_id,GuaranteeLetterASN.id.label('link_id'),
        ASNBooking.id.label('asn_id'),ASNBooking.asn_number,ASNBooking.proforma_number)
        .join(ASNBooking,ASNBooking.id==GuaranteeLetterASN.asn_id).where(GuaranteeLetterASN.letter_id.in_(ids)))}
    asn_ids=[v.asn_id for v in links.values()]
    from SIERRA_HEALTHCARE.app.modules.asn_booking.status import statuses_by_ids
    states=statuses_by_ids(asn_ids) if asn_ids else {}
    dates=dict(db.session.execute(select(OperationsBooking.booking_header_id,func.min(OperationsBooking.delivery_date))
        .where(OperationsBooking.booking_header_id.in_(asn_ids)).group_by(OperationsBooking.booking_header_id)).all()) if asn_ids else {}
    result=[]
    for h in headers:
        link=links.get(h.id);n=counts.get(h.id);when=dates.get(link.asn_id) if link else None
        if with_lines:
            line_count = len({line.operations_entry_id for line in h.lines})
            item_count = len({line.item_id for line in h.lines})
            batch_count = len(h.lines)
        else:
            line_count, item_count, batch_count = (n.line_count,n.item_count,n.batch_count) if n else (0,0,0)
        result.append(dict(id=str(h.id),reference=h.reference,po_number=h.po_number,issue_date=h.issue_date.isoformat(),
            creator=h.creator_name,line_count=line_count,item_count=item_count,batch_count=batch_count,
            document_status=h.document_status,asn_id=str(link.asn_id) if link else None,asn_number=link.asn_number if link else None,
            proforma_number=link.proforma_number if link else h.proforma_number,booking_status=states.get(link.asn_id) if link else 'No ASN',
            delivery_date=when.isoformat() if when else None))
    return result


def register(user,args):
    require(user);stmt=visible_letters(user)
    if args.get('q'):
        p=pattern(args['q'])
        match_lines=select(GuaranteeLetterLine.letter_id).where(or_(GuaranteeLetterLine.item_name.ilike(p,escape='\\'),
            GuaranteeLetterLine.item_code.ilike(p,escape='\\'),GuaranteeLetterLine.batch.ilike(p,escape='\\')))
        match_asn=select(GuaranteeLetterASN.letter_id).join(ASNBooking,ASNBooking.id==GuaranteeLetterASN.asn_id).where(ASNBooking.asn_number.ilike(p,escape='\\'))
        stmt=stmt.where(or_(GuaranteeLetter.reference.ilike(p,escape='\\'),GuaranteeLetter.po_number.ilike(p,escape='\\'),
            GuaranteeLetter.id.in_(match_lines),GuaranteeLetter.id.in_(match_asn)))
    if args.get('document_status'):
        if args['document_status'] not in ('Issued','Void'):raise ValueError('Choose a valid GL document status.')
        stmt=stmt.where(GuaranteeLetter.document_status==args['document_status'])
    for key,op in (('date_from','from'),('date_to','to')):
        if args.get(key):
            try:day=date.fromisoformat(str(args[key]))
            except (ValueError,TypeError):raise ValueError('Choose a valid issue date.') from None
            stmt=stmt.where(GuaranteeLetter.issue_date>=day if op=='from' else GuaranteeLetter.issue_date<=day)
    status=args.get('booking_status')
    if status=='No ASN':stmt=stmt.where(~exists(select(GuaranteeLetterASN.id).where(GuaranteeLetterASN.letter_id==GuaranteeLetter.id)))
    elif status:
        from SIERRA_HEALTHCARE.app.modules.asn_booking.status import status_rows,filter_value
        base_ids=select(GuaranteeLetterASN.asn_id).where(GuaranteeLetterASN.letter_id.in_(stmt.with_only_columns(GuaranteeLetter.id)))
        states=status_rows(base_ids)
        stmt=stmt.where(GuaranteeLetter.id.in_(select(GuaranteeLetterASN.letter_id).join(states,states.c.id==GuaranteeLetterASN.asn_id).where(states.c.status==filter_value(status))))
    from SIERRA_HEALTHCARE.app.core.list_pagination import pagination
    stmt,info=page_info(stmt.order_by(GuaranteeLetter.id.desc()),args.get('page'),args.get('per_page'),maximum=pagination.maximum())
    stmt = stmt.options(load_only(
        GuaranteeLetter.id, GuaranteeLetter.reference, GuaranteeLetter.po_number,
        GuaranteeLetter.issue_date, GuaranteeLetter.creator_name,
        GuaranteeLetter.document_status, GuaranteeLetter.proforma_number,
    ))
    return {'rows':cards(db.session.scalars(stmt)),**info}


def line_payload(row):
    return dict(id=str(row.id),po_line_id=str(row.operations_entry_id),item_id=str(row.item_id),inventory_id=str(row.anchor_receipt_id),
        line_number=row.line_number,item_name=row.item_name,item_code=row.item_code,batch=row.batch,
        mfg_date=row.mfg_date.isoformat(),exp_date=row.exp_date.isoformat(),quantity=str(row.quantity),uom=row.uom)


def detail(user,letter_id):
    letter=get_letter(user,letter_id,display=True)
    return {**cards([letter],with_lines=True)[0], 'recipient':letter.recipient,'attention':letter.attention,'template_version':letter.template_version,
        'wording':letter.wording,'closing_wording':letter.closing_wording,'lines':[line_payload(line) for line in letter.lines],
        'void_reason':letter.void_reason}
