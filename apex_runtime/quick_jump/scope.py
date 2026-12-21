"""Project the same record predicates as a native screen, under its own grant."""
from importlib import import_module
import re
from sqlalchemy import select, or_, and_, false, text
from sqlalchemy.dialects import postgresql
from apex_runtime.submodule_access import endpoint_access, endpoint_context


class Scope:
    def __init__(self, w, user):
        self.w=w
        self.life=w=='life'
        self.user=user
        self.root=('SIERRA_LIFE' if self.life else 'SIERRA_HEALTHCARE')+'.app.'
        self.db=import_module(self.root+'extensions').db
        self.tables=self.db.metadata.tables
        self.cache={}

    def module(self, path):
        return import_module(self.root+'modules.'+path)

    def allowed(self, endpoint):
        if endpoint not in self.cache:
            with endpoint_context(self.w,endpoint):
                policy=import_module(self.root+'core.permissions').endpoint_policy(endpoint,'GET')
                security=import_module(self.root+'core.security')
                access=import_module(self.root+'core.workspaces').access_state(self.user)
                self.cache[endpoint]=bool(access.get('active') and access.get(self.w) and
                    endpoint_access(self.user,self.w,endpoint) and
                    (not policy or security.has_any_permission(self.user,policy)))
        return self.cache[endpoint]

    def ids(self, stmt):
        # Only server-built role, identity and status expressions are compiled.
        # The submitted reference always stays a separate bound parameter.
        sql=str(stmt.order_by(None).compile(dialect=postgresql.dialect(paramstyle='named'),
                compile_kwargs={'literal_binds':True}))
        return re.sub(r'(?<!:):(?=\w)',r'\\:',sql)

    def shipping_ids(self):
        from sqlalchemy import column,table
        ids=select(column('id')).select_from(table('jump_batch_candidates'))
        eligible=self.module('flow.dispatch_selection').source_statement(batch_ids=ids)
        return self.ids(select(eligible.c.batch_id))

    def predicate(self,k,table):
        u,m,T=self.user,self.module,self.tables
        def limits(*conditions):
            return self.ids(select(t.c.id).where(*conditions))
        def project(stmt):
            return self.ids(stmt.with_only_columns(t.c.id,maintain_column_froms=True))
        if k=='raw':
            if self.life and not u.is_admin:
                owners=m('delivery_requests.access').order_request_owner_ids(u) or (u.id,)
                return 'SELECT id FROM raw_requests WHERE actor_id IN ('+','.join(str(int(i)) for i in owners)+')'
            return None
        t=T[table]
        if k=='task':
            if not m('tasks.services').can_team_view(u):
                return limits(or_(t.c.created_by_user_id==u.id,m('tasks.assignments').assigned_task_predicate(u.id)))
        if k=='sales_approval':
            return project(m('operations.approval_services').approval_statement(u))
        if k=='sales':
            lines=T['operations_order_lines']
            gate=m('operations.sales_scope').operations_line_scope_predicate(u)
            return limits(t.c.id.in_(select(lines.c.operations_order_id).where(gate if gate is not None else True)))
        if k=='direct_sheet':
            return limits(not m('operations.sales_scope').scope_for_user(u).restricted and
                import_module(self.root+'core.security').module_permissions(u,'operations_booked_qty').view)
        if k=='invoice':
            if self.life:
                return project(m('invoices.queries').invoice_list_statement(u,{}))
            return self.ids(m('invoices.register_queries').authorized_ids(u,bounded=True).where(~t.c.is_deleted))
        if k in ('line','asn_line'):
            cond=(m('asn_booking.access').line_visibility_predicate(u) if k=='asn_line'
                  else m('operations.sales_scope').operations_line_scope_predicate(u))
            if cond is not None:
                return limits(cond)
        if k=='asn':
            return project(m('asn_booking.services').visible_header_statement(u))
        if k=='schedule_dr':
            return limits(m('delivery_requests.queries')._request_access_predicate(u))
        if k=='child_booking':
            bq=m('operations.booking_queries')
            stmt=bq.booking_list_statement(state={'_schedule_history':True},user=u,include_details=False)
            if not self.life:
                stmt=stmt.where(bq.booking_request_id_expression().is_(None),
                    or_(t.c.booking_header_id.is_(None),~t.c.booking_header_id.in_(select(T['asn_booking_headers'].c.id))))
            return project(stmt)
        if k=='header':
            b=T['operations_bookings']
            line=T['operations_order_lines']
            stmt=select(b.c.booking_header_id).join_from(b,line,line.c.id==b.c.operations_entry_id)
            stmt=stmt.where(b.c.booking_header_id.in_(select(T['asn_booking_headers'].c.id)))
            condition=m('asn_booking.access').line_visibility_predicate(u)
            if condition is not None:
                stmt=stmt.where(condition)
            return self.ids(m('operations.booking_queries')._booking_cost_scope(stmt,u))
        if k=='mine':
            return limits(m('delivery_requests.queries')._request_access_predicate(u))
        if k in ('dr','approval'):
            service=m('delivery_requests.approval_services')
            whole=service.full_request_scope_predicate(u)
            if k=='dr':
                if m('operations.sales_scope').scope_for_user(u).restricted:
                    return limits(false())
                return limits(whole,service.warehouse_approved_predicate())
            return limits(whole,t.c.approval_required,
                T['delivery_request_approvals'].c.delivery_request_id==t.c.id)
        if k=='transfer' and not self.life:
            return self.ids(m('transfer_out.navigation').visible_transfer_statement(u,select(t.c.id)))
        if k=='note':
            return project(m('delivery_notes.services').visible_statement(u))
        if k=='gl':
            return project(m('guarantee_letters.queries').visible_letters(u))
        if k=='celiac':
            return project(m('celiac_notes.ledger').visible(u))
        if k=='auto':
            return limits(t.c.created_by==u.id)
        if k=='adjust':
            return limits(m('stock_adjustment.services').request_scope(u))
        if k=='damage_sample':
            return limits(m('damage_samples.services').scope(u))
        if k in ('own','pending','opened'):
            svc=m('procurement.queries')
            if k=='own':
                return project(svc.accessible_requester_orders_statement(u,summary_only=True))
            if k=='pending':
                return project(svc.pending_purchase_orders_statement(include_details=False))
            return project(svc.open_purchase_orders_statement(include_details=False))
        if k=='ready':
            po=T['purchase_orders']
            return limits(po.c.id==t.c.purchase_order_id,m('procurement.ready_queries').ready_record_scope(u))
        if k=='ohold':
            return limits(t.c.id.in_(select(T['operations_stock_holding_origins'].c.holding_id)))
        if k=='hold' and not self.life:
            return limits(t.c.purpose=='CELIAC')
        if k in ('item','material','denom'):
            if self.life:
                return project(m('flow.masters')._filter('raw' if k=='material' else 'finished'))
            return project(m('items.queries').item_list_statement(user=u))
        if k in ('stock','movement','damage','shortage','hospital','expiry','handover','receipt','inbound','warehouse','place','shipment','hold','supplier','shortfall','type','po'):
            if 'item_id' in t.c:
                item=T['items']
                return limits(t.c.item_id.in_(select(item.c.id).where(m('stock_adjustment.services').item_scope(u))))
        if self.life:
            c=m('flow.common')
            if k=='work':
                return project(m('flow.order_workspace')._sales_scope())
            if k=='review':
                return limits(c.work_scope(),t.c.status.in_(['PENDING','SETUP','PROPOSED']))
            if k=='floor':
                return limits(c.configuration_scope(t.c.id))
            if k=='production_batch':
                return limits(m('flow.production').visible_batches('production'))
            if k in ('qa','finished','shipping'):
                visible=m('flow.production').visible_batches({'qa':'quality'}.get(k,k))
                if k=='shipping':
                    # Use the existing exact-batch dispatch eligibility projection.
                    return self.shipping_ids()
                return limits(visible,~t.c.is_run,t.c.status=='COMPLETED',t.c.produced_qty>0)
            if k=='direct':
                return limits(c.scope(t.c.line_id))
            if k in ('prod','loaded','dispatch_req'):
                work=T['flow_work']
                legal=select(work.c.id).where(c.work_scope() if k=='prod' else c.warehouse_work_scope()).correlate(None)
                if k=='loaded':
                    part=T['flow_load_line']
                    return limits(t.c.dispatch_id.is_not(None),t.c.work_id.in_(legal),
                        ~select(part.c.id).where(part.c.load_id==t.c.id,~part.c.work_id.in_(legal)).exists())
                return limits(t.c.work_id.in_(legal))
        return None
