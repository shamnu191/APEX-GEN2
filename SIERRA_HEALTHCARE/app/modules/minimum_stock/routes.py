from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import select, or_, func
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.pagination import paginate
from SIERRA_HEALTHCARE.app.core.security import module_permissions, permission_required
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from .models import MinimumStockLevel, MinimumStockImportRow
from .services import (HEADERS, StockConflict, save_single, compare_workbook, owned_import, apply_import, workbook_bytes)

bp = Blueprint('minimum_stock', __name__, url_prefix='/master-data/minimum-stock', template_folder='templates')


@bp.after_request
def no_cache(response):
    response.headers['Cache-Control'] = 'private, no-store'
    return response



def _filtered_list_levels(args):
    from werkzeug.datastructures import MultiDict
    args = MultiDict(args)
    q = args.get('q', '').strip()[:160]
    configured = args.get('configured', '')
    stmt = select(Item).outerjoin(MinimumStockLevel, MinimumStockLevel.item_id == Item.id)
    if q:
        pattern = '%' + q.replace('\\','\\\\').replace('%','\\%').replace('_','\\_') + '%'
        stmt = stmt.where(or_(Item.item_code.ilike(pattern), (Item.nupco_code.ilike(pattern) | Item.nupco_shared_code.ilike(pattern)), Item.item_name.ilike(pattern)))
    if configured == 'set':
        stmt = stmt.where(MinimumStockLevel.quantity.is_not(None))
    elif configured == 'unset':
        stmt = stmt.where(MinimumStockLevel.quantity.is_(None))
    sort = args.get('sort', 'code')
    ordering = {'code': Item.item_code, 'name': Item.item_name, 'nupco': Item.nupco_code,
                'minimum': MinimumStockLevel.quantity}.get(sort, Item.item_code)
    return stmt, q, configured, sort, ordering


@bp.get('/')
@login_required
@permission_required('minimum_stock', 'view')
def list_levels():
    if request.args.get("_facets") == "1":
        from SIERRA_HEALTHCARE.app.core.facets import Facet, enum, render_facets
        return render_facets(lambda a: _filtered_list_levels(a)[0], {'configured': enum('set','unset')})
    stmt, q, configured, sort, ordering = _filtered_list_levels(request.args)
    page = paginate(stmt.order_by(ordering.asc().nullslast(), Item.id), request.args.get('page', 1))
    levels = {row.item_id: row for row in db.session.scalars(select(MinimumStockLevel).where(
        MinimumStockLevel.item_id.in_([item.id for item in page.items])))}
    return render_template('minimum_stock/list.html', page=page, levels=levels, q=q,
        configured=configured, sort=sort, can_edit=module_permissions(current_user, 'minimum_stock').edit)


@bp.route('/<int:item_id>/edit', methods=['GET','POST'])
@login_required
@permission_required('minimum_stock', 'edit')
def edit(item_id):
    item = db.get_or_404(Item, item_id)
    level = db.session.get(MinimumStockLevel, item_id)
    if request.method == 'POST':
        try:
            save_single(item_id=item_id, actor_id=current_user.id, value=request.form.get('quantity'),
                expected_version=request.form.get('version', '-1'))
            flash('Minimum Stock Level saved.', 'success')
            return redirect(url_for('.list_levels', q=item.item_code))
        except (ValueError, PermissionError) as exc:
            flash(str(exc), 'error')
            return render_template('minimum_stock/edit.html', item=item, level=db.session.get(MinimumStockLevel, item_id)), 409 if isinstance(exc, StockConflict) else 400
    return render_template('minimum_stock/edit.html', item=item, level=level)


@bp.get('/template')
@login_required
@permission_required('minimum_stock', 'view')
def template():
    stmt = select(Item.item_code, Item.nupco_code, Item.item_name, MinimumStockLevel.quantity).outerjoin(
        MinimumStockLevel, MinimumStockLevel.item_id == Item.id).order_by(Item.item_code, Item.id)
    content = workbook_bytes(HEADERS, db.session.execute(stmt.execution_options(yield_per=1000)), instructions=[
        'All registered items are included, including inactive and zero-stock items.',
        'Edit only Minimum Stock Level. Item Code and NUPCO Code must both match Item Master.',
        'Blank = No Change. 0 = an explicit zero minimum. [CLEAR] = return to Not Set.',
        'Whole numbers only. Preserve identifiers as Text, especially leading zeros.',
        'Upload, review Old/New values, then Confirm & Apply. Invalid/conflicting rows block the entire import.',
        'This template does not change physical inventory or create items.'])
    return send_file(content, as_attachment=True, download_name='Minimum_Stock_Levels.xlsx')


@bp.route('/upload', methods=['GET','POST'])
@login_required
@permission_required('minimum_stock', 'edit')
def upload():
    if request.method == 'POST':
        file = request.files.get('file')
        try:
            if not file or not file.filename.lower().endswith('.xlsx'):
                raise ValueError('Select the completed .xlsx template.')
            preview = compare_workbook(file, current_user.id)
            return redirect(url_for('.preview', import_id=preview.id))
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), 'error')
    return render_template('minimum_stock/upload.html')


@bp.get('/imports/<int:import_id>')
@login_required
@permission_required('minimum_stock', 'edit')
def preview(import_id):
    try:
        job = owned_import(import_id, current_user.id)
    except PermissionError:
        abort(403)
    if request.args.get('_facets')=='1':
        from SIERRA_HEALTHCARE.app.core.facets import Facet,render_facets
        def candidate(a):
            stmt=select(MinimumStockImportRow).where(MinimumStockImportRow.import_id==job.id)
            if a.get('result') in ('Changed','Unchanged','Invalid','Conflict'):stmt=stmt.where(MinimumStockImportRow.result==a['result'])
            return stmt
        return render_facets(candidate,{'result':Facet(MinimumStockImportRow.result)})
    result = request.args.get('result', '')
    stmt = select(MinimumStockImportRow).where(MinimumStockImportRow.import_id == job.id)
    if result in ('Changed','Unchanged','Invalid','Conflict'):
        stmt = stmt.where(MinimumStockImportRow.result == result)
    page = paginate(stmt.order_by(MinimumStockImportRow.row_number), request.args.get('page', 1))
    return render_template('minimum_stock/preview.html', job=job, page=page, result=result)


@bp.post('/imports/<int:import_id>/apply')
@login_required
@permission_required('minimum_stock', 'edit')
def apply(import_id):
    try:
        count = apply_import(import_id, current_user.id)
        flash(f'{count:,} Minimum Stock Level changes applied. Repeated confirmation does not apply twice.', 'success')
    except PermissionError:
        abort(403)
    except ValueError as exc:
        flash(str(exc), 'error')
    return redirect(url_for('.preview', import_id=import_id))


@bp.get('/imports/<int:import_id>/changes')
@login_required
@permission_required('minimum_stock', 'edit')
def changes(import_id):
    try:
        job = owned_import(import_id, current_user.id)
    except PermissionError:
        abort(403)
    rows = db.session.scalars(select(MinimumStockImportRow).where(
        MinimumStockImportRow.import_id == job.id, MinimumStockImportRow.result != 'Unchanged')
        .order_by(MinimumStockImportRow.row_number).execution_options(yield_per=1000))
    content = workbook_bytes(('Item Code','NUPCO','Item Name','Old Minimum','New Minimum','Change Type','Validation Status','Remarks'),
        ((row.item_code, row.nupco_code, row.item_name, row.old_quantity if row.old_quantity is not None else 'Not Set',
          row.new_quantity if row.new_quantity is not None else 'Not Set', row.result,
          'Valid' if row.result == 'Changed' else row.result, row.remarks) for row in rows), sheet='Changes')
    return send_file(content, as_attachment=True, download_name=f'Minimum_Stock_Changes_{job.id}.xlsx')
