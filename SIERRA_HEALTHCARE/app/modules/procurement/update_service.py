"""One atomic requester update, preserving confirmations and original line IDs."""

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key
from flask import current_app, url_for
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from .models import PurchaseOrder, PurchaseOrderLine, PurchaseOrderCancellationAction
from .update_models import PurchaseOrderUpdate
from .returned_editor import _line_state, _digest, _normalize as normalize_editor
from .amendment_service import _eligible
from .confirmation_rules import exact_qty, idempotency_key
from .local_routing import is_sierra_supplier, route_for_item
from .sierra_cancellation import automatic_cancellation_allowed


class UpdateConflict(ValueError):
    pass


def can_update(actor, po):
    return bool(actor and actor.is_active and actor.access_status == 'ACTIVE' and
        po.requester_id == actor.id and module_permissions(actor, 'procurement_my_orders').edit)


def authorize(actor, po_id, lock=False):
    stmt = select(PurchaseOrder).where(PurchaseOrder.id == po_id, PurchaseOrder.requester_id == actor.id)
    if lock:
        stmt = stmt.with_for_update().execution_options(populate_existing=True)
    po = db.session.scalar(stmt)
    if po is None or not can_update(actor, po):
        raise PermissionError('Only the original requester with Order Request edit access may update this PO.')
    return po


def _signer():
    return URLSafeTimedSerializer(business_signing_key(), salt='po-update-0133')


def _snapshot(po, actor, rows):
    from .supplier_order import current_supplier_order_snapshot
    from SIERRA_HEALTHCARE.app.modules.factory.lifecycle import request_record
    review = request_record(po.id)
    return {'po':str(po.id), 'actor':str(actor.id), 'version':int(po.document_version),
        'issued':int(po.issued_version), 'updated':po.updated_at.isoformat(),
        'source':current_supplier_order_snapshot(po.id).state_token,
        'review': [review.review_status, review.updated_at.isoformat()] if review else None,
        'lines': [[str(row['line'].id),row['active_qty'],row['cancelled_qty'],row['accepted_qty'],
                   row['committed_qty'],row['received_qty'],row['invoice']] for row in rows]}


def editor_state(po_id, actor_id, *, restore_draft=True):
    actor = db.session.get(User, actor_id)
    po = authorize(actor, po_id)
    _eligible(po)
    rows = _line_state(po)
    signed = _signer().dumps(_snapshot(po, actor, rows))
    result = {'po_id':str(po.id),'po_ref':po.po_ref,'status':po.status_label,
        'supplier':{'id':str(po.supplier_id),'name':po.supplier.name,'email':po.supplier.email},
        'planned_etd':po.planned_etd.isoformat() if po.planned_etd else '', 'remarks':po.remarks or '',
        'factory_remarks':'Supplier Confirmed Quantity and ETA remain owned by Factory / Supplier response.',
        'state_token':signed, 'lines':[]}
    for row in rows:
        if row['active_qty'] <= 0: continue
        line, item = row['line'], row['line'].item
        result['lines'].append({'line_id':str(line.id),'line_number':line.line_number,'item_id':str(item.id),
            'item_code':item.item_code,'item_name':item.item_name,'nupco_code':item.nupco_code,
            'ordered_qty':str(row['active_qty']), 'confirmed_qty':str(row['accepted_qty']) if row['accepted_qty'] is not None else 'Not confirmed',
            'can_edit_quantity':True, 'can_remove':True,
            'restriction':('Confirmed / committed line: increases require the existing response correction workflow; eligible reductions use cancellation review.' if row['protected'] else None)})
    result['canonical_lines'] = [dict(row) for row in result['lines']]
    if restore_draft:
        draft = db.session.scalar(select(PurchaseOrderUpdate).where(PurchaseOrderUpdate.purchase_order_id==po.id,
            PurchaseOrderUpdate.actor_id==actor.id).order_by(PurchaseOrderUpdate.id.desc()).limit(1))
        if draft and draft.status == 'DRAFT':
            try:
                valid = _signer().loads(draft.payload['state_token'], max_age=60*60*24*30) == _snapshot(po, actor, rows)
            except (BadSignature, SignatureExpired, KeyError): valid = False
            if valid:
                stored = draft.payload
                identities = {row['item_id']:row for row in result['lines']}
                additions = {str(i.id):i for i in db.session.scalars(select(Item).where(Item.id.in_(
                    [int(row['item_id']) for row in stored['lines'] if not row.get('line_id')])))}
                result['lines'] = []
                for value in stored['lines']:
                    ident = identities.get(str(value['item_id']))
                    if ident is None:
                        item = additions[str(value['item_id'])]
                        ident = {'item_code':item.item_code,'item_name':item.item_name,'nupco_code':item.nupco_code}
                    result['lines'].append({**ident, **value, 'item_id':str(value['item_id']), 'ordered_qty':str(value['ordered_qty'])})
                result.update(planned_etd=stored.get('planned_etd') or '',remarks=stored.get('remarks') or '',draft_reason=stored.get('reason') or '')
                result['factory_remarks'] = 'Your saved draft is restored. Save Updates applies it to the original PO.'
            else:
                result['factory_remarks'] = 'A previous draft is stale because this PO changed. Current values are shown; review and save a new draft.'
    return result


def save_update(po_id, actor_id, payload):
    try:
        if not isinstance(payload, dict): raise ValueError('Submit the current PO form.')
        if set(payload) - {'action','lines','planned_etd','remarks','reason','state_token','request_key','confirm_reduction'}:
            raise ValueError('Only requester-owned Ordered Quantity, items, Planned ETD and remarks may be changed.')
        action = str(payload.get('action') or '').upper()
        if action not in ('DRAFT','SAVE','CANCEL_ALL','CANCEL_REMAINING'):
            raise ValueError('Choose Save Draft, Save Updates or an explicit cancellation action.')
        key = idempotency_key(payload.get('request_key'))
        actor = db.session.get(User, actor_id)
        po = authorize(actor, po_id, lock=True)
        digest = _digest(payload)
        previous = db.session.scalar(select(PurchaseOrderUpdate).where(PurchaseOrderUpdate.purchase_order_id==po.id,
            PurchaseOrderUpdate.request_key==key))
        if previous:
            if previous.actor_id != actor_id or previous.payload_sha256 != digest:
                raise UpdateConflict('This submission key was already used for different changes.')
            db.session.commit()
            return previous, True
        _eligible(po)
        rows = _line_state(po, lock=True)
        try: expected = _signer().loads(str(payload.get('state_token') or ''), max_age=3600)
        except (BadSignature, SignatureExpired): raise UpdateConflict('This PO editor expired. Reopen it before saving.') from None
        if expected != _snapshot(po, actor, rows):
            raise UpdateConflict('The PO, Factory response or commitments changed. Reopen it before saving; nothing was applied.')
        by_line = {row['line'].id:row for row in rows if row['active_qty'] > 0}
        from .services import po_line_progress, create_multi_product_cancellation_request, refresh_po_status
        progress = {int(row['line_id']):row for row in po_line_progress(po.id)}
        reason = str(payload.get('reason') or '').strip()
        if len(reason)>2000: raise ValueError('Update remarks must be at most 2,000 characters.')
        if action in ('CANCEL_ALL','CANCEL_REMAINING') and not reason:
            raise ValueError('Enter the reason for this explicit cancellation.')
        reductions, additions, increases = [], [], []
        if action in ('CANCEL_ALL','CANCEL_REMAINING'):
            if payload.get('confirm_reduction') is not True:
                raise ValueError('Confirm the cancellation before continuing.')
            for line_id, row in by_line.items():
                qty = int(progress[line_id]['cancellable'])
                if action == 'CANCEL_ALL' and qty < row['active_qty']:
                    raise ValueError('The entire PO cannot be cancelled because quantities are committed or received. Use Cancel Eligible Remaining Quantity.')
                if qty > 0: reductions.append({'purchase_order_line_id':line_id,'requested_qty':qty,'remarks':reason})
            planned, remarks, submitted = po.planned_etd, po.remarks or '', []
        else:
            clean = {k:v for k,v in payload.items() if k != 'confirm_reduction'}
            clean['action'] = 'DRAFT'
            _, submitted, planned, remarks, reason = normalize_editor(clean, require_reason=False, allow_empty=True)
            kept = {row['line_id'] for row in submitted if row['line_id'] is not None}
            if kept - set(by_line): raise ValueError('An existing line is inactive or belongs to another PO.')
            items = {item.id:item for item in db.session.scalars(select(Item).where(Item.id.in_([row['item_id'] for row in submitted])))}
            active_items = {row['line'].item_id for row in by_line.values()}
            for value in submitted:
                item = items.get(value['item_id'])
                if value['line_id'] is None:
                    if not item or not item.is_active or item.supplier_id != po.supplier_id or item.id in active_items:
                        raise ValueError('New items must be active, belong to the existing Supplier, and not duplicate an active line.')
                    additions.append(value)
                    continue
                original = by_line[value['line_id']]
                if value['item_id'] != original['line'].item_id: raise ValueError('Existing PO Line identity cannot be changed.')
                difference = value['ordered_qty'] - original['active_qty']
                if difference > 0:
                    if original['protected']:
                        raise ValueError(f"Line {original['line'].line_number} has a confirmed response or fulfillment history. Use the existing Factory/Supplier correction workflow before increasing it. Confirmed Quantity and ETA cannot be edited here.")
                    exact_qty(original['line'].ordered_qty + difference, 'Ordered Quantity', positive=True)
                    increases.append((original, difference))
                elif difference < 0:
                    reductions.append({'purchase_order_line_id':original['line'].id,'requested_qty':-difference,'remarks':reason})
            for line_id in sorted(set(by_line)-kept):
                reductions.append({'purchase_order_line_id':line_id,'requested_qty':by_line[line_id]['active_qty'],'remarks':reason})
        for value in reductions:
            if value['requested_qty'] > int(progress[value['purchase_order_line_id']]['cancellable']):
                raise ValueError('A reduction exceeds eligible remaining quantity. Dispatch, readiness, receipts and other commitments must be retained.')
        header_changes = {}
        if planned != po.planned_etd:
            header_changes['planned_etd'] = {'old':po.planned_etd.isoformat() if po.planned_etd else None,'new':planned.isoformat() if planned else None}
        if remarks != (po.remarks or ''):
            header_changes['remarks'] = {'old':po.remarks,'new':remarks or None}
        header_changed = bool(header_changes)
        if not (reductions or increases or additions or header_changed): raise ValueError('There are no changes to save.')
        if reductions and action != 'DRAFT' and payload.get('confirm_reduction') is not True:
            raise ValueError('Confirm the quantity reductions / removed lines before applying.')
        auto = automatic_cancellation_allowed(po) if reductions else False
        if reductions and not auto and (increases or additions or header_changed):
            raise ValueError('These reductions require cancellation review. Submit the reductions separately, then update other fields after the review is resolved.')
        submission = PurchaseOrderUpdate(purchase_order_id=po.id,actor_id=actor_id,request_key=key,
            payload_sha256=digest,payload=payload,status='DRAFT' if action=='DRAFT' else 'APPLIED')
        db.session.add(submission); db.session.flush()
        if action == 'DRAFT':
            add_audit_event(module='procurement',action='po_update_draft_saved',summary=f'{po.po_ref}: update draft saved.',
                entity_type='purchase_order',entity_id=po.id,reference=po.po_ref,actor_id=actor_id,
                metadata={'submission_id':submission.id,'canonical_po_unchanged':True})
            db.session.commit(); return submission, False
        from SIERRA_HEALTHCARE.app.modules.factory.documents import prepare_factory_po_change
        if additions or increases or header_changed:
            prepare_factory_po_change(po, actor_id)
        version = int(po.document_version) + 1
        changes=[]
        for original, delta in increases:
            line=original['line']; line.ordered_qty += delta; line.updated_at=utcnow()
            changes.append({'line_id':line.id,'item_id':line.item_id,'old':original['active_qty'],'new':original['active_qty']+delta,'action':'INCREASE'})
        for value in additions:
            line=PurchaseOrderLine(purchase_order_id=po.id,item_id=value['item_id'],ordered_qty=value['ordered_qty'],
                added_version=version,procurement_route=route_for_item(items[value['item_id']],po.supplier))
            db.session.add(line); db.session.flush()
            changes.append({'line_id':line.id,'line_number':line.line_number,'item_id':line.item_id,'old':0,'new':line.ordered_qty,'action':'ADD'})
        if additions or increases or header_changed:
            po.document_version=version; po.planned_etd=planned; po.remarks=remarks or None
            po.updated_at=utcnow(); po.updated_by=actor_id
            db.session.flush()
        if reductions:
            # The ordinary editor has optional remarks. Existing cancellation
            # services still receive an explicit, truthful audit description;
            # their approval, locking and commitment checks remain unchanged.
            for reduction in reductions:
                if not reduction['remarks']:
                    reduction['remarks'] = 'Quantity reduced or item removed through Update Order Request.'
            cancellation=create_multi_product_cancellation_request(po_id=po.id,requester_id=actor_id,lines=reductions,commit=False,
                publish_document=not bool(additions or increases or header_changed))
            submission.cancellation_request_id=cancellation.id
            if cancellation.status=='PENDING': submission.status='PENDING_REVIEW'
            for value in reductions:
                row=by_line[value['purchase_order_line_id']]
                changes.append({'line_id':row['line'].id,'item_id':row['line'].item_id,'old':row['active_qty'],
                    'new':row['active_qty']-value['requested_qty'],'action':'CANCEL','status':cancellation.status})
        # Combined updates publish one final internal document after all mutations.
        if (additions or increases or header_changed) and is_sierra_supplier(po.supplier) and po.issued_version:
            from SIERRA_HEALTHCARE.app.modules.factory.documents import ensure_factory_document, _notify_internal_resend
            from SIERRA_HEALTHCARE.app.modules.factory.lifecycle import mark_internal_issue
            from SIERRA_HEALTHCARE.app.modules.factory.proposals import invalidate_factory_proposals
            invalidate_factory_proposals(po,actor_id,reason)
            po.issued_version=po.document_version; db.session.flush()
            document=ensure_factory_document(po,actor_id,reason='REQUESTER_PO_UPDATE')
            mark_internal_issue(po,actor_id,po.document_version,document.id)
            _notify_internal_resend(po,actor_id,document)
        refresh_po_status(po)
        add_audit_event(module='procurement',action='purchase_order_updated',summary=f'{po.po_ref}: requester update {submission.status}.',
            entity_type='purchase_order',entity_id=po.id,reference=po.po_ref,actor_id=actor_id,
            metadata={'submission_id':submission.id,'changes':changes,'header_changes':header_changes,'reason':reason,'document_version':po.document_version,
                'cancellation_request_id':submission.cancellation_request_id})
        db.session.flush()
        from .confirmation_eligibility import record_internal_additions
        record_internal_additions(po,actor_id,[row['line_id'] for row in changes if row['action']=='ADD'],source='Order Request update')
        db.session.commit(); return submission, False
    except Exception:
        db.session.rollback(); raise
