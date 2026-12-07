from math import ceil

from flask import Blueprint, abort, render_template, request, send_file
from flask_login import current_user, login_required
from sqlalchemy import String, cast, func, select

from SIERRA_HEALTHCARE.app.core.excel import xlsx_multi_sheet_response_bytes
from SIERRA_HEALTHCARE.app.core.list_pagination import list_size
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize
from SIERRA_HEALTHCARE.app.core.workflow_http import install_errors
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from . import queries

bp = Blueprint('inventory_entry_list', __name__, url_prefix='/inventory/entry-list', template_folder='templates')
install_errors(bp)


@bp.before_request
@login_required
def access():
    authorize(current_user, 'inventory_entry_list')


@bp.after_request
def private(response):
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.get('/')
def index():
    if request.args.get('_facets')=='1':
        from SIERRA_HEALTHCARE.app.core.facets import Facet,render_facets
        return render_facets(lambda args:queries.entries(args,include_totals=False)[0],{
            'warehouse_id':Facet(query=lambda args:select(cast(Warehouse.id,String).label('value'),Warehouse.warehouse_code.label('label'))),
            'entered_by':Facet(query=lambda args:select(cast(User.id,String).label('value'),User.username.label('label')))})
    filters = request.args.to_dict()
    statement, registry = queries.entries(filters,include_totals=False)
    total = int(db.session.scalar(select(func.count()).select_from(statement.subquery())))
    per_page = list_size()
    page = min(max(1, ceil(total / per_page)), max(1, request.args.get('page', 1, type=int) or 1))
    from SIERRA_HEALTHCARE.app.core.side_cards import configuration,definition
    fields=configuration(current_user,definition(current_user,'inventory_entry_list.index'))['fields']
    rows = queries.cards(db.session.execute(queries.ordered(statement, registry, filters)
        .limit(per_page).offset((page - 1) * per_page)).mappings(),fields)
    return render_template('inventory_entry_list/index.html', rows=rows, total=total, page=page,
        filters=filters, warehouses=list(db.session.scalars(select(Warehouse).where(Warehouse.id==queries._positive_id(filters.get('warehouse_id'))))) if filters.get('warehouse_id') else [],
        actors=db.session.execute(select(User.id,User.username).where(User.id==queries._positive_id(filters.get('entered_by')))).all() if filters.get('entered_by') else [])


@bp.get('/<kind>/<int:entry_id>/preview')
def preview(kind, entry_id):
    if kind not in {'inbound', 'inventory'}:
        abort(404)
    statement, registry = queries.entries(inbound_ids=[entry_id] if kind=='inbound' else [],
        receipt_ids=[entry_id] if kind=='inventory' else [])
    rows = queries.details(db.session.execute(statement.where(registry.c.kind == kind, registry.c.id == entry_id)).mappings())
    if not rows:
        abort(404)
    return render_template('inventory_entry_list/_preview.html', entry=rows[0])


@bp.get('/export.xlsx')
def export():
    statement, registry = queries.entries(request.args)
    statement = queries.ordered(statement, registry, request.args)
    # A single ordered result fixes the exported parent identities. New receipts
    # arriving during an export cannot shift offset pages and duplicate a parent.
    result = db.session.execute(statement.execution_options(yield_per=200)).mappings()
    def exported_rows():
        try:
            for parent_rows in result.partitions(200):
                for entry in queries.details(parent_rows):
                    for item in entry['items']:
                        yield (entry['entry_reference'], entry['entry_date_iso'], item['item_name'], item['item_code'],
                            item['nupco_code'], item['batch'], item['mfg'], item['exp'], item['warehouse'], item['location'],
                            item['entered_qty'], entry['entered_by'], entry['remarks'], entry['kind'], str(entry['id']),
                            str(item['line_id'] or ''), str(item['batch_id'] or ''), str(item['inventory_receipt_id'] or ''),
                            str(item['item_id']), str(item['location_id'] or ''))
        finally:
            result.close()
    content = xlsx_multi_sheet_response_bytes([{'name': 'Entry List', 'headers': [
        'Entry Reference', 'Entry Date', 'Item Name', 'Item Code', 'NUPCO', 'Batch', 'MFG', 'EXP', 'Warehouse', 'Location',
        'Entered Qty', 'Entered By', 'Remarks', 'Entry Source', 'Entry ID', 'Entry Line ID', 'Batch ID',
        'Inventory Record ID', 'Item ID', 'Location ID'], 'rows': exported_rows()}], report_name='Inventory Entry List',
        filters={key: value for key, value in request.args.items() if key not in {'page', 'per_page'}})
    return send_file(content, as_attachment=True, download_name='Inventory_Entry_List.xlsx',
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
