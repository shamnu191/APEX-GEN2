"""Server-scoped list, note editor, history and note-based Celiac intake."""
from uuid import uuid4
from flask import Blueprint, abort, jsonify, render_template, request, url_for, flash
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from apex_runtime.overlap import stage
from apex_runtime.submodule_access import submodule_permissions
from ...core.pagination import paginate
from ...core.security import module_permissions
from ...core.timezone import business_today
from ...extensions import db
from ..delivery_requests.celiac_selection import hospitals, hospital_for
from ..delivery_requests.models import DeliveryRequest
from . import ledger, source, intake
from .models import Note, Attached, Event

bp=Blueprint('celiac_notes',__name__,url_prefix='/operations/celiac-delivery-notes',template_folder='templates')


@bp.before_request
def release_only():
    if stage()!='release':
        abort(404)


def require(capability):
    access=submodule_permissions(current_user,'healthcare','celiac_notes.index')
    if not access[capability]:
        abort(403)
    return access['edit']


def invoice_card(doc):
    return dict(id=str(doc['id']),number=doc['number'],po=doc['po_number'],internal=doc['internal_po'],
                order=str(doc['order_id']),lines=[dict(id=str(l['item_id']),name=l['name'],code=l['code'],
                unit=l['uom'],qty=str(l['qty'])) for l in doc['lines']])


def render(selector=False):
    q=request.args.get('q','').strip()[:200]
    can_edit=False if selector else require('view')
    template=dict(selector=selector,q=q,edit=can_edit,today=business_today(),token=str(uuid4()),view=None)
    try:
        if request.args.get('id'):
            n=ledger.get(current_user,request.args['id'])
            if selector and n.status!='ACTIVE':
                raise ValueError('Choose an active note.')
            if n.status=='CANCELLED':
                template['cancelled']=n
            else:
                view=ledger.snapshot(n,current_user)
                if selector:
                    view['rows']=[v for v in view['rows'] if v['available']>0]
                    if not view['rows']:
                        raise ValueError('There are no available quantities on this note. Choose another Delivery Note.')
                template.update(view=view,n=n)
                if not selector:
                    used=db.session.scalar(select(DeliveryRequest.id).where(DeliveryRequest.celiac_note_id==n.id).limit(1))
                    template['changeable']=can_edit and not used and not view['columns'] and not any(r['booked'] for r in view['rows'])
                    template['cancellable']=can_edit and not used and not any(
                        not col['event'].voided_at for col in view['columns'])
                    if request.args.get('amend') and template['changeable']:
                        template.update(editor=True,initial=[invoice_card(doc) for doc in view['docs']],version=ledger.version(n))
        elif request.args.get('new') and not selector:
            require('edit')
            template.update(editor=True,initial=[])
        else:
            stmt=ledger.visible(current_user,q)
            if selector:
                stmt=stmt.where(Note.status=='ACTIVE')
            page=paginate(stmt.order_by(Note.id.desc()),request.args.get('page',1,type=int))
            template['page']=page
            numbers={}
            for nid,num in db.session.execute(select(Attached.note_id,Attached.invoice_number).where(
                    Attached.note_id.in_([n.id for n in page.items]),Attached.active).order_by(Attached.id)):
                numbers.setdefault(nid,[]).append(num)
            template['numbers']=numbers
    except ValueError as exc:
        template['message']=str(exc)
    return render_template('celiac_notes/index.html',**template)


@bp.get('/')
@login_required
def index():
    return render()


@bp.get('/invoices')
@login_required
def invoices():
    require('edit')
    page=request.args.get('page',1,type=int)
    q=request.args.get('q','').strip()[:200]
    try:
        if not request.args.get('hospital'):
            rows=paginate(hospitals(current_user,q),page)
            return jsonify(items=[dict(id=str(r.id),name=r.name,area=r.area.name) for r in rows.items],
                           page=rows.page,pages=rows.pages)
        h=hospital_for(current_user,request.args['hospital'])
        result=source.search(current_user,h.area_id,q,page,
            order_id=ledger.positive(request.args['order']) if request.args.get('order') else None,
            internal_po=request.args.get('internal','')[:180],
            exclude_ids=select(Attached.invoice_id).where(Attached.active))
        result['items']=[invoice_card(d) for d in result['items']]
        return jsonify(result)
    except ValueError as exc:
        return jsonify(error=str(exc)),400


def write(action):
    try:
        form=request.form
        if action=='request':
            r=intake.create(current_user,form.get('note_id'),form)
            target=(url_for('delivery_requests.operations_request_details',request_id=r.id)
                    if module_permissions(current_user,'operations_delivery_request').view else url_for('operations.order_tracking'))
            reference=r.request_ref
            saved=r.id
        else:
            require('edit')
            if action=='save':
                n=(ledger.amend if form.get('note_id') else ledger.save)(current_user,form)
            else:
                n=ledger.get(current_user,form.get('note_id'),lock=True)
                (ledger.record if action=='record' else ledger.correct)(current_user,n,form)
            target=url_for('celiac_notes.index',id=n.id)
            reference=n.reference
            saved=n.id
        db.session.commit()
    except (ValueError,IntegrityError) as exc:
        db.session.rollback()
        return jsonify(ok=False,error=str(exc) if isinstance(exc,ValueError) else
            'The reference or selected quantities changed. Review the latest document before trying again.'),409
    flash(reference+(' submitted for approval.' if action=='request' else ' saved.'),'success')
    return jsonify(ok=True,redirect=target,id=str(saved),reference=reference)


@bp.post('/save')
@login_required
def save():
    return write('save')


@bp.post('/deliveries')
@login_required
def record():
    return write('record')


@bp.post('/corrections')
@login_required
def correct():
    return write('correct')


@bp.route('/request',methods=['GET','POST'])
@login_required
def request_note():
    from ..delivery_requests.routes import _require_order_tracking_edit
    _require_order_tracking_edit()
    return render(True) if request.method=='GET' else write('request')

