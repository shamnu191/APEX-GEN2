"""Shared authorization, cache clocks and audit helpers for the Life session."""
import json
from uuid import uuid4
from sqlalchemy.orm import defer
from flask import abort, g, has_request_context, request, url_for
from flask_login import current_user
from sqlalchemy import and_, case, exists, false, or_, select, true, text

from ...core.audit import add_audit_event
from ...core.security import module_permissions
from ...core.workspaces import access_state
from ...extensions import db
from ...independent.models import LifeCustomer, LifeCustomerOrder, IntercompanyMapping, IntercompanyPeer
from ..factory.routing import _membership_scope
from ..procurement.models import PurchaseOrder
from .master_models import ProductionLine
from .models import Work, TeamAccess, Profile, Document, CustomerAccess

ROLES = {'orders': 'factory_order_requests', 'confirmed': 'factory_confirmed_orders',
         'masters':'items', 'bom':'items', 'materials':'flow_materials', 'raw':'flow_raw',
         'lines':'flow_lines', 'planner':'flow_planner', 'production':'flow_production',
         'quality':'flow_quality','release':'flow_quality','shipping':'flow_shipping',
         'reports':'flow_reports','admin':'flow_admin','finished':'flow_finished',
         'dispatch_requests':'flow_dispatch_requests','dispatched':'flow_dispatched',
         'procurement':'procurement_pending_orders'}


def serialize():
    db.session.execute(text('SELECT pg_advisory_xact_lock(309110)'))


def profile():
    if not hasattr(g,'flow_profile'):
        g.flow_profile = db.session.scalar(select(Profile).where(Profile.user_id==current_user.id))
    return g.flow_profile


def language():
    return getattr(profile(),'language',None) or 'en'


def tr(en, ar):
    return ar if language() == 'ar' else en


def _permissions():
    if not hasattr(g, 'flow_rights'):
        g.flow_rights = {}
    return g.flow_rights


def _team():
    if not hasattr(g, 'flow_team'):
        rows = db.session.execute(select(TeamAccess.line_id, TeamAccess.active, ProductionLine.active)
                                  .join(ProductionLine,ProductionLine.id==TeamAccess.line_id)
                                  .where(TeamAccess.user_id==current_user.id)).all()
        # Line deactivation revokes operational access just like removing staff.
        # Keep this one bounded lookup in the request, never in a process cache.
        g.flow_team = frozenset(i for i, enabled, line_active in rows if enabled and line_active)
        g.flow_restricted = bool(rows)
    return g.flow_team


def can(role, edit=False, line_id=None):
    if not current_user.is_authenticated:
        return False
    if isinstance(role,(list,tuple,set)):
        return any(can(r,edit,line_id) for r in role)
    if role not in ROLES:
        return False
    cache = _permissions()
    if (role,edit) not in cache:
        p = module_permissions(current_user, ROLES[role])
        allowed = p.edit if edit else p.view
        if role == 'bom':
            allowed = allowed and bool(getattr(profile(), 'approve_bom', False))
        cache[role,edit] = bool(allowed)
    if not cache[role,edit]:
        return False
    if line_id is not None and role in ('quality', 'release'):
        team = _team()
        return (not g.flow_restricted or int(line_id) in team or access_state(current_user)['admin'])
    if line_id is not None and role not in ('masters','bom','raw','lines','admin','quality','release',
                                          'shipping','dispatch_requests','dispatched'):
        # Module privileges and operational line membership are independent.
        # An Administrator has no implicit factory production-line assignment.
        return int(line_id) in _team()
    return True


def require(role, edit=False, line_id=None):
    if not can(role,edit,line_id):
        abort(403)


def scope(column, uid=None):
    """Operational manufacturing rows always require active line membership.

    Explicit actors are used by bounded notification/background projections;
    current-user requests reuse a single indexed team lookup. Master-data
    administration deliberately uses ``configuration_scope`` instead.
    """
    if uid is not None:
        return exists(select(TeamAccess.id).join(ProductionLine,
            ProductionLine.id==TeamAccess.line_id).where(TeamAccess.user_id==uid,
            TeamAccess.line_id==column, TeamAccess.active, ProductionLine.active)
            .correlate_except(TeamAccess, ProductionLine))
    team = _team()
    return column.in_(team) if team else false()


def unscoped_master():
    if not can('masters', edit=True):
        return False
    if access_state(current_user)['admin']:
        return True
    _team()
    return not g.flow_restricted


def configuration_scope(column):
    # A synced product may await its first line assignment. Editors can
    # classify it without ever gaining access to another line's existing work.
    if unscoped_master():
        return true()
    if can('masters', edit=True):
        return or_(column.is_(None), scope(column))
    return scope(column)


def customer_scope(column, uid=None):
    # This can narrow the existing supplier grant, never extend it. A restricted
    # account with no current memberships retains an empty customer scope.
    uid = current_user.id if uid is None else uid
    restricted = exists(select(Profile.id).where(Profile.user_id==uid,Profile.limit_customers).correlate_except(Profile))
    allowed = select(CustomerAccess.customer_id).where(CustomerAccess.user_id==uid,CustomerAccess.active).correlate_except(CustomerAccess)
    return or_(~restricted,column.in_(allowed))


def raw_scope():
    from .material_models import RawLot
    return or_(RawLot.customer_id.is_(None), customer_scope(RawLot.customer_id))


def verified_healthcare_order(po_id, source_instance, customer_id):
    """Local evidence of a signed, paired Healthcare customer order.

    A display label or intercompany customer flag alone is not authority. Both
    the permanent source instance and the PO's origin mapping must agree with
    the reviewed Healthcare peer. No remote call or cross-database read occurs.
    """
    return exists(select(IntercompanyMapping.id).join(IntercompanyPeer,
        IntercompanyPeer.instance_id==IntercompanyMapping.origin_instance)
        .join(LifeCustomer,LifeCustomer.id==customer_id).where(
            IntercompanyPeer.workspace=='healthcare',
            IntercompanyPeer.instance_id==source_instance,
            IntercompanyMapping.table_name=='purchase_orders',
            IntercompanyMapping.local_id==po_id,LifeCustomer.intercompany,LifeCustomer.active)
        .correlate_except(IntercompanyMapping, IntercompanyPeer, LifeCustomer))


def factory_customer_scope(uid=None):
    """PO/LifeCustomerOrder predicate shared by rows and notification audiences.

    Verified Healthcare demand is governed by line staff and module grants.
    Existing supplier/customer limits continue to constrain other customers.
    """
    uid = current_user.id if uid is None else uid
    return or_(verified_healthcare_order(PurchaseOrder.id, LifeCustomerOrder.source_instance,
                                        LifeCustomerOrder.customer_id),
        and_(_membership_scope(uid,PurchaseOrder.supplier_id),
             customer_scope(LifeCustomerOrder.customer_id,uid)))


def po_scope(uid=None):
    # A distinct parent relation keeps repeated peer/mapping checks at PO
    # granularity instead of reevaluating them for every production work row.
    authorized = (select(PurchaseOrder.id).join(LifeCustomerOrder, LifeCustomerOrder.purchase_order_id==PurchaseOrder.id)
                  .where(factory_customer_scope(uid)).distinct()
                  .correlate_except(PurchaseOrder, LifeCustomerOrder))
    return authorized


def _quality_administrator(uid):
    """Match the local Life actor, including during background reconciliation.

    Administrator status is a signed shared-login attribute. The local user
    row deliberately does not persist it. The caller still needs the explicit
    Quarantine grant and the underlying work must satisfy the order fence.
    """
    if isinstance(uid, int):
        from apex_runtime.notification_projection import current_projection
        projection = current_projection()
        if projection and int(projection.user.id) == uid:
            return bool(projection.user.is_admin and projection.user.is_active)
        if has_request_context() and getattr(g, 'life_actor_id', None) == uid:
            return bool(g.shared_identity_access.get('admin'))
    # Set-based audience queries pass User.id, not a Healthcare principal ID.
    from ...independent.identity import shared_administrator_identity_ids
    from ...independent.models import LifeIdentity
    return exists(select(LifeIdentity.id).where(LifeIdentity.user_id == uid,
        LifeIdentity.healthcare_identity_id.in_(shared_administrator_identity_ids()))
        .correlate_except(LifeIdentity))


def quality_line_scope(column, uid=None):
    """Preserve the existing independent QA grant and explicit staff limits."""
    if uid is None:
        _team()
        if not g.flow_restricted or access_state(current_user)['admin']:
            return true()
        return scope(column)
    configured = exists(select(TeamAccess.id).where(TeamAccess.user_id == uid)
                        .correlate_except(TeamAccess))
    return or_(~configured, scope(column, uid), _quality_administrator(uid))


def operational_order_ids(uid):
    """Customer-order IDs only, shared by QA, Warehouse and their counts.

    Inventory and notification requests have an independent ORM fence against
    reading customer orders as purchasing records. Never remove that fence.
    Use a positive identity-only join here, requiring customer access even for
    signed Healthcare demand and the supplier grant for all other orders.
    """
    po = PurchaseOrder.__table__
    order = LifeCustomerOrder.__table__
    return (select(po.c.id).join(order, order.c.purchase_order_id == po.c.id)
        .where(customer_scope(order.c.customer_id, uid),
            or_(verified_healthcare_order(po.c.id, order.c.source_instance, order.c.customer_id),
                _membership_scope(uid, po.c.supplier_id)))
        .distinct().correlate_except(po, order))


def _unrestricted_customer(uid):
    return ~exists(select(Profile.id).where(Profile.user_id == uid, Profile.limit_customers)
                   .correlate_except(Profile))


def quality_work_scope(uid=None):
    """Historical work without a customer must still prove its PO line."""
    from ..procurement.models import PurchaseOrderLine
    actor = current_user.id if uid is None else uid
    po, line = PurchaseOrder.__table__, PurchaseOrderLine.__table__
    # Legacy work still has a known supplier. Test that supplier below,
    # reserving the NULL supplier check for genuinely unattributed lots.
    legacy = and_(_unrestricted_customer(actor),
        ~exists(select(LifeCustomerOrder.id).where(
            LifeCustomerOrder.purchase_order_id == Work.po_id).correlate_except(LifeCustomerOrder)),
        exists(select(line.c.id).join(po, po.c.id == line.c.purchase_order_id).where(
            line.c.id == Work.po_line_id, po.c.id == Work.po_id,
            line.c.item_id == Work.item_id, _membership_scope(actor, po.c.supplier_id))
            .correlate_except(line, po)))
    return and_(quality_line_scope(Work.line_id, uid),
                or_(Work.po_id.in_(operational_order_ids(actor)), legacy))


def unrestricted_quality_opening(uid=None):
    """Unattributed lots cannot satisfy an explicit customer or supplier limit."""
    uid = current_user.id if uid is None else uid
    return and_(_unrestricted_customer(uid), _membership_scope(uid, None))


def warehouse_work_scope(uid=None):
    """Warehouse placement and dispatch never require production staffing."""
    if uid is not None:
        return Work.po_id.in_(operational_order_ids(uid))
    actor = current_user.id
    cached = getattr(g, 'flow_warehouse_predicate', None)
    if cached is None or cached[0] != actor:
        cached = g.flow_warehouse_predicate = (actor, Work.po_id.in_(operational_order_ids(actor)))
    return cached[1]


def unrestricted_warehouse_opening(uid=None):
    """Unattributed opening stock is visible only without a restricted scope."""
    # NULL supplier cannot satisfy an assigned supplier grant. This preserves
    # explicit current and historical supplier boundaries until an approved
    # customer schedule provides the stock's authoritative order attribution.
    uid = current_user.id if uid is None else uid
    return unrestricted_quality_opening(uid)


def effective_work_line():
    """Read-only routing for pre-upgrade setup rows with no saved line yet.

    Existing committed assignments always keep their stored line. Only a SETUP
    row without a line can use its currently configured, active finished-product
    line so the assigned team can open it and run the normal Recheck action.
    """
    from .master_models import FactoryItem
    configured=(select(FactoryItem.line_id).join(ProductionLine,ProductionLine.id==FactoryItem.line_id)
        .where(FactoryItem.item_id==Work.item_id,FactoryItem.kind=='FINISHED',ProductionLine.active)
        .correlate(Work).scalar_subquery())
    return case((and_(Work.status=='SETUP',Work.line_id.is_(None)),configured),else_=Work.line_id)


def work_scope(uid=None):
    if uid is None and has_request_context() and hasattr(g,'flow_work_predicate'):
        return g.flow_work_predicate
    # Keep the ordinary line_id predicate visible to PostgreSQL's existing
    # indexes. Only old NULL-line SETUP rows need the master-routing fallback.
    from .master_models import FactoryItem
    fallback=select(FactoryItem.item_id).where(FactoryItem.kind=='FINISHED',
        scope(FactoryItem.line_id,uid)).correlate_except(FactoryItem)
    assigned=or_(scope(Work.line_id,uid),and_(Work.line_id.is_(None),Work.status=='SETUP',
                                           Work.item_id.in_(fallback)))
    predicate=and_(assigned, Work.po_id.in_(po_scope(uid)))
    if uid is None and has_request_context():
        g.flow_work_predicate=predicate
    return predicate


def invalidate_scope():
    """Refresh this request after an explicit staff/master configuration write."""
    if has_request_context():
        for name in ('flow_profile','flow_team','flow_restricted','flow_rights','flow_work_predicate','flow_warehouse_predicate'):
            g.pop(name,None)


def factory_line_scope(po_line_id, item_id, uid=None):
    """Exact saved routing, with active product routing only before intake.

    A later master change must not move an already committed work record into
    another team's scope. Legacy lines without Work use their actual Item ID.
    Customer isolation is enforced separately by ``po_scope`` on the parent.
    """
    from .master_models import FactoryItem
    saved = select(Work.id).where(Work.po_line_id==po_line_id).correlate_except(Work)
    configured = select(FactoryItem.item_id).where(FactoryItem.item_id==item_id,
        FactoryItem.kind=='FINISHED',scope(FactoryItem.line_id,uid)).correlate_except(FactoryItem)
    return or_(saved.where(work_scope(uid)).exists(), and_(~saved.exists(),configured.exists()))


def work_for(work_id, lock=False):
    stmt = select(Work).where(Work.id==work_id,work_scope())
    if lock:
        stmt = stmt.with_for_update(of=Work).execution_options(populate_existing=True)
    return db.session.scalar(stmt) or abort(404)


def page(statement):
    size = max(1,min(request.args.get('size',10,type=int),100))
    return db.paginate(statement,page=max(1,request.args.get('page',1,type=int)),per_page=size,error_out=False)


def page_url(n):
    args = dict(request.args)
    args.update(request.view_args or {})
    args['page'] = n
    return url_for(request.endpoint,**args)


def audit(action,obj,before=None,after=None,reason=None,*,work_id=None,line_id=None):
    from .bridge import publish
    pk = getattr(obj,'id',None) or getattr(obj,'item_id',None)
    if not pk:
        db.session.flush()
        pk = getattr(obj,'id',None) or getattr(obj,'item_id',None)
    meta = {'before':before,'after':after,'reason':reason,
            'work_id':str(work_id) if work_id else None,'line_id':str(line_id) if line_id else None}
    add_audit_event(module='FactoryFlow',action=action[:64],summary=action,
        entity_type=obj.__tablename__,entity_id=pk,reference=('FW-'+str(work_id)) if work_id else None,
        metadata=json.loads(json.dumps(meta,default=str)))
    if work_id:
        db.session.info.setdefault('ff_publish',set()).add(int(work_id))
    # Aggregate repetitive material events per transaction. No supplier, recipe,
    # customer, or quantities are embedded in notification text.
    table = obj.__tablename__
    if table in ('flow_direct_order', 'flow_direct_usage'):
        # Direct and sales production share these view clocks. Invalidate the
        # projection without interpreting a direct key as an unrelated sales ID.
        # The existing deferred journal coalesces changes at transaction commit.
        domain = 'flow_material_usage' if table == 'flow_direct_usage' else 'flow_production_order'
        db.session.execute(text("""
            INSERT INTO browser_cache_pending(transaction_id,source_id)
            SELECT txid_current(),id FROM browser_cache_sources WHERE source_table=:domain
            ON CONFLICT (transaction_id,source_id) DO UPDATE SET record_ids=NULL,operations=NULL
        """), dict(domain=domain))
    key = ('flow_quality' if table.startswith(('flow_quality','flow_check','flow_batch')) else
           'flow_shipping' if table.startswith('flow_load') else
           'flow_planner' if table.startswith(('flow_slot','flow_production_event','flow_line_block')) else
           'flow_materials' if table.startswith(('flow_requirement','flow_raw','flow_reservation','purchase_order_line')) else
           'factory_order_requests' if table in ('flow_work','flow_change','flow_bom') else None)
    if key:
        db.session.info.setdefault('ff_alerts',{}).setdefault(key,set()).add(action[:120])
        if work_id or line_id:
            limits=db.session.info.setdefault('ff_alert_scopes',{}).setdefault(key,dict(work=set(),line=set()))
            if work_id:limits['work'].add(int(work_id))
            elif line_id:limits['line'].add(int(line_id))


def _flush_events(session):
    from .bridge import publish
    ids = session.info.pop('ff_publish',set())
    alerts = session.info.pop('ff_alerts',{})
    scopes = session.info.pop('ff_alert_scopes',{})
    if ids:
        session.flush()
        for po_id in session.scalars(select(Work.po_id).where(Work.id.in_(ids)).distinct()):
            publish(po_id)
    if not alerts:
        return
    from ..notifications.services import notify_permission_users, notify_user_ids
    for key,titles in alerts.items():
        limits=scopes.get(key)
        recipients=None
        if key == 'flow_quality':
            from ...core.models import User
            from apex_runtime.submodule_access import activity_user_condition
            audience = select(User.id).where(User.is_active, activity_user_condition(
                'life', 'flow_quality', 'view', user_id_column=User.id, include_legacy=False))
            if limits and limits['work']:
                audience = audience.where(exists(select(Work.id).where(Work.id.in_(limits['work']),
                    quality_work_scope(User.id)).correlate(User)))
            elif limits and limits['line']:
                audience = audience.where(unrestricted_quality_opening(User.id),
                    or_(*(quality_line_scope(line, User.id) for line in limits['line'])))
            recipients = list(session.scalars(audience))
        elif key == 'flow_shipping' and limits:
            from ...core.models import User
            from apex_runtime.submodule_access import activity_user_condition
            from ...core.security import administrator_user_condition
            audience = select(User.id).where(User.is_active, or_(administrator_user_condition(),
                activity_user_condition('life', key, 'view', user_id_column=User.id)))
            if limits['work']:
                audience = audience.where(exists(select(Work.id).where(Work.id.in_(limits['work']),
                    warehouse_work_scope(User.id)).correlate(User)))
            else:
                audience = audience.where(unrestricted_warehouse_opening(User.id))
            recipients = list(session.scalars(audience))
        elif limits:
            # One set query per event category, independent of changed row
            # count. No role (including Administrator) skips current staffing.
            relevant=[]
            if limits['line']:
                relevant.append(TeamAccess.line_id.in_(limits['line']))
            if limits['work']:
                relevant.append(exists(select(Work.id).where(Work.id.in_(limits['work']),
                    work_scope(TeamAccess.user_id)).correlate(TeamAccess)))
            recipients=list(session.scalars(select(TeamAccess.user_id).join(ProductionLine,
                ProductionLine.id==TeamAccess.line_id).where(TeamAccess.active,ProductionLine.active,
                or_(*relevant)).distinct()))
        sender=notify_permission_users if recipients is None else notify_user_ids
        args={} if recipients is None else {'user_ids':recipients}
        sender(**args,permission_key=key,capability='view',
            notification_type='SYSTEM',source_type='SYSTEM',source_id=None,
            title='Factory · '+sorted(titles)[0],message=' · '.join(sorted(titles))[:500],
            target_action='FACTORY_FLOW',event_key='flow:'+str(uuid4()))


def files(kind,record_id):
    cache = getattr(g, 'flow_prefetched_docs', {})
    if (kind, record_id) in cache:
        return cache[kind, record_id]
    return list(db.session.scalars(select(Document).options(defer(Document.body)).where(Document.kind==kind,
        Document.record_id==record_id).order_by(Document.id.desc())))


def install_windows(app):
    from apex_runtime.business_cache import register_dataset, registry
    from .material_inventory import CACHE_COMMITMENT_SOURCES, CACHE_SUPPLY_SOURCES
    from ...independent.database import IsolatedSession
    from sqlalchemy import event
    if not event.contains(IsolatedSession,'before_commit',_flush_events):
        event.listen(IsolatedSession,'before_commit',_flush_events,insert=True)
        @event.listens_for(IsolatedSession,'after_rollback')
        def clear(session):
            session.info.pop('ff_publish',None)
            session.info.pop('ff_alerts',None)
            session.info.pop('ff_alert_scopes',None)
            session.info.pop('material_refresh_versions',None)
    # Internal derived-work clocks are not cached business records or a reason
    # to invalidate unrelated display windows after an acknowledgement.
    sources = sorted(name for name in db.metadata.tables if name.startswith('flow_')
                     and name not in ('flow_material_refresh','flow_material_change_signal'))
    sources.append("life_receipt_acknowledgements")  # registered by the 0310 migration
    prior = set().union(*registry()['workspaces']['life']['source_profiles'].values())
    sources += sorted(prior.intersection({'items','suppliers','purchase_orders','purchase_order_lines',
        'life_customer_orders','inventory_receipt_locations','inventory_receipts',
        'ready_to_ship_lines','purchase_order_dispatch_lines','factory_department_access','factory_supplier_access'}))
    for name in ('finished_products','raw_materials','production_lines','orders','materials','shortage_report',
                 'raw_supply','raw_usage','quality','production','finished','shipping','dispatched','dispatch_requests','planning'):
        endpoint = 'flow.' + name
        if endpoint in app.view_functions:
            # Labels and usable stock can change without any Item, lot or batch
            # write. Track the referenced master clocks on the affected pages.
            dependencies = []
            if name in ('finished_products','raw_materials','materials','shortage_report','raw_supply',
                        'raw_usage','production','quality','finished','orders','planning','shipping','dispatched','dispatch_requests'):
                dependencies.append('item_measurement_units')
            if name=='quality':
                dependencies.extend(('inventory_receipts','inventory_receipt_locations'))
            if name=='orders':dependencies.extend(('life_customers','life_customer_orders'))
            if name in ('orders','materials','shortage_report','production','quality','finished'):
                dependencies.extend(('locations','warehouses'))
            if name in ('orders','materials','shortage_report','raw_usage','production','quality','finished',
                        'planning','shipping','dispatched','dispatch_requests'):
                dependencies.extend(('stock_activities','inventory_stock_removals'))
            if name in ('orders','materials','shortage_report','raw_supply','raw_usage','production','planning'):
                dependencies.extend(CACHE_COMMITMENT_SOURCES | CACHE_SUPPLY_SOURCES)
            if name in ('finished','shipping','dispatch_requests','dispatched'):
                from .live import _WAREHOUSE
                dependencies.extend(_WAREHOUSE)
                dependencies.extend(CACHE_COMMITMENT_SOURCES)
                dependencies.extend(('locations','warehouses'))
            register_dataset(app,'life',dict(key=endpoint,endpoint=endpoint,methods=['GET'],format='html',
                fields=[],sources=sorted(set(sources + dependencies)),authorization='Life grants, line and customer scope',read_only=True,
                page=True,requires_window_authorization=True))

    # Only label/unit/BOM master pickers; never material availability or stock.
    if 'flow.master_lookup' in app.view_functions:
        register_dataset(app, 'life', dict(key='flow.master_lookup', endpoint='flow.master_lookup',
            methods=['GET'], format='json', fields=['results','more','id','code','name','symbol','display',
                'label','text','kind','is_custom','source_standard','source_revision','unit','units',
                'source','conversion','factor'], sources=['items','suppliers','flow_item','flow_conversion',
                'item_measurement_units','item_measurement_unit_aliases'],
            authorization='Current Life master/BOM permissions and exact picker path', read_only=True,
            page=False, requires_window_authorization=True))



def require_parent_visibility(actor, po_id):
    """A legacy document or history can contain every item on the parent."""
    if not has_request_context() or not current_user.is_authenticated:
        return
    if actor.id!=current_user.id:
        raise PermissionError('Check the current signed-in account.')
    # The existing authorization still decides access to ordinary non-factory POs.
    visible=select(Work.id).where(work_scope()).correlate(None)
    hidden=select(Work.id).where(Work.po_id==po_id,~Work.id.in_(visible)).limit(1)
    if db.session.scalar(hidden):
        raise PermissionError('Use the assigned production-line view for this order.')
    if not db.session.scalar(select(Work.id).where(Work.po_id==po_id).limit(1)):
        from .request_queue import hidden_legacy_lines
        if db.session.scalar(select(PurchaseOrder.id).where(PurchaseOrder.id==po_id,
                PurchaseOrder.id.in_(select(LifeCustomerOrder.purchase_order_id)),
                hidden_legacy_lines(PurchaseOrder.id).correlate(PurchaseOrder).exists()).limit(1)):
            raise PermissionError('This request includes production lines outside your assigned access.')
