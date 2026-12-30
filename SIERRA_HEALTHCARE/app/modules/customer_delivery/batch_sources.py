"""Bounded, whole-document reads shared by selection and final posting."""
from collections import defaultdict
from sqlalchemy import func, select
from sqlalchemy.orm import joinedload
from ...extensions import db
from ..operations.models import OperationsOrderLine as PO
from ..delivery_notes.models import DeliveryNote as Note, DeliveryNoteLine as NL
from ..invoices.models import Invoice, InvoiceLine as IL
from ..invoices.register_queries import authorized_ids, active_quantity_exists
from ..transfer_out.models import TransferOut, TransferOutLine, TransferOutReplacementOriginalLine, TransferOutReturnLine
from .queries import invoice_coverage_by_line_ids, note_line_coverage


def candidates(user, kind, query, page):
    from .document_lookup import _query, document_read_budget
    from .services import CustomerDeliveryError, integer
    from ..delivery_notes.services import visible_statement, authorize_notes
    from ..invoices.operations_services import require_permission
    if kind not in ('INVOICE','DELIVERY_NOTE'):
        raise CustomerDeliveryError('Choose Invoice or Delivery Note.')
    search = _query(query,kind)
    page = integer(page or 1,'Page')
    if not search:
        return dict(ok=True,rows=[],page=1,per_page=10,pages=1,total=0)
    with document_read_budget():
        if kind=='INVOICE':
            require_permission(user,'view')
            model,number,match = Invoice,Invoice.invoice_number,Invoice.invoice_number_norm
            stmt = authorized_ids(user,bounded=True).add_columns(number,Invoice.gr_status).where(
                Invoice.is_deleted.is_(False),Invoice.status=='ACTIVE',active_quantity_exists(bounded=True))
        else:
            authorize_notes(user)
            model,number,match = Note,Note.note_ref,func.upper(Note.note_ref)
            stmt = visible_statement(user).with_only_columns(Note.id,number).where(
                Note.status=='ACTIVE',select(NL.id).where(NL.delivery_note_id==Note.id, NL.effective_qty>0).exists())
        stmt=stmt.where(match.contains(search.upper(),autoescape=True))
        total=db.session.scalar(select(func.count()).select_from(stmt.subquery()))
        pages=max(1,(total+9)//10)
        page=min(page,pages)
        results=db.session.execute(stmt.order_by((match==search.upper()).desc(),model.id.desc()).offset((page-1)*10).limit(10))
        return dict(ok=True,rows=[dict(kind=kind,id=str(r[0]),number=r[1],gr_status=r[2] if kind=='INVOICE' else None)
                                  for r in results],total=total,page=page,pages=pages,per_page=10)


def read(user, normalized, lock, lookup):
    from ..delivery_notes.services import visible_statement, authorize_notes
    from ..invoices.operations_services import require_permission
    from .services import CustomerDeliveryError
    docs,lines,coverage={},defaultdict(list),{}
    for kind,model,line,parent in (('DELIVERY_NOTE',Note,NL,NL.delivery_note_id),('INVOICE',Invoice,IL,IL.invoice_id)):
        ids=sorted(pk for key,pk in normalized if key==kind)
        if not ids:
            continue
        if kind=='INVOICE':
            require_permission(user,'view')
            headers=select(model).where(Invoice.is_deleted.is_(False),Invoice.id.in_(
                authorized_ids(user,bounded=True).where(Invoice.id.in_(ids))))
        else:
            authorize_notes(user)
            headers=visible_statement(user,note_ids=ids)
        headers=headers.where(model.id.in_(ids)).order_by(model.id)
        details=select(line).where(parent.in_(ids)).order_by(parent,line.id).options(
            joinedload(line.item),joinedload(line.operations_line).joinedload(PO.order),
            joinedload(line.operations_line).joinedload(PO.facility_type),
            joinedload(line.operations_line).joinedload(PO.sales_area))
        if lock:
            headers=headers.with_for_update(of=model).execution_options(populate_existing=True)
            details=details.with_for_update(of=line).execution_options(populate_existing=True)
        for doc in db.session.scalars(headers):
            docs[kind,doc.id]=doc
        if any((kind,i) not in docs for i in ids):
            raise PermissionError(('Invoice' if kind=='INVOICE' else 'Delivery Note')+' unavailable in your current scope. Review your selection.')
        line_ids=[]
        for entry in db.session.scalars(details):
            lines[kind,getattr(entry,parent.key)].append(entry)
            line_ids.append(entry.id)
        for pk in ids:
            doc=docs[kind,pk]
            if doc.status!='ACTIVE' or ((kind=='INVOICE' or lookup) and not any(l.effective_qty>0 for l in lines[kind,pk])):
                ref=doc.invoice_number if kind=='INVOICE' else doc.note_ref
                raise CustomerDeliveryError(f'{ref} is cancelled or has no active quantity.')
        coverage[kind]=(invoice_coverage_by_line_ids if kind=='INVOICE' else note_line_coverage)(line_ids)
    return docs,lines,coverage


def prior_transfers(invoice_ids):
    """Legacy transfers have an invoice and item, but no financial line identity."""
    from ..inventory.balances import confirmed_return_qty_by_transfer_line_subquery
    if not invoice_ids:
        return {}
    T,L,R=TransferOut,TransferOutLine,TransferOutReplacementOriginalLine
    where=(T.source_type=='Invoice',T.source_record_id.in_(invoice_ids),T.status=='Confirmed')
    own=select(L.id).join(T,T.id==L.transfer_out_id).where(*where,T.replacement_mode.is_(False))
    returned=confirmed_return_qty_by_transfer_line_subquery('source_legacy_returned').element.where(
        TransferOutReturnLine.transfer_out_line_id.in_(own)).subquery('source_legacy_returned')
    normal=select(T.source_record_id,L.item_id,func.sum(L.quantity-func.coalesce(returned.c.returned_qty,0))).select_from(L).join(
        T,T.id==L.transfer_out_id).outerjoin(returned,returned.c.transfer_out_line_id==L.id).where(
        *where,T.replacement_mode.is_(False)).group_by(T.source_record_id,L.item_id)
    replacements=select(T.source_record_id,R.item_id,func.sum(R.reference_qty)).select_from(R).join(
        T,T.id==R.transfer_out_id).where(*where,T.replacement_mode.is_(True)).group_by(T.source_record_id,R.item_id)
    prior=defaultdict(lambda:defaultdict(int))
    for pk,item,qty in db.session.execute(normal.union_all(replacements)):
        prior[pk][item]+=int(qty)
    return prior


def label(row):
    doc=row['document']
    return doc.invoice_number if row['kind']=='INVOICE' else doc.note_ref


def compatible(rows):
    """Check structural identity when present, and reject ambiguous shared obligations."""
    from .services import CustomerDeliveryError, _norm
    from .models import DeliveryReconciliationCommitment as C, DeliveryCoverage as Coverage, DeliveryPhysical as P
    from .models import DeliveryReconciliationCoverage as RC, DeliveryReconciliationPhysical as RP
    from .queries import active_reconciliation_ids
    values={}
    by_line=defaultdict(dict)
    for row in rows:
        if row['legacy_review']:
            raise CustomerDeliveryError(f"{label(row)} · {row['line'].line_ref} has ambiguous earlier item coverage. Review it before combining.")
        if not row['outstanding_qty']:
            continue
        for field,caption in [('customer_key','customer'),('customer_id','customer'),('facility_id','facility'),
                ('facility_name','facility'),('destination','destination'),('city','city')]:
            value=_norm(row.get(field))
            if not value or (field=='destination' and not row.get('destination_explicit')):
                continue
            first=values.setdefault(field,(value,label(row)))
            if value!=first[0]:
                raise CustomerDeliveryError(f'{label(row)} has a different {caption} from {first[1]}. Remove one document to continue.')
        by_line[row['kind']][row['line_id']]=row
    inv,notes=by_line['INVOICE'],by_line['DELIVERY_NOTE']
    if not inv or not notes:
        return
    # Current coverage already subtracts reconciled and previously issued units.
    # A returned or partial pair can expose two claims against one delivery.
    # Resolve explicit IDs only. Never infer a match by item, number or facility.
    direct=select(C.invoice_line_id,C.delivery_note_line_id).where(C.invoice_line_id.in_(inv),
        C.delivery_note_line_id.in_(notes),C.reconciliation_id.in_(active_reconciliation_ids()))
    # Original stock maps to its exact source coverage. A pooled replacement
    # has no original line key, so inspect only its own shipment's note lines.
    physical=(select(RC.invoice_line_id,Coverage.delivery_note_line_id).select_from(RC)
        .join(RP,RP.reconciliation_id==RC.reconciliation_id).join(P,P.id==RP.delivery_physical_id)
        .join(Coverage,Coverage.shipment_id==P.shipment_id)
        .where(RC.invoice_line_id.in_(inv), Coverage.delivery_note_line_id.in_(notes),
               Coverage.revoked_correction_id.is_(None), RC.reconciliation_id.in_(active_reconciliation_ids()),
               (P.original_coverage_id==Coverage.id) | P.original_coverage_id.is_(None)))
    pair=db.session.execute(direct.union_all(physical).limit(1)).first()
    if pair:
        raise CustomerDeliveryError(f'{label(inv[pair[0]])} and {label(notes[pair[1]])} share delivery coverage. Review the remaining linked quantities before combining.')
