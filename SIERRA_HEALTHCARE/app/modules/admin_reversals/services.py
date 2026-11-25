"""Signed previews, reauthentication, locked revalidation and one final commit."""
from __future__ import annotations

from SIERRA_HEALTHCARE.app.independent.tokens import business_signing_key
from datetime import timedelta
import hmac
from uuid import uuid4
from flask import current_app
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import lazyload
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import AuditEvent, User
from SIERRA_HEALTHCARE.app.core.security import verify_current_password
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from .models import AdminActionReversal as Reversal
from .policy import (HANDLER_VERSION, ReversalError, ReversalConflict, canonical_hash,
                     confirmation_reason, positive_id, request_key)
from .handlers import assess, apply

PREVIEW_SECONDS = 300
REAUTH_FAILURE_LIMIT = 5
REAUTH_WINDOW_MINUTES = 15


class ReauthenticationError(ReversalError):
    pass


def _serializer():
    key = business_signing_key()
    if not key or len(key) < 16:
        raise ReversalError('Secure preview signing is not configured.')
    return URLSafeTimedSerializer(key, salt='apex-admin-domain-reversal-v1')


def _admin(actor_id, *, expected_auth_version=None, lock=False):
    stmt=select(User).options(lazyload('*')).where(User.id==positive_id(actor_id,'Admin'))
    if lock:
        # FOR SHARE protects role/auth-version changes. Compatible with ordinary
        # FK KEY SHARE checks; unlike FOR UPDATE it does not deadlock writers
        # that already locked a domain row before inserting an actor audit FK.
        stmt=stmt.with_for_update(read=True,of=User).execution_options(populate_existing=True)
    user=db.session.scalar(stmt)
    if not user or not user.is_active or not user.is_admin or user.access_status!='ACTIVE' or user.must_change_password:
        raise PermissionError('An active Admin with current authentication is required.')
    if expected_auth_version is not None and int(user.auth_version)!=int(expected_auth_version):
        raise PermissionError('Your authentication changed. Sign in again before reversing an action.')
    return user


def _event(action_id, *, lock=False):
    stmt=select(AuditEvent).options(lazyload('*')).where(AuditEvent.id==positive_id(action_id))
    if lock:
        stmt=stmt.with_for_update(of=AuditEvent).execution_options(populate_existing=True)
    row=db.session.scalar(stmt)
    if row is None:
        raise ReversalError('The selected audit action was not found.')
    return row


def _fingerprint(event, assessment):
    # Includes current versions/line identities and the actual proposed impact;
    # client-supplied before/after values are never accepted by confirm.
    return canonical_hash({'action':str(event.id),'guard':assessment.guard,
                           'impact':assessment.public(),'proposed':assessment.proposed})


def preview_reversal(*, action_id, actor_id, auth_version):
    user=_admin(actor_id,expected_auth_version=auth_version)
    event=_event(action_id)
    assessment=assess(event,lock=False)
    result=assessment.public()
    result.update(action_id=str(event.id),reference=event.display_reference or '',summary=event.display_summary,
                  preview_token=None,expires_in=PREVIEW_SECONDS)
    if assessment.state=='can_revert':
        result['preview_token']=_serializer().dumps({
            'action_id':str(event.id),'actor_id':str(user.id),'auth_version':int(user.auth_version),
            'handler':assessment.handler,'handler_version':HANDLER_VERSION,
            'impact':_fingerprint(event,assessment),'nonce':str(uuid4())})
    return result


def _decode(token, action_id, actor_id, auth_version):
    if not isinstance(token,str) or not token or len(token)>4096:
        raise ReversalError('Generate a valid server preview before confirming.')
    try:
        payload=_serializer().loads(token,max_age=PREVIEW_SECONDS)
    except SignatureExpired:
        raise ReversalConflict('The preview expired. Generate and review a fresh preview.') from None
    except BadSignature:
        raise ReversalError('The preview is invalid or was modified. Generate a new preview.') from None
    if not isinstance(payload,dict) or payload.get('handler_version')!=HANDLER_VERSION:
        raise ReversalError('This preview version is unsupported. Generate a new preview.')
    if payload.get('action_id')!=str(positive_id(action_id)) or payload.get('actor_id')!=str(positive_id(actor_id,'Admin')):
        raise PermissionError('The preview belongs to a different action or Admin.')
    if payload.get('auth_version')!=int(auth_version):
        raise PermissionError('The preview belongs to an older authentication session.')
    payload['nonce']=request_key(payload.get('nonce'))
    return payload


def _reauthenticate(user,password):
    # Per-actor transaction advisory lock serializes this Admin's confirmations
    # and rate-limit decisions across processes. Original-event uniqueness also
    # prevents two different Admins applying the same action.
    recent=utcnow()-timedelta(minutes=REAUTH_WINDOW_MINUTES)
    failures=int(db.session.scalar(select(func.count(AuditEvent.id)).where(
        AuditEvent.actor_id==user.id,AuditEvent.module=='admin_reversals',
        AuditEvent.action=='reauth_failed',AuditEvent.created_at>=recent)) or 0)
    if failures>=REAUTH_FAILURE_LIMIT:
        raise ReauthenticationError('Too many unsuccessful confirmations. Retry after 15 minutes using your current password.')
    # Never put a password in a preview, digest, error, session, audit or log.
    if not isinstance(password,str) or len(password)>256 or not verify_current_password(user,password):
        add_audit_event(module='admin_reversals',action='reauth_failed',actor_id=user.id,
                        summary='Admin reversal reauthentication was unsuccessful.',
                        entity_type='user',entity_id=user.id,
                        metadata={'purpose':'action_reversal'})
        db.session.commit()  # security attempt only; no business action has run
        raise ReauthenticationError('Current password verification failed. No business action was reversed.')


def confirm_reversal(*, action_id, actor_id, auth_version, preview_token, reason, confirmed, password):
    try:
        reason=confirmation_reason(reason,confirmed)
        token=_decode(preview_token,action_id,actor_id,auth_version)
        actor_id=positive_id(actor_id,'Admin')
        # Stable numeric namespace, not a business display reference.
        db.session.execute(select(func.pg_advisory_xact_lock(1095784530, actor_id % 2147483647)))
        user=_admin(actor_id,expected_auth_version=auth_version,lock=True)
        _reauthenticate(user,password)
        event=_event(action_id,lock=True)
        request_hash=canonical_hash({'action':str(event.id),'impact':token['impact'],
                                     'nonce':token['nonce'],'reason':reason,'confirmed':True})
        prior=db.session.scalar(select(Reversal).where(Reversal.original_event_id==event.id))
        if prior:
            if prior.actor_id==actor_id and prior.request_key==token['nonce'] and hmac.compare_digest(prior.request_hash,request_hash):
                result={'ok':True,'replayed':True,'reversal_id':str(prior.id),
                        'reversal_event_id':str(prior.reversal_event_id),'message':'This exact reversal already committed; no second action was performed.'}
                db.session.commit()
                return result
            raise ReversalConflict('Another committed reversal already exists for this action. Reload Action History.')
        assessment=assess(event,lock=True)
        if assessment.state!='can_revert':
            raise ReversalConflict(assessment.message)
        if token.get('handler')!=assessment.handler or not hmac.compare_digest(str(token.get('impact','')),_fingerprint(event,assessment)):
            raise ReversalConflict('The record, dependencies or business impact changed after preview. Review a new preview; nothing was reversed.')
        before=assessment.guard.get('current') or {'status':assessment.guard.get('status'),
                                                  'warehouse_held':assessment.guard.get('warehouse_held')}
        after=dict(assessment.proposed)
        compensation_id=apply(event,assessment,actor_id=actor_id,reason=reason,nonce=token['nonce'])
        audit=add_audit_event(module='admin_reversals',action='action_reverted',actor_id=actor_id,
            entity_type='audit_event',entity_id=event.id,reference=event.reference,
            summary=f'Reverted supported action #{event.id} for {event.reference or "the selected record"}.',
            metadata={'original_event_id':event.id,'compensation_event_id':compensation_id,
                      'handler':assessment.handler,'handler_version':HANDLER_VERSION,
                      'reason':reason,'before':before,'after':after,
                      'external_effects':'No sent emails, documents or payments recalled or replayed.'})
        db.session.flush()
        target_fields={
            'PO_TYPE_EDIT':{'po_type_id':event.entity_id},
            'ORDER_ETD_EDIT':{'purchase_order_id':event.entity_id},
            'UNUSED_HOLDING_CREATE':{'holding_id':event.entity_id},
        }[assessment.handler]
        reversal=Reversal(original_event_id=event.id,reversal_event_id=audit.id,
                          compensation_event_id=compensation_id,actor_id=actor_id,
                          handler_key=assessment.handler,handler_version=HANDLER_VERSION,
                          request_key=token['nonce'],request_hash=request_hash,reason=reason,
                          before_values=before,after_values=after,**target_fields)
        db.session.add(reversal);db.session.flush()
        result={'ok':True,'replayed':False,'reversal_id':str(reversal.id),'reversal_event_id':str(audit.id),
                'message':'Reversal committed. Original history is preserved. Select the previous effective original action to step back again.'}
        db.session.commit()
        return result
    except IntegrityError:
        db.session.rollback()
        raise ReversalConflict('The correction conflicts with an existing record or reversal. Nothing was partially applied; refresh the preview.') from None
    except OperationalError:
        db.session.rollback()
        raise ReversalConflict('Database confirmation could not be verified. Review Action History before retrying; a committed reversal must not be submitted as a new action. No automatic retry was performed.') from None
    except Exception:
        db.session.rollback()
        raise
