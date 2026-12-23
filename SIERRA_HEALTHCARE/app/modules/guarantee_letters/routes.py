from io import BytesIO
from flask import Blueprint,render_template,request,jsonify,send_file,current_app,abort
from flask_login import current_user,login_required
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.workflow_http import install_errors,body,commit_result
from .access import require,rights
from . import queries,services,pdf

bp=Blueprint('guarantee_letters',__name__,url_prefix='/warehouse/gl',template_folder='templates')
install_errors(bp)

@bp.before_request
@login_required
def access():
    require(current_user)
    if request.content_length and request.content_length>2*1024*1024:abort(413)

@bp.after_request
def private(response):
    response.headers['Cache-Control']='private, no-store';response.headers['X-APEX-Workspace']='healthcare'
    return response

@bp.errorhandler(services.StockShortage)
def shortage(error):
    db.session.rollback()
    return jsonify(ok=False,message=str(error),shortages=error.shortages,not_applied=True),400

@bp.get('/')
def index():
    from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
    args=dict(request.args);args['per_page']=list_size()
    data=queries.register(current_user,args)
    return render_template('guarantee_letters/index.html',data=data,rights=rights(current_user))

@bp.get('/records')
def records():return jsonify(ok=True,**queries.register(current_user,request.args))

@bp.get('/new')
def new():
    require(current_user,'create')
    return render_template('guarantee_letters/new.html',rights=rights(current_user))

@bp.get('/orders')
def orders():return jsonify(ok=True,**queries.po_page(current_user,request.args))

@bp.get('/orders/<int:po_id>/lines')
def lines(po_id):return jsonify(ok=True,**queries.po_lines(current_user,po_id,request.args))

@bp.get('/lines/<int:line_id>/batches')
def batches(line_id):return jsonify(ok=True,**queries.batch_page(current_user,line_id,request.args))

@bp.post('/propose')
def propose():return jsonify(ok=True,**services.propose(current_user,body()))

@bp.post('/review')
def review():return jsonify(ok=True,**services.review(current_user,body()))

@bp.post('/asn-review')
def asn_review():return jsonify(ok=True,**services.review_asn(current_user,body()))

@bp.post('/create')
def create():return commit_result(services.create(current_user,body()))

@bp.get('/<int:letter_id>')
def detail(letter_id):
    return render_template('guarantee_letters/detail.html',row=queries.detail(current_user,letter_id),rights=rights(current_user))

@bp.get('/<int:letter_id>/preview')
def preview(letter_id):
    # Explicit context only. Flask render_template would run all global
    # processors, including navigation, shortcuts and preferences, on each click.
    row = queries.detail(current_user, letter_id)
    template = current_app.jinja_env.get_template('guarantee_letters/_preview.html')
    response = current_app.make_response(template.render(row=row, rights=rights(current_user)))
    response.headers['X-APEX-Preview-Record']='gl:'+str(letter_id)
    return response

@bp.get('/<int:letter_id>/pdf')
def download(letter_id):
    require(current_user,'print');letter=queries.get_letter(current_user,letter_id)
    content=pdf.render(letter,current_app.config)
    return send_file(BytesIO(content),mimetype='application/pdf',download_name=letter.reference+'.pdf',
        as_attachment=request.args.get('download')=='1',max_age=0)

@bp.post('/<int:letter_id>/asn-review')
def saved_asn_review(letter_id):return jsonify(ok=True,**services.review_asn(current_user,body(),letter_id))

@bp.post('/<int:letter_id>/add-asn')
def add_asn(letter_id):return commit_result(services.add_asn(current_user,letter_id,body()))

@bp.post('/delete-review')
def delete_review():
    return jsonify(ok=True, **services.delete_review(current_user, body()))


@bp.post('/delete')
def delete_records():
    return commit_result(services.delete_records(current_user, body()))
