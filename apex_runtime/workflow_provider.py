"""Workspace-local, authorized projections of canonical operational ledgers."""
from collections import defaultdict
from importlib import import_module
from sqlalchemy import select, func
from sqlalchemy.orm import selectinload
from apex_runtime.workflow import line, stage, workflow


class WorkflowProvider:
    def __init__(self, package, user):
        self.package, self.user = package, user
        self.db = self.mod('extensions').db
        self._actors = {}
        self._cancel_requirements = {}

    def mod(self, name): return import_module(self.package + '.' + name)
    def get(self, module, model, identity): return self.db.session.get(getattr(self.mod('modules.'+module+'.models'),model),identity)
    def label(self, row):
        item=getattr(row,'item',None)
        name=(getattr(item,'item_name',None) or getattr(row,'product_description',None) or 'Line')
        ref=getattr(row,'line_number',None) or getattr(row,'requested_line_number',None) or row.id
        return str(ref)+' · '+str(name)
    def unit(self, row):
        item=getattr(row,'item',None)
        if hasattr(item,'stock_uom'):
            from apex_runtime.stock_units import label
            return label(item.stock_uom or getattr(row,'stock_uom',None))
        unit = getattr(row,'celiac_uom',None) or getattr(row,'uom',None) or getattr(item,'uom',None) or getattr(item,'unit',None) or 'PCS'
        return getattr(unit, 'display_label', None) or unit
    def actor(self, identity):
        if not identity:return None
        if identity not in self._actors:
            user=self.db.session.get(self.mod('core.models').User,identity)
            self._actors[identity]=user.username if user else None
        return self._actors[identity]
    def row(self, obj, required, done, **kw):
        return line(obj.id,self.label(obj),required,done,unit=self.unit(obj),**kw)
    def event(self,key,label,done,*,at=None,actor=None,reference=None,reason=None,state=None,applicable=True):
        return stage(key,label,(),state=state or ('not_applicable' if not applicable else 'completed' if done else 'pending'),quantities=False,
                     at=at,actor=actor,reference=reference,reason=reason)

    def scope_predicate(self):
        p=self.mod('modules.operations.sales_scope').operations_line_scope_predicate(self.user)
        return p if p is not None else True

    def sales(self,identity,*,detail_key=None,page=1):
        from sqlalchemy.orm import joinedload
        from apex_runtime.workflow import StageAccumulator
        M=self.mod('modules.operations.models'); scope=self.mod('modules.operations.sales_scope')
        order=self.db.session.get(M.OperationsOrder,identity)
        if order is None:return None
        order_active = order.po_status == 'Active' if hasattr(order, 'po_status') else not order.is_closed
        predicate=scope.operations_line_scope_predicate(self.user)
        membership=select(M.OperationsOrderLine).options(joinedload(M.OperationsOrderLine.item)).where(
            M.OperationsOrderLine.operations_order_id==identity,predicate if predicate is not None else True)
        accumulators={key:StageAccumulator(key,label,detail=key==detail_key,page=page,
            **({'at':order.created_at,'reference':order.operations_ref,
                'state':'not_applicable' if not order_active else None} if key=='active' else {}))
            for key,label in (('active','Active'),('delivery','Delivery'),('invoicing','Invoicing'),('completed','Completed'))}
        cursor=0
        while True:
            # Aggregate all authoritative children, retaining only 250 ORM rows
            # and at most 40 requested stage rows. No hidden full-parent graph.
            rows=list(self.db.session.scalars(membership.where(M.OperationsOrderLine.id>cursor)
                .order_by(M.OperationsOrderLine.id).limit(250)).unique())
            if not rows:break
            ids=[row.id for row in rows]
            snapshots=self.mod('modules.operations.tracking_quantities').tracking_quantity_snapshots_by_line_ids(ids)
            delivered=self.physical_fulfillment(ids)
            for row in rows:
                applicable=row.is_active and not row.is_cancelled
                invoiced=getattr(snapshots.get(row.id),'invoiced_qty',0)
                historical=getattr(snapshots.get(row.id),'historical_invoiced_qty',0)
                physical=delivered.get(row.id,0)
                accumulators['active'].add(self.row(row,row.quantity,row.quantity if order_active else 0,applicable=applicable))
                accumulators['delivery'].add(self.row(row,row.quantity,physical,applicable=applicable,
                    reason='Confirmed Transfer Out, net of confirmed returns; historical opening quantities are separate.'))
                accumulators['invoicing'].add(self.row(row,row.quantity,invoiced,applicable=applicable,
                    reason='Canonical effective invoiced quantity, including authorized historical opening values.'))
                accumulators['completed'].add(self.row(row,row.quantity,min(max(physical,historical),invoiced),applicable=applicable,
                    reason='Physical delivery and invoicing matched, with authorized historical invoiced fulfilment retained separately.'))
            cursor=rows[-1].id
        if not accumulators['active'].total:return None
        return workflow('sales',order.id,order.external_po_number,[value.result() for value in accumulators.values()],
            note='Actual physical delivery and effective invoicing are independent. Historical invoice values do not prove delivery.')

    def physical_fulfillment(self,ids):
        """Canonical confirmed movements, counting replacement reference fulfilment
        once, with confirmed return ratio. Imported invoicing is never delivery."""
        M=self.mod('modules.operations.models'); T=self.mod('modules.transfer_out.models')
        lifecycle=self.mod('modules.operations.stock_lifecycle').lifecycle
        bookings=list(self.db.session.scalars(select(M.OperationsBooking).where(M.OperationsBooking.operations_entry_id.in_(ids))))
        owner_ids={b.fulfillment_owner_booking_id or b.id for b in bookings}
        owners={b.id:b for b in self.db.session.scalars(select(M.OperationsBooking).where(M.OperationsBooking.id.in_(owner_ids)))}
        transfer_owner={b.transfer_out_id:b.id for b in owners.values() if b.transfer_out_id}
        physical=[]
        for p in lifecycle.booking_lines(bookings):
            owner=p.operations_booking_id or (p.replacement_pair.operations_booking_id if p.replacement_pair else None) or transfer_owner.get(p.transfer_out_id)
            entry=owners[owner].operations_entry_id if owner in owners else None
            if p.replacement_pair_id or entry in ids:physical.append((p,entry))
        pids=[p.id for p,_ in physical]
        returned=dict(self.db.session.execute(select(T.TransferOutReturnLine.transfer_out_line_id,func.sum(T.TransferOutReturnLine.return_qty)).join(T.TransferOutReturn,T.TransferOutReturn.id==T.TransferOutReturnLine.return_id).where(T.TransferOutReturnLine.transfer_out_line_id.in_(pids),T.TransferOutReturn.status=='Confirmed').group_by(T.TransferOutReturnLine.transfer_out_line_id)).all()) if pids else {}
        total=defaultdict(int)
        pairs={}
        for p,entry in physical:
            if p.replacement_pair_id:pairs[p.replacement_pair_id]=None
            else:total[entry]+=max(0,int(p.quantity)-int(returned.get(p.id,0)))
        if pairs:
            for pair in self.db.session.scalars(select(T.TransferOutReplacementOriginalLine).where(T.TransferOutReplacementOriginalLine.id.in_(pairs))):
                # Reference units belong to the original line; never add actual
                # replacement units to the original unit denominator.
                linked=[p for p,_ in physical if p.replacement_pair_id==pair.id]
                issued=sum(p.quantity for p in linked);back=sum(returned.get(p.id,0) for p in linked)
                if pair.operations_order_line_id in ids and issued:
                    total[pair.operations_order_line_id]+=int(pair.reference_qty)*max(0,issued-back)/issued
        return dict(total)

    def procurement_email(self, po):
        P=self.mod('modules.procurement.models')
        local=self.mod('modules.procurement.local_routing').is_sierra_supplier(po.supplier)
        sent=self.db.session.scalars(select(P.PurchaseOrderEmailAttempt).where(
            P.PurchaseOrderEmailAttempt.purchase_order_id==po.id,
            P.PurchaseOrderEmailAttempt.status.in_(('SENT','EXTERNAL_SENT'))
        ).order_by(P.PurchaseOrderEmailAttempt.id)).first()
        done=bool(sent or (po.email_status=='SENT' and not local))
        return self.event('email_sent','Email Sent',done,applicable=not local or bool(sent),
            at=(sent.confirmed_at if sent else None) or (po.placed_at if done else None),
            actor=self.actor((sent.confirmed_by or sent.attempted_by) if sent else None),
            reference=sent.email_ref if sent else po.po_ref if done else None,
            reason='Signed intercompany routing; supplier email is not required.' if local and not sent else None)

    def procurement_cancellation(self, po, rows, *, confirmed=None, dispatched=None, received=None):
        """Committed cancellation evidence, scoped to the already authorized lines.

        Pending requests and CANNOT_CANCEL decisions are not cancellation events.
        This projection never calls a cancellation or stock movement service.
        """
        P=self.mod('modules.procurement.models');ids={r.id for r in rows}
        actions=list(self.db.session.scalars(select(P.PurchaseOrderCancellationAction).where(
            P.PurchaseOrderCancellationAction.purchase_order_id==po.id,
            P.PurchaseOrderCancellationAction.action_type.in_(tuple(P.APPROVED_CANCELLATION_ACTIONS)),
            P.PurchaseOrderCancellationAction.approved_cancel_qty>0
        ).order_by(P.PurchaseOrderCancellationAction.created_at,P.PurchaseOrderCancellationAction.id)))
        full=po.status=='CANCELLED'
        if not actions and not full:return None
        all_count=self.db.session.scalar(select(func.count()).select_from(P.PurchaseOrderLine).where(P.PurchaseOrderLine.purchase_order_id==po.id))
        actions=[a for a in actions if a.purchase_order_line_id in ids or (a.purchase_order_line_id is None and len(ids)==all_count)]
        if not actions and not full:return None
        grouped=defaultdict(list)
        for action in actions:grouped[action.purchase_order_line_id].append(action)
        # Resolve quantities as they stood at each line's last cancellation,
        # not later confirmations or subsequent deliveries of unaffected stock.
        cutoffs={identity:entries[-1].created_at for identity,entries in grouped.items() if identity is not None}
        prior_confirmed={};prior_dispatched=defaultdict(int);prior_received=defaultdict(int)
        if cutoffs:
            C=self.mod('modules.procurement.confirmation_models')
            for detail,event in self.db.session.execute(select(C.SupplierConfirmationEventLine,C.SupplierConfirmationEvent).join(
                C.SupplierConfirmationEvent,C.SupplierConfirmationEvent.id==C.SupplierConfirmationEventLine.event_id).where(
                C.SupplierConfirmationEvent.purchase_order_id==po.id,C.SupplierConfirmationEventLine.purchase_order_line_id.in_(cutoffs))
                .order_by(C.SupplierConfirmationEvent.created_at,C.SupplierConfirmationEvent.id)):
                if event.created_at<=cutoffs[detail.purchase_order_line_id]:prior_confirmed[detail.purchase_order_line_id]=int(detail.current_qty)
            if po.supplier_response:
                for detail in po.supplier_response.lines:
                    if detail.purchase_order_line_id in cutoffs and detail.response_recorded and detail.updated_at<=cutoffs[detail.purchase_order_line_id]:
                        prior_confirmed[detail.purchase_order_line_id]=int(detail.approved_qty)
            pairs=list(self.db.session.execute(select(P.PurchaseOrderDispatchLine,P.PurchaseOrderDispatch).join(
                P.PurchaseOrderDispatch,P.PurchaseOrderDispatch.id==P.PurchaseOrderDispatchLine.dispatch_id).where(
                P.PurchaseOrderDispatchLine.purchase_order_line_id.in_(cutoffs))))
            seen={header.id for _,header in pairs}
            for detail,header in pairs:
                cutoff=cutoffs[detail.purchase_order_line_id]
                if header.created_at<=cutoff and (header.is_active or (header.voided_at and header.voided_at>cutoff)):
                    prior_dispatched[detail.purchase_order_line_id]+=int(detail.dispatched_qty)
            for header in self.db.session.scalars(select(P.PurchaseOrderDispatch).where(P.PurchaseOrderDispatch.purchase_order_id==po.id,P.PurchaseOrderDispatch.purchase_order_line_id.in_(cutoffs))):
                cutoff=cutoffs[header.purchase_order_line_id]
                if header.id not in seen and header.created_at<=cutoff and (header.is_active or (header.voided_at and header.voided_at>cutoff)):
                    prior_dispatched[header.purchase_order_line_id]+=int(header.dispatched_qty)
            lineage=self.mod('modules.procurement.receiving_balance').receipt_lineage_statement(line_ids=list(cutoffs),trace=True).subquery()
            R=self.mod('modules.shipments.models').WarehouseReceipt
            receipts=select(lineage.c.line_id,lineage.c.received,R.created_at).join(R,(R.id==lineage.c.receipt_id)&(R.purchase_order_id==lineage.c.po_id))
            if self.package.startswith('SIERRA_LIFE'):receipts=receipts.where(R.purchase_order_id.not_in(self.mod('independent.ownership').customer_order_ids()))
            for identity,quantity,at in self.db.session.execute(receipts):
                if at<=cutoffs[identity]:prior_received[identity]+=int(quantity)
        details=[];byid={r.id:r for r in rows}
        self._cancel_requirements[po.id]={identity:max(0,int(byid[identity].ordered_qty)-sum(a.approved_cancel_qty for a in entries[:-1])) for identity,entries in grouped.items() if identity in byid}
        for identity, entries in grouped.items():
            last=entries[-1];qty=sum(a.approved_cancel_qty for a in entries)
            history='; '.join(' · '.join(str(v) for v in (a.action_ref,a.created_at,self.actor(a.performed_by),a.remarks) if v is not None) for a in entries)
            source=byid.get(identity)
            facts=[]
            for label, values in [('Previously confirmed quantity',prior_confirmed),('Previously dispatched quantity',prior_dispatched),('Previously received quantity',prior_received)]:
                if source and (identity in values or values is not prior_confirmed):facts.append(f'{label}: {values.get(identity,0)}')
            details.append(line(identity if source else 'action:'+str(last.id),self.label(source) if source else po.po_ref,
                qty,qty,unit=self.unit(source) if source else 'PCS',reference='; '.join(a.action_ref for a in entries),
                at=last.created_at,actor=self.actor(last.performed_by),reason=history+(' | '+'; '.join(facts) if facts else '')))
            details[-1]['state']='cancelled'
        latest=actions[-1] if actions else None
        result=stage('cancelled','Cancelled' if full else 'Cancelled Quantity',details,state='cancelled',
            note=('The order is cancelled. Recorded confirmations and physical movements remain historical evidence.' if full else
                  'Only the listed quantities were cancelled. Other order lines and completed movements keep their existing lifecycle.') +
                 (' Historical cancellation details were not recorded.' if not actions else ''),
            at=latest.created_at if latest else None,actor=self.actor(latest.performed_by) if latest else None,
            reference=latest.action_ref if latest else po.po_ref,reason=latest.remarks if latest else None)
        result.update(quantity_mode='cancelled',cancelled_lines=len([r for r in details if r['applicable']]))
        return result

    def pending_procurement(self, po, rows, answers, cancellation):
        response=po.supplier_response;full_cancel=po.status=='CANCELLED'
        confirmed=[]
        for r in rows:
            a=answers.get(r.id,{})
            required=int(self._cancel_requirements.get(po.id,{}).get(r.id,r.ordered_qty) if full_cancel else a.get('ordered',r.ordered_qty))
            done=int(a.get('confirmed',0)) if a.get('responded') else 0
            current=self.row(r,required,done,applicable=required>0,reference=getattr(response,'response_ref',None),
                at=getattr(response,'recorded_at',None),reason='Purchaser decision required.' if a.get('awaiting_requester') else
                'Supplier revision required.' if a.get('revision_required') else None)
            if current['applicable'] and (a.get('awaiting_requester') or a.get('revision_required')):
                current['state']='partial' if done>0 else 'pending'
            confirmed.append(current)
        applicable=[r for r in confirmed if r['applicable']]
        complete=bool(applicable) and all(r['state']=='completed' for r in applicable)
        some=any(r['completed']>0 for r in applicable)
        E=self.mod('modules.procurement.confirmation_models').SupplierConfirmationEvent
        # An actual earlier partial event may be retained after final confirmation.
        # A direct full confirmation must never manufacture that event.
        previous=self.db.session.scalars(select(E).where(E.purchase_order_id==po.id,
            E.status.in_(('PARTIALLY_CONFIRMED','SHORTFALL'))).order_by(E.created_at,E.id)).first() if complete else None
        created=self.event('created','Order Created',True,at=po.created_at,actor=self.actor(po.created_by),reference=po.po_ref)
        email=self.procurement_email(po)
        partial=stage('partially_confirmed','Partially Confirmed',confirmed,state='partial' if some and not complete else 'pending')
        if complete:
            partial=self.event('partially_confirmed','Partially Confirmed',bool(previous),applicable=bool(previous),
                at=getattr(previous,'created_at',None),actor=self.actor(getattr(previous,'actor_id',None)),
                reference=getattr(previous,'supplier_reference',None),reason='Recorded earlier partial response.' if previous else 'Not required: the complete order was confirmed directly.')
        fully=stage('fully_confirmed','Fully Confirmed',confirmed,state='completed' if complete else 'pending' if applicable else 'not_applicable',
            note='All applicable adjusted line requirements and required purchaser decisions must be satisfied.')
        stages=[created,email,partial,fully]
        if full_cancel:
            stages=[created]+([email] if email['state']=='completed' else [])
            if complete:
                if previous:stages.append(partial)
                stages.append(fully)
            elif some:stages.append(partial)
        if cancellation:stages.append(cancellation)
        if full_cancel:
            for current in stages:
                for row in current['rows']:
                    if row['state'] in {'pending','current','review'}:row['state']='cancelled'
        return workflow('procurement',po.id,po.po_ref,stages)

    def procurement(self,identity,*,factory=False,open_orders=False,pending_orders=False):
        P=self.mod('modules.procurement.models');po=self.db.session.get(P.PurchaseOrder,identity)
        if po is None:return None
        if factory:
            q=self.mod('modules.factory.queries').line_statement(self.user,identity)
            rows=list(self.db.session.scalars(q).unique())
        else:
            rows=list(self.db.session.scalars(select(P.PurchaseOrderLine).options(selectinload(P.PurchaseOrderLine.item)).where(P.PurchaseOrderLine.purchase_order_id==identity).order_by(P.PurchaseOrderLine.id)))
        if not rows:return None
        ids=[r.id for r in rows]
        confirmation=self.mod('modules.procurement.confirmation_queries')
        answer_query=getattr(confirmation,'confirmation_stage_lines_statement',confirmation.confirmation_lines_statement) if pending_orders else confirmation.confirmation_lines_statement
        answers={int(r['line_id']):dict(r) for r in self.db.session.execute(answer_query([identity])).mappings()}
        if pending_orders and not hasattr(confirmation,'confirmation_stage_lines_statement'):
            for line_id,(_,proposal) in self.mod('modules.factory.proposals').current_proposals_for_lines(ids).items():
                if line_id in answers:answers[line_id].update(awaiting_requester=proposal.status=='PENDING',revision_required=proposal.status in {'REJECTED','CHANGES_REQUESTED'})
        progress={int(r['line_id']):dict(r) for r in self.db.session.execute(self.mod('modules.procurement.open_progress').progress_lines_statement([identity])).mappings() if int(r['line_id']) in ids}
        # Open Orders is the accepted fulfillment subset, not the original PO
        # confirmation queue. Keep the original line identities and history.
        if open_orders and po.status!='CANCELLED':
            rows=[r for r in rows if r.id in progress]
            ids=[r.id for r in rows]
            if not rows:return None
        response=po.supplier_response
        responses={r.purchase_order_line_id:r for r in response.lines} if response else {}
        dispatches=list(self.db.session.execute(select(P.PurchaseOrderDispatchLine,P.PurchaseOrderDispatch).join(P.PurchaseOrderDispatch,P.PurchaseOrderDispatch.id==P.PurchaseOrderDispatchLine.dispatch_id).where(P.PurchaseOrderDispatchLine.purchase_order_line_id.in_(ids),P.PurchaseOrderDispatch.is_active.is_(True))))
        dispatched=defaultdict(int); refs=defaultdict(list)
        for r,h in dispatches:dispatched[r.purchase_order_line_id]+=r.dispatched_qty;refs[r.purchase_order_line_id].append(h.dispatch_ref)
        # Legacy single-line dispatches have no child rows.
        known={h.id for _,h in dispatches}
        for h in self.db.session.scalars(select(P.PurchaseOrderDispatch).where(P.PurchaseOrderDispatch.purchase_order_id==identity,P.PurchaseOrderDispatch.is_active.is_(True),P.PurchaseOrderDispatch.purchase_order_line_id.in_(ids))):
            if h.id not in known:dispatched[h.purchase_order_line_id]+=h.dispatched_qty;refs[h.purchase_order_line_id].append(h.dispatch_ref)
        def quantities(key):
            result=[]
            for r in rows:
                p=progress.get(r.id,{}); req=int(p.get('confirmed',0));rs=responses.get(r.id)
                if key=='confirmed':
                    req=int(self._cancel_requirements.get(po.id,{}).get(r.id,r.ordered_qty)) if po.status=='CANCELLED' else int(p.get('confirmed',0)) if open_orders else int(answers.get(r.id,{}).get('ordered',r.ordered_qty))
                    done=int(p.get('confirmed',0)) if open_orders and po.status!='CANCELLED' else int(rs.approved_qty) if rs and rs.response_recorded else 0
                elif key=='dispatched':done=dispatched[r.id]
                elif key=='ready_current':done=int(p.get('ready',0))
                else:done=int(p.get(key,0))
                result.append(self.row(r,req,done,applicable=req>0,reference=', '.join(refs[r.id]) if key=='dispatched' else getattr(response,'response_ref',None) if key=='confirmed' else None,
                    at=getattr(response,'recorded_at',None) if key=='confirmed' else None,
                    reason='Current outstanding quantity' if key in {'under_production','dispatched_outstanding'} else None))
            return result
        receipt_rows=self.mod('modules.procurement.receiving_balance').receipt_lineage_statement(line_ids=ids,trace=True).subquery()
        R=self.mod('modules.shipments.models').WarehouseReceipt
        receipts=defaultdict(list)
        # The canonical lineage resolves legacy sources; no item-name matching.
        receipt_evidence=select(receipt_rows.c.line_id,R).join(R,(R.id==receipt_rows.c.receipt_id)&(R.purchase_order_id==receipt_rows.c.po_id))
        if self.package.startswith('SIERRA_LIFE'):
            receipt_evidence=receipt_evidence.where(R.purchase_order_id.not_in(self.mod('independent.ownership').customer_order_ids()))
        for record in self.db.session.execute(receipt_evidence).all():receipts[record[0]].append(record[1])
        recorded_confirmed={r.id:int(answers.get(r.id,{}).get('confirmed',0)) if answers.get(r.id,{}).get('responded') else 0 for r in rows}
        physical_received=dict(self.db.session.execute(select(receipt_rows.c.line_id,func.sum(receipt_rows.c.received)).where(receipt_rows.c.receipt_id.in_([r.id for records in receipts.values() for r in records])).group_by(receipt_rows.c.line_id)).all()) if po.status=='CANCELLED' or po.cancellation_actions else {}
        cancellation=self.procurement_cancellation(po,rows,confirmed=recorded_confirmed,dispatched=dispatched,received=physical_received)
        if pending_orders:return self.pending_procurement(po,rows,answers,cancellation)
        confirmed=quantities('confirmed')
        # Ready events are the sole readiness evidence; dispatch does not invent it.
        ready=defaultdict(int);staged_history=defaultdict(int)
        for record in self.db.session.execute(self.mod('modules.procurement.ready_queries').ready_line_balances(po_line_ids=ids)).mappings():
            ready[record['line_id']]+=max(0,int(record['staged_qty'])-int(record['released_qty']))
            staged_history[record['line_id']]+=int(record['staged_qty'])
        placed=bool(po.placed_at or po.email_status=='SENT' or int(po.issued_version or 0)>0)
        stages=[]
        if not open_orders:
            stages=[self.event('created','Received' if factory else 'Created',True,at=po.created_at,reference=po.po_ref),self.event('placed','Placed',placed,at=po.placed_at,reference=po.po_ref)]
        if not factory and not open_orders:
            pending=[]
            for r in rows:
                a=answers.get(r.id,{})
                qty=int(a.get('ordered',r.ordered_qty))
                waiting=int(a.get('waiting',qty)) if placed else 0
                pending.append(self.row(r,qty,waiting,applicable=qty>0 and placed,
                    reason='Awaiting supplier response.' if waiting else 'Supplier response recorded; any agreed shortfall is separate from pending confirmation.' if a.get('responded') else 'Not yet placed.'))
            s=stage('pending','Pending',pending,state='current' if any(r['completed'] for r in pending) else 'completed' if placed else 'not_applicable',
                    note='Outstanding supplier confirmation only. Recorded shortfalls, explicit zero responses and cancelled quantities are not awaiting confirmation.')
            stages.append(s)
        if factory:
            proposals=self.mod('modules.factory.proposals').current_proposals_for_lines(ids)
            stages.append(stage('department_review','Department Review',[self.row(r,1,1 if (responses.get(r.id) and responses[r.id].response_recorded) or r.id in proposals else 0) for r in rows],quantities=False))
            decisions=[line(r.id,self.label(r),1,1 if proposals[r.id][1].status=='APPROVED' else 0,reason=proposals[r.id][1].status,reference='Proposal '+str(proposals[r.id][1].id)) for r in rows if r.id in proposals]
            decision_states={p.status for _,p in proposals.values()}
            decision_state='rejected' if 'REJECTED' in decision_states else 'returned' if 'CHANGES_REQUESTED' in decision_states else None
            stages.append(stage('customer_decision','Customer Decision',decisions,quantities=False,state=decision_state or ('not_applicable' if not decisions else None)))
        stages += [stage('confirmed','Supplier Confirmed',confirmed,at=getattr(response,'recorded_at',None),note='Accepted supplier quantities. A partially confirmed line is not counted as fully confirmed against its requirement.'),
                   stage('production','Under Production',quantities('under_production'),state='review' if any(p.get('review') for p in progress.values()) else 'current' if any(p.get('under_production',0)>0 for p in progress.values()) else 'completed' if progress else 'pending',note='Current confirmed quantity still unready. ETD today or earlier requires Review; this does not add a stock position.'),
                   stage('ready','Ready to Dispatch',[self.row(r,progress.get(r.id,{}).get('confirmed',0),min(ready[r.id],progress.get(r.id,{}).get('confirmed',0)),applicable=progress.get(r.id,{}).get('confirmed',0)>0) for r in rows],note='Cumulative recorded readiness, including subsequently dispatched stock and excluding released staging. The order-lines table shows current ready stock.'),
                   stage('dispatched','Dispatched',quantities('dispatched'),note='Cumulative valid dispatch quantity, including received dispatches.'),
                   stage('transit','In Transit',[self.row(r,progress.get(r.id,{}).get('confirmed',0),progress.get(r.id,{}).get('in_transit',0),applicable=progress.get(r.id,{}).get('confirmed',0)>0) for r in rows],state='current' if any(p.get('in_transit',0)>0 for p in progress.values()) else 'completed' if any(p.get('received',0)>0 for p in progress.values()) else 'pending',note='Current quantity in transportation, including port and customs stages, until physical receipt. Local dispatch enters transit immediately; international shipments follow their recorded status.'),
                   stage('received','Received',quantities('received'),note='Physical receipts include good and damaged quantities; missing stock is excluded.')]
        if open_orders and self.package == 'SIERRA_HEALTHCARE.app' and po.status != 'CANCELLED':
            schedules = self.mod('modules.procurement.open_schedule').open_order_schedule(po, progress)
            for current in stages:
                schedule = schedules.get(current['key'])
                if schedule:
                    current['schedule'] = schedule['summary']
                    for row in current['rows']:
                        row['schedule'] = schedule['lines'].get(row['id'], [])
        for current in stages:
            if current['key']=='received':
                for r in current['rows']:
                    records=receipts[int(r['id'])]
                    if records:
                        latest=max(records,key=lambda x:x.id)
                        r.update(reference='; '.join(x.receipt_ref for x in records),at=str(latest.created_at),actor=self.actor(latest.created_by))
            if current['key']=='dispatched':
                for r in current['rows']:
                    records=[h for detail,h in dispatches if detail.purchase_order_line_id==int(r['id'])]
                    if records:
                        latest=max(records,key=lambda x:x.id);r.update(at=str(latest.dispatch_date),actor=self.actor(latest.created_by))
        for current in stages:
            if current['key'] in {'pending','production','transit'}:
                current['outstanding_lines']=sum(r['applicable'] and r['completed']>0 for r in current['rows'])
                current['quantity_mode']='outstanding'
                # An outstanding balance is a current position, not a completed
                # milestone. Keep its meaning in the on-demand line breakdown.
                for r in current['rows']:
                    if r['applicable']:r['state']='current' if r['completed']>0 else 'completed'
        if po.status=='CANCELLED':
            # Only milestones with actual evidence precede cancellation. Current
            # outstanding balances are not historical completion events.
            historical=[self.event('created','Received' if factory else 'Order Created',True,at=po.created_at,reference=po.po_ref)]
            email=self.procurement_email(po)
            if email['state']=='completed':historical.append(email)
            for current in stages:
                if current['key'] not in {'confirmed','ready','dispatched','received','department_review','customer_decision'}:continue
                if current['key'] in {'ready','dispatched','received'}:
                    amounts=staged_history if current['key']=='ready' else dispatched if current['key']=='dispatched' else physical_received
                    evidence={r['id']:{k:r[k] for k in ('reference','actor','at') if r.get(k)} for r in current['rows']}
                    current=stage(current['key'],current['label'],[self.row(r,max(recorded_confirmed.get(r.id,0),amounts.get(r.id,0)),amounts.get(r.id,0),**evidence.get(str(r.id),{})) for r in rows],
                        note='Recorded staging; subsequent cancellations or releases remain in its history.' if current['key']=='ready' else current['note'])
                if any(r['completed']>0 for r in current['rows']) or (not current['rows'] and current['state']=='completed'):
                    historical.append(current)
            stages=historical
        if cancellation:stages.append(cancellation)
        if po.status=='CANCELLED':
            for current in stages:
                for row in current['rows']:
                    if row['state'] in {'pending','current','review'}:row['state']='cancelled'
        return workflow('factory' if factory else 'procurement',identity,po.po_ref,stages)

    def booking_stages(self,bookings):
        M=self.mod('modules.operations.models');T=self.mod('modules.transfer_out.models')
        bookings=list(self.db.session.scalars(select(M.OperationsBooking).options(selectinload(M.OperationsBooking.operations_entry).selectinload(M.OperationsOrderLine.item),selectinload(M.OperationsBooking.replacement_item),selectinload(M.OperationsBooking.transfer_out),selectinload(M.OperationsBooking.fulfillment_owner_booking)).where(M.OperationsBooking.id.in_([b.id for b in bookings]))))
        lifecycle=self.mod('modules.operations.stock_lifecycle').lifecycle
        physical=lifecycle.booking_lines(bookings)
        returned=lifecycle.return_rows(physical)
        issued=defaultdict(int);back=defaultdict(int);return_by_line=defaultdict(int)
        for r in returned:return_by_line[r.transfer_out_line_id]+=r.return_qty
        owner_by_transfer={b.transfer_out_id:(b.fulfillment_owner_booking_id or b.id) for b in bookings if b.transfer_out_id}
        for p in physical:
            owner=p.operations_booking_id or (p.replacement_pair.operations_booking_id if p.replacement_pair else None) or owner_by_transfer.get(p.transfer_out_id)
            issued[owner]+=p.quantity;back[owner]+=return_by_line[p.id]
        if self.package.startswith('SIERRA_LIFE.'):
            # Life keeps its own active allocation ledger and has no Healthcare
            # booked_positions projection. Use that ledger in the current DB.
            A=M.OperationsBatchAllocation
            allocated=dict(self.db.session.execute(select(A.operations_booking_id,func.sum(A.allocated_qty))
                .where(A.operations_booking_id.in_([b.id for b in bookings]),A.status=='ACTIVE')
                .group_by(A.operations_booking_id)).all())
        else:
            positions=self.mod('modules.inventory.booked_positions').booking_positions_statement().where(M.OperationsBooking.id.in_([b.id for b in bookings])).subquery()
            allocated=dict(self.db.session.execute(select(positions.c.booking_id,func.sum(positions.c.quantity)).group_by(positions.c.booking_id)).all())
        def rows(kind):
            result=[]
            for b in bookings:
                e=b.operations_entry;qty=int(b.actual_fulfillment_qty or b.booked_qty)
                owner=b.fulfillment_owner_booking_id or b.id
                done=allocated.get(b.id,0) if kind=='allocated' else issued[owner] if kind=='delivered' else back[owner] if kind=='returned' else max(0,issued[owner]-back[owner])
                target=issued[owner] if kind in {'returned','net'} else qty
                result.append(line(b.id,self.label(e),target,done,unit=self.unit(b.replacement_item or e),
                    reference=b.transfer_out.transfer_ref if kind!='allocated' and b.transfer_out else b.booking_ref,
                    at=b.delivered_at if kind in {'delivered','net'} else None,
                    reason=b.cancellation_reason if b.status=='CANCELLED' else None))
            return result
        stages=[stage('allocated','Allocated',rows('allocated'),note='Current active allocation. Consumed and released reservations are not active stock.'),stage('delivered','Delivered',rows('delivered'),note='Confirmed physical Transfer Out evidence.')]
        A=M.OperationsBatchAllocation
        history=list(self.db.session.scalars(select(A).options(selectinload(A.item)).where(A.operations_booking_id.in_([b.id for b in bookings]),A.status.in_(['RELEASED','CONSUMED'])).order_by(A.id)))
        for status,key,label in [('RELEASED','released_allocations','Released Allocations'),('CONSUMED','consumed_allocations','Allocation Used')]:
            records=[a for a in history if a.status==status]
            if records:
                stages.append(stage(key,label,[line(a.id,a.allocation_ref,a.allocated_qty,a.allocated_qty,unit=self.unit(a),reference=a.allocation_ref,at=a.released_at,actor=getattr(a.releaser,'username',None),reason=a.release_reason) for a in records],state='completed',note='Historical reservation transactions; excluded from current active allocation. Reallocation cycles remain separate.'))
        if returned:
            s=stage('returned','Returned',rows('returned'),state='returned',note='Confirmed returned quantity, not the whole original delivery.')
            s['evidence']['history']='; '.join(f'{r.return_transaction.return_ref} · {r.return_transaction.confirmed_at} · {r.return_transaction.reason}' for r in {r.return_id:r for r in returned}.values())
            stages += [s,stage('net','Net Delivered',rows('net'),note='Original physical delivery less confirmed returns.')]
            s['evidence']['returns']='; '.join(sorted({r.return_transaction.return_ref for r in returned}))
        return stages

    def asn(self,identity,*,detail_key=None,page=1):
        return self.mod('modules.asn_booking.workflow').project(self,identity,detail_key=detail_key,page=page)

    def booking(self,identity):
        M=self.mod('modules.operations.models');b=self.db.session.get(M.OperationsBooking,identity)
        if b is None:return None
        if not self.mod('modules.operations.sales_scope').can_access_operations_line(self.user,b.operations_entry):return None
        stages=[self.event('booked','Booked',True,at=b.created_at,reference=b.booking_ref),self.event('scheduled','Scheduled',bool(b.delivery_date),at=b.delivery_date)]+self.booking_stages([b])
        if b.status=='CANCELLED':stages.append(self.event('cancelled','Cancelled',False,state='cancelled',at=b.cancelled_at,reason=b.cancellation_reason))
        return workflow('booking',identity,b.booking_ref,stages)

    def holding(self,identity):
        H=self.mod('modules.warehouse_stock_holdings.models');h=self.db.session.get(H.WarehouseStockHolding,identity)
        if h is None:return None
        balances=self.mod('modules.warehouse_stock_holdings.queries').current_line_balances(identity)
        lines=list(self.db.session.scalars(select(H.WarehouseStockHoldingLine).options(selectinload(H.WarehouseStockHoldingLine.item)).where(H.WarehouseStockHoldingLine.holding_id==identity)))
        def qty(key):return [self.row(r,balances[r.id]['original'],balances[r.id][key]) for r in lines]
        stages=[self.event('created','Created',True,at=h.created_at,reference=h.holding_ref),
                stage('held','Held Stock',qty('remaining'),state='current' if any(v['remaining'] for v in balances.values()) else 'pending',note='Indefinite manual holding; only authorized movements change its quantity.'),
                stage('released','Released',qty('released')),stage('transferred','Transferred',qty('transferred'))]
        cancelled=sum(v['cancelled'] for v in balances.values())
        if cancelled:stages.append(stage('cancelled','Cancelled',qty('cancelled'),state='cancelled'))
        closed=bool(balances) and all(v['remaining']==0 for v in balances.values())
        stages.append(self.event('closed','Closed',closed))
        actions=list(self.db.session.scalars(select(H.WarehouseHoldingAction).where(H.WarehouseHoldingAction.holding_id==identity).order_by(H.WarehouseHoldingAction.id)))
        for s in stages:
            if s['key'] in {'released','transferred','cancelled'}:
                kind={'released':'RELEASE','transferred':'TRANSFER','cancelled':'CANCEL'}[s['key']]
                found=[a for a in actions if a.kind.startswith(kind)]
                s['evidence']['transactions']='; '.join(getattr(a,'action_ref',str(a.id)) for a in found)
        return workflow('holding',identity,h.holding_ref,stages)

    def request(self,identity):
        D=self.mod('modules.delivery_requests.models');r=self.db.session.get(D.DeliveryRequest,identity)
        if r is None:return None
        lines=self.mod('modules.delivery_requests.access').visible_operations_request_lines(self.user,r)
        # Warehouse routes have their own explicit read permission; private/Celiac
        # request lines do not have Sales PO area relationships.
        if not lines and not self.mod('modules.operations.sales_scope').scope_for_user(self.user).restricted:lines=list(r.lines)
        if not lines:return None
        offer=r.offer;approval=r.approval
        stages=[stage('submitted','Submitted',[self.row(l,l.requested_qty,l.requested_qty) for l in lines],at=r.created_at,reference=r.request_ref)]
        task = getattr(r, 'asn_task', None)
        if not (task and task.source == 'REQUEST' and not r.approval_required):
            stages.append(self.event('first_approval','First Approval',bool(approval and approval.status=='APPROVED'),applicable=bool(r.approval_required),
                    state={'REJECTED':'rejected','RETURNED':'returned'}.get(getattr(approval,'status',None)),
                    at=getattr(approval,'reviewed_at',None),reason=getattr(approval,'remarks',None)))
        if task:
            R = self.mod('modules.delivery_requests.coordinator_models').AsnResult
            results = list(self.db.session.scalars(select(R).where(
                R.task_id == task.id, R.line_id.in_([l.id for l in lines])))) if task.answered_at else []
            if task.source == 'WAREHOUSE':
                stages.append(self.event('forwarded', 'Warehouse Forwarded', True, at=task.created_at))
            stages.append(self.event('asn_response', 'ASN Response', bool(task.answered_at),
                state='rejected' if r.status == 'ASN_DECLINED' else None, at=task.answered_at))
            direct = [x for x in results if x.action == 'DIRECT']
            if direct:
                stages.append(self.event('direct_resubmission', 'Direct Delivery', all(x.direct_request_id for x in direct)))
            ids = {x.booking_id for x in results if x.booking_id}
            if ids:
                from types import SimpleNamespace
                stages += self.booking_stages([SimpleNamespace(id=i) for i in sorted(ids)])
            if r.cancelled_at:
                stages.append(self.event('cancelled','Cancelled',False,state='cancelled',at=r.cancelled_at,reason=r.cancellation_reason))
            return workflow('request', identity, r.request_ref, stages)
        public=self.mod('modules.delivery_requests.presentation').response_is_public(r)
        if public and offer:
            byline=defaultdict(int)
            for l in offer.lines:
                if l.disposition!='UNABLE_TO_SUPPLY':byline[l.delivery_request_line_id]+=int(l.original_qty_consumed or l.proposed_qty or 0)
            stages.append(stage('warehouse_response','Warehouse Response',[self.row(l,l.requested_qty,byline[l.id]) for l in lines],at=offer.response_at,reference=offer.offer_ref))
            state={'ACCEPTED':'completed','CONVERTED_TO_BOOKING':'completed','REJECTED':'rejected','EXPIRED':'review','PENDING':'current','AWAITING_RESPONSE':'current'}.get(offer.status)
            stages.append(self.event('requester_decision','Auto-Approved' if offer.is_auto_approved else 'Requester Decision',offer.status in {'ACCEPTED','CONVERTED_TO_BOOKING'},state=state,at=offer.responded_at,reason=offer.rejection_reason or ('Response deadline expired' if offer.status=='EXPIRED' else None),reference=offer.offer_ref))
        else:
            stages.extend([self.event('warehouse_response','Warehouse Response',False,state='rejected' if r.warehouse_rejected_at else None,reason=r.warehouse_rejection_reason),self.event('requester_decision','Requester Decision',False)])
        B=self.mod('modules.operations.models').OperationsBooking
        bs=list(self.db.session.scalars(select(B).where(B.source_delivery_request_line_id.in_([l.id for l in lines]))))
        if bs:stages+=self.booking_stages(bs)
        if r.cancelled_at:stages.append(self.event('cancelled','Cancelled',False,state='cancelled',at=r.cancelled_at,reason=r.cancellation_reason))
        return workflow('request',identity,r.request_ref,stages)

    def transfer(self,identity):
        T=self.mod('modules.transfer_out.models');t=self.db.session.get(T.TransferOut,identity)
        if t is None:return None
        rows=list(self.db.session.scalars(select(T.TransferOutLine).options(selectinload(T.TransferOutLine.item)).where(T.TransferOutLine.transfer_out_id==identity)))
        returned=list(self.db.session.scalars(select(T.TransferOutReturnLine).join(T.TransferOutReturn).where(T.TransferOutReturn.transfer_out_id==identity,T.TransferOutReturn.status=='Confirmed')))
        back=defaultdict(int)
        for r in returned:back[r.transfer_out_line_id]+=r.return_qty
        stages=[self.event('prepared','Prepared',True,at=t.created_at,reference=t.transfer_ref),
                self.event('confirmed','Stock Confirmed',t.status=='Confirmed',at=t.confirmed_at,actor=self.actor(t.confirmed_by)),
                stage('issued','Issued',[self.row(r,r.quantity,r.quantity if t.status=='Confirmed' else 0) for r in rows],at=t.confirmed_at,reference=t.transfer_ref)]
        if returned:
            stages.append(stage('returned','Return Confirmed',[self.row(r,r.quantity,back[r.id]) for r in rows],state='returned',reference='; '.join(sorted({r.return_transaction.return_ref for r in returned}))))
            stages.append(stage('net','Net Issued',[self.row(r,r.quantity,max(0,r.quantity-back[r.id])) for r in rows]))
        return workflow('transfer',identity,t.transfer_ref,stages)

    def sales_approval(self,identity):
        A=self.mod('modules.operations.approval_models');r=self.db.session.get(A.SalesOrderApproval,identity)
        if r is None:return None
        state={'REJECTED':'rejected','RETURNED':'returned'}.get(r.status)
        return workflow('sales_approval',identity,r.request_ref,[self.event('submitted','Submitted',True,at=r.created_at),
            self.event('reviewed','Admin Review',bool(r.reviewed_at),at=r.reviewed_at,state=state,reason=r.review_remarks,actor=getattr(r.reviewer,'username',None)),
            stage('added','Added to Sales PO',[self.row(l,l.quantity,l.quantity if l.operations_order_line_id else 0) for l in r.lines])])

    def auto_allocation(self,identity):
        M=self.mod('modules.auto_allocation.models');r=self.db.session.get(M.AutoAllocationDraft,identity)
        if r is None:return None
        ids=[l.operations_entry_id for l in r.lines];O=self.mod('modules.operations.models')
        ops={o.id:o for o in self.db.session.scalars(select(O.OperationsOrderLine).options(selectinload(O.OperationsOrderLine.item)).where(O.OperationsOrderLine.id.in_(ids),self.scope_predicate()))}
        lines=[l for l in r.lines if l.operations_entry_id in ops]
        return workflow('auto_allocation',identity,r.draft_ref,[self.event('draft','Draft Prepared',True,at=r.created_at),
            stage('review','Saved Validation',[line(l.id,self.label(ops[l.operations_entry_id]),1,1 if l.validation_state in {'Fully Covered','Partially Covered'} else 0,reason=l.validation_state) for l in lines],quantities=False),
            stage('booked','Booked',[line(l.id,self.label(ops[l.operations_entry_id]),l.proposed_qty,l.proposed_qty if l.booking_id else 0,unit=self.unit(ops[l.operations_entry_id]),reference=l.booking_reference,at=r.booked_at) for l in lines])])

    def invoice(self,identity):
        M=self.mod('modules.invoices.models');r=self.db.session.get(M.Invoice,identity)
        if r is None:return None
        lines=list(self.db.session.scalars(self.mod('modules.invoices.queries').visible_lines_statement(self.user,[identity])).unique())
        if not lines:return None
        stages=[stage('recorded','Invoice Recorded',[self.row(l,l.invoice_qty,l.invoice_qty) for l in lines],at=r.created_at,reference=r.invoice_number),
                self.event('receipt','GR Received',bool(r.receipt),reference=r.gr_number),
                self.event('gr','GR Reference',bool(r.gr_number),reference=r.gr_number)]
        if r.status=='CANCELLED':stages.append(self.event('cancelled','Cancelled',False,state='cancelled',at=r.cancelled_at,reason=r.cancel_reason))
        return workflow('invoice',identity,r.invoice_number,stages,note='This invoice stores receipt and GR facts. Portal upload, approval and payment transactions are not recorded in this workflow.')

    def task(self,identity):
        r=self.get('tasks','Task',identity)
        if r is None:return None
        return workflow('task',identity,r.task_ref,[self.event('submitted','Created',True,at=r.created_at),
            self.event('assigned','Assigned',bool(r.assigned_to_user_id),actor=getattr(r.assigned_to,'username',None)),
            self.event('resolved','Resolved',bool(r.resolved_at),at=r.resolved_at),self.event('closed','Closed',bool(r.closed_at),at=r.closed_at),
            *([self.event('cancelled','Cancelled',False,state='cancelled',at=r.cancelled_at)] if r.cancelled_at else [])])

    def placed_by_receipt(self,ids):
        """Original shelf placement plus recorded moves out of the unallocated
        area, less moves back. Dispatch/clearance cannot erase placement history."""
        I=self.mod('modules.inventory.models');L=self.mod('modules.locations.models').Location
        original=dict(self.db.session.execute(select(I.InventoryReceiptLocation.receipt_id,func.sum(I.InventoryReceiptLocation.quantity)).join(L,L.id==I.InventoryReceiptLocation.location_id).where(I.InventoryReceiptLocation.receipt_id.in_(ids),L.location_kind!='UNALLOCATED').group_by(I.InventoryReceiptLocation.receipt_id)).all())
        for column,sign in [(I.StockActivity.from_location_id,1),(I.StockActivity.to_location_id,-1)]:
            for rid,qty in self.db.session.execute(select(I.StockActivity.inventory_receipt_id,func.sum(I.StockActivity.internal_quantity)).join(L,L.id==column).where(I.StockActivity.inventory_receipt_id.in_(ids),L.location_kind=='UNALLOCATED',I.StockActivity.internal_quantity.is_not(None)).group_by(I.StockActivity.inventory_receipt_id)):
                original[rid]=original.get(rid,0)+sign*int(qty or 0)
        return original

    def inventory(self,identity):
        r=self.get('inventory','InventoryReceipt',identity)
        if r is None:return None
        if self.package == 'SIERRA_LIFE.app':
            lot = self.mod('modules.flow.material_models').RawLot
            allocation = self.mod('modules.inventory.models').InventoryReceiptLocation
            controlled = self.db.session.scalar(select(lot.id).join(allocation, allocation.id == lot.allocation_id)
                                              .where(allocation.receipt_id == identity).limit(1))
            if controlled:
                # Controlled lots arrive in a physical position. The current
                # position shrinks on issue, while the initial placement stands.
                placement = line(r.id, self.label(r), r.received_qty, r.received_qty, unit=r.item.uom_display)
                placement.update(required=r.received_qty, completed=r.received_qty)
                placed = stage('placed', 'Stock Placement', [placement])
                for value in [placement, *placed['quantities']]:
                    for key in ('required', 'completed', 'remaining'):
                        value[key] = format(value[key], 'f') if not isinstance(value[key], int) else str(value[key])
                return workflow('inventory',identity,r.inventory_ref,[
                    self.event('received','Received',True,at=r.created_at,reference=r.inventory_ref),
                    placed,self.event('completed','Fully Placed',True)])
        placed=min(r.received_qty,max(0,self.placed_by_receipt([identity]).get(identity,0)))
        return workflow('inventory',identity,r.inventory_ref,[self.event('received','Received',True,at=r.created_at,reference=r.inventory_ref),
            stage('placed','Stock Placement',[self.row(r,r.received_qty,placed)]),self.event('completed','Fully Placed',placed>=r.received_qty and r.received_qty>0)])

    def inbound_line(self,identity):
        I=self.mod('modules.inventory.models');r=self.db.session.get(I.InboundReceiptLine,identity)
        if r is None:return None
        # Work only with the received line. In particular a production lot
        # can still have unreleased quarantine stock on the same receipt.
        life = self.package == 'SIERRA_LIFE.app'
        from .placement_details import issued_units, unit_label
        if life:
            units = {}
            if r.receipt.source_type == 'FACTORY':
                self.mod('modules.flow.pending_allocation').factory_line_references([r], unit_labels=units)
            unit = unit_label(units.get(r.id) or r.item.uom_display)
        else:
            po = ((r.shipment_line and r.shipment_line.purchase_order_id)
                  or (r.warehouse_receipt and r.warehouse_receipt.purchase_order_id)
                  or r.receipt.purchase_order_id)
            unit = unit_label(r.item.stock_uom or r.stock_uom or 'UOM pending')
        if r.receipt.source_type in ('PURCHASE', 'RAW_TRANSFER', 'FACTORY'):
            lookup = self.mod('modules.inventory.services').unallocated_placement_state_for_batches
            balances = lookup([b.id for b in r.batches if b.inventory_receipt_id],
                              **({} if life else {'operational': True}))
            pending = sum(balances[b.id]['placeable_qty'] if b.id in balances
                          else (0 if b.inventory_receipt_id else b.quantity) for b in r.batches)
            qty = max(0, min(r.good_qty, sum(b.quantity for b in r.batches)) - pending)
        else:
            qty = sum(b.quantity for b in r.batches if b.inventory_receipt_id)
        def progress(done):
            return line(r.id, self.label(r), r.good_qty, done, unit=unit)
        return workflow('inbound_line',identity,r.receipt.receipt_ref,[
            stage('received', 'Received', [progress(r.good_qty)], note='Good stock received for this line.'),
            stage('placed', 'Stock Placement', [progress(qty)],
                  note='Good quantity already placed or used. Remaining is the physical balance to place.'),
            self.event('completed','Fully Placed',qty >= r.good_qty)])

    def expired(self,identity):
        I=self.mod('modules.inventory.models');r=self.db.session.get(I.InventoryReceipt,identity)
        if r is None:return None
        rows=self.mod('modules.expired_stock.queries').locations(identity)
        movements=list(self.db.session.scalars(select(I.StockActivity).where(I.StockActivity.inventory_receipt_id==identity,I.StockActivity.activity_type=='EXPIRED_CLEARANCE').order_by(I.StockActivity.id)))
        cleared=defaultdict(int)
        for a in movements:cleared[a.clearance_inventory_allocation_id]+=int(a.quantity_out or 0)
        remaining=sum(int(x['remaining_qty']) for x in rows)
        breakdown=[line(x['allocation_id'],'Location '+str(x['location_id']),int(x['remaining_qty'])+cleared[x['allocation_id']],cleared[x['allocation_id']],unit=self.unit(r),reason='Held quantity '+str(x['held_stock_qty'])+'; expired holdings require manual reconciliation.') for x in rows]
        return workflow('expired',identity,r.inventory_ref,[self.event('detected','Expired',True,at=r.exp_date,reference=r.inventory_ref),stage('clearance','Clearance',breakdown,reference='; '.join(a.activity_ref for a in movements),note='Remaining physical expired stock: '+str(remaining)),self.event('cleared','Cleared from Warehouse',remaining==0 and bool(movements))])

    def shipment(self,identity,*,receiving=False):
        S=self.mod('modules.shipments.models');I=self.mod('modules.inventory.models');s=self.db.session.get(S.Shipment,identity)
        if s is None:return None
        lines=list(self.db.session.scalars(select(S.ShipmentLine).options(selectinload(S.ShipmentLine.item)).where(S.ShipmentLine.shipment_id==identity)))
        receipts=list(self.db.session.scalars(select(S.WarehouseReceipt).where(S.WarehouseReceipt.shipment_id==identity)))
        received=defaultdict(int)
        by_po=defaultdict(list)
        for l in lines:by_po[l.purchase_order_line_id].append(l.id)
        lineage=self.mod('modules.procurement.receiving_balance').receipt_lineage_statement(po_ids=[s.purchase_order_id],trace=True).subquery()
        exact=dict(self.db.session.execute(select(lineage.c.receipt_id,lineage.c.line_id).where(lineage.c.shipment_id==identity)).all())
        for r in receipts:
            target=r.shipment_line_id
            if not target and r.shipment_line_batch_id:target=r.shipment_line_batch.shipment_line_id
            candidates=by_po.get(exact.get(r.id),[])
            if not target and len(candidates)==1:target=candidates[0]
            received[target]+=max(0,r.received_qty-(r.missing_qty or 0))
            r._workflow_target=target
        inbound=list(self.db.session.scalars(select(I.InboundReceiptLine).options(selectinload(I.InboundReceiptLine.batches)).join(I.InboundReceipt,I.InboundReceipt.id==I.InboundReceiptLine.inbound_receipt_id).where(I.InboundReceipt.shipment_id==identity)))
        placements=self.placed_by_receipt([b.inventory_receipt_id for l in inbound for b in l.batches if b.inventory_receipt_id])
        good=defaultdict(int);placed=defaultdict(int)
        for l in inbound:
            good[l.shipment_line_id]+=l.good_qty
            placed[l.shipment_line_id]+=sum(min(b.quantity,max(0,placements.get(b.inventory_receipt_id,0))) for b in l.batches)
        if lines:
            receive_rows=[self.row(r,r.shipped_qty,received[r.id]) for r in lines]
            transit=[self.row(r,r.shipped_qty,max(0,r.shipped_qty-received[r.id])) for r in lines]
            placement=[self.row(r,good[r.id],placed[r.id],applicable=good[r.id]>0) for r in lines]
        else:
            done=sum(received.values());receive_rows=[line(s.id,s.shipment_ref,s.shipped_qty,done)]
            transit=[line(s.id,s.shipment_ref,s.shipped_qty,max(0,s.shipped_qty-done))];placement=[]
        for row in receive_rows:
            records=[r for r in receipts if str(getattr(r,'_workflow_target',None))==row['id']]
            if records:
                latest=max(records,key=lambda x:x.id);row.update(reference='; '.join(r.receipt_ref for r in records),at=str(latest.created_at),actor=self.actor(latest.created_by))
        if receiving:
            stages=[self.event('awaiting','Awaiting Receipt',True,reference=s.shipment_ref),stage('received','Received',receive_rows,note='Good and damaged physical receipts, excluding missing quantity.'),stage('placed','Stock Placement',placement,note='Good stock successfully placed in Inventory.'),self.event('completed','Completed',bool(receive_rows) and all(r['completed']>=r['required'] for r in receive_rows) and bool(receipts) and all(r['completed']>=r['required'] for r in placement))]
        else:
            stages=[self.event('dispatched','Dispatched',bool(s.dispatch_id and s.dispatch and s.dispatch.is_active),at=s.dispatch_date,reference=getattr(s.dispatch,'dispatch_ref',None)),stage('transit','In Transit',transit,state='current' if any(r['completed']>0 for r in transit) else 'completed',note='Dispatched stock still awaiting physical receipt.')]
            if str(s.transport_mode).upper()!='LOCAL':
                stages += [self.event('port','Port Arrival',bool(s.actual_port_arrival_date),at=s.actual_port_arrival_date),self.event('cleared_port','Port Cleared',bool(s.cleared_from_port_date),at=s.cleared_from_port_date)]
            stages += [self.event('warehouse','Warehouse Arrival',bool(s.actual_warehouse_arrival_date),at=s.actual_warehouse_arrival_date),stage('received','Received',receive_rows,note='Arrival at port or warehouse is not receipt confirmation.')]
        for current in stages:
            if current['key']=='transit':current.update(outstanding_lines=sum(r['completed']>0 for r in transit),quantity_mode='outstanding')
        if not s.is_active:
            historical=[self.event('dispatched','Dispatched',True,at=s.dispatch_date,reference=getattr(s.dispatch,'dispatch_ref',None))]
            historical += [current for current in stages if current['key'] not in {'dispatched','transit','awaiting','completed'} and
                           (any(r['completed']>0 for r in current['rows']) or (not current['rows'] and current['state']=='completed'))]
            historical.append(self.event('cancelled','Cancelled',False,state='cancelled',at=s.voided_at,
                actor=self.actor(s.voided_by),reference=s.shipment_ref,reason=s.void_reason))
            stages=historical
        return workflow('receiving' if receiving else 'shipment',identity,s.shipment_ref,stages)

    def ready(self,identity):
        M=self.mod('modules.procurement.ready_models');r=self.db.session.get(M.ReadyToShip,identity)
        if r is None:return None
        # The existing summary uses the exact staging/dispatch/release ledger.
        Q=self.mod('modules.procurement.ready_queries')
        stages=[self.event('created','Staged',True,at=r.created_at,reference=r.ready_ref)]
        A=M.ReadyDispatchAllocation
        allocations=list(self.db.session.scalars(select(A).where(A.ready_line_id.in_([l.id for l in r.lines]))))
        dispatched=defaultdict(int)
        for a in allocations:
            if a.dispatch_line.dispatch.is_active:dispatched[a.ready_line_id]+=a.quantity
        P=self.mod('modules.procurement.models');po=r.purchase_order
        actions=list(self.db.session.scalars(select(P.PurchaseOrderCancellationAction).where(
            P.PurchaseOrderCancellationAction.purchase_order_id==po.id,
            P.PurchaseOrderCancellationAction.purchase_order_line_id.in_([l.purchase_order_line_id for l in r.lines]),
            P.PurchaseOrderCancellationAction.action_type.in_(tuple(P.APPROVED_CANCELLATION_ACTIONS)),
            P.PurchaseOrderCancellationAction.approved_cancel_qty>0,
            P.PurchaseOrderCancellationAction.created_at>=r.created_at).order_by(P.PurchaseOrderCancellationAction.created_at,P.PurchaseOrderCancellationAction.id)))
        affected=[];cancelled={}
        if actions:
            balances={v['ready_line_id']:v for v in self.db.session.execute(Q.ready_details_statement(ready_ids=[identity])).mappings()}
            authority=self.mod('modules.factory.dispatch').factory_dispatch_authority_value
            response_lines={l.purchase_order_line_id:l for l in po.supplier_response.lines} if po.supplier_response else {}
            for detail in r.lines:
                events=[a for a in actions if a.purchase_order_line_id==detail.purchase_order_line_id]
                value=balances.get(detail.id)
                if not value or not events:continue
                cancelled_qty=sum(a.approved_cancel_qty for a in events)
                def capacity(active):
                    confirmed=int(value['confirmed_qty']);response=response_lines.get(detail.purchase_order_line_id)
                    # Use the canonical factory formula only for local supply;
                    # current and prior capacity share the same response basis.
                    if value['workflow']=='LOCAL':
                        accepted=authority(active,confirmed,int(response.ordered_qty) if response else int(detail.purchase_order_line.ordered_qty))
                    else:accepted=min(confirmed,active)
                    return max(0,accepted-int(value['committed_qty']))
                active=int(value['active_ordered_qty']);prior=int(value['prior_ready_qty']);raw=int(value['raw_ready_qty'])
                before=min(raw,max(0,capacity(active+cancelled_qty)-prior))
                after=min(raw,max(0,capacity(active)-prior))
                quantity=max(0,before-after)
                if not quantity:continue
                cancelled[detail.id]=quantity;last=events[-1]
                row=self.row(detail,quantity,quantity,reference='; '.join(a.action_ref for a in events),at=last.created_at,
                    actor=self.actor(last.performed_by),reason='; '.join(a.remarks for a in events))
                row['state']='cancelled';affected.append(row)
        dispatch_stage=stage('dispatch','Dispatched',[self.row(l,max(dispatched[l.id],l.staged_qty-cancelled.get(l.id,0)),dispatched[l.id],applicable=l.staged_qty>cancelled.get(l.id,0)) for l in r.lines])
        if po.status!='CANCELLED' or any(dispatched.values()):stages.append(dispatch_stage)
        if affected:
            full=po.status=='CANCELLED' and not any(dispatched.values())
            stages.append(stage('cancelled','Cancelled' if full else 'Cancelled Quantity',affected,state='cancelled',
                note='Cancelled undispatched staging only, attributed by the existing FIFO capacity projection. Completed dispatches remain unchanged.'))
            stages[-1].update(quantity_mode='cancelled',cancelled_lines=len(affected))
        return workflow('ready',identity,r.ready_ref,stages)

    def factory_proposal(self,identity):
        M=self.mod('modules.factory.proposal_models');p=self.db.session.get(M.FactoryQuantityProposal,identity)
        if p is None:return None
        rows=list(p.lines)
        if self.package.startswith('SIERRA_LIFE'):
            allowed=set(self.db.session.scalars(self.mod('modules.factory.routing').factory_lines_statement(self.user,po_ids=(p.purchase_order_id,)).with_only_columns(self.mod('modules.procurement.models').PurchaseOrderLine.id)))
            rows=[r for r in rows if r.purchase_order_line_id in allowed]
        if not rows:return None
        P=self.mod('modules.procurement.models').PurchaseOrderLine
        po_lines={l.id:l for l in self.db.session.scalars(select(P).options(selectinload(P.item)).where(P.id.in_([r.purchase_order_line_id for r in rows])))}
        decision=self.db.session.scalar(select(M.FactoryQuantityDecision).where(M.FactoryQuantityDecision.proposal_id==identity))
        state={'REJECTED':'rejected','CHANGES_REQUESTED':'returned','SUPERSEDED':'cancelled'}.get(p.status)
        return workflow('factory_proposal',identity,'Proposal '+str(identity),[
            self.event('submitted','Submitted',True,at=p.created_at,actor=getattr(p.actor,'username',None),reason=p.remarks),
            self.event('decision','Customer Decision',bool(decision and decision.decision=='APPROVE'),state=state,at=getattr(decision,'created_at',None),reason=getattr(decision,'remarks',None)),
            stage('confirmed','Applied Confirmation',[line(r.purchase_order_line_id,self.label(po_lines[r.purchase_order_line_id]),r.proposed_qty,r.proposed_qty if decision and decision.confirmation_event_id else 0,applicable=r.proposed_qty>0,reference=getattr(decision,'confirmation_event_id',None)) for r in rows])])

    def cancellation(self,identity):
        P=self.mod('modules.procurement.models');r=self.db.session.get(P.PurchaseOrderCancellationRequest,identity)
        if r is None:return None
        actions=list(r.actions);approved=sum(a.approved_cancel_qty or 0 for a in actions if a.action_type in P.APPROVED_CANCELLATION_ACTIONS)
        return workflow('cancellation',identity,r.request_ref,[self.event('submitted','Submitted',True,at=r.created_at,reason=r.remarks),
            self.event('reviewed','Reviewed',bool(actions),at=actions[-1].created_at if actions else None,reason=actions[-1].remarks if actions else None,state='rejected' if r.status=='CANNOT_CANCEL' else None),
            stage('cancelled','Cancelled Quantity',[line(r.id,r.request_ref,r.requested_qty,approved)],state='cancelled' if approved>=r.requested_qty else None)])

    def dispatch(self,identity):
        P=self.mod('modules.procurement.models');d=self.db.session.get(P.PurchaseOrderDispatch,identity)
        if d is None:return None
        rows=list(d.lines)
        if self.package.startswith('SIERRA_LIFE'):
            allowed=set(self.db.session.scalars(self.mod('modules.factory.routing').factory_lines_statement(self.user,po_ids=(d.purchase_order_id,)).with_only_columns(P.PurchaseOrderLine.id)))
            rows=[r for r in rows if r.purchase_order_line_id in allowed]
        ids=[r.purchase_order_line_id for r in rows]
        if not rows:return None
        lineage=self.mod('modules.procurement.receiving_balance').receipt_lineage_statement(line_ids=ids,trace=True).subquery()
        received=dict(self.db.session.execute(select(lineage.c.line_id,func.sum(lineage.c.received)).where(lineage.c.dispatch_id==identity).group_by(lineage.c.line_id)).all())
        staged=[self.row(r,r.dispatched_qty,r.dispatched_qty if d.is_active else 0) for r in rows]
        recv=[self.row(r,r.dispatched_qty,received.get(r.purchase_order_line_id,0)) for r in rows]
        transit=[self.row(r,r.dispatched_qty,max(0,r.dispatched_qty-received.get(r.purchase_order_line_id,0))) for r in rows]
        active=stage('transit','In Transit',transit,state='current' if any(r['completed'] for r in transit) else 'completed')
        active.update(outstanding_lines=sum(r['completed']>0 for r in transit),quantity_mode='outstanding')
        stages=[stage('dispatched','Dispatched',staged,at=d.dispatch_date),active,stage('received','Received',recv)]
        if not d.is_active:
            stages=[stage('dispatched','Dispatched',[self.row(r,r.dispatched_qty,r.dispatched_qty) for r in rows],at=d.dispatch_date)]
            if any(r['completed']>0 for r in recv):stages.append(stage('received','Received',recv))
            stages.append(self.event('cancelled','Cancelled',False,state='cancelled',at=d.voided_at,
                actor=self.actor(d.voided_by),reference=d.dispatch_ref,reason=d.void_reason))
        return workflow('dispatch',identity,d.dispatch_ref,stages)

    def local_receiving(self,identity):
        result=self.procurement(identity)
        if not result:return None
        I=self.mod('modules.inventory.models')
        inbound=list(self.db.session.scalars(select(I.InboundReceiptLine).options(selectinload(I.InboundReceiptLine.batches),selectinload(I.InboundReceiptLine.item)).join(I.InboundReceipt).where(I.InboundReceipt.purchase_order_id==identity)))
        placements=self.placed_by_receipt([b.inventory_receipt_id for l in inbound for b in l.batches if b.inventory_receipt_id])
        good=defaultdict(int);placed=defaultdict(int);labels={}
        for l in inbound:
            key=l.purchase_order_line_id or l.id;good[key]+=l.good_qty;labels[key]=self.label(l)
            placed[key]+=sum(min(b.quantity,max(0,placements.get(b.inventory_receipt_id,0))) for b in l.batches)
        rows=[line(k,labels[k],good[k],placed[k],applicable=good[k]>0) for k in good]
        received=next((s for s in result['stages'] if s['key']=='received'),stage('received','Received',[]))
        if any(s['key']=='cancelled' and s['label']=='Cancelled' for s in result['stages']):
            result['kind']='local_receiving';return result
        result['kind']='local_receiving';result['stages']=[self.event('awaiting','Awaiting Receipt',True),received,stage('placed','Stock Placement',rows),self.event('completed','Completed',received['state']=='completed' and bool(rows) and all(r['remaining']==0 for r in rows))]
        return result

    def direct_allocation(self,identity):
        if self.package!='SIERRA_HEALTHCARE.app':return None
        r=self.mod('modules.auto_allocation.direct_services').get_record(self.user,identity)
        stages=[self.event('created','Created',True,at=r.created_at,reference=r.reference)]
        if r.link_status=='NOT_REQUIRED':
            stages.append(stage('proposed','Proposed Quantities',[
                line(l.id,str(l.po_number or 'Direct')+' / '+str(l.line_number or l.excel_row),
                     l.requested_qty,int(l.snapshot.get('qty',0))) for l in r.lines],
                note='Informational availability check. No stock is booked or reserved.'))
        else:
            stages.append(stage('allocated','Active Allocation',[
                line(l.id,str(l.po_number or 'Direct')+' / '+str(l.line_number or l.excel_row),
                     l.requested_qty,sum(p.allocated_qty for p in l.positions) if r.status=='ACTIVE' else 0) for l in r.lines]))
        if r.status in {'RELEASED','CANCELLED','UNALLOCATED'}:stages.append(self.event('closed',r.status.title(),True,state='cancelled' if r.status=='CANCELLED' else 'completed',at=r.closed_at,actor=self.actor(r.closed_by),reason=r.close_reason))
        return workflow('direct_allocation',identity,r.reference,stages)
