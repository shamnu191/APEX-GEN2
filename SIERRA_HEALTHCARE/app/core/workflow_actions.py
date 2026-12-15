"""Replay identities only; stock and Booking accounting stay in their canonical ledgers."""
import hashlib,json
from sqlalchemy import BigInteger,ForeignKey,Identity,String,DateTime,UniqueConstraint,select,func
from sqlalchemy.dialects.postgresql import JSONB
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.modules.warehouse_stock_holdings.accounting import request_token

class HealthcareWorkflowAction(db.Model):
    __tablename__='healthcare_workflow_actions'
    __table_args__=(UniqueConstraint('actor_id','request_key',name='uq_healthcare_workflow_request'),)
    id=db.Column(BigInteger,Identity(),primary_key=True)
    actor_id=db.Column(BigInteger,ForeignKey('users.id',ondelete='RESTRICT'),nullable=False)
    request_key=db.Column(String(64),nullable=False)
    kind=db.Column(String(40),nullable=False)
    request_hash=db.Column(String(64),nullable=False)
    result=db.Column(JSONB,nullable=False,default=dict)
    created_at=db.Column(DateTime(timezone=True),nullable=False,default=utcnow)

def authorize(user,key,edit=False):
    from SIERRA_HEALTHCARE.app.independent.database import target
    if target()!='healthcare' or not user or not user.is_active:
        raise PermissionError('This action requires an active Healthcare user.')
    rights=module_permissions(user,key)
    if not (rights.edit if edit else rights.view):raise PermissionError('You do not have permission for this action.')

def action_digest(kind,payload):
    return hashlib.sha256(json.dumps({'kind':kind,**payload},sort_keys=True,separators=(',',':'),default=str).encode()).hexdigest()


def action_outcome(user,kind,payload):
    # Same principal, scope, token, lock and digest as the original transaction.
    # Never create a request or block a stock posting from an outcome lookup.
    token=request_token(payload.get('request_key'))
    if not db.session.scalar(select(func.pg_try_advisory_xact_lock(
            func.hashtextextended(f'healthcare-action:{user.id}:{token}',0)))):
        return 'pending',None
    old=db.session.scalar(select(HealthcareWorkflowAction).where(
        HealthcareWorkflowAction.actor_id==user.id,HealthcareWorkflowAction.request_key==token))
    if not old:
        return 'unconfirmed',None
    if old.kind!=kind or old.request_hash!=action_digest(kind,payload):
        raise ValueError('This confirmation key belongs to different values. Review Transfer Out history.')
    return 'confirmed',old.result


def begin_action(user,kind,payload):
    token=request_token(payload.get('request_key'))
    digest=action_digest(kind,payload)
    db.session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f'healthcare-action:{user.id}:{token}',0))))
    old=db.session.scalar(select(HealthcareWorkflowAction).where(HealthcareWorkflowAction.actor_id==user.id,HealthcareWorkflowAction.request_key==token))
    if old:
        if old.kind!=kind or old.request_hash!=digest:raise ValueError('This request was already used with different values. Reload before starting a new action.')
        return old,True
    row=HealthcareWorkflowAction(actor_id=user.id,request_key=token,kind=kind,request_hash=digest,result={})
    db.session.add(row);db.session.flush()
    return row,False
