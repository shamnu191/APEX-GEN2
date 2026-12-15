"""Restricted teams, per-user preferences and private delivered evidence."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from flask import abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import select, or_
from werkzeug.utils import secure_filename

from ...core.timezone import utcnow
from ...extensions import db
from ...independent.models import LifeCustomer
from . import bp, back
from .common import audit, can, page, profile, require, tr, work_for, raw_scope, invalidate_scope, warehouse_work_scope
from .models import Document, Profile, TeamAccess, CustomerAccess, Work
from .master_models import ProductionLine
from .staff import staff_page, staff_for_ids
from .masters import _id


def _get_profile(uid):
    p = db.session.scalar(select(Profile).where(Profile.user_id==uid).with_for_update())
    if not p:
        p=Profile(user_id=uid)
        db.session.add(p)
        db.session.flush()
    return p


@bp.post('/preferences')
def preferences():
    p=_get_profile(current_user.id)
    # Factory controls use the existing, user-owned Life profile. Only display
    # choices are accepted here; no record IDs or business state are stored.
    if 'ui_screen' in request.form:
        screen=request.form.get('ui_screen','')
        if (screen not in current_app.view_functions or
                not (screen.startswith('flow.') or screen in
                     ('factory.order_requests','factory.confirmed_orders','operations.order_tracking'))):
            raise ValueError('Choose a valid Factory screen.')
        rules={
            'flow.production': {'item','line','due','progress'},
            'flow.quality': {'item','production','expiry','quantity','progress'},
        }
        all_ui=dict((p.layout or {}).get('ui',{}))
        setting=dict(all_ui.get(screen,{}))
        if 'details_visible' in request.form:
            value=request.form['details_visible']
            if value not in ('true','false'):raise ValueError('Choose a valid display preference.')
            setting['details_visible']=value=='true'
        if 'filters_open' in request.form:
            value=request.form['filters_open']
            if value not in ('true','false'):raise ValueError('Choose a valid filter preference.')
            setting['filters_open']=value=='true'
        if 'reference_visible' in request.form:
            value=request.form['reference_visible']
            if value not in ('true','false'):raise ValueError('Choose a valid reference preference.')
            setting['reference_visible']=value=='true'
        if 'ui_fields' in request.form:
            fields=request.form.getlist('field')
            if screen not in rules or not fields or len(fields)!=len(set(fields)) or not set(fields)<=rules[screen]:
                raise ValueError('Choose available card fields.')
            setting['card_fields']=fields
            if 'width' in request.form:
                widths=request.form.getlist('width')
                if len(widths)!=len(fields) or any(not v.isdigit() or not 30<=int(v)<=360 for v in widths):
                    raise ValueError('Enter card field widths between 30 and 360 pixels.')
                setting['card_widths']=[int(v) for v in widths]
        all_ui[screen]=setting
        p.layout={**(p.layout or {}),'ui':all_ui}
        db.session.commit()
        return {'ok':True,'configuration':setting}
    if request.form.get('lang') in ('ar','en'):
        p.language=request.form['lang']
    if 'cards' in request.form:
        key='sales_cards' if request.form.get('cards')=='sales' else 'cards'
        p.layout={**(p.layout or {}),key:[v for v in request.form.getlist('field') if v in
            ('code','team','customer','ordered','confirmed','material','due')][:7]}
    db.session.commit()
    if request.headers.get('X-Flow-Preferences')=='1':return {'ok':True}
    return back()


def _line_stamp(ids):
    return sha256(','.join(str(x) for x in sorted(ids)).encode()).hexdigest()


@bp.route('/teams',methods=['GET','POST'])
def teams():
    require('admin',request.method=='POST')
    lines=list(db.session.scalars(select(ProductionLine).where(ProductionLine.active)
                                  .order_by(ProductionLine.name,ProductionLine.id)))
    active_ids={x.id for x in lines}
    if request.method=='POST':
        uid=_id(request.form.get('id'))
        subject=staff_for_ids([uid],lock=True).get(uid)
        reason=request.form.get('reason','').strip()
        selected={_id(x) for x in request.form.getlist('line')}
        if not subject or not reason or len(reason)>500 or not selected.issubset(active_ids):
            raise ValueError(tr('Choose an active Life identity and active lines, and record why.',
                                'اختر حساب لايف نشطاً وخطوطاً نشطة واكتب السبب.'))
        p=_get_profile(subject.id)
        grants={row.line_id:row for row in db.session.scalars(select(TeamAccess).where(
            TeamAccess.user_id==subject.id).with_for_update())}
        current={k for k,a in grants.items() if a.active and k in active_ids}
        if request.form.get('line_snapshot') != _line_stamp(current):
            raise ValueError(tr('Line assignments changed. Refresh and review before saving.',
                                'تغيرت تعيينات الخطوط. أعد التحميل والمراجعة قبل الحفظ.'))
        restrict='restrict_customers' in request.form
        codes={code.strip() for code in request.form.get('customer_codes','').splitlines() if code.strip()}
        if len(codes)>500 or any(len(code)>80 for code in codes):
            raise ValueError('Choose up to 500 exact customer codes.')
        customers=dict(db.session.execute(select(LifeCustomer.customer_code,LifeCustomer.id)
            .where(LifeCustomer.active,LifeCustomer.customer_code.in_(codes))).all())
        if restrict and set(customers)!=codes:
            raise ValueError(tr('Check each active customer code. Enter one per line.',
                                'تحقق من رمز كل عميل نشط واكتب رمزاً واحداً في كل سطر.'))
        if p.limit_customers and not restrict and 'remove_limits' not in request.form:
            raise ValueError(tr('Confirm removal of the existing customer restriction.',
                                'أكّد إلغاء تقييد العملاء الحالي.'))
        memberships={m.customer_id:m for m in db.session.scalars(select(CustomerAccess).where(CustomerAccess.user_id==subject.id))}
        def state():
            return dict(customer_limit=p.limit_customers,customers=[str(k) for k,v in memberships.items() if v.active],
                lines=[str(k) for k,v in grants.items() if v.active],
                approve_bom=p.approve_bom,release=p.release,user=str(subject.id),
                restricted=bool(grants) and not all(v.active for v in grants.values()))
        before=state()
        p.limit_customers=restrict
        selected_clients=set(customers.values()) if restrict else set()
        for cid in selected_clients - memberships.keys():
            memberships[cid]=CustomerAccess(user_id=subject.id,customer_id=cid)
            db.session.add(memberships[cid])
        for cid,m in memberships.items():
            m.active=cid in selected_clients
        # Historical Profile.release is retained as audit evidence only.
        # Central User Access independently governs Quarantine operations.
        p.approve_bom='approve_bom' in request.form
        if 'all_lines' in request.form:
            selected=active_ids
        for line in lines:
            if line.id not in current ^ selected:
                continue
            if line.id not in grants:
                grants[line.id]=TeamAccess(user_id=subject.id,line_id=line.id)
                db.session.add(grants[line.id])
            grants[line.id].active=line.id in selected
            line.updated_at=utcnow()
        audit('Factory team access changed',p,before,state(),reason)
        invalidate_scope()
        db.session.commit()
        flash(tr('Team permissions saved.','تم حفظ صلاحيات الفريق.'),'success')
        return back()
    keyword=request.args.get('q','').strip()[:120]
    result=staff_page(keyword,request.args.get('page',1,type=int),request.args.get('size',10,type=int))
    ids=[u.id for u in result.items]
    rights={p.user_id:p for p in db.session.scalars(select(Profile).where(Profile.user_id.in_(ids)))}
    assigned={(t.user_id,t.line_id) for t in db.session.scalars(select(TeamAccess).where(TeamAccess.user_id.in_(ids),TeamAccess.active))}
    customer_codes={}
    for uid,code in db.session.execute(select(CustomerAccess.user_id,LifeCustomer.customer_code)
            .join(LifeCustomer,LifeCustomer.id==CustomerAccess.customer_id)
            .where(CustomerAccess.user_id.in_(ids),CustomerAccess.active).order_by(LifeCustomer.customer_code)):
        customer_codes.setdefault(uid,[]).append(code)
    return render_template('flow/teams.html',result=result,customer_codes=customer_codes,lines=lines,rights=rights,assigned=assigned,
        stamps={uid:_line_stamp(lid for user,lid in assigned if user==uid and lid in active_ids) for uid in ids})


def doc_target(kind,pk,edit=False):
    from .material_models import Requirement, RawLot
    from .production_models import Batch
    from .production import visible_batches
    from .shipping_models import Load
    if kind=='work':
        w=work_for(pk)
        require(('orders','confirmed','planner','production','shipping'),edit,w.line_id)
        return w.id
    if kind=='batch':
        require(('production','quality','release'),edit)
        quality_role = 'quality' if can(('quality','release'), edit) else 'production'
        b=db.session.scalar(select(Batch).where(Batch.id==pk,visible_batches(quality_role))) or abort(404)
        require(('production','quality','release'),edit,b.line_id)
        return None
    if kind=='raw_lot':
        require(('quality','materials','release'),edit)
        if not db.session.scalar(select(RawLot.id).where(RawLot.id==pk,raw_scope())):
            abort(404)
        return None
    if kind in ('requirement','load'):
        target=Requirement if kind=='requirement' else Load
        obj=db.session.get(target,pk) or abort(404)
        if kind=='load':
            require('shipping' if edit else ('shipping','dispatched'),edit)
            w=db.session.scalar(select(Work).where(Work.id==obj.work_id,warehouse_work_scope())) or abort(404)
            from .shipping import load_visible
            if not load_visible(pk):
                abort(403)
        else:
            w=work_for(obj.work_id)
            require(('materials','planner'),edit,w.line_id)
        return w.id
    abort(404)


def _validate_file(upload):
    if not upload:
        raise ValueError('Choose a PDF, PNG or JPEG file.')
    raw=upload.stream.read(8388609)
    ext=Path(upload.filename or '').suffix.lower()
    if not raw or len(raw)>8388608 or ext not in ('.png','.jpg','.jpeg','.pdf'):
        raise ValueError('Choose a PDF, PNG or JPEG up to 8 MB.')
    try:
        if ext=='.pdf':
            from pypdf import PdfReader
            if not raw.startswith(b'%PDF-') or b'%%EOF' not in raw[-1024:] or any(
                    key in raw for key in (b'/JavaScript',b'/OpenAction',b'/Launch',b'/EmbeddedFile')):
                raise ValueError()
            reader=PdfReader(BytesIO(raw),strict=True)
            if reader.is_encrypted or '/Pages' not in reader.root_object:
                raise ValueError()
            mime='application/pdf'
        else:
            from PIL import Image
            with Image.open(BytesIO(raw)) as image:
                if image.width*image.height>24000000 or image.format!=('PNG' if ext=='.png' else 'JPEG'):
                    raise ValueError()
                mime=Image.MIME[image.format]
                image.verify()
    except Exception:
        raise ValueError('This document could not be validated. Use a standard PDF or photo.') from None
    return (secure_filename(Path(upload.filename).stem)[:140] or 'evidence')+ext,mime,raw


@bp.post('/evidence/<kind>/<int:record_id>')
def upload_document(kind,record_id):
    work_id=doc_target(kind,record_id,True)
    name,mime,raw=_validate_file(request.files.get('file'))
    doc=Document(kind=kind,record_id=record_id,actor_id=current_user.id,filename=name,media_type=mime,
                 body=raw,digest=sha256(raw).hexdigest())
    db.session.add(doc)
    db.session.flush()
    audit('Evidence attached',doc,after={'kind':kind,'record_id':str(record_id),'filename':name,'sha256':doc.digest},work_id=work_id)
    db.session.commit()
    return back()


@bp.get('/evidence/<int:doc_id>')
def download(doc_id):
    doc=db.session.get(Document,doc_id) or abort(404)
    doc_target(doc.kind,doc.record_id)
    response=send_file(BytesIO(doc.body),as_attachment=True,mimetype=doc.media_type,download_name=doc.filename)
    response.headers['Cache-Control']='private, no-store'
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Content-Security-Policy']="default-src 'none'; sandbox"
    return response

