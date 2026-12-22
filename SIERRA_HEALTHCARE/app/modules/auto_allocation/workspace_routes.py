"""The approved Healthcare allocation workspace API and navigation context."""
from __future__ import annotations
from base64 import b64encode
from functools import wraps
from io import BytesIO
from pathlib import Path

from flask import current_app, jsonify, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, select
from sqlalchemy.exc import DBAPIError

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import permission_required, module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import business_today
from . import workspace_services as service, workspace_queries as queries, workspace_rules as rules, workspace_reports as reports
from . import services as legacy

BASE = '/api/workspace'


def config(initial_view='new', plan_id=None):
    rights = service.permissions(current_user)
    allowed = rights['can_edit']
    asn_allowed = False
    if rights['can_confirm_normal']:
        try:
            from SIERRA_HEALTHCARE.app.modules.asn_booking.access import require_action
            require_action(current_user,'create'); require_action(current_user,'allocate'); asn_allowed = True
        except PermissionError:pass
    return {'api_base':url_for('auto_allocation.workspace_options').removesuffix('/options'),
        'can_edit':allowed,'can_confirm_normal':rights['can_confirm_normal'],'can_confirm_asn':asn_allowed,
        'business_date':business_today().isoformat(),'initial_plan_id':str(plan_id) if plan_id else None,
        'initial_view':initial_view,'asn_url':url_for('asn_booking.index'),'schedule_url':url_for('operations.booked_qty')}


def _body():
    value = request.get_json(silent=True)
    if not isinstance(value,dict):raise rules.AllocationError('Provide a valid allocation request.')
    return value


def _handled(function):
    @wraps(function)
    def wrapped(*args,**kwargs):
        try:return function(*args,**kwargs)
        except PermissionError as exc:
            db.session.rollback(); return jsonify(ok=False,message=str(exc)),403
        except ValueError as exc:
            db.session.rollback(); return jsonify(ok=False,message=str(exc)),409 if isinstance(exc,legacy.ProposalChanged) else 400
        except DBAPIError as exc:
            db.session.rollback()
            if getattr(exc.orig, 'sqlstate', None) == '57014' or getattr(exc.orig, 'pgcode', None) == '57014':
                return jsonify(ok=False,message='The allocation search exceeded its query limit. Narrow the filters and press Search again.'),503
            raise
    return wrapped


def _read_timeout(milliseconds):
    if db.session.get_bind().dialect.name == 'postgresql':
        db.session.execute(select(func.set_config('statement_timeout', str(milliseconds), True)))


def _review_commit(plan, **extra):
    db.session.flush()
    result = service.review(current_user,plan.id)
    db.session.commit()
    return jsonify(ok=True,**result,**extra)


def _download(data,name,mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'):
    return send_file(BytesIO(data),as_attachment=True,download_name=name,mimetype=mimetype,
        max_age=0,conditional=False,etag=False)


def register_workspace(bp):
    view = permission_required('operations_booked_qty','view')
    edit = permission_required('operations_booked_qty','edit')

    @bp.get(BASE + '/options')
    @login_required
    @view
    @_handled
    def workspace_options():
        _read_timeout(8000)
        return jsonify(ok=True,**queries.options(current_user))

    @bp.post(BASE + '/filter-options')
    @login_required
    @view
    @_handled
    def workspace_filter_options():
        _read_timeout(8000)
        return jsonify(ok=True,**queries.options(current_user,_body()))

    @bp.post(BASE + '/demand')
    @login_required
    @view
    @_handled
    def workspace_demand():
        _read_timeout(30000)
        return jsonify(ok=True,**queries.demand(current_user,_body()))

    @bp.post(BASE + '/po-lines')
    @login_required
    @view
    @_handled
    def workspace_po_lines():
        value = _body(); identity = rules.identity(value.get('po_id'),'Sales PO')
        rows = queries.load_lines(current_user,value.get('filters'),po_ids=[identity],
            item_ids=rules.identities(value.get('selected_item_ids'),'Item',allow_none=True))
        rows = [{**row,'id':row['operations_line_id'],'remaining_qty':row['open_qty']} for row in rows]
        return jsonify(ok=True,rows=rows,lines=rows,po_id=str(identity))

    @bp.post(BASE + '/stock-summary')
    @login_required
    @view
    @_handled
    def workspace_stock_summary():return jsonify(ok=True,**service.stock_summary(current_user,_body()))

    @bp.get(BASE + '/stock/<int:item_id>')
    @login_required
    @view
    @_handled
    def workspace_stock(item_id):return jsonify(ok=True,**service.stock_rows(current_user,item_id,
        request.args.get('min_shelf_life','40'),request.args.get('page',1),request.args.get('per_page',10)))

    @bp.get(BASE + '/excel/template/<kind>')
    @login_required
    @edit
    @_handled
    def workspace_asn_template(kind):
        service._require(current_user, edit=True)
        filename = {'po': 'PO_Requirements.xlsx', 'stock': 'Available_Stock.xlsx'}.get(kind)
        if filename is None:
            return jsonify(ok=False, message='Choose a valid ASN workbook template.'), 404
        return _download((Path(__file__).parent / 'assets' / filename).read_bytes(), filename)

    @bp.post(BASE + '/excel/allocate')
    @login_required
    @edit
    @_handled
    def workspace_excel_allocate():
        from . import asn_plan, asn_upload
        service._require(current_user, edit=True)
        today = business_today()
        options = asn_plan.settings(request.form)
        # All access checks are complete. End the read transaction before
        # parsing the two files so large reports do not tie up a pool slot.
        session = db.session()
        if session.in_transaction() and not (
                session.in_nested_transaction() or session.new or session.dirty or session.deleted):
            session.rollback()
        data, errors, mappings = asn_upload.inputs(
            request.files, request.form, today, sharing=0 < options[1] < 1)
        if errors:
            return jsonify(ok=False, message='Review the highlighted workbook entries and try again.',
                           errors=errors, mappings=mappings), 400
        # Return the report and any shortfalls together. No draft, validation
        # token, cached download or second request is needed to retrieve it.
        report, summary = asn_plan.plan(data['po'], data['stock'], today, options)
        return jsonify(ok=True, workbook=b64encode(report).decode('ascii'), **summary)

    @bp.post(BASE + '/excel/validate')
    @login_required
    @edit
    def workspace_excel_validate():
        # A tab from a previous deployment must never submit a live PO validation here.
        return jsonify(ok=False, message='Reopen Auto Allocation and select Excel to plan from both workbooks.'), 410

    @bp.post(BASE + '/calculate')
    @login_required
    @edit
    @_handled
    def workspace_calculate():return _review_commit(service.calculate(current_user,_body()))

    @bp.get(BASE + '/plans')
    @login_required
    @view
    @_handled
    def workspace_plans():return jsonify(ok=True,**service.list_plans(current_user,request.args))

    @bp.get(BASE + '/plans/<int:plan_id>')
    @login_required
    @view
    @_handled
    def workspace_plan(plan_id):return jsonify(ok=True,**service.review(current_user,plan_id,request.args))

    @bp.get(BASE + '/plans/<int:plan_id>/lines/<int:line_id>/batches')
    @login_required
    @view
    @_handled
    def workspace_batches(plan_id,line_id):return jsonify(ok=True,**service.line_batches(current_user,plan_id,line_id))

    @bp.post(BASE + '/plans/<int:plan_id>/save')
    @login_required
    @edit
    @_handled
    def workspace_save(plan_id):return _review_commit(service.save(current_user,plan_id,_body()))

    @bp.post(BASE + '/plans/<int:plan_id>/remove')
    @login_required
    @edit
    @_handled
    def workspace_remove(plan_id):return _review_commit(service.remove(current_user,plan_id,_body()))

    @bp.post(BASE + '/plans/<int:plan_id>/restore')
    @login_required
    @edit
    @_handled
    def workspace_restore(plan_id):return _review_commit(service.remove(current_user,plan_id,_body(),restore=True))

    @bp.post(BASE + '/plans/<int:plan_id>/recalculate')
    @login_required
    @edit
    @_handled
    def workspace_recalculate(plan_id):return _review_commit(service.calculate(current_user,{**_body(),'plan_id':str(plan_id)},recalculate=True))

    @bp.post(BASE + '/plans/<int:plan_id>/lines/<int:line_id>/booking')
    @login_required
    @edit
    @_handled
    def workspace_booking(plan_id,line_id):return _review_commit(service.setup_booking(current_user,plan_id,line_id,_body()))

    @bp.post(BASE + '/plans/<int:plan_id>/lines/<int:line_id>/confirm')
    @login_required
    @edit
    @_handled
    def workspace_confirm(plan_id,line_id):
        value = _body()
        try:plan,repeated,result = service.confirm(current_user,plan_id,line_id,value)
        except (ValueError,PermissionError) as exc:
            db.session.rollback()
            try:
                service.audit_confirmation_failure(current_user,plan_id,line_id,exc); db.session.commit()
            except Exception:
                db.session.rollback(); current_app.logger.info('Allocation failure audit was unavailable.',exc_info=True)
            raise
        return _review_commit(plan,confirmation=result,repeated=repeated)

    @bp.get(BASE + '/pending-count')
    @login_required
    @view
    @_handled
    def workspace_pending_count():return jsonify(ok=True,**service.pending_count(current_user,
        request.args.get('scope'),request.args.get('plan_id')))

    @bp.post(BASE + '/delete-pending')
    @login_required
    @edit
    @_handled
    def workspace_delete_pending():
        result = service.delete_pending(current_user,_body()); db.session.commit()
        return jsonify(ok=True,**result)

    @bp.get(BASE + '/plans/<int:plan_id>/export')
    @login_required
    @view
    @_handled
    def workspace_export(plan_id):
        snapshot = service.report_snapshot(current_user,plan_id)
        return _download(reports.export_xlsx(snapshot),snapshot['plan']['reference'] + '_Full_Allocation.xlsx')

    @bp.get(BASE + '/plans/<int:plan_id>/lines/<int:line_id>/gl')
    @login_required
    @view
    @_handled
    def workspace_gl(plan_id,line_id):
        snapshot = service.report_snapshot(current_user,plan_id)
        data,name = reports.guarantee_letter(snapshot,str(line_id))
        return _download(data,name,'application/pdf')
