"""Raw materials travel from Healthcare to Life independently of customer orders."""
from uuid import UUID, uuid4
from flask import Blueprint, abort, current_app, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required
from sqlalchemy import select, or_
from sqlalchemy.exc import IntegrityError, OperationalError

from apex_runtime.submodule_access import submodule_permissions
from . import documents, stock
from .exchange import Local, number, require


def status(lines):
    total = sum(r['qty'] for r in lines)
    issued = sum(r['dispatched'] for r in lines)
    arrived = sum(r['received'] for r in lines)
    missing = sum(r['missing'] for r in lines)
    if missing:
        return 'Partially Received · Shortage' if arrived else 'Shortage reported'
    if arrived == total:
        return 'Received'
    if arrived:
        return 'Partially Received'
    if issued == total:
        return 'Dispatched / Pending Arrival'
    return 'Partially Dispatched' if issued else 'Delivery Pending'


def pending(table):
    return f"""EXISTS(SELECT 1 FROM intercompany_outbox o
        WHERE o.id={table}.outbox_id AND o.acknowledged_at IS NULL) AS syncing"""


def history(w, owners, term, offset, size, rid=None):
    scope, args = [], {}
    if owners:
        scope.append('r.actor_id=ANY(:owners)')
        args['owners'] = list(owners)
    if rid:
        scope.append('r.id=:rid')
        args['rid'] = rid
    elif term:
        args['term'] = '%' + term + '%'
        scope.append("""(r.reference ILIKE :term OR EXISTS(SELECT 1 FROM raw_lines x WHERE x.request_id=r.id
            AND (x.item_name ILIKE :term OR x.item_code ILIKE :term)) OR EXISTS(
            SELECT 1 FROM raw_dispatches d WHERE d.request_id=r.id AND d.reference ILIKE :term))""")
    where = ' WHERE ' + ' AND '.join(scope) if scope else ''
    records = w.rows(f"""SELECT r.*,count(*) over() AS total,{pending('r')} FROM raw_requests r{where}
        ORDER BY r.id DESC LIMIT :size OFFSET :offset""", **args, size=size, offset=offset)
    if not records:
        return []
    by_id = {r['id']: dict(r, lines=[], dispatches=[]) for r in records}
    ids = list(by_id)
    lines = w.rows('SELECT * FROM raw_lines WHERE request_id=ANY(:ids) ORDER BY id', ids=ids)
    stock.current_labels(w, lines)
    for line in lines:
        by_id[line['request_id']]['lines'].append(line)
    if w.life:
        maps = stock.links(w, [x['healthcare_item_id'] for x in lines])
        for line in lines:
            line['mapping'] = maps.get(line['healthcare_item_id'])
    dispatches = w.rows(f"""SELECT d.*,{pending('d')} FROM raw_dispatches d WHERE request_id=ANY(:ids)
                          ORDER BY d.id DESC""", ids=ids)
    if dispatches:
        batch = {d['id']: dict(d, lots=[], receipts=[]) for d in dispatches}
        for d in batch.values():
            by_id[d['request_id']]['dispatches'].append(d)
        for lot in w.rows("""SELECT t.*, l.item_name,l.unit_code FROM raw_lots t JOIN raw_lines l ON l.id=t.line_id
                         WHERE t.dispatch_id=ANY(:ids) ORDER BY t.id""", ids=list(batch)):
            batch[lot['dispatch_id']]['lots'].append(lot)
        evidence='u.stock_unit,u.stock_good,u.factor,' if w.life else ''
        evidence_join='LEFT JOIN raw_receipt_units u ON u.line_id=p.inbound_line_id' if w.life else ''
        for part in w.rows(f"""SELECT {evidence}r.reference,r.created_at,r.dispatch_id,p.good,p.damage,p.missing,p.reason,
                 t.batch,l.item_name,l.unit_code,{pending('r')} FROM raw_receipts r JOIN raw_parts p ON p.receipt_id=r.id
                 JOIN raw_lots t ON t.id=p.lot_id JOIN raw_lines l ON l.id=t.line_id
                 {evidence_join} WHERE r.dispatch_id=ANY(:ids) ORDER BY r.id DESC,p.id""", ids=list(batch)):
            batch[part['dispatch_id']]['receipts'].append(part)
        for d in batch.values():
            d['arrived'] = all(t['qty'] == t['received'] + t['missing'] for t in d['lots'])
            d['short'] = any(t['missing'] for t in d['lots'])
    for r in by_id.values():
        r['status'] = status(r['lines'])
    return list(by_id.values())


def selected():
    ids = [number(v) for v in request.form.getlist('selected')]
    require(len(ids) == len(set(ids)), 'Remove duplicate selections.')
    return ids


def install(app, workspace):
    life = workspace == 'life'
    module = 'raw.delivery' if life else 'raw.requests'
    title = 'Raw Material Delivery Request' if life else 'Raw Material Request'
    bp = Blueprint('raw', __name__)
    root = '/inventory/raw-material-delivery-request' if life else '/warehouse/raw-material-request'

    def rights(owner=module, edit=False):
        grants = submodule_permissions(current_user, workspace, owner)
        if not grants['edit' if edit or request.method == 'POST' else 'view']:
            abort(403)
        return grants['edit']

    @bp.after_request
    def live(response):
        response.headers['Cache-Control'] = 'private, no-store'
        return response

    def retry_key():
        return f"raw_retry_{current_user.id}_{request.endpoint}_{request.view_args}"

    def current_url(n=None):
        args = {k: request.args[k] for k in ('page','q','size','view','unit') if k in request.args}
        if n is not None:
            args['page'] = n
        return url_for(request.endpoint, **request.view_args, **args)

    def revision(w, owners=()):
        # The central change clocks avoid repeated item and lot reads. Names are
        # never sent to the browser and the token is bound to the viewer's scope.
        from apex_runtime.business_cache import _source_versions
        stamps = _source_versions(w.local.db, [s for s in sources if s.startswith('raw_')])
        return w.local.sign([str(current_user.id), sorted(owners or ()), stamps])

    def unchanged(stamp):
        return request.headers.get('X-Raw-Revision') == stamp and not request.headers.get('X-Raw-Sync')

    def page(screen, edit, **kwargs):
        total = int(kwargs.pop('total', 0))
        term, size, offset = paging()
        return render_template('raw/workspace.html', screen=screen, edit=edit, life=life,
            permission='raw_delivery_request' if life else 'raw_material_request',
            title='Warehouse Receipt' if screen == 'receipt' else title, module=module,
            token=session.get(retry_key()) or str(uuid4()), current_url=current_url,
            q=term, size=size, page=1 + offset//size,
            total=total, pages=(total + size - 1)//size, **kwargs)

    def paging():
        size = min(250, max(1, request.args.get('size', 10, type=int)))
        return request.args.get('q', '').strip()[:120], size, (max(1, min(10000000,
            request.args.get('page', 1, type=int))) - 1) * size

    def save(w, action, destination):
        try:
            doc = action()
            w.db.commit()
            session.pop(retry_key(), None)
            flash((doc['reference'] + ' saved. Synchronization is automatic.') if doc else
                  'Raw material and unit verified.', 'success')
            return redirect(destination, 303)
        except (ValueError, w.mod('federation.transport').RemoteError, OperationalError, IntegrityError) as exc:
            w.db.rollback()
            if isinstance(exc, (OperationalError, IntegrityError)):
                current_app.logger.warning('Raw material transaction rolled back', exc_info=True)
                message = 'Could not confirm the transaction. Check its status and retry the original submission.'
            else:
                message = str(exc)
            if isinstance(exc, OperationalError) and request.form.get('key'):
                session[retry_key()] = str(UUID(request.form['key']))
            else:
                session.pop(retry_key(), None)
            flash(message, 'danger')
            return redirect(current_url(), 303)

    @bp.route(root, methods=['GET','POST'] if life else ['GET'], endpoint=module.split('.')[1])
    @login_required
    def listing():
        edit = rights()
        w = Local(workspace)
        term, size, offset = paging()
        if request.method == 'POST':
            return save(w, lambda: documents.submit(w, current_user.id, request.form['key'],
                {i:number(request.form.get('qty_' + str(i))) for i in selected()}), url_for(module, view='requests'))
        if life and request.args.get('view') != 'requests':
            error = ''
            try:
                rows = w.remote('available', q=term, size=size, offset=offset)['rows']
            except (w.mod('federation.transport').RemoteError, ValueError) as exc:
                rows, error = [], str(exc)
            maps = stock.links(w, [number(i['id']) for i in rows])
            for item in rows:
                item['mapping'] = maps.get(number(item['id']))
            return page('available', edit, rows=rows, error=error, total=rows[0]['total'] if rows else 0)
        owners = None
        if life and not current_user.is_admin:
            owners = w.mod('modules.delivery_requests.access').order_request_owner_ids(current_user) or (current_user.id,)
        stamp = revision(w, owners)
        if unchanged(stamp):
            return '', 204
        rows = history(w, owners, term, offset, size)
        return page('history', edit, records=rows, stamp=stamp, total=rows[0]['total'] if rows else 0)

    if not life:
        @bp.route(root + '/<int:rid>', methods=['GET','POST'])
        @login_required
        def detail(rid):
            edit = rights()
            w = Local(workspace)
            if request.method == 'POST':
                def dispatch():
                    picks = {p: (number(request.form['line_' + str(p)]), number(request.form['qty_' + str(p)]),
                                 request.form['seen_' + str(p)]) for p in selected()}
                    return documents.dispatch(w, current_user.id, request.form['key'], rid, picks)
                return save(w, dispatch, url_for('raw.detail', rid=rid))
            stamp = revision(w)
            if unchanged(stamp):
                return '', 204
            docs = history(w, None, '', 0, 1, rid)
            if not docs:
                abort(404)
            record = docs[0]
            if request.headers.get('X-Raw-Revision'):
                return page('detail', False, doc=record, stamp=stamp, tracking_only=True)
            error = ''
            try:
                mapped = w.remote('mapping', request_id=str(record['life_id']))['rows']
            except (ValueError, w.mod('federation.transport').RemoteError) as exc:
                error, mapped = str(exc), {}
            positions = stock.sources(w, record['lines'])
            for line in record['lines']:
                line['mapped'] = str(line['life_line_id']) in mapped
                line['positions'] = []
                remaining = line['qty'] - line['dispatched']
                line['available'] = 0
                for pos in positions.values():
                    if pos['item_id'] == line['healthcare_item_id']:
                        pos['suggest'] = min(remaining, int(pos['available_qty']))
                        remaining -= pos['suggest']
                        pos['signature'] = documents.lot_signature(w, pos)
                        line['available'] += int(pos['available_qty'])
                        line['positions'].append(pos)
            return page('detail', edit, doc=record, error=error, stamp=stamp,
                ready=any(x['mapped'] and x['positions'] and x['dispatched'] < x['qty'] for x in record['lines']))
    else:
        @bp.route(root + '/verify/<int:item_id>', methods=['GET','POST'])
        @login_required
        def mapping(item_id):
            rights(edit=True)
            return redirect(url_for(module))

        @bp.route('/warehouse-receipts/raw/<int:dispatch_id>', methods=['GET','POST'])
        @login_required
        def receipt(dispatch_id):
            edit = rights(owner)
            w = Local(workspace)
            if request.method == 'POST':
                def confirm():
                    rows = {}
                    for lot in selected():
                        k = str(lot)
                        places = request.form.getlist('location_' + k)
                        quantities = request.form.getlist('place_' + k)
                        require(len(places) == len(quantities), 'Check all placement quantities.')
                        rows[lot] = dict(good=documents.receipt_input(request.form.get('good_' + k) or '0', True),
                            damage=documents.receipt_input(request.form.get('damage_' + k) or '0', True),
                            missing=documents.receipt_input(request.form.get('missing_' + k) or '0', True),
                            reason=request.form.get('reason_' + k, '')[:2000],
                            allocations=[dict(location_id=number(loc), quantity=documents.receipt_input(qty,False))
                                for loc, qty in zip(places, quantities) if loc or qty not in ('', '0')])
                    return documents.confirm(w, current_user.id, request.form['key'],
                        dispatch_id, number(request.form.get('warehouse_id')), rows)
                return save(w, confirm, url_for(owner))
            doc = w.one("""SELECT d.*,r.reference AS request_ref FROM raw_dispatches d JOIN raw_requests r
                ON r.id=d.request_id WHERE d.id=:id""", id=dispatch_id)
            if not doc:
                abort(404)
            lots = w.rows("""SELECT t.*,l.healthcare_item_id,l.item_name,l.item_code,l.unit_code,i.item_name AS life_name,
                t.qty-t.received-t.missing AS open_qty FROM raw_lots t JOIN raw_lines l ON l.id=t.line_id
                JOIN items i ON i.id=t.life_item_id WHERE t.dispatch_id=:id ORDER BY t.id""", id=dispatch_id)
            stock.current_labels(w, (t for t in lots if t['open_qty'] > 0))
            mappings=stock.links(w,[t['healthcare_item_id'] for t in lots])
            for t in lots:
                entry=mappings.get(t['healthcare_item_id'])
                if entry and entry['unit_code']==t['unit_code']:
                    t['local_unit']=entry['local_code']
                    t['factor']=stock.conversion(t['unit_code'],entry['local_code'])
            return page('receipt', edit, doc=doc, lots=lots, outstanding=any(t['open_qty'] for t in lots),
                warehouses=w.mod('modules.warehouses.destinations').allocation_warehouses())

        @bp.get('/warehouse-receipts/raw/locations')
        @login_required
        def locations():
            rights(owner, True)
            w = Local(workspace)
            m = w.mod('modules.flow.material_inventory')
            loc = m.Location
            term, _, _ = paging()
            stmt = select(loc).join(m.Warehouse, m.Warehouse.id == loc.warehouse_id).where(
                m.physical_clause(), loc.warehouse_id == request.args.get('warehouse', 0, type=int))
            if term:
                stmt = stmt.where(or_(*(f.icontains(term, autoescape=True)
                    for f in (loc.location_ref, loc.main_location, loc.rack, loc.level, loc.aisle_name))))
            return jsonify(rows=[dict(id=str(p.id), label=' · '.join(str(v) for v in
                (p.location_ref,p.main_location,p.rack,p.level,p.aisle_name) if v))
                for p in w.db.scalars(stmt.order_by(loc.main_location, loc.id).limit(50))])

    app.register_blueprint(bp)
    from apex_runtime.business_cache import register_dataset
    sources = ['raw_requests','raw_lines','raw_dispatches','raw_lots','raw_receipts','raw_parts','items']
    sources += ['raw_links','flow_item','item_measurement_units'] if life else [
        'item_types','inventory_receipts','inventory_receipt_locations','stock_activities']
    register_dataset(app, workspace, dict(key=module, endpoint=module, methods=['GET'], format='html',
        fields=[], sources=sources, authorization='Live transfer access and local requester scope',
        read_only=True, page=True, live_transfer=True, requires_window_authorization=True))
