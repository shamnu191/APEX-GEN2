"""Capture bounded business dependencies, not generic HTTP activity.

ORM and ORM/Core DML changes are collected in their actual transaction. The
outer commit resolves exact source IDs through foreign keys and reconciles only
those sources. Read requests, login timestamps, preferences, notification read
flags, message text and audit writes have no work on this path.
"""
from __future__ import annotations

from collections import defaultdict

from flask import g, has_request_context
from sqlalchemy import event, inspect, select, text, true, update, or_
from sqlalchemy.orm import lazyload

from .notification_state import ROOT_TABLES, module, provider_root, _catalog, reconcile_sources, signal_bridge
from .notification_projection import source_id_predicate

KEY = 'pending_notification_changes'
GUARD = 'pending_notification_reconciling'
ROOT_BY_TABLE = {value: key for key, value in ROOT_TABLES.items() if key != 'access'}
IGNORED = frozenset(('notifications', 'notification_email_deliveries', 'notification_sales_po_events',
    'task_messages', 'invoice_remarks', 'invoice_history', 'audit_events', 'reference_counters',
    'user_dashboard_layouts', 'user_dashboard_widgets', 'user_notification_preferences',
    'user_quick_modules', 'user_quick_module_preferences', 'user_quick_module_shortcuts',
    'federation_sessions', 'factory_purchase_order_documents',
    'factory_response_draft_lines', 'delivery_asn_draft_letters',
    # Validation choices and retained comparison evidence do not change a
    # business balance. Their FKs identify the proposed record, not a mutation
    # of it. Actual order/opening/match writes are captured independently.
    'operations_opening_import_batches', 'operations_opening_import_rows',
    'operations_opening_import_invoice_selections', 'operations_po_import_changes',
    'operations_import_file_chunks', 'operations_import_workers',
    'minimum_stock_imports', 'minimum_stock_import_rows'))
USER_FIELDS = frozenset(('is_active', 'is_admin', 'staff_access', 'is_factory_account',
    'access_status', 'must_change_password'))
TASK_FIELDS = frozenset(('status', 'assigned_to_user_id', 'assignment_version'))
SUPPLIER_FIELDS = frozenset(('name', 'is_active'))
SCOPE_WORDS = ('permission', 'access', 'profile', 'grant', 'scope', 'factory_account_supplier')
REVERSE_DEPENDENCIES = {
    'transfer_outs': (('transfer_out_lines', 'transfer_out_id'), ('operations_bookings', 'transfer_out_id')),
    'transfer_out_returns': (('transfer_out_return_lines', 'return_id'),),
    'inbound_receipts': (('inbound_receipt_lines', 'inbound_receipt_id'),),
    'operations_booking_headers': (('operations_bookings', 'booking_header_id'),),
    'operations_order_lines': (('operations_bookings', 'operations_entry_id'), ('delivery_request_lines', 'operations_entry_id')),
    'operations_orders': (('operations_order_lines', 'operations_order_id'),),
}


def _pending(session):
    return session.info.setdefault(KEY, {'objects': {}, 'rows': defaultdict(list), 'roots': defaultdict(set), 'users': set()})


def adjustment_changed(session, adjustment):
    """Notify the requester, even when no approval action is theirs."""
    session.execute(text("SELECT pg_notify('apex_actions_0337',:hint || txid_current())"),
        dict(hint=f's:{int(adjustment.requested_by)}:{int(adjustment.id)}:'))
    touch_sources(session,stock_adjustment=[adjustment.id])


def signal_cancelled_request(session, request_id):
    signal_closed_request(session, request_id)


def signal_closed_request(session, request_id):
    """The existing trigger alerts the requester and last responder. Include
    prior reviewers before the action projection removes them. PostgreSQL
    coalesces identical hints in the same transaction and drops them on abort.
    """
    session.execute(text("""
        SELECT pg_notify('apex_actions_0337',
            concat('d:', recipient_user_id, ':', action_parent_id, ':', txid_current()))
        FROM notifications
        WHERE action_pending = true AND action_parent_id = :request_id
          AND action_provider = 'delivery_requests.warehouse'
    """), {'request_id': int(request_id)})


def touch_sources(session, **roots):
    if session.info.get(GUARD): return
    pending = _pending(session)
    for root, ids in roots.items():
        if root not in ROOT_TABLES: raise ValueError('Unknown notification source kind.')
        pending['roots'][root].update(int(value) for value in ids if value is not None)


def touch_event(session, source_type, source_id, target_action=None, notification_type=None):
    if source_id is None or notification_type == 'TASK_REPLY': return
    target = str(target_action or '').upper(); source = str(source_type or '').upper()
    roots = {'FACTORY_DISPATCH_REQUEST':'life_dr','TASK':'task', 'DELIVERY_REQUEST':'drq', 'SHIPMENT':'shipment', 'INVENTORY':'inventory'}
    if source in roots: touch_sources(session, **{roots[source]: [source_id]})
    elif target == 'PENDING_ALLOCATION': touch_sources(session, inbound=[source_id])
    elif target in ('PROCUREMENT_ORDER','PROCUREMENT_OPEN_ORDER','PROCUREMENT_MY_ORDER','PROCUREMENT_RETURNED_ORDER','FACTORY_ORDER','LOCAL_FACTORY_RECEIPT'):
        touch_sources(session, po=[source_id])
    elif target == 'BOOKING_DETAIL': touch_sources(session, booking=[source_id])
    elif target == 'SALES_ORDER_APPROVAL': touch_sources(session, sales_approval=[source_id])
    elif target == 'SALES_LINE_CHANGE': touch_sources(session, sales_change=[source_id])


def _scope_table(table):
    return 'user_id' in table.c and (table.name == 'life_identities' or any(word in table.name for word in SCOPE_WORDS))


def _interesting(table):
    name = table.name
    if name in IGNORED or name.startswith(('intercompany_', 'notification_', 'erp_email_', 'user_email_')):
        return False
    if name == 'users' or _scope_table(table) or name in ('suppliers', 'password_reset_requests'):
        return True
    if name in ROOT_BY_TABLE or name in REVERSE_DEPENDENCIES: return True
    # Follow only business foreign keys; user/master links cannot fan out into
    # another user's work or unrelated products/warehouses.
    return any(fk.target_fullname.split('.')[0] not in ('users','items','suppliers','warehouses','warehouse_locations','locations')
        for column in table.c for fk in column.foreign_keys)


def _row_snapshot(obj):
    table = obj.__table__
    mapper = inspect(obj).mapper
    return {column.name: obj.__dict__.get(mapper.get_property_by_column(column).key) for column in table.c
        if column.primary_key or column.foreign_keys or column.name in USER_FIELDS}


def _record_row(session, table, values):
    if table.name in IGNORED: return
    pending = _pending(session)
    if table.name == 'users':
        if values.get('id') is not None:
            pending['users'].add(int(values['id']))
            pending['roots']['access'].add(int(values['id']))
    elif _scope_table(table):
        pending['users'].update(int(values[key]) for key in ('user_id', 'supervisor_user_id') if values.get(key) is not None)
    elif table.name == 'password_reset_requests':
        if values.get('user_id') is not None: pending['roots']['access'].add(int(values['user_id']))
    pending['rows'][table.name].append(values)


def _fk_target(column):
    # Drafts have their own legitimate action, but their proposed stock/order
    # references are not actual reservations or business mutations.
    draft_parent = {'auto_allocation_draft_lines': 'draft_id',
        'auto_allocation_draft_batches': 'draft_line_id'}.get(column.table.name)
    if draft_parent is not None and column.name != draft_parent:
        return None
    return next((fk.target_fullname.split('.')[0] for fk in column.foreign_keys
        if fk.target_fullname.endswith('.id')), None)


def _roots_from_changes(session, db, pending):
    roots = defaultdict(set, {k: set(v) for k,v in pending['roots'].items()})
    frontier = defaultdict(set)
    for kind, ids in roots.items():
        if kind != 'access':frontier[ROOT_TABLES[kind]].update(ids)
    for name, rows in pending['rows'].items():
        if name in IGNORED: continue
        table = db.metadata.tables.get(name)
        if table is None: continue
        for row in rows:
            value = row.get('id')
            if value is not None: frontier[name].add(int(value))
            for col in table.c:
                target = _fk_target(col); value = row.get(col.name)
                if value is not None and target and target not in ('users','items','suppliers','warehouses','warehouse_locations','locations'):
                    frontier[target].add(int(value))
    connection = session.connection()
    # Header state and Sales assignment changes affect existing child work even
    # when the service does not rewrite every child row. These are exact reverse
    # dependencies of directly changed headers, not a walk across entire modules.
    reverse = REVERSE_DEPENDENCIES
    direct = defaultdict(set)
    for parent, rows in pending['rows'].items():
        if parent in IGNORED: continue
        direct[parent].update(int(row['id']) for row in rows if row.get('id') is not None)
    for kind, ids in pending['roots'].items():
        direct[ROOT_TABLES[kind]].update(ids)
    expanded = defaultdict(set)
    for _ in range(len(reverse) + 1):
        added = False
        for parent, children in reverse.items():
            ids = direct[parent] - expanded[parent]
            if not ids: continue
            expanded[parent].update(ids)
            for child, foreign in children:
                table = db.metadata.tables.get(child)
                if table is None or foreign not in table.c: continue
                ordered = sorted(ids)
                for offset in range(0, len(ordered), 500):
                    values = set(connection.scalars(select(table.c.id).where(source_id_predicate(table.c[foreign],ordered[offset:offset+500]))))
                    frontier[child].update(values)
                    if values - direct[child]: added = True
                    direct[child].update(values)
        if not added: break
    seen = defaultdict(set)
    for _ in range(12):
        following = defaultdict(set)
        for name, values in frontier.items():
            ids = values - seen[name]
            if not ids: continue
            seen[name].update(ids)
            if name in ROOT_BY_TABLE: roots[ROOT_BY_TABLE[name]].update(ids)
            table = db.metadata.tables.get(name)
            if table is None or 'id' not in table.c or name in IGNORED: continue
            columns = [column for column in table.c if _fk_target(column) not in
                (None,'users','items','suppliers','warehouses','warehouse_locations','locations')]
            if not columns: continue
            for offset in range(0, len(ids), 500):
                chunk = sorted(ids)[offset:offset+500]
                for row in connection.execute(select(*columns).where(source_id_predicate(table.c.id,chunk))).mappings():
                    for col in columns:
                        if row[col.name] is not None: following[_fk_target(col)].add(int(row[col.name]))
        frontier = following
        if not frontier: break
    # Child lineage may change aggregate eligibility for a sibling in the same
    # actual ASN/PO/lot. Expand those explicit relationships, never whole tables.
    tables = db.metadata.tables
    if seen.get('operations_booking_headers') and 'asn_booking_headers' in tables:
        t=tables['asn_booking_headers'];roots['asn'].update(connection.scalars(select(t.c.id).where(source_id_predicate(t.c.id,seen['operations_booking_headers']))))
    if seen.get('operations_order_lines') and 'invoice_lines' in tables:
        t=tables['invoice_lines'];roots['invoice'].update(connection.scalars(select(t.c.invoice_id).where(source_id_predicate(t.c.operations_order_line_id,seen['operations_order_lines']))))
    if seen.get('operations_orders'):
        t=tables['operations_order_lines'];ids=set(connection.scalars(select(t.c.id).where(source_id_predicate(t.c.operations_order_id,seen['operations_orders']))))
        roots['sales_change'].update(ids)
        if ids and 'invoice_lines' in tables:
            t=tables['invoice_lines'];roots['invoice'].update(connection.scalars(select(t.c.invoice_id).where(source_id_predicate(t.c.operations_order_line_id,ids))))
    if seen.get('suppliers'):
        t=tables['purchase_orders'];roots['po'].update(connection.scalars(select(t.c.id).where(source_id_predicate(t.c.supplier_id,seen['suppliers']))))
    # Marketplace/final submissions depend on sibling invoices of the same PO.
    if roots.get('invoice') and 'invoice_lines' in tables:
        il=tables['invoice_lines'];ol=tables['operations_order_lines']
        orders=select(ol.c.operations_order_id).join(il,il.c.operations_order_line_id==ol.c.id).where(source_id_predicate(il.c.invoice_id,roots['invoice']))
        roots['invoice'].update(connection.scalars(select(il.c.invoice_id).join(ol,ol.c.id==il.c.operations_order_line_id).where(ol.c.operations_order_id.in_(orders))))
    return {key: set(values) for key, values in roots.items() if values}


def _recipient_ids(session, db, roots, workspace):
    User=module('core.models',workspace).User
    N=module('modules.notifications.models',workspace).Notification
    users=set()
    if roots.get('task'):
        t=db.metadata.tables['tasks'];a=db.metadata.tables['task_assignments'];ids=roots['task']
        users.update(session.scalars(select(t.c.created_by_user_id).where(source_id_predicate(t.c.id,ids))))
        users.update(session.scalars(select(a.c.user_id).where(source_id_predicate(a.c.task_id,ids))))
        users.update(session.scalars(select(t.c.assigned_to_user_id).where(source_id_predicate(t.c.id,ids))))
    if roots.get('damage_samples') and workspace=='healthcare':
        samples = db.metadata.tables['damage_sample_requests']
        users.update(session.scalars(select(samples.c.approver_id).where(
            source_id_predicate(samples.c.id, roots['damage_samples']), samples.c.approver_id.is_not(None))))
    other_roots = set(roots) - {'task','damage_samples'}
    if other_roots:
        # Candidate recipients are narrowed by the existing grant rows before
        # building any source query. Each canonical provider still applies its
        # complete Edit/View, Sales, supplier and department rules afterwards.
        keys = {key for p in _catalog(workspace).values() if provider_root(p)[0] in other_roots
            for key in p.permission_keys}
        from .submodule_access import activity_user_condition
        granted = [activity_user_condition(workspace, key, 'view') for key in sorted(keys)]
        administrators = module('core.security', workspace).administrator_user_condition()
        users.update(session.scalars(select(User.id).where(User.is_active.is_(True),
            User.access_status=='ACTIVE', or_(administrators, *granted))))
    for root, ids in roots.items():
        provider_ids=[p.id for p in _catalog(workspace).values() if provider_root(p)[0]==root]
        users.update(session.scalars(select(N.recipient_user_id).where(N.action_provider.in_(provider_ids),
            source_id_predicate(N.action_parent_id,ids),N.action_pending == true())))
    return sorted(int(value) for value in users if value is not None)


def install_change_capture(app):
    workspace='life' if app.import_name.startswith('SIERRA_LIFE') else 'healthcare'
    Session=module('independent.database',workspace).IsolatedSession
    if getattr(Session,'_pending_notification_capture',False):return
    Session._pending_notification_capture=True
    db=module('extensions',workspace).db

    @event.listens_for(Session,'before_flush')
    def track(session, *_):
        if session.info.get(GUARD):return
        for obj in session.new | session.dirty | session.deleted:
            table=getattr(obj,'__table__',None)
            if table is None or not _interesting(table):continue
            state=inspect(obj);changed={attr.key for attr in state.attrs if attr.history.has_changes()}
            if obj not in session.new and obj not in session.deleted:
                if table.name=='users' and not changed & USER_FIELDS:continue
                if table.name=='tasks' and not changed & TASK_FIELDS:continue
                if table.name=='suppliers' and not changed & SUPPLIER_FIELDS:continue
                if not session.is_modified(obj,include_collections=False):continue
            before = _row_snapshot(obj)
            for column in table.c:
                if not (column.primary_key or column.foreign_keys):continue
                history = state.attrs[state.mapper.get_property_by_column(column).key].history
                if history.deleted:before[column.name] = history.deleted[0]
            _pending(session)['objects'].setdefault(id(obj), (obj, before))

    @event.listens_for(Session,'do_orm_execute')
    def capture_dml(execution):
        session=execution.session
        if session.info.get(GUARD) or not (execution.is_update or execution.is_delete or execution.is_insert):return
        statement=execution.statement;table=getattr(statement,'table',None)
        if table is None or not _interesting(table):return
        if execution.is_update or execution.is_delete:
            values=getattr(statement,'_values',{}) or {}
            names={getattr(key,'name',str(key)) for key in values}
            if not names and execution.is_update:
                batches = execution.parameters if isinstance(execution.parameters,list) else [execution.parameters or {}]
                names = {key for params in batches for key in params if key not in table.primary_key.columns.keys()}
            if table.name=='users' and execution.is_update and names and not names & USER_FIELDS:return
            if table.name=='tasks' and execution.is_update and names and not names & TASK_FIELDS:return
            if table.name=='suppliers' and execution.is_update and names and not names & SUPPLIER_FIELDS:return
            columns=[col for col in table.c if col.primary_key or col.foreign_keys or col.name in USER_FIELDS]
            selection=select(*columns).where(*getattr(statement,'_where_criteria',()))
            parameters=execution.parameters
            batches=parameters if isinstance(parameters,list) else [parameters or {}]
            for params in batches:
                for row in session.connection().execute(selection,params).mappings():_record_row(session,table,dict(row))
        else:
            fixed={getattr(key,'name',str(key)):getattr(value,'value',value) for key,value in (getattr(statement,'_values',{}) or {}).items()}
            batches=execution.parameters if isinstance(execution.parameters,list) else [execution.parameters or {}]
            for params in batches:
                row=dict(fixed,**params)
                _record_row(session,table,row)

    @event.listens_for(Session,'before_commit')
    def reconcile_commit(session):
        if session.info.get(GUARD) or session.in_nested_transaction():return
        session.flush()
        defer_actions=session.info.pop('refresh_delivery_actions', False)
        pending=session.info.pop(KEY,None)
        if not pending:return
        session.info[GUARD]=True
        try:
            for obj,before in pending['objects'].values():
                snapshot=_row_snapshot(obj);snapshot.update({k:v for k,v in before.items() if snapshot.get(k) is None and v is not None})
                pending['rows'][obj.__table__.name].extend((before, snapshot))
                if obj.__table__.name=='users' and snapshot.get('id') is not None:
                    pending['users'].add(int(snapshot['id']))
                    pending['roots']['access'].add(int(snapshot['id']))
                if _scope_table(obj.__table__):
                    pending['users'].update(int(row[key]) for row in (before, snapshot)
                        for key in ('user_id', 'supervisor_user_id') if row.get(key) is not None)
                if obj.__table__.name=='password_reset_requests' and snapshot.get('user_id') is not None:pending['roots']['access'].add(int(snapshot['user_id']))
            roots=_roots_from_changes(session,db,pending)
            if not roots and not pending['users']:return
            if roots.get('task'):
                # The general bell may have been cleared. Wake active participants
                # and removed assignees independently, still in this transaction.
                # PostgreSQL emits the opaque hints only after the outer commit.
                changed = [int(row['id']) for row in pending['rows'].get('task_assignments', ())
                           if row.get('id') is not None]
                session.execute(text('''SELECT pg_notify('apex_actions_0337',
                    concat('t:',uid,':',task_id,':',txid_current()))
                    FROM (
                        SELECT id AS task_id, created_by_user_id AS uid FROM tasks
                        WHERE id = ANY(CAST(:ids AS bigint[]))
                        UNION
                        SELECT task_id, user_id FROM task_assignments
                        WHERE task_id = ANY(CAST(:ids AS bigint[]))
                        AND (removed_at IS NULL OR id = ANY(CAST(:changed AS bigint[])))
                    ) recipients'''), dict(ids=sorted(roots['task']), changed=changed))
            if (defer_actions and workspace=='healthcare' and not pending['users']
                    and not roots.get('access') and not roots.get('task')):
                pairs = sorted((root, int(pk)) for root, ids in roots.items() for pk in ids)
                if pairs:
                    names, keys = zip(*pairs)
                    session.execute(text('''INSERT INTO delivery_action_refresh(root,source_id)
                        SELECT * FROM unnest(CAST(:names AS text[]),CAST(:keys AS bigint[]))'''),
                        dict(names=list(names), keys=list(keys)))
                    signal_bridge(session,'work')
                    session.info['delivery_refresh_queued'] = True
                return
            User=module('core.models',workspace).User;N=module('modules.notifications.models',workspace).Notification
            # Account checkpoints share the normal User lock order. Acquire
            # those rows before the projection lock, including grant-only
            # changes, so a concurrent User update cannot invert those locks.
            if pending['users']:
                session.execute(select(User.id).where(User.id.in_(pending['users']))
                    .order_by(User.id).with_for_update()).all()
            # Serialize pending-state writes with permission changes, without
            # locking business source rows or sending mail from this phase.
            session.execute(text('SELECT pg_advisory_xact_lock(250055, 1)'))
            recipients=_recipient_ids(session,db,roots,workspace) if roots else []
            for user in session.scalars(select(User).options(lazyload('*')).where(User.id.in_(recipients)).order_by(User.id).execution_options(populate_existing=True)):
                reconcile_sources(user,roots,workspace=workspace)
            # Existing work is immediately revalidated after a permission/scope
            # change. Newly granted historical work uses the same bounded,
            # resumable account reconciliation as deployment, not a GET scan.
            for user in session.scalars(select(User).options(lazyload('*')).where(User.id.in_(pending['users'])).order_by(User.id).execution_options(populate_existing=True)):
                previous=defaultdict(set)
                for provider_id,parent in session.execute(select(N.action_provider,N.action_parent_id).where(N.recipient_user_id==user.id,N.action_pending == true())):
                    provider=_catalog(workspace).get(provider_id)
                    if provider and parent:previous[provider_root(provider)[0]].add(int(parent))
                if previous:reconcile_sources(user,previous,workspace=workspace)
                session.execute(update(User).where(User.id==user.id).values(notification_actions_cursor=None,notification_actions_reconciled_at=None))
                # An earlier interrupted account checkpoint can already have
                # NULL status. Always wake revalidation after a new grant.
                session.execute(text("SELECT pg_notify('apex_actions_0337','accounts'),"
                                     "pg_notify('apex_actions_0337',:hint)"),dict(hint='a:'+str(user.id)))
        finally:
            session.info.pop(GUARD,None)

    @event.listens_for(Session,'after_commit')
    def committed(session):
        if session.in_nested_transaction():return
        if session.info.pop('delivery_refresh_queued', False):
            _wake.set()
        if session.info.pop('notification_state_changed',False) and has_request_context():
            g.notification_state_committed=True
        session.info.pop(KEY,None)

    @event.listens_for(Session,'after_rollback')
    def rolled_back(session):
        if session.in_nested_transaction():return
        session.info.pop('refresh_delivery_actions',None)
        session.info.pop('delivery_refresh_queued',None)
        session.info.pop(KEY,None);session.info.pop('notification_state_changed',None)


from threading import Event, Thread
from time import monotonic
_wake = Event()


def drain_delivery_actions(app, limit=48):
    """Run under the existing projection lock. Never claim future changes."""
    workspace = 'healthcare'
    db = module('extensions', workspace).db
    User = module('core.models',workspace).User
    with app.app_context():
        session = db.session()
        session.info[GUARD] = True
        try:
            if not session.scalar(text('SELECT pg_try_advisory_xact_lock(250055, 1)')):
                return -1
            session.execute(text("SET LOCAL lock_timeout='1200ms'"))
            session.execute(text("SET LOCAL statement_timeout='7s'"))
            rows = session.execute(text('''SELECT id, root, source_id, queued_at > now()-interval '45 seconds' AS fresh FROM delivery_action_refresh
                ORDER BY id LIMIT :size'''),dict(size=max(1,min(100,limit)))).all()
            if not rows:
                return 0
            roots = defaultdict(set)
            for row in rows:
                roots[row.root].add(row.source_id)
            if roots.get('drq') and all(r.fresh for r in rows if r.root=='drq'):
                session.execute(text("SET LOCAL apex.delivery_transition='on'"))
            recipients = _recipient_ids(session, db, roots, workspace)
            for user in session.scalars(select(User).options(lazyload('*')).where(
                    User.id.in_(recipients)).order_by(User.id).execution_options(populate_existing=True)):
                reconcile_sources(user,roots,workspace=workspace)
            session.execute(text('DELETE FROM delivery_action_refresh WHERE id=ANY(CAST(:ids AS bigint[]))'),
                            dict(ids=[row.id for row in rows]))
            session.commit()
            return len(rows)
        finally:
            session.rollback()
            db.session.remove()


account_wake = {ws: Event() for ws in ('healthcare','life')}


def start_delivery_refresh(combined):
    # No idle queue reads. Reconnect performs bounded catch-up and existing
    # date-based providers are rescheduled at the business-day boundary.
    from .business_dates import seconds_to_midnight
    from .notification_state import reconcile_pending_batch
    from .notification_transport import listen, _stopping
    from .traffic_control import background_slot
    def run(app, workspace, delivery=False):
        wake = _wake if delivery else account_wake[workspace]
        delay = None
        failure = 1
        while not _stopping.is_set():
            wake.wait(delay)
            if _stopping.is_set():
                return
            wake.clear()
            try:
                with background_slot(app) as admitted:
                    if not admitted or not app.extensions['apex_schema_check'].verified():
                        delay = 3
                        continue
                    if delivery:
                        size = drain_delivery_actions(app, limit=16)
                        delay = .25 if size < 0 else .05 if size == 16 else None
                    else:
                        with app.app_context():
                            result = reconcile_pending_batch(workspace=workspace, source_limit=100,
                                user_limit=1, include_dates=True)
                        delay = seconds_to_midnight() if result['complete'] else (.1 if result['users'] else 1)
                failure = 1
            except Exception as exc:
                app.logger.warning('Pending action recovery deferred (%s)',type(exc).__name__)
                delay = failure = min(60,failure*2)
    for workspace,app in combined.applications.items():
        if app.extensions.get('delivery_refresh_started'):
            continue
        app.extensions['delivery_refresh_started'] = True
        listen(app,workspace)
        Thread(target=run,args=(app,workspace),daemon=True,name='action-reconcile-'+workspace).start()
        if workspace=='healthcare':
            Thread(target=run,args=(app,workspace,True),daemon=True,name='delivery-action-refresh').start()
