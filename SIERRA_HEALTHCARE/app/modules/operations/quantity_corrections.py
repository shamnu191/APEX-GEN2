"""Reviewed Sales PO quantity corrections, shared by popup and bulk Excel.

Only historical opening evidence and Sales PO base quantities are changed.
Callers hold canonical PO line locks and own commit/rollback. Bulk reads/writes
are bounded; no invoice or physical stock record is invented or edited here.
"""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
from sqlalchemy import select, func, insert, update, bindparam
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.modules.historical_openings.models import (
    HistoricalOpening, OpeningInvoiceMatch, OpeningCorrection, OpeningImportBatch, OpeningImportRow)
from SIERRA_HEALTHCARE.app.modules.historical_openings.services import opening_states, require_reason
from SIERRA_HEALTHCARE.app.modules.historical_openings.rules import quantity, OpeningValidationError
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import actual_invoiced_qty_subquery
from .models import OperationsOrderLine
from .sales_scope import scope_for_user
from .tracking_quantities import tracking_quantity_snapshots_by_line_ids, remaining_qty_value


class QuantityCorrectionError(OpeningValidationError):
    pass


def require_actor(actor):
    if (not getattr(actor, 'is_active', False) or getattr(actor, 'access_status', '') != 'ACTIVE'
            or scope_for_user(actor).restricted
            or not module_permissions(actor, 'operations_order_tracking').edit):
        raise QuantityCorrectionError('Authorized Staff/Admin Sales Orders Edit access is required for quantity corrections.')


def correction_context(line_ids, *, lock=False, snapshots=None, states=None, actual=None):
    ids=sorted({int(i) for i in line_ids})
    if not ids:return {}
    if snapshots is None:snapshots=tracking_quantity_snapshots_by_line_ids(ids)
    if states is None or lock:states=opening_states(ids,lock=lock)
    if actual is None:
        actual_sq=actual_invoiced_qty_subquery('quantity_correction_actual',line_ids=ids)
        actual=dict(db.session.execute(select(actual_sq.c.operations_order_line_id,actual_sq.c.invoiced_qty)).all())
    matches=dict(db.session.execute(select(HistoricalOpening.operations_line_id,func.sum(OpeningInvoiceMatch.matched_qty))
        .join(OpeningInvoiceMatch,OpeningInvoiceMatch.opening_id==HistoricalOpening.id)
        .where(HistoricalOpening.operations_line_id.in_(ids)).group_by(HistoricalOpening.operations_line_id)).all())
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.services import active_requested_qty_by_entry
    pending=active_requested_qty_by_entry(ids)
    return {i:dict(snapshot=snapshots[i],state=states.get(i),actual=int(actual.get(i,0)),
                  all_matches=int(matches.get(i,0)),pending=int(pending.get(i,0))) for i in ids}


def context_version(line, context):
    state=context['state']; snap=context['snapshot']
    values=dict(line_id=int(line.id),updated_at=str(line.updated_at),quantities=asdict(snap),
        actual=context['actual'],all_matches=context['all_matches'],pending=context['pending'],
        opening=[state.opening.id,state.opening.version,state.opening.historical_invoiced_qty,state.active_matched_qty] if state else None)
    return sha256(json.dumps(values,sort_keys=True,separators=(',',':')).encode()).hexdigest()


@dataclass(frozen=True)
class CorrectionPlan:
    line_id:int
    old_ordered:int
    ordered:int
    old_invoiced:int
    invoiced:int
    old_remaining:int
    remaining:int
    historical_remaining:int
    historical_invoiced:int
    opening_id:int|None
    opening_version:int
    old_historical_invoiced:int
    old_overlap:int
    overlap:int
    old_adjustment:int
    adjustment:int
    booked:int
    held:int
    doe:int
    delivered:int
    pending:int
    actual_invoiced:int
    matched:int
    explicit_remaining:bool
    automatic_remaining:int

    @property
    def changed(self):
        return (self.old_ordered,self.old_invoiced,self.old_overlap,self.old_adjustment)!=(self.ordered,self.invoiced,self.overlap,self.adjustment)

    def as_dict(self):return asdict(self)


def plan_correction(line, values, *, actor, context, cancelled=None):
    """Pure plan using fresh batched context; zero is explicit and absent is unchanged."""
    snap=context['snapshot']; state=context['state']; actual=context['actual']
    ordered=quantity(values['quantity'],'Ordered Qty') if values.get('quantity') is not None else int(line.quantity or 0)
    invoice_supplied=values.get('invoiced_qty') is not None
    invoiced=quantity(values['invoiced_qty'],'Invoiced Qty') if invoice_supplied else snap.invoiced_qty
    if line.line_type=='PENALTY' and (ordered or invoiced):
        raise QuantityCorrectionError('Penalty lines must retain zero Ordered and Invoiced quantities.')
    old_hist=int(state.opening.historical_invoiced_qty) if state else 0
    matched=state.active_matched_qty if state else 0
    historical=invoiced-actual+matched
    if invoice_supplied:
        minimum=actual+context['all_matches']-matched
        if invoiced<minimum:
            raise QuantityCorrectionError(f'Invoiced Qty cannot be less than {minimum:,}: actual active invoices {actual:,} and protected historical invoice matches {context["all_matches"]:,}. Correct actual invoices through the authorized financial workflow.')
        if state and historical!=old_hist and not actor.is_admin:
            raise QuantityCorrectionError('An Admin must authorize correction of an existing historical invoiced opening.')
    if ordered!=snap.quantity:
        if line.order.is_closed:
            raise QuantityCorrectionError('This PO is closed. Reopen it through the existing workflow before changing Ordered Qty.')
        if line.is_cancelled and cancelled is not False:
            raise QuantityCorrectionError('This PO line is cancelled. Reactivate it through the existing workflow before changing Ordered Qty.')
    old_overlap=int(line.opening_invoiced_overlap_qty or 0)
    # Imported Delivered is identifiable historical evidence. A reviewed absolute
    # invoiced target reconciles only its historical contribution, never a new
    # physical delivery. Unresolved delivery remains protected in the balance.
    overlap=min(int(line.opening_delivered_qty or 0),historical) if invoice_supplied else old_overlap
    adjustment=int(line.historical_remaining_adjustment or 0)
    automatic=remaining_qty_value(ordered,invoiced,snap.booked_qty,snap.on_hold_qty,snap.doe_qty,
        snap.opening_delivered_qty,adjustment,overlap,int(line.delivered or 0),historical)
    explicit=values.get('remaining') is not None
    if explicit:
        target=quantity(values['remaining'],'Remaining Qty')
        # An explicit historical override cannot erase real invoices, physical
        # issues, DOE, bookings or proposal commitments.
        actual_delivered=max(0,int(line.delivered or 0)-snap.opening_delivered_qty)
        maximum=ordered-max(actual,actual_delivered)-snap.booked_qty-snap.on_hold_qty-snap.doe_qty
        if target>maximum:
            raise QuantityCorrectionError(f'Maximum Remaining is {maximum:,}: active Booked {snap.booked_qty:,}, Hold {snap.on_hold_qty:,}, DOE {snap.doe_qty:,}, actual invoices {actual:,} and physical delivered {actual_delivered:,} are protected.')
        adjustment+=target-automatic
    resulting=remaining_qty_value(ordered,invoiced,snap.booked_qty,snap.on_hold_qty,snap.doe_qty,
        snap.opening_delivered_qty,adjustment,overlap,int(line.delivered or 0),historical)
    changed=(ordered,invoiced,overlap,adjustment)!=(snap.quantity,snap.invoiced_qty,old_overlap,int(line.historical_remaining_adjustment or 0))
    if changed:
        protected_request=max(0,context['pending']-snap.on_hold_qty)
        if resulting<0 or ordered<snap.opening_delivered_qty or resulting<protected_request:
            minimum_order=max(snap.opening_delivered_qty,ordered-resulting+protected_request)
            maximum_invoice=ordered-snap.booked_qty-snap.on_hold_qty-snap.doe_qty+adjustment-protected_request-max(0,int(line.delivered or 0)-snap.opening_delivered_qty-actual+matched)
            raise QuantityCorrectionError(f'Quantity correction exceeds active commitments. Minimum Ordered Qty is {minimum_order:,}; maximum permissible Invoiced Qty is {max(0,maximum_invoice):,}. Active Booked {snap.booked_qty:,}, Hold {snap.on_hold_qty:,}, DOE {snap.doe_qty:,}, pending requests {context["pending"]:,}, delivered {int(line.delivered or 0):,}. No bookings or holdings were released.')
    return CorrectionPlan(int(line.id),snap.quantity,ordered,snap.invoiced_qty,invoiced,snap.remaining_qty,
        0 if (line.is_cancelled if cancelled is None else cancelled) else resulting,resulting,historical,
        state.opening.id if state else None,state.opening.version if state else 0,old_hist,
        old_overlap,overlap,int(line.historical_remaining_adjustment or 0),adjustment,
        snap.booked_qty,snap.on_hold_qty,snap.doe_qty,int(line.delivered or 0),context['pending'],actual,matched,explicit,automatic)


def apply_correction_batch(plans, *, actor, reason, source, batch, stages):
    """Persist validated plans set-wise with normalized opening/correction history."""
    require_actor(actor);reason=require_reason(reason)
    plans=[p for p in plans if p.changed]
    if not plans:return 0
    now=utcnow(); stage_by_line={int(s.operations_line_id):s for s in stages}
    existing_ids=[p.opening_id for p in plans if p.opening_id]
    openings={o.id:o for o in db.session.scalars(select(HistoricalOpening).where(HistoricalOpening.id.in_(existing_ids)))} if existing_ids else {}
    create=[]; corrections=[]; opening_updates=[]; line_updates=[];audits=[]
    for p in plans:
        stage=stage_by_line[p.line_id]
        if p.opening_id and p.historical_invoiced!=p.old_historical_invoiced:
            opening=openings[p.opening_id]
            corrections.append(dict(opening_id=p.opening_id,version=p.opening_version+1,
                old_remaining_qty=opening.imported_remaining_qty,new_remaining_qty=opening.original_po_qty-p.historical_invoiced,
                old_historical_qty=p.old_historical_invoiced,new_historical_qty=p.historical_invoiced,reason=reason,created_by=actor.id,created_at=now))
            opening_updates.append(dict(_id=p.opening_id,imported_remaining_qty=opening.original_po_qty-p.historical_invoiced,
                historical_invoiced_qty=p.historical_invoiced,version=p.opening_version+1,updated_by=actor.id,updated_at=now))
        elif not p.opening_id and p.historical_invoiced:
            create.append(dict(operations_line_id=p.line_id,original_po_qty=p.ordered,imported_remaining_qty=p.ordered-p.historical_invoiced,
                historical_invoiced_qty=p.historical_invoiced,import_batch_id=batch.id,import_row_id=stage.id,created_by=actor.id,created_at=now,version=1))
        line_updates.append(dict(_id=p.line_id,quantity=p.ordered,historical_remaining_adjustment=p.adjustment,opening_invoiced_overlap_qty=p.overlap,updated_at=now))
        audits.append(dict(created_at=now,actor_id=actor.id,module='operations',entity_type='operations_order_line',entity_id=p.line_id,
            reference=batch.reference,action='sales_po_quantities_corrected',summary=f'Sales PO {stage.po_number} / {stage.line_number}: quantities corrected.',
            metadata={**p.as_dict(),'po_number':stage.po_number,'line_number':stage.line_number,'reason':reason,'source':source,'import_reference':batch.reference}))
    if create:db.session.execute(insert(HistoricalOpening),create)
    if corrections:db.session.execute(insert(OpeningCorrection),corrections)
    if opening_updates:
        table=HistoricalOpening.__table__
        db.session.execute(table.update().where(table.c.id==bindparam('_id')),opening_updates)
    table=OperationsOrderLine.__table__
    db.session.execute(table.update().where(table.c.id==bindparam('_id')),line_updates)
    from SIERRA_HEALTHCARE.app.core.models import AuditEvent
    db.session.execute(insert(AuditEvent.__table__),audits)
    # Refresh identity-map objects after Core writes without reloading unrelated data.
    for plan in plans:
        obj=db.session.identity_map.get(db.session.identity_key(OperationsOrderLine,plan.line_id))
        if obj:db.session.expire(obj)
    for obj in openings.values():db.session.expire(obj)
    return len(create)


def apply_popup_correction(line, values, *, actor, reason, expected_version=None, source='PO Line Popup'):
    require_actor(actor)
    context=correction_context([line.id],lock=True)[int(line.id)]
    if expected_version and expected_version!=context_version(line,context):
        raise QuantityCorrectionError('Quantities, invoices, DOE or commitments changed after you opened this line. Reload and review before saving.')
    plan=plan_correction(line,values,actor=actor,context=context,cancelled=values.get('line_cancelled'))
    if not plan.changed:return plan
    reason=require_reason(reason)
    from SIERRA_HEALTHCARE.app.core.references import next_reference
    fingerprint=sha256(json.dumps(plan.as_dict(),sort_keys=True).encode()).hexdigest()
    now=utcnow()
    batch=OpeningImportBatch(reference=next_reference('OPI'),file_name=source+' quantity correction',file_sha256=fingerprint,
        source_kind='MANUAL',state='COMMITTED',created_by=actor.id,committed_by=actor.id,committed_at=now,
        completed_at=now,updated_at=now,processed_rows=1,total_rows=1,reconciliation_reason=reason,summary={'quantity_correction':True,'source':source})
    db.session.add(batch);db.session.flush()
    stage=OpeningImportRow(batch_id=batch.id,excel_row=1,po_number=line.order.external_po_number,line_number=line.line_number,
        operations_line_id=line.id,operations_order_id=line.operations_order_id,po_qty=plan.ordered,
        imported_remaining_qty=plan.ordered-plan.historical_invoiced,historical_invoiced_qty=plan.historical_invoiced,
        existing_effective_qty=plan.old_invoiced,projected_effective_qty=plan.invoiced,
        current_remaining_qty=plan.old_remaining,projected_remaining_qty=plan.remaining,
        booked_qty=plan.booked,on_hold_qty=plan.held,status='VALID',action='UPDATE_LINE',fingerprint=fingerprint,payload=plan.as_dict(),errors=[])
    db.session.add(stage);db.session.flush()
    apply_correction_batch([plan],actor=actor,reason=reason,source=source,batch=batch,stages=[stage])
    return plan
