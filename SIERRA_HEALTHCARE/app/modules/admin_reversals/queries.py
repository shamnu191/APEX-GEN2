"""Bounded history queries. Domain dependency checks run only on detail/preview."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.orm import aliased
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.models import AuditEvent, User
from SIERRA_HEALTHCARE.app.core.pagination import Page
from .models import AdminActionReversal as Reversal
from .policy import SUPPORTED, SECURITY_MODULES, READ_ONLY_ACTIONS, ReversalError

FILTER_STATES = {
    '':'All recorded actions', 'preview_required':'Supported family — preview required',
    'already_reverted':'Already Reverted','compensation':'Compensation / Reversal',
    'correction_workflow':'Requires Correction Workflow','not_reversible':'Not Reversible',
}


def history_statement(args, *, timezone_name='Asia/Riyadh'):
    filters={key:str(args.get(key,'') or '').strip() for key in
             ('q','user','module','reference','action','date_from','date_to','eligibility','direction')}
    filters['direction']='asc' if filters['direction']=='asc' else 'desc'
    if filters['eligibility'] not in FILTER_STATES:
        raise ReversalError('Invalid reversal eligibility filter.')
    r=aliased(Reversal,name='original_reversal');c=aliased(Reversal,name='compensation')
    supported=or_(*[and_(AuditEvent.module==m,AuditEvent.action==a,AuditEvent.entity_type==e) for m,a,e in SUPPORTED])
    classification=case(
        (r.id.is_not(None),'already_reverted'),
        (or_(c.id.is_not(None),AuditEvent.module=='admin_reversals'),'compensation'),
        (or_(AuditEvent.module.in_(tuple(SECURITY_MODULES)),func.lower(AuditEvent.action).in_(tuple(READ_ONLY_ACTIONS))),'not_reversible'),
        (supported,'preview_required'),else_='correction_workflow')
    stmt=(select(AuditEvent.id,AuditEvent.created_at,AuditEvent.module,AuditEvent.action,
                 AuditEvent.entity_type,AuditEvent.entity_id,AuditEvent.display_reference.label("reference"),AuditEvent.display_summary.label("summary"),
                 User.username,classification.label('eligibility'),r.id.label('reversal_id'))
          .outerjoin(User,User.id==AuditEvent.actor_id)
          .outerjoin(r,r.original_event_id==AuditEvent.id)
          .outerjoin(c,c.compensation_event_id==AuditEvent.id))
    if filters['q']:
        term=f"%{filters['q'][:200]}%"
        stmt=stmt.where(or_(AuditEvent.summary.ilike(term),AuditEvent.reference.ilike(term),AuditEvent.display_reference.ilike(term)))
    if filters['user']:
        stmt=stmt.where(User.username.ilike(f"%{filters['user'][:80]}%"))
    for key,column in [('module',AuditEvent.module),('action',AuditEvent.action),('reference',AuditEvent.reference)]:
        if filters[key]:
            term=f"%{filters[key][:100]}%"
            stmt=stmt.where(or_(column.ilike(term),AuditEvent.display_reference.ilike(term)) if key=='reference' else column.ilike(term))
    tz=ZoneInfo(timezone_name)
    try:
        if filters['date_from']:
            start=datetime.combine(date.fromisoformat(filters['date_from']),time.min,tz)
            stmt=stmt.where(AuditEvent.created_at>=start.astimezone(timezone.utc))
        if filters['date_to']:
            end=datetime.combine(date.fromisoformat(filters['date_to'])+timedelta(days=1),time.min,tz)
            stmt=stmt.where(AuditEvent.created_at<end.astimezone(timezone.utc))
        if filters['date_from'] and filters['date_to'] and filters['date_from']>filters['date_to']:
            raise ValueError()
    except (ValueError,OverflowError):
        raise ReversalError('Enter a valid date range (From must not be after To).') from None
    if filters['eligibility']:stmt=stmt.where(classification==filters['eligibility'])
    return stmt, filters


def history_page(args, *, timezone_name='Asia/Riyadh'):
    stmt,filters=history_statement(args,timezone_name=timezone_name)
    total=int(db.session.scalar(select(func.count()).select_from(stmt.subquery())) or 0)
    try:p=max(1,int(args.get('page',1)))
    except (ValueError,TypeError):p=1
    pages=max(1,(total+9)//10)
    if p>pages:p=1
    ordering=(AuditEvent.created_at.asc(),AuditEvent.id.asc()) if filters['direction']=='asc' else (AuditEvent.created_at.desc(),AuditEvent.id.desc())
    rows=list(db.session.execute(stmt.order_by(*ordering).limit(10).offset((p-1)*10)).mappings())
    return Page(rows,p,10,total),filters


def activation_time():
    return db.session.scalar(select(func.min(AuditEvent.created_at)).where(
        AuditEvent.module=='admin_reversals',AuditEvent.action=='tracking_enabled',AuditEvent.reference=='20261024_0095'))
