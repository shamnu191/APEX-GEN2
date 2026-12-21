"""Production line configuration and permanent staff assignments."""
import re

from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from sqlalchemy import func, or_, select

from ...core.timezone import utcnow
from ...extensions import db
from . import bp
from .common import audit, can, page, require, scope, tr, invalidate_scope
from .master_models import ProductionLine
from .masters import _text, _id
from .models import TeamAccess, Work
from .staff import staff_for_ids, staff_page


def _person(u):
    return dict(id=str(u.id), login=str(u.login_id), username=u.username, name=u.name)


@bp.get('/production-lines')
def production_lines():
    require(('lines', 'planner'))
    q = request.args.get('q', '').strip()[:120]
    # Configuration access is independent of operational production staffing.
    # Otherwise an Administrator could not create a line or assign its staff.
    stmt = select(ProductionLine)
    if not can('lines'):
        stmt = stmt.where(scope(ProductionLine.id))
    if q:
        stmt = stmt.where(or_(ProductionLine.code.icontains(q, autoescape=True),
                              ProductionLine.name.icontains(q, autoescape=True)))
    status = request.args.get('status','active')
    if status in ('active', 'inactive'):
        stmt = stmt.where(ProductionLine.active.is_(status == 'active'))
    sort = request.args.get('sort', 'newest')
    order = {'oldest':ProductionLine.id,'name':ProductionLine.name}.get(sort, ProductionLine.id.desc())
    records = page(stmt.order_by(order,ProductionLine.id))
    ids = [line.id for line in records.items]
    counts = dict(db.session.execute(select(TeamAccess.line_id,func.count()).where(
        TeamAccess.active,TeamAccess.line_id.in_(ids)).group_by(TeamAccess.line_id)).all()) if ids else {}
    return render_template('flow/master_lines.html', records=records, counts=counts, status=status, sort=sort,
                           title=tr('Production Lines','خطوط الإنتاج'), editable=can('lines', edit=True))


@bp.get('/production-lines/staff')
def line_staff():
    require('lines',edit=True)
    # Editing must preserve current membership before saving. Defer directory
    # searches until the operator submits criteria, even on an empty query.
    if request.args.get('line_id') and request.args.get('members_only') == '1':
        reply = dict(rows=[], page=1, pages=1)
    else:
        result = staff_page(request.args.get('q',''),request.args.get('page',1,type=int),
                            request.args.get('size',10,type=int))
        reply = dict(rows=[_person(u) for u in result.items], page=result.page, pages=result.pages)
    if request.args.get('line_id'):
        lid = _id(request.args['line_id'])
        require('lines',edit=True,line_id=lid)
        line = db.session.get(ProductionLine,lid) or abort(404)
        if request.args.get('snapshot') != line.updated_at.isoformat():
            raise ValueError(tr('Line settings changed. Reload before editing.',
                                'تغيرت إعدادات الخط. أعد التحميل قبل التعديل.'))
        ids = list(db.session.scalars(select(TeamAccess.user_id).where(
            TeamAccess.line_id==lid, TeamAccess.active).order_by(TeamAccess.id)))
        selected = staff_for_ids(ids)
        reply['selected'] = [_person(selected[uid]) for uid in ids if uid in selected]
        reply['unavailable'] = len(ids) - len(selected)
    return jsonify(reply), 200, {'Cache-Control':'private, no-store'}


@bp.post('/production-lines/save')
def master_save_line():
    require('lines', edit=True)
    form = request.form
    code = _text(form.get('code'), 40, 'Line code').upper()
    if not re.fullmatch(r'[A-Z0-9][A-Z0-9_-]{0,39}', code):
        raise ValueError(tr('Use letters A–Z, numbers, underscores or hyphens for the production line code.',
                            'استخدم الحروف الإنجليزية والأرقام والشرطة أو الشرطة السفلية لرمز الخط.'))
    name = _text(form.get('name'), 120, 'Line name')
    line_id = _id(form['id']) if form.get('id') else None
    if form.get('staff_loaded') != '1':
        raise ValueError(tr('Review the current staff list before saving.',
                            'راجع قائمة الموظفين الحالية قبل الحفظ.'))
    selected = {_id(x) for x in form.getlist('staff')}
    if len(selected) != len(form.getlist('staff')):
        raise ValueError(tr('Each employee may appear only once.', 'اختر الموظف مرة واحدة فقط.'))
    clash = db.session.scalar(select(ProductionLine.id).where(ProductionLine.id != (line_id or 0),
        or_(func.lower(ProductionLine.name).in_([name.lower(),code.lower()]),
            func.lower(ProductionLine.code).in_([code.lower(),name.lower()]))).limit(1))
    if clash:
        raise ValueError(tr('Another production line uses this name or code. Check inactive lines to reactivate a saved code.',
                            'هذا الاسم أو الرمز مستخدم. راجع الخطوط غير النشطة لإعادة تنشيط رمز محفوظ.'))
    reason = form.get('reason','').strip()[:500] or None
    if line_id:
        require('lines', edit=True, line_id=line_id)
        row = db.session.get(ProductionLine,line_id,with_for_update=True) or abort(404)
        if form.get('snapshot') != row.updated_at.isoformat():
            raise ValueError(tr('Line settings changed. Reload before updating.',
                                'تغيرت إعدادات الخط. أعد التحميل قبل التعديل.'))
        if row.code != code:
            raise ValueError(tr('Production line codes are permanent.', 'رموز خطوط الإنتاج ثابتة.'))
        grants = {a.user_id:a for a in db.session.scalars(select(TeamAccess)
                  .where(TeamAccess.line_id==line_id).with_for_update())}
        before = dict(name=row.name,code=row.code,active=row.active,
                      staff=[str(uid) for uid,a in grants.items() if a.active])
    else:
        row = ProductionLine(code=code,name=name,team=name)
        before, grants = None, {}
    if set(staff_for_ids(selected,lock=True)) != selected:
        raise ValueError(tr('Staff access changed. Reload and choose active Sierra Life accounts.',
                            'تغيرت الصلاحيات. أعد التحميل واختر حسابات سييرا لايف النشطة.'))
    # The legacy non-null label is descriptive only. Never use it to authorize.
    if before and row.team == row.name:
        row.team = name
    row.name, row.active, row.updated_at = name, form.get('active') == '1', utcnow()
    if not line_id:
        db.session.add(row)
    db.session.flush()
    for uid in sorted(selected - grants.keys()):
        grants[uid] = TeamAccess(user_id=uid,line_id=row.id,active=True)
        db.session.add(grants[uid])
    for uid, grant in grants.items():
        grant.active = uid in selected
    db.session.flush()
    invalidate_scope()
    audit('Production line updated' if before else 'Production line created', row, before=before,
          after=dict(code=code, name=name, active=row.active,staff=[str(uid) for uid in sorted(selected)],
                     assignments=[str(a.id) for a in grants.values() if a.active]), reason=reason,line_id=row.id)
    if row.active and before and not before['active']:
        from .orders import intake
        from .master_models import FactoryItem
        todo = select(Work.po_id).join(FactoryItem,FactoryItem.item_id==Work.item_id).where(
            FactoryItem.line_id==row.id,Work.status=='SETUP').distinct().order_by(Work.po_id)
        for po_id in db.session.scalars(todo):
            intake(po_id,retry=True)
    db.session.commit()
    if request.accept_mimetypes.best=='application/json':
        return jsonify(ok=True,id=str(row.id))
    flash(tr('Production line saved.', 'تم حفظ خط الإنتاج.'), 'success')
    return redirect(url_for('flow.production_lines',status='active' if row.active else 'inactive'))
