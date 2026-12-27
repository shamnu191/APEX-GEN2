"""Evidence is uploaded outside stock transactions and claimed inside the final posting."""
from dataclasses import dataclass
from hashlib import sha256
from decimal import Decimal
import json
from flask import abort
from sqlalchemy import select, text
from apex_runtime.documents.registry import Owner, one, rows, audit
from apex_runtime.documents.service import allow, lock_requirements, verified, now
from apex_runtime.documents.registry import applicable
from apex_runtime.documents.settings import Actor, connection
from ...core.security import module_permissions
from ...extensions import db
from ..damage_samples import services as issues
from .services import WarehouseReceiptValidationError as Invalid

SOURCES = ('shipment','incoming','local','issue')


@dataclass(frozen=True)
class EvidenceOwner(Owner):
    receipt: bool = False
    damage: bool = False
    business_ref: str | None = None
    damage_field: str = 'damage'

    def permits_type(self, field, choice):
        return choice == 'file' and ((self.receipt and field == 'receipt') or (self.damage and field == self.damage_field))


def _receipt_removals(warehouse, reports, damage):
    fields = {'receipt'} if warehouse.view and warehouse.edit else set()
    if damage and (fields or (reports and reports.view and reports.edit)):
        fields.add('damage')
    return frozenset(fields)


def owner(user, pk, row=None):
    r = row or one(db.session,"""SELECT e.*,coalesce(r.receipt_ref,s.reference) business_ref
        FROM physical_evidence e LEFT JOIN inbound_receipts r ON r.id=e.inbound_id
        LEFT JOIN damage_sample_requests s ON s.id=e.damage_sample_id WHERE e.id=:pk""",pk=pk)
    if not r:
        abort(404)
    posted = r['posted_at'] is not None
    creator = r['created_by'] == user.id
    if not posted and not (creator or user.is_admin):
        abort(403)
    damage_field = 'damage'
    if r['issue_id']:
        # Keep a pre-upgrade issue's original file and replacement slot intact.
        legacy = db.session.scalar(text('''SELECT 1 FROM apex_doc_files a
            JOIN apex_doc_types t ON a.type_id=t.id JOIN apex_doc_fields f ON t.field_id=f.id
            WHERE a.physical_evidence_id=:pk AND f.code='damage' LIMIT 1'''),dict(pk=pk))
        if not legacy:
            damage_field = 'issue_damage'
        rights = issues.grants(user)
        if not rights['view']:
            abort(403)
        if posted:
            if not db.session.scalar(select(issues.Record.id).where(issues.Record.id == r['damage_sample_id'],issues.scope(user))):
                abort(403)
        else:
            if not db.session.scalar(select(issues.Item.id).where(issues.Item.id == r['issue_id'], issues.stock.active_item(user))):
                abort(403)
        edit = rights['edit']
        receipt = False
        removable = {damage_field} if edit else set()
    else:
        wh = module_permissions(user,'warehouse_receipt')
        reports = module_permissions(user,'damage_reports') if posted and r['damage'] else None
        receipt = wh.view
        if not receipt and not (reports and reports.view):
            abort(403)
        edit = wh.edit if receipt else reports.edit
        removable = _receipt_removals(wh, reports, r['damage'])
    return EvidenceOwner(r['reference'],bool(edit),r['created_at'],posted or creator,receipt,r['damage'],r.get('business_ref'),
                         damage_field=damage_field,remove_fields=frozenset(removable))


def body(kind, data):
    # Include all business inputs, including placements, version and retry keys.
    if kind == 'issue':
        return {'review':data.get('review'),'token':data.get('token')}
    common = ['lines','warehouse_id','sfda_status']
    extra = {'incoming':['expected_route_version','operation_id'],'shipment':['manifest_version'],'local':['request_key']}
    if kind == 'incoming' and data.get('batch_version') is not None:
        extra['incoming'].append('batch_version')
    return {k:data.get(k) for k in common + extra[kind]}


def fingerprint(kind, pk, actor, data):
    value = [kind,str(pk),str(actor),body(kind,data)]
    return sha256(json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def draft(user, kind, pk, data):
    if kind not in SOURCES or not isinstance(data,dict):
        abort(400)
    if kind == 'issue':
        from ..damage_samples.services import prepare
        result = prepare(user,data)
        if (result['params']['kind']!='DAMAGE' or result['item'].id!=pk or result['review']!=data.get('review')):
            raise Invalid('Review the current damage quantities and destruction form first.')
        label = result['item'].item_ref
        damage = True
        key = result['params']['request_token']
    else:
        if not module_permissions(user,'warehouse_receipt').edit:
            abort(403)
        lines = data.get('lines')
        if not isinstance(lines,list) or not lines or not all(isinstance(x,dict) for x in lines):
            raise Invalid('Review the receipt lines before adding evidence.')
        try:
            damage = any(Decimal(str(x.get('damage_qty') or 0))>0 for x in lines)
        except ArithmeticError:
            raise Invalid('Check the damage quantities.') from None
        if kind == 'incoming':
            from .intercompany import _load, _active_receiving
            obj = _load(pk)
            _active_receiving(obj,user.id,data.get('expected_route_version'))
            key, label = data.get('operation_id'),obj.source_reference
        elif kind == 'local':
            from .local_factory import local_receiving_po
            obj = local_receiving_po(user,pk,edit=True)
            key,label = data.get('request_key'),obj.po_ref
        else:
            from ..shipments.models import Shipment, SHIPMENT_ARRIVED_WAREHOUSE
            obj = db.session.get(Shipment,pk)
            if not obj or not obj.is_active or obj.status!=SHIPMENT_ARRIVED_WAREHOUSE:
                raise Invalid('Confirm warehouse arrival before adding receipt evidence.')
            key,label = data.get('manifest_version'),obj.shipment_ref
    if not key or len(str(key))>256:
        raise Invalid('Refresh the review to obtain the current confirmation reference.')
    digest = fingerprint(kind,pk,user.id,data)
    # Identical retries recover the original document slot, including an interrupted upload.
    r = one(db.session,f"""INSERT INTO physical_evidence
        (created_by,created_at,operation_key,fingerprint,reference,damage,{kind}_id)
        VALUES(:actor,now(),:key,:sig,:label,:damage,:pk)
        ON CONFLICT(created_by,operation_key,fingerprint) DO NOTHING RETURNING id""",
        actor=user.id,key=str(key),sig=digest,label=label,damage=damage,pk=pk)
    if r:
        eid = r['id']
        db.session.execute(text("UPDATE physical_evidence SET reference=reference||'-EV-'||id WHERE id=:eid"),dict(eid=eid))
        audit(db.session,user.id,'prepared','physical',eid,after={'source':kind,'id':pk,'fingerprint':digest})
    else:
        previous = one(db.session,"SELECT * FROM physical_evidence WHERE created_by=:actor AND operation_key=:key AND fingerprint=:sig",
                       actor=user.id,key=str(key),sig=digest)
        if previous['posted_at']:
            raise Invalid('This operation was already saved. Open its history.')
        eid = previous['id']
    db.session.commit()
    return str(eid)


def claim(kind, pk, actor_id, evidence_id, data, damage):
    from ...core.models import User
    digest = fingerprint(kind,pk,actor_id,data)
    if not evidence_id:
        # Optional confirmations still need a permanent owner for history and
        # later uploads. Create it inside the stock transaction, never commit here.
        r = one(db.session,f"""INSERT INTO physical_evidence
            (created_by,created_at,operation_key,fingerprint,reference,damage,{kind}_id)
            VALUES(:actor,now(),:key,:sig,'Evidence',:damage,:pk)
            ON CONFLICT DO NOTHING RETURNING id""",
            actor=actor_id,key='post:'+digest,sig=digest,damage=damage,pk=pk)
        if not r:
            raise Invalid('This confirmation was already saved. Check its history.')
        evidence_id = r['id']
        db.session.execute(text("UPDATE physical_evidence SET reference='EV-'||id WHERE id=:pk"),dict(pk=evidence_id))
    if not str(evidence_id).isdigit() or len(str(evidence_id))>19 or int(evidence_id)>=2**63:
        raise Invalid('Invalid attachment reference. Review the confirmation again.')
    r = one(db.session,'SELECT * FROM physical_evidence WHERE id=:pk FOR UPDATE',pk=int(evidence_id))
    if (not r or r['posted_at'] or r[kind+'_id']!=int(pk) or actor_id!=r['created_by'] or r['damage']!=damage
            or r['fingerprint']!=digest):
        raise Invalid('The evidence does not match this confirmation. Check history or review the current entry again.')
    user = db.session.get(User,actor_id,populate_existing=True)
    target = owner(user,r['id'],r)
    actor = Actor('healthcare',actor_id,bool(user.is_admin))
    expected = (set() if kind=='issue' else {'receipt'}) | ({target.damage_field} if damage else set())
    rules, files = lock_requirements('physical',r['id'])
    rules = {s['field']:s for s in rules if s['choice']=='file'}
    accepted = []
    for field in sorted(expected):
        rule = rules.get(field)
        if not rule:
            raise Invalid('Receipt and damage document registration is incomplete. Check Document Storage Settings.')
        file = files.get(rule['tid'])
        if not verified(file):
            if applicable(rule,r['created_at']):
                raise Invalid('Upload and verify the '+rule['caption']+' before confirmation. Refresh the attachment settings and retry.')
            continue
        if (file['actor_id']!=actor_id or
            not target.permits_type(field,'file') or not allow('view',actor,target,rule['policy'])):
            raise Invalid('Check the '+rule['caption']+' upload before confirming. The attachment is not verified for this operation.')
        accepted.append(file['id'])
    return r['id'],actor_id,accepted


def link(proof, *, inbound=None, issue=None):
    pk, actor_id, files = proof
    db.session.flush()
    result = one(db.session,"""UPDATE physical_evidence SET posted_at=clock_timestamp(),
         inbound_id=:inbound,damage_sample_id=:issue WHERE id=:pk AND posted_at IS NULL RETURNING id""",
         inbound=inbound,issue=issue,pk=pk)
    if not result:
        raise Invalid('Confirmation already saved. Open its history.')
    audit(db.session,actor_id,'posted','physical',pk,after=dict(inbound=inbound,issue=issue,files=files))


def for_damage(report_id):
    return db.session.scalar(text("""SELECT e.id FROM warehouse_damage_reports d
       JOIN inbound_receipt_lines l ON l.id=d.inbound_receipt_line_id OR
         (d.inbound_receipt_line_id IS NULL AND l.warehouse_receipt_id=d.warehouse_receipt_id)
       JOIN physical_evidence e ON e.inbound_id=l.inbound_receipt_id
       WHERE d.id=:pk AND e.damage"""),dict(pk=report_id))


def for_receipts(user, receipts):
    """Batch locally authorized receipt cards, even after the queue entry has closed."""
    from apex_runtime.documents.service import public_file
    ids = [r.id for r in receipts]
    if not ids:
        return {}
    p = module_permissions(user,'warehouse_receipt')
    if not p.view:
        return {}
    actor = Actor('healthcare',user.id,bool(user.is_admin))
    links = rows(db.session,"""SELECT l.warehouse_receipt_id rid,e.id eid,concat(r.receipt_ref,' · ',e.reference) ref,e.damage,
         f.code field,t.code choice,t.policy,t.enabled,t.required_since,e.created_at evidence_date,
         (m.registered AND f.registered AND t.registered) effective,a.*
         FROM inbound_receipt_lines l JOIN physical_evidence e ON e.inbound_id=l.inbound_receipt_id
         JOIN inbound_receipts r ON r.id=l.inbound_receipt_id
         JOIN apex_doc_modules m ON m.code='physical' JOIN apex_doc_fields f ON f.module_id=m.id
         JOIN apex_doc_types t ON t.field_id=f.id AND t.code='file'
         LEFT JOIN apex_doc_owners o ON o.record_id=e.id AND o.module_id=m.id
         LEFT JOIN apex_doc_files a ON a.type_id=t.id AND a.owner_id=o.id AND a.live=1 AND a.physical_evidence_id=e.id
         WHERE l.warehouse_receipt_id=ANY(:ids) AND (f.code='receipt' OR (f.code='damage' AND e.damage))
         ORDER BY f.id""",ids=ids)
    result = {}
    # A receipt viewer may separately edit its damage report. Use the same
    # field permissions here as when opening the corresponding record.
    reports = module_permissions(user,'damage_reports') if not p.edit and any(r['damage'] for r in links) else None
    for r in links:
        if not r['id'] and not (r['enabled'] and r['effective']):
            continue
        target = EvidenceOwner(r['ref'],p.edit,receipt=True,damage=r['damage'],
                               remove_fields=_receipt_removals(p, reports, r['damage']))
        if not allow('view',actor,target,r['policy']):
            continue
        info = result.setdefault(r['rid'],dict(id=str(r['eid']),reference=r['ref'],files=[]))
        info['files'].append(dict(field=r['field'], required=applicable(r,r['evidence_date']), removed=not r['id'] and applicable(r,r['evidence_date']), file=public_file(actor,r,target,r['policy'],code='physical',pk=r['eid']) if r['id'] else None))
    return result


def policy(user):
    # Local policy only. No provider or token requests on a page read.
    if not user.is_authenticated:
        return {}
    actor = Actor('healthcare',user.id,bool(user.is_admin))
    state = one(db.session,"SELECT * FROM apex_doc_state WHERE workspace='healthcare'")
    active = connection(actor,state)['active']
    result = {}
    for r in rows(db.session,"""SELECT f.code,t.policy,m.base_id,t.folder,t.required_since,t.enabled FROM apex_doc_modules m
      JOIN apex_doc_fields f ON f.module_id=m.id JOIN apex_doc_types t ON t.field_id=f.id
      WHERE m.code='physical' AND t.code='file' AND m.registered AND f.registered AND t.enabled AND t.registered"""):
        permitted = all(allow(a,actor,Owner('draft',True),r['policy']) for a in ('view','upload'))
        result[r['code']] = dict(formats=r['policy']['formats'],limit=r['policy']['limit'],required=applicable(r,now()),
            ready=bool(active and r['base_id'] and r['folder'] and permitted))
    return result

