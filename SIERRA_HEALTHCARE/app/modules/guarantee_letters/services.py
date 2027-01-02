"""GL issue/link transactions; canonical ASN owns all commitments and stock."""
from collections import defaultdict
from datetime import date
from hashlib import sha256
from hmac import compare_digest
import json
import os
from flask import current_app
from itsdangerous import URLSafeTimedSerializer, BadSignature
from sqlalchemy import select, func, or_
from sqlalchemy.orm import selectinload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import SalesProfile
from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
from SIERRA_HEALTHCARE.app.core.timezone import business_today, utcnow
from SIERRA_HEALTHCARE.app.core.workflow_actions import begin_action
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, InventoryReceiptLocation
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsBatchAllocation, OperationsBatchAllocationLine
from SIERRA_HEALTHCARE.app.modules.operations import booking_services as canonical
from SIERRA_HEALTHCARE.app.modules.asn_booking import services as asn_services
from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
from .access import require
from . import queries
from .models import GuaranteeLetter, GuaranteeLetterLine, GuaranteeLetterStockEvidence, GuaranteeLetterASN, GuaranteeLetterASNAllocation

TEMPLATE_VERSION='HC-GL-0321-1'
WORDING='We, Alasgmary Trading Company, hereby confirm our commitment to replace any slow-moving or expired quantities of the product listed below, supplied against the referenced purchase order.'
CLOSING='This guarantee applies to the product, batch and quantity specified above.'


class StockShortage(ValueError):
    def __init__(self,rows):
        self.shortages=rows
        super().__init__('; '.join(f"PO line {r['line_number']} / batch {r['batch']}: required {r['required']}, eligible {r['available']}" for r in rows))


def whole(value,label='Quantity'):
    return queries.identity(value,label)


def digest(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()


def signer():return URLSafeTimedSerializer(current_app.secret_key,salt='healthcare-gl-0321')


def token(user,kind,value):return signer().dumps({'actor':str(user.id),'kind':kind,**value})


def read_token(user,value,kind):
    try:result=signer().loads(str(value or ''),max_age=3600)
    except BadSignature:raise ValueError('This review expired or changed. Review the saved selections again.') from None
    if result.get('actor')!=str(user.id) or result.get('kind')!=kind:raise PermissionError('This review is not authorized for your account.')
    return result


def recipient(lines):
    """Use the established NUPCO commercial classification, never a PO prefix.

    For non-NUPCO/ambiguous orders the administrator can supply a server-side
    approved recipient keyed by exact local Sales PO ID. Browser text is ignored.
    """
    first=next(iter(lines.values()))
    value=current_app.config.get('GUARANTEE_RECIPIENTS')
    if value is None:
        try:value=json.loads(os.environ.get('GUARANTEE_RECIPIENTS_JSON','{}'))
        except (ValueError,TypeError):raise ValueError('The approved GL recipient configuration is invalid.') from None
    if not isinstance(value,dict):raise ValueError('The approved GL recipient configuration is invalid.')
    approved=value.get(str(first.operations_order_id))
    if approved is not None:
        if not isinstance(approved,dict) or approved.get('approved') is not True:
            raise ValueError('This PO needs approved GL recipient configuration.')
        name=str(approved.get('recipient') or '').strip(); attention=str(approved.get('attention') or 'Warehouse Manager').strip()
        approval=str(approved.get('approval_reference') or '').strip()
        if not name or len(name)>300 or not attention or len(attention)>200 or not approval or len(approval)>200:
            raise ValueError('The approved GL recipient configuration needs recipient, attention and approval reference.')
        if any(ord(c)<32 for c in name+attention+approval):raise ValueError('The approved GL recipient contains invalid characters.')
        return name,attention,{'source':'approved_po_configuration','po_id':str(first.operations_order_id),'approval_reference':approval}
    from SIERRA_HEALTHCARE.app.modules.invoices.line_workflows import source_operation
    allowed={'bags_tender','direct_purchase','formula_tender','celiac_tender','low_protein_tender','gluten_free_tender','marketplace'}
    operations={source_operation(line) for line in lines.values()}
    if not operations or not operations.issubset(allowed):
        raise ValueError('The GL recipient is not established as NUPCO for this PO. An administrator must configure its approved recipient by Sales PO ID before issuance.')
    return 'National Unified Procurement Company (NUPCO)','Warehouse Manager',{
        'source':'canonical_nupco_po_classification','po_id':str(first.operations_order_id),
        'po_type_ids':sorted({str(line.po_type_id) for line in lines.values() if line.po_type_id}),
        'operations':sorted(operations)}


def _selection(user,payload,*,lock=False,saved=None):
    raw=payload.get('lines')
    if not isinstance(raw,list) or not 1<=len(raw)<=queries.MAX_LINES or any(not isinstance(r,dict) for r in raw):
        raise ValueError('Select between 1 and 100 PO lines.')
    ids=[whole(r.get('po_line_id'),'PO Line') for r in raw]
    if len(set(ids))!=len(ids):raise ValueError('Each PO line must appear once in the GL selection.')
    lines=queries.authorized_lines(user,ids,lock=lock)
    po_id=whole(payload.get('po_id'),'Sales PO')
    if any(line.operations_order_id!=po_id for line in lines.values()):raise ValueError('All GL lines must belong to the selected Sales PO identity.')
    limits=queries.capacity(ids)
    for entry in raw:
        line=lines[whole(entry['po_line_id'])]
        asn_services.validate_asn_line(line)
        if line.line_type!='NORMAL' or not line.item.is_active:raise ValueError('Only active product PO lines are eligible for a GL.')
        qty=whole(entry.get('quantity'),'GL Quantity')
        if qty>limits[line.id]:raise ValueError(f'PO line {line.line_number}: requested {qty} exceeds current bookable quantity {limits[line.id]}.')
    anchors=[]
    for entry in raw:
        batches=entry.get('batches')
        if not isinstance(batches,list) or not batches or any(not isinstance(b,dict) for b in batches):raise ValueError('Select real Inventory batches for every PO line.')
        anchors.extend(whole(b.get('inventory_id'),'Batch source') for b in batches)
    if len(anchors)>queries.MAX_BATCHES:raise ValueError('Select at most 500 batch rows per GL.')
    receipts={r.id:r for r in db.session.scalars(select(InventoryReceipt).where(InventoryReceipt.id.in_(sorted(set(anchors)))))}
    if len(receipts)!=len(set(anchors)):raise ValueError('A selected canonical batch source no longer exists.')
    from ..items.stock_match import resolve
    matching=resolve({r.item_id for r in lines.values()},lock=lock)
    pools={pk:min(group) if group else pk for pk,group in matching.items()}
    source_pools={source:pools[pk] for pk,group in matching.items() for source in group}
    planned=[];identities=set()
    saved_by_key={(r.operations_entry_id,r.anchor_receipt_id):r for r in saved.lines} if saved else {}
    for entry in raw:
        line=lines[whole(entry['po_line_id'])];total=0;seen=set()
        for batch in entry['batches']:
            anchor=receipts[whole(batch['inventory_id'])];quantity=whole(batch.get('quantity'),'Batch Quantity')
            if anchor.item_id not in matching[line.item_id]:raise ValueError('A selected batch belongs to a different Item identity.')
            identity=(pools[line.item_id],anchor.batch,anchor.mfg_date,anchor.exp_date)
            if identity in seen:raise ValueError('The same batch/date group appears twice for one PO line.')
            seen.add(identity)
            identities.update((source,*identity[1:]) for source in matching[line.item_id])
            total+=quantity
            old=saved_by_key.get((line.id,anchor.id))
            if saved and (old is None or (old.item_id,old.batch,old.mfg_date,old.exp_date,old.quantity)!=(line.item_id,anchor.batch,anchor.mfg_date,anchor.exp_date,quantity)):
                raise ValueError('A saved batch identity changed. Preserve this letter and use the authorized correction/reissue workflow.')
            planned.append({'po_line_id':str(line.id),'item_id':str(line.item_id),'inventory_id':str(anchor.id),
                'line_number':old.line_number if old else line.line_number,'item_name':old.item_name if old else line.item.item_name,
                'item_code':old.item_code if old else line.item.item_code,'batch':anchor.batch,'mfg_date':anchor.mfg_date.isoformat(),
                'exp_date':anchor.exp_date.isoformat(),'quantity':str(quantity),'uom':old.uom if old else 'units',
                '_identity':identity,'_saved_id':old.id if old else None})
        if total!=whole(entry['quantity']):raise ValueError(f'Batch quantities must equal GL quantity for PO line {line.line_number}.')
    if lock:
        # Receipt roots and positions use the exact lock protocol used by
        # Warehouse/Transfer Out. Relocation is resolved after those locks.
        from SIERRA_HEALTHCARE.app.modules.inventory.internal_movements import lock_inventory_receipts
        candidates=queries.source_positions(source_pools,identities,actor=user)
        lock_inventory_receipts({r['inventory_id'] for r in candidates})
    sources=queries.source_positions(source_pools,identities,actor=user)
    grouped=defaultdict(list)
    eligible_receipts={s['inventory_id'] for s in sources}
    if not saved and not set(anchors).issubset(eligible_receipts):
        raise ValueError('Select a current, accessible receipt for each batch.')
    for source in sources:grouped[(source_pools[source['item_id']],source['batch'],source['mfg_date'],source['exp_date'])].append(source)
    used=defaultdict(int);shortages=[]
    for row in planned:
        remaining=int(row['quantity']);evidence=[];available=0
        for source in grouped[row['_identity']]:
            free=max(0,int(source['available_qty'])-used[source['allocation_id']]);available+=free
            take=min(remaining,free)
            if take:
                evidence.append({**source,'quantity':take,'available_at_issue':free});used[source['allocation_id']]+=take;remaining-=take
        row['_sources']=evidence
        if remaining:shortages.append({'po_line_id':row['po_line_id'],'line_number':row['line_number'],'batch':row['batch'],
            'mfg_date':row['mfg_date'],'exp_date':row['exp_date'],'required':row['quantity'],'available':str(available),'shortage':str(remaining)})
    if shortages:raise StockShortage(shortages)
    if saved:
        name,attention,evidence=saved.recipient,saved.attention,saved.recipient_evidence
    else:name,attention,evidence=recipient(lines)
    public=[{k:v for k,v in row.items() if not k.startswith('_')} for row in planned]
    public.sort(key=lambda row:(int(row['po_line_id']),row['exp_date'],row['batch'],row['mfg_date']))
    content={'po_id':str(po_id),'po_number':saved.po_number if saved else next(iter(lines.values())).order.external_po_number,
        'recipient':name,'attention':attention,'template_version':saved.template_version if saved else TEMPLATE_VERSION,
        'wording':saved.wording if saved else WORDING,'closing_wording':saved.closing_wording if saved else CLOSING,'lines':public}
    # Receipt/position changes do not alter printed scope. The permanent saved
    # line still retains its original anchor and issue evidence independently.
    scope={'po_id':content['po_id'],'lines':[{k:row[k] for k in ('po_line_id','item_id','batch','mfg_date','exp_date','quantity','uom')} for row in public]}
    return dict(content,scope_digest=digest(scope),review_digest=digest(content),recipient_evidence=evidence,_rows=planned,_lines=lines,_raw=raw)


def review(user,payload):
    require(user,'create');plan=_selection(user,payload)
    return {k:v for k,v in plan.items() if not k.startswith('_')} | {'review_token':token(user,'document',{'review_digest':plan['review_digest']})}


def saved_selection(letter):
    grouped={}
    for row in letter.lines:
        entry=grouped.setdefault(row.operations_entry_id,{'po_line_id':str(row.operations_entry_id),'quantity':0,'batches':[]})
        entry['quantity']+=row.quantity;entry['batches'].append({'inventory_id':str(row.anchor_receipt_id),'quantity':str(row.quantity)})
    for entry in grouped.values():entry['quantity']=str(entry['quantity'])
    return {'po_id':str(letter.operations_order_id),'lines':list(grouped.values())}


def completion(user,payload,*,required=False,previous=None):
    raw=str(payload.get('asn_number') or '').strip()
    proforma=asn_services.normalize_proforma(payload.get('proforma_number')) or previous
    if not raw:
        if required:raise ValueError('ASN Number is required when adding an ASN to this GL.')
        return {'asn_number':None,'proforma_number':proforma}
    require(user,'link')
    state=asn_services.status_value(payload.get('status') or 'New')
    if state not in ('New','Approved'):raise ValueError('Choose New or Approved as the initial ASN status.')
    if state=='Approved':asn_services.require_action(user,'status')
    from SIERRA_HEALTHCARE.app.modules.asn_booking.lifecycle import approval_date
    when=approval_date(state,payload.get('delivery_date'))
    return {'asn_number':asn_services.normalize_number(raw),'proforma_number':proforma,'status':state,'delivery_date':when.isoformat() if when else None}


def _existing(user,details,plan,*,lock=False):
    row=db.session.scalar(select(ASNBooking).where(ASNBooking.asn_number==details['asn_number']))
    if row is None:return None,[],None
    row=asn_services.get_header(user,row.id,manage=True,lock=lock)
    asn_services.stock_lifecycle.guard_asn(row)
    children=asn_services.visible_bookings(user,row.id,fresh=lock)
    if not children or row.status!=details['status'] or row.status not in ('New','Approved'):
        raise ValueError('The existing ASN has a conflicting status. Use its authorized ASN Update workflow.')
    if any(b.status!='AWAITING_DELIVERY' or b.transfer_out_id or b.fulfillment_mode!='NORMAL' for b in children):
        raise ValueError('The existing ASN contains closed, issued or replacement lines and cannot accept this GL.')
    if any(b.operations_entry.operations_order_id!=int(plan['po_id']) for b in children):
        raise ValueError('This ASN belongs to a different Sales PO. Select a compatible canonical ASN.')
    if {b.operations_entry_id for b in children}.intersection(plan['_lines']):
        raise ValueError('This PO line is already covered by the ASN. Review its existing canonical booking; it cannot be booked again through GL.')
    dates={b.delivery_date.isoformat() if b.delivery_date else None for b in children}
    if dates!={details['delivery_date']}:raise ValueError('The existing ASN has a conflicting Delivery Date. Its saved date cannot be overwritten here.')
    if row.proforma_number and details['proforma_number'] and row.proforma_number!=details['proforma_number']:
        raise ValueError('Proforma Number conflicts with the existing ASN reference. Review its authorized correction workflow.')
    from SIERRA_HEALTHCARE.app.modules.asn_booking.editor import snapshot
    return row,children,snapshot(row,children)


def review_asn(user,payload,letter_id=None):
    require(user,'link')
    letter=queries.get_letter(user,letter_id) if letter_id else None
    if letter and (letter.asn_link or letter.document_status!='Issued'):raise ValueError('This GL already has an ASN or is void. Open its saved details.')
    plan=_selection(user,saved_selection(letter) if letter else payload,saved=letter)
    details=completion(user,payload,required=True,previous=letter.proforma_number if letter else None)
    existing,children,snapshot=_existing(user,details,plan)
    if not existing:return {'existing':False,'asn_number':details['asn_number']}
    body={'asn_id':str(existing.id),'snapshot':snapshot,'scope_digest':plan['scope_digest'],'completion_digest':digest(details)}
    return {'existing':True,'asn_id':str(existing.id),'asn_number':existing.asn_number,
        'status':existing.status,'delivery_date':details['delivery_date'],'proforma_number':existing.proforma_number,
        'existing_lines':[{'po_number':b.operations_entry.order.external_po_number,'line_number':b.operations_entry.line_number,
            'quantity':str(b.booked_qty),'id':str(b.id)} for b in children],
        'new_lines':[{'line_number':r['line_number'],'batch':r['batch'],'quantity':r['quantity']} for r in plan['lines']],
        'review_token':token(user,'existing_asn',body)}


def _book(user,letter,plan,details,payload):
    require(user,'link')
    # Same lock namespace as all ordinary/manual/import/Auto Allocation ASN saves.
    db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('asn-number:'+details['asn_number'],0))))
    existing,children,snapshot=_existing(user,details,plan,lock=True)
    if existing:
        approved=read_token(user,payload.get('existing_asn_review_token'),'existing_asn')
        expected={'asn_id':str(existing.id),'snapshot':snapshot,'scope_digest':plan['scope_digest'],'completion_digest':digest(details)}
        if any(not compare_digest(str(approved.get(k,'')),str(v)) for k,v in expected.items()):
            raise ValueError('The existing ASN changed after review. Review its current lines and references again.')
    elif payload.get('existing_asn_review_token'):
        raise ValueError('The reviewed ASN no longer matches. Review the requested ASN again.')
    by_line={}
    for row in plan['_rows']:
        entry=by_line.setdefault(int(row['po_line_id']),{'operations_entry_id':int(row['po_line_id']),'booked_qty':0,
            'remarks':details['asn_number'],'delivery_date':details['delivery_date'],'allocation_lines':[]})
        entry['booked_qty']+=int(row['quantity'])
        entry['allocation_lines'].extend({'allocation_id':s['allocation_id'],'quantity':s['quantity']} for s in row['_sources'])
    bookings=canonical.create_bookings_bulk(po_number=plan['po_number'],remarks='GL '+letter.reference+' / ASN '+details['asn_number'],
        lines=list(by_line.values()),actor_id=user.id,existing_asn_id=existing.id if existing else None,
        _allocation_workspace=canonical._GL_ASN)
    if existing is None:
        asn=ASNBooking(id=bookings[0].booking_header_id,asn_number=details['asn_number'],proforma_number=details['proforma_number'],status=details['status'])
        db.session.add(asn);db.session.flush()
        asn_services.audit(user,asn,'created',None,{'status':asn.status,'date':details['delivery_date'],'proforma_number':asn.proforma_number,
            'creation_method':'GUARANTEE_LETTER','gl_id':str(letter.id),'booking_line_ids':[str(b.id) for b in bookings]})
    else:
        asn=existing
        if not asn.proforma_number and details['proforma_number']:
            asn.proforma_number=details['proforma_number']
            asn_services.audit(user,asn,'proforma_updated',{'proforma_number':None},{'proforma_number':asn.proforma_number,'gl_id':str(letter.id)})
        asn_services.audit(user,asn,'gl_lines_added',{'reviewed_snapshot':snapshot},{'gl_id':str(letter.id),'booking_line_ids':[str(b.id) for b in bookings]})
    link=GuaranteeLetterASN(letter_id=letter.id,asn_id=asn.id,created_by=user.id,reviewed_snapshot=snapshot)
    db.session.add(link);db.session.flush()
    booked={b.operations_entry_id:b for b in bookings}
    allocations=list(db.session.execute(select(OperationsBatchAllocation.operations_booking_id,OperationsBatchAllocationLine)
        .join(OperationsBatchAllocationLine,OperationsBatchAllocationLine.allocation_id==OperationsBatchAllocation.id)
        .where(OperationsBatchAllocation.operations_booking_id.in_([b.id for b in bookings]))))
    mapped={(bid,line.inventory_allocation_id):line for bid,line in allocations}
    document_lines={(r.operations_entry_id,r.batch,r.mfg_date,r.exp_date):r for r in letter.lines}
    for row in plan['_rows']:
        doc=document_lines[(int(row['po_line_id']),row['batch'],date.fromisoformat(row['mfg_date']),date.fromisoformat(row['exp_date']))]
        booking=booked[doc.operations_entry_id]
        for source in row['_sources']:
            exact=mapped[(booking.id,source['allocation_id'])]
            db.session.add(GuaranteeLetterASNAllocation(link_id=link.id,letter_line_id=doc.id,booking_id=booking.id,
                allocation_line_id=exact.id,quantity=source['quantity']))
    letter.proforma_number=asn.proforma_number or letter.proforma_number
    add_audit_event(module='guarantee_letters',action='gl_asn_linked',summary=f'{letter.reference} linked to ASN {asn.asn_number}.',
        entity_type='guarantee_letter',entity_id=letter.id,reference=letter.reference,actor_id=user.id,
        metadata={'asn_id':str(asn.id),'link_id':str(link.id),'gl_scope_digest':letter.scope_digest,
            'booking_line_ids':[str(b.id) for b in bookings],'existing_asn_reviewed':bool(existing)})
    db.session.flush()
    return asn


def result(letter,asn=None):
    return {'id':str(letter.id),'reference':letter.reference,'asn_id':str(asn.id) if asn else None,
        'asn_number':asn.asn_number if asn else None,'message':'GL saved and ASN booked.' if asn else 'GL saved.'}


def create(user,payload):
    require(user,'create')
    # A replay returns its original committed outcome even after its planned
    # delivery date passes; current permissions and record scope still apply.
    if str(payload.get('asn_number') or '').strip():
        require(user,'link')
        if str(payload.get('status') or '').casefold()=='approved':asn_services.require_action(user,'status')
    action,replay=begin_action(user,'gl_create',payload)
    if replay:
        queries.get_letter(user,action.result['id'])
        return action.result
    details=completion(user,payload)
    review_state=read_token(user,payload.get('review_token'),'document')
    if details['asn_number']:
        db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('asn-number:'+details['asn_number'],0))))
    plan=_selection(user,payload,lock=True)
    if not compare_digest(str(review_state.get('review_digest','')),plan['review_digest']):raise ValueError('The reviewed PO, item or recipient changed. Review the GL again before completing.')
    db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('gl-scope:'+plan['scope_digest'],0))))
    prior=db.session.scalar(select(GuaranteeLetter).where(GuaranteeLetter.scope_digest==plan['scope_digest'],GuaranteeLetter.document_status=='Issued'))
    if prior:raise ValueError(f'An issued GL already covers this exact selection ({prior.reference}). Open that GL to print or add its ASN.')
    from .pdf import validate_assets
    asset_digest=validate_assets()
    display=db.session.scalar(select(SalesProfile.display_name).where(SalesProfile.user_id==user.id)) or user.username
    letter=GuaranteeLetter(reference=next_serial_reference('GL',pad=6),operations_order_id=int(plan['po_id']),po_number=plan['po_number'],
        issue_date=business_today(),created_by=user.id,creator_name=display[:200],recipient=plan['recipient'],attention=plan['attention'],
        recipient_evidence=plan['recipient_evidence'],template_version=TEMPLATE_VERSION,wording=plan['wording'],closing_wording=plan['closing_wording'],
        asset_digest=asset_digest,scope_digest=plan['scope_digest'],proforma_number=details['proforma_number'])
    db.session.add(letter);db.session.flush()
    for row in plan['_rows']:
        line=GuaranteeLetterLine(letter_id=letter.id,operations_entry_id=int(row['po_line_id']),item_id=int(row['item_id']),
            anchor_receipt_id=int(row['inventory_id']),line_number=row['line_number'],item_name=row['item_name'],item_code=row['item_code'],
            batch=row['batch'],mfg_date=date.fromisoformat(row['mfg_date']),exp_date=date.fromisoformat(row['exp_date']),uom=row['uom'],quantity=int(row['quantity']))
        db.session.add(line);db.session.flush()
        for source in row['_sources']:
            db.session.add(GuaranteeLetterStockEvidence(letter_line_id=line.id,inventory_receipt_id=source['inventory_id'],
                inventory_allocation_id=source['allocation_id'],location_id=source['location_id'],warehouse_id=source['warehouse_id'],
                quantity=source['quantity'],available_at_issue=source['available_at_issue']))
    db.session.flush();db.session.expire(letter,['lines'])
    asn=_book(user,letter,plan,details,payload) if details['asn_number'] else None
    add_audit_event(module='guarantee_letters',action='gl_issued',summary=f'{letter.reference} issued for PO {letter.po_number}.',
        entity_type='guarantee_letter',entity_id=letter.id,reference=letter.reference,actor_id=user.id,
        metadata={'scope_digest':letter.scope_digest,'template_version':letter.template_version,'proforma_number':letter.proforma_number,
            'stock_evidence_only':asn is None,'asn_id':str(asn.id) if asn else None,'po_id':str(letter.operations_order_id)})
    action.result=result(letter,asn);return action.result


def add_asn(user,letter_id,payload):
    require(user,'link')
    action,replay=begin_action(user,'gl_add_asn',{**payload,'letter_id':str(letter_id)})
    letter=queries.get_letter(user,letter_id,lock=True)
    if replay:return action.result
    if letter.document_status!='Issued':raise ValueError('A void GL cannot create an ASN. Issue an authorized replacement letter.')
    details=completion(user,payload,required=True,previous=letter.proforma_number)
    if letter.asn_link:
        raise ValueError('This GL already has a canonical ASN. Open ASN Booking to manage its current status.')
    db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended('asn-number:'+details['asn_number'],0))))
    plan=_selection(user,saved_selection(letter),lock=True,saved=letter)
    asn=_book(user,letter,plan,details,payload)
    action.result=result(letter,asn);return action.result


def _delete_set(user, payload, *, lock=False):
    """Read only selected, wholly visible documents. Lock parents before children."""
    require(user, 'void')  # existing action permission, including legacy grants
    values = payload.get('ids')
    if not isinstance(values, list) or not values or len(values) > 1000:
        raise ValueError('Select between 1 and 1,000 saved Guarantee Letters.')
    ids = sorted(queries.identity(value, 'GL') for value in values)
    if len(ids) != len(set(ids)):
        raise ValueError('Select each Guarantee Letter only once.')

    def read(model, stmt):
        stmt = stmt.order_by(model.id).execution_options(populate_existing=True)
        if lock:
            stmt = stmt.with_for_update(of=model)
        return list(db.session.scalars(stmt))

    letters = read(GuaranteeLetter, queries.visible_letters(user).where(GuaranteeLetter.id.in_(ids)))
    if len(letters) != len(ids):
        raise PermissionError('A selected GL is missing or outside your authorized scope. Review the register.')
    # The live FK also covers a concurrent upload. Tombstones retain the
    # permanent owner identity without blocking later approved GL deletion.
    from sqlalchemy import text
    if db.session.execute(text("""SELECT 1 FROM apex_doc_files
        WHERE healthcare_guarantee_letters_id=ANY(:ids) AND live=1 LIMIT 1"""),
        dict(ids=ids)).first():
        raise ValueError('A selected GL has attachments. A workspace administrator must first remove or reconcile them in Attachments.')
    links = read(GuaranteeLetterASN, select(GuaranteeLetterASN).where(GuaranteeLetterASN.letter_id.in_(ids)))
    lines = read(GuaranteeLetterLine, select(GuaranteeLetterLine).where(GuaranteeLetterLine.letter_id.in_(ids)))
    link_ids = [r.id for r in links]
    line_ids = [r.id for r in lines]
    evidence = read(GuaranteeLetterStockEvidence, select(GuaranteeLetterStockEvidence).where(
        GuaranteeLetterStockEvidence.letter_line_id.in_(line_ids)))
    splits = read(GuaranteeLetterASNAllocation, select(GuaranteeLetterASNAllocation).where(or_(
        GuaranteeLetterASNAllocation.link_id.in_(link_ids), GuaranteeLetterASNAllocation.letter_line_id.in_(line_ids))))
    owners = {row.id: row.letter_id for row in lines}
    linked = {row.id: row.letter_id for row in links}
    if any(linked.get(r.link_id) != owners.get(r.letter_line_id) for r in splits):
        raise ValueError('The selected GL has inconsistent ASN evidence. No documents were deleted.')
    asns = read(ASNBooking, select(ASNBooking).where(ASNBooking.id.in_([r.asn_id for r in links]))) if links else []
    numbers = {r.id: r.asn_number for r in asns}
    by_letter = {r.letter_id: dict(id=str(r.asn_id), reference=numbers[r.asn_id]) for r in links}
    records = [(GuaranteeLetterASNAllocation, splits), (GuaranteeLetterStockEvidence, evidence),
               (GuaranteeLetterASN, links), (GuaranteeLetterLine, lines), (GuaranteeLetter, letters)]
    stamp = digest([[[getattr(r, col.key) for col in model.__table__.columns] for r in rows]
                    for model, rows in records] + [by_letter])
    return letters, by_letter, records, stamp


def delete_review(user, payload):
    letters, linked, _, stamp = _delete_set(user, payload)
    return dict(count=len(letters), linked=len(linked), references=[r.reference for r in letters],
                review=token(user, 'delete-gl', dict(stamp=stamp)))


def delete_records(user, payload):
    from sqlalchemy import delete
    require(user, 'void')
    action, replay = begin_action(user, 'gl_delete', payload)
    if replay:
        return action.result
    reviewed = read_token(user, payload.get('review'), 'delete-gl')
    letters, linked, records, stamp = _delete_set(user, payload, lock=True)
    if not compare_digest(stamp, reviewed['stamp']):
        raise ValueError('A selected GL or linked ASN changed. Review the selection again.')
    events = []
    deleted_at = utcnow().isoformat()
    for letter in letters:
        events.append(add_audit_event(module='guarantee_letters', action='gl_deleted', actor_id=user.id,
            entity_type='guarantee_letter', entity_id=letter.id, reference=letter.reference,
            summary=f'{letter.reference} permanently deleted.',
            metadata={'deleted_at': deleted_at, 'previous_status': letter.document_status,
                      'retained_asn': linked.get(letter.id), 'po': letter.po_number, 'request_id': str(action.id)}))
    db.session.flush()
    from sqlalchemy import text
    db.session.execute(text('''
        INSERT INTO hc_gl_record_keys(id,reference,deleted_event_id)
        SELECT l.id,l.reference,e.id FROM healthcare_guarantee_letters l
        JOIN audit_events e ON e.entity_id=l.id WHERE e.id=ANY(:ids)
        ON CONFLICT(id) DO UPDATE SET deleted_event_id=excluded.deleted_event_id
        WHERE hc_gl_record_keys.deleted_event_id IS NULL
    '''), {'ids':[event.id for event in events]})
    # None of these five models is a business booking, reservation or stock ledger.
    for model, rows in records:
        if rows:
            removed = db.session.execute(delete(model).where(model.id.in_([r.id for r in rows]))
                .execution_options(synchronize_session=False))
            if removed.rowcount != len(rows):
                raise ValueError('A selected letter changed. Review the selection again.')
    action.result = {'count':len(letters), 'message':f'Deleted {len(letters)} Guarantee Letter(s).'}
    return action.result


def propose(user,payload):
    """Read-only FEFO draft across all selected lines, sharing source capacity."""
    require(user,'create');raw=payload.get('lines')
    if not isinstance(raw,list) or not 1<=len(raw)<=queries.MAX_LINES or any(not isinstance(r,dict) for r in raw):raise ValueError('Select between 1 and 100 PO lines.')
    ids=[whole(r.get('po_line_id'),'PO Line') for r in raw]
    if len(set(ids))!=len(ids):raise ValueError('Select each PO line once.')
    lines=queries.authorized_lines(user,ids);limits=queries.capacity(ids);po_id=whole(payload.get('po_id'),'Sales PO')
    from ..items.stock_match import resolve
    matching=resolve({line.item_id for line in lines.values()})
    pools={pk:min(ids) if ids else pk for pk,ids in matching.items()}
    source_pools={source:pools[pk] for pk,group in matching.items() for source in group}
    sources=queries.source_positions(source_pools,actor=user)
    grouped={}
    for source in sources:
        key=(source_pools[source['item_id']],source['batch'],source['mfg_date'],source['exp_date'])
        group=grouped.setdefault(key,{'id':str(source['inventory_id']),'batch':source['batch'],'pool':key[0],
            'mfg_date':source['mfg_date'].isoformat(),'exp_date':source['exp_date'].isoformat(),'available_qty':0,'position_count':0,'source_codes':[]})
        if source['item_code'] not in group['source_codes']:group['source_codes'].append(source['item_code'])
        group['id']=str(min(int(group['id']),source['inventory_id']));group['available_qty']+=int(source['available_qty']);group['position_count']+=1
    ordered=sorted(grouped.values(),key=lambda r:(r['exp_date'],r['batch'],int(r['id'])))
    used=defaultdict(int);result=[];count=0
    for entry in raw:
        line=lines[whole(entry['po_line_id'])];asn_services.validate_asn_line(line);qty=whole(entry.get('quantity'),'GL Quantity')
        if line.operations_order_id!=po_id:raise ValueError('A selected line belongs to a different Sales PO.')
        if qty>limits[line.id]:raise ValueError(f'PO line {line.line_number} exceeds current bookable quantity {limits[line.id]}.')
        remaining=qty;batches=[]
        for group in ordered:
            if group['pool']!=pools[line.item_id]:continue
            free=group['available_qty']-used[group['id']];take=min(free,remaining)
            if take:
                batches.append({**{k:v for k,v in group.items() if k!='pool'},'item_id':str(line.item_id),'available_qty':str(group['available_qty']),'quantity':str(take),'uom':'PCS' if line.item.stock_uom=='H87' else line.item.stock_uom})
                count+=1;used[group['id']]+=take;remaining-=take
                if count>queries.MAX_BATCHES:raise ValueError('FEFO exceeds 500 batch rows. Narrow this GL selection.')
            if remaining==0:break
        result.append({'po_line_id':str(line.id),'batches':batches,'shortage':str(remaining)})
    return {'lines':result}
