"""Manual Add/Edit opening input, using the same canonical rules and tables.

Caller owns the Operations line lock and the single commit. The live Remaining
field is never edited. Complex existing-invoice classification remains in the
shared authorized reconciliation workspace, not guessed by this form.
"""
from __future__ import annotations
import hashlib
from sqlalchemy import select
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.references import next_reference
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import tracking_quantity_snapshots_by_line_ids
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import actual_invoiced_qty_subquery
from .models import OpeningImportBatch, OpeningImportRow, HistoricalOpening
from .rules import OpeningValidationError, project_opening, quantity
from .services import opening_states, correct_opening, require_reason


def apply_manual_opening(line, payload, *, actor_id, reason=None):
    if 'imported_remaining_qty' not in payload:
        return None
    remaining = quantity(payload.get('imported_remaining_qty'), 'Historical opening Remaining Quantity', optional=True, signed=True)
    if remaining is None:
        return None  # blank is not zero and never deletes an existing opening
    reason = require_reason(payload.get('opening_reason') or reason)
    actor = db.session.get(User, int(actor_id))
    if actor is None or not actor.is_active:
        raise OpeningValidationError('An active canonical User is required.')
    db.session.flush()
    # Same canonical line lock used by invoices and Excel final confirmation.
    db.session.execute(select(OperationsOrderLine.id).where(OperationsOrderLine.id==line.id).with_for_update()).scalar_one()
    state = opening_states([line.id], lock=True).get(int(line.id))
    if state:
        if remaining == state.opening.imported_remaining_qty:
            return {'unchanged':True, 'version':state.opening.version}
        version = payload.get('opening_version')
        if type(version) is not int:
            raise OpeningValidationError('Existing opening corrections require the displayed version. Use Historical opening review in Upload Excel.')
        return correct_opening(opening_id=state.opening.id, imported_remaining_qty=remaining,
            expected_version=version, actor=actor, reason=reason,
            acknowledge_commitments=payload.get('acknowledge_commitments', False))
    snapshots = tracking_quantity_snapshots_by_line_ids([line.id])
    snap = snapshots[int(line.id)]
    actual_sq = actual_invoiced_qty_subquery('manual_opening_actual', line_ids=[line.id])
    actual = int(db.session.execute(select(actual_sq.c.invoiced_qty)).scalar_one_or_none() or 0)
    projection = project_opening(po_qty=line.quantity, imported_remaining=remaining, actual=actual,
        effective=snap.invoiced_qty, booked=snap.booked_qty, held=snap.on_hold_qty)
    if snap.doe_qty and projection.remaining - snap.doe_qty < 0:
        raise OpeningValidationError('This opening would overlap posted DOE and overfulfil the Sales PO line. Reconcile the historical opening or reverse incorrect DOE first.')
    if projection.issues:
        raise OpeningValidationError(' '.join(projection.issues) + ' Use the saved import/reconciliation workspace for explicit review.')
    now=utcnow()
    fingerprint=hashlib.sha256(f'MANUAL:{line.id}:{line.quantity}:{remaining}'.encode()).hexdigest()
    batch=OpeningImportBatch(reference=next_reference('OPI'),file_name='Manual historical opening',file_sha256=fingerprint,
        source_kind='MANUAL',state='COMMITTED',created_by=actor.id,committed_by=actor.id,committed_at=now,
        completed_at=now,updated_at=now,processed_rows=1,total_rows=1,reconciliation_reason=reason,
        summary={'total_rows':1,'valid_rows':1,'invalid_rows':0,'reconciliation_rows':0,'new_lines':0,
                 'openings_created':1,'total_historical_invoiced_qty':projection.historical})
    db.session.add(batch);db.session.flush()
    row=OpeningImportRow(batch_id=batch.id,excel_row=1,po_number=line.order.external_po_number,line_number=line.line_number,
        item_id=line.item_id,po_type_id=line.po_type_id,supervisor_user_id=line.supervisor_user_id,
        salesman_user_id=line.salesman_user_id,operations_line_id=line.id,po_qty=line.quantity,
        imported_remaining_qty=remaining,historical_invoiced_qty=projection.historical,
        existing_effective_qty=snap.invoiced_qty,projected_effective_qty=projection.effective,
        current_remaining_qty=snap.remaining_qty,projected_remaining_qty=projection.remaining-snap.doe_qty,
        booked_qty=snap.booked_qty,on_hold_qty=snap.on_hold_qty,status='VALID',action='ADD_OPENING',
        fingerprint=fingerprint,payload={'source':'MANUAL','line_type':line.line_type},errors=[])
    db.session.add(row);db.session.flush()
    opening=HistoricalOpening(operations_line_id=line.id,original_po_qty=line.quantity,imported_remaining_qty=remaining,
        historical_invoiced_qty=projection.historical,import_batch_id=batch.id,import_row_id=row.id,created_by=actor.id)
    db.session.add(opening)
    add_audit_event(module='operations',action='manual_historical_opening_created',entity_type='operations_order_line',
        entity_id=line.id,reference=batch.reference,actor_id=actor.id,summary='Manual historical opening recorded; no Invoice or stock movement created.',
        metadata={'po_qty':line.quantity,'imported_remaining_qty':remaining,'historical_invoiced_qty':projection.historical,'reason':reason})
    return {'unchanged':False,'version':1,'effective_invoiced_qty':projection.effective,'remaining_qty':projection.remaining-snap.doe_qty}
