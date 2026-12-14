"""Bounded read model for the currently authorized order review page."""
from collections import defaultdict
from flask import g
from sqlalchemy import select,func
from sqlalchemy.orm import joinedload,selectinload
from ...extensions import db
from ..items.models import Item
from . import bp
from .models import Change,Schedule

@bp.app_template_global()
def ff_exact_qty(value):
    if value is None:
        return '—'
    value = format(value, 'f')
    return value.rstrip('0').rstrip('.') if '.' in value else value


@bp.app_template_global()
def ff_review(works):
    ids=tuple(sorted(w.id for w in works))
    cache=g.setdefault('flow_review_windows',{})
    if ids in cache:return cache[ids]
    result={wid:{'change':None,'schedules':[],'materials':[],'assigned_line':None} for wid in ids}
    if not ids:return result
    from .models import Work
    from .master_models import ProductionLine
    from .common import effective_work_line
    setup=[w.id for w in works if w.status=='SETUP' and w.line_id is None]
    if setup:
        for wid,name in db.session.execute(select(Work.id,ProductionLine.name)
                .join(ProductionLine,ProductionLine.id==effective_work_line()).where(Work.id.in_(setup))):
            result[wid]['assigned_line']=name
    latest=select(Change.work_id,func.max(Change.id).label('id')).where(Change.work_id.in_(ids)).group_by(Change.work_id).subquery()
    for c in db.session.scalars(select(Change).join(latest,latest.c.id==Change.id).options(selectinload(Change.schedules))):
        result[c.work_id].update(change=c,schedules=list(c.schedules))
    from .production_orders import active_work_qty
    active=active_work_qty([w.id for w in works if w.confirmed])
    for w in works:
        r=result[w.id]
        proposed=r['change'] if r['change'] and r['change'].status=='PENDING' else None
        # Reconciliation continues to protect an approved commitment while a
        # revision is pending. Do not imply that an increase is already covered.
        basis=w.confirmed or (proposed.proposed_qty if proposed else w.requested_qty)
        unbooked=max(0,basis-w.produced-active.get(w.id,0))
        r['shortage']=None if w.error or (w.confirmed and proposed and proposed.proposed_qty!=basis) else max(0,unbooked-w.can_produce)
    from .shortages import work_breakdown
    for offset in range(0,len(ids),100):
        for wid,values in work_breakdown(ids[offset:offset+100]).items():
            result[wid]['materials']=values
    cache[ids]=result
    return result
