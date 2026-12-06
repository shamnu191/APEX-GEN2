"""One authoritative invoice/physical-document reconciliation boundary.

Corrections retire document associations and append their replacements. Confirmed
Transfer Out, Return, batch, location and inventory movement rows are never edited.
Original quantities follow actual net stock; Replacement financial coverage is an
explicit independent quantity and never uses a physical conversion ratio.
"""
from collections import defaultdict
import hashlib
import json
from types import SimpleNamespace

from sqlalchemy import select, func, or_, and_

from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.timezone import utcnow
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.workflow_actions import authorize, begin_action
from SIERRA_HEALTHCARE.app.core.audit import add_audit_event
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine
from SIERRA_HEALTHCARE.app.modules.invoices.services import InvoiceValidationError
from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import integer, record_history
from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut, TransferOutLine
from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNote, DeliveryNoteLine
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrder, OperationsOrderLine, OperationsBooking
from .models import (DeliveryArrangement, DeliveryShipment, DeliveryCoverage, DeliveryPhysical,
    DeliveryReconciliation, DeliveryReconciliationPhysical, DeliveryReconciliationCoverage,
    DeliveryCoverageAdjustment, DeliveryConnectionCorrection)

MAX_ROWS = 500


def _physical_id(value):
    if isinstance(value,str) and value.startswith('legacy:'):
        return -integer(value[7:],'Original Transfer Out line ID')
    return integer(value,'Delivered physical source ID')


def _norm(value):
    return ' '.join(str(value or '').split()).casefold()


def _reason(value):
    if not isinstance(value, str) or not value.strip():
        raise InvoiceValidationError('A concise connection correction reason is required.')
    if len(value.strip()) > 4000:
        raise InvoiceValidationError('The connection correction reason is too long.')
    return value.strip()


def _rows(value, label, *, empty=False):
    if not isinstance(value, list) or len(value) > MAX_ROWS or (not empty and not value) or any(not isinstance(row, dict) for row in value):
        raise InvoiceValidationError(f'{label} must contain the selected records.')
    return value


def _active_reconciliations():
    return select(DeliveryReconciliation.id).where(DeliveryReconciliation.revoked_correction_id.is_(None))


def _scope(scope, identity):
    scope = str(scope or '').upper()
    if scope not in ('INVOICE', 'TRANSFER_OUT', 'DELIVERY_NOTE'):
        raise InvoiceValidationError('Choose an Invoice, Transfer Out or Delivery Note connection.')
    return scope, integer(identity, 'Source document ID')


def _authorize_scope(user, scope, identity, *, edit=True):
    from .queries import authorized_transfer
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import authorize_notes, load_note
    if scope == 'INVOICE':
        authorize(user, 'invoices', edit=edit)
        return _load_invoice(user, identity)[0]
    if scope == 'TRANSFER_OUT':
        authorize(user, 'transfer_out', edit=edit)
        return authorized_transfer(user, identity)
    authorize_notes(user, reconcile=edit)
    return load_note(user, identity)[0]


def lock_transfer_reconciliation(transfer_ids):
    """Return and document correction take these before any PO/document locks."""
    for identity in sorted({int(value) for value in transfer_ids}):
        db.session.execute(select(func.pg_advisory_xact_lock(
            func.hashtextextended('healthcare-delivery-connections:' + str(identity), 0))))


def _invoice_transfer_ids(invoice_id):
    lines=select(InvoiceLine.id).where(InvoiceLine.invoice_id==int(invoice_id))
    direct=select(DeliveryShipment.transfer_out_id).join(DeliveryCoverage,DeliveryCoverage.shipment_id==DeliveryShipment.id).where(
        DeliveryCoverage.invoice_line_id.in_(lines),DeliveryCoverage.revoked_correction_id.is_(None))
    reconciled=select(DeliveryShipment.transfer_out_id).join(DeliveryPhysical,DeliveryPhysical.shipment_id==DeliveryShipment.id).join(
        DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.delivery_physical_id==DeliveryPhysical.id).join(
        DeliveryReconciliationCoverage,DeliveryReconciliationCoverage.reconciliation_id==DeliveryReconciliationPhysical.reconciliation_id).where(
        DeliveryReconciliationCoverage.invoice_line_id.in_(lines),DeliveryReconciliationCoverage.reconciliation_id.in_(_active_reconciliations()))
    return set(db.session.scalars(direct))|set(db.session.scalars(reconciled))


def lock_invoice_cancellation_sources(user,invoice_id):
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    _load_invoice(user,int(invoice_id))
    identities=_invoice_transfer_ids(invoice_id)
    lock_transfer_reconciliation(identities)
    return sorted(identities)


def assert_invoice_cancellation_sources(user,invoice_id,locked_transfer_ids=None):
    """Full cancellation cannot orphan a new zero-extra-coverage shipment."""
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    _load_invoice(user,int(invoice_id))
    identities=_invoice_transfer_ids(invoice_id)
    if locked_transfer_ids is not None and identities-set(locked_transfer_ids):
        raise InvoiceValidationError('A new delivery was connected while cancellation was opening. Review the invoice and retry.')
    if not identities:return
    from .queries import physical_quantities_subquery
    physical=physical_quantities_subquery('cancel_source_net',transfer_line_ids=select(TransferOutLine.id).where(TransferOutLine.transfer_out_id.in_(identities)))
    physical_rows=list(db.session.execute(select(physical).where(physical.c.transfer_out_id.in_(identities))).mappings())
    for source in physical_rows:
        if source['delivery_note_id'] is not None or int(source['net_qty'])<=0:continue
        transfer=db.session.get(TransferOut,int(source['transfer_out_id']))
        if transfer.source_type not in ('Customer Delivery','Delivery Note'):continue
        dp=db.session.get(DeliveryPhysical,int(source['physical_id']))
        direct=select(InvoiceLine.invoice_id).join(DeliveryCoverage,DeliveryCoverage.invoice_line_id==InvoiceLine.id).join(
            Invoice,Invoice.id==InvoiceLine.invoice_id).where(DeliveryCoverage.shipment_id==dp.shipment_id,
                DeliveryCoverage.revoked_correction_id.is_(None),InvoiceLine.invoice_id!=int(invoice_id),
                Invoice.status=='ACTIVE',InvoiceLine.effective_qty>0)
        joined=select(InvoiceLine.invoice_id).join(DeliveryReconciliationCoverage,DeliveryReconciliationCoverage.invoice_line_id==InvoiceLine.id).join(
            DeliveryReconciliationPhysical,DeliveryReconciliationPhysical.reconciliation_id==DeliveryReconciliationCoverage.reconciliation_id).join(
            Invoice,Invoice.id==InvoiceLine.invoice_id).where(DeliveryReconciliationPhysical.delivery_physical_id==dp.id,
                DeliveryReconciliationCoverage.reconciliation_id.in_(_active_reconciliations()),InvoiceLine.invoice_id!=int(invoice_id),
                Invoice.status=='ACTIVE',InvoiceLine.effective_qty>0)
        if db.session.scalar(direct.limit(1)) is None and db.session.scalar(joined.limit(1)) is None:
            raise InvoiceValidationError('This customer Transfer Out would lose its only valid Invoice source. Correct its connection to another eligible invoice or Delivery Note before full cancellation.')


def _target(row, *, effective=None):
    line = db.session.get(InvoiceLine, row.invoice_line_id)
    invoice = db.session.get(Invoice, line.invoice_id)
    order = db.session.get(OperationsOrder, line.operations_order_id) if line.operations_order_id else None
    return {'invoice_line_id': str(line.id), 'invoice_id': str(invoice.id),
        'invoice_number': invoice.invoice_number, 'line_ref': line.line_ref,
        'operations_order_id': str(line.operations_order_id) if line.operations_order_id else None,
        'operations_line_id': str(line.operations_order_line_id) if line.operations_order_line_id else None,
        'operations_order_line_id': str(line.operations_order_line_id) if line.operations_order_line_id else None,
        'po_number': order.external_po_number if order else None,
        'item_id': str(line.item_id), 'item_name': line.item.item_name, 'item_code': line.item.item_code,
        'covered_qty': str(row.covered_qty), 'effective_covered_qty': str(row.covered_qty if effective is None else effective),
        'invoice_qty': str(line.effective_qty), 'version': int(invoice.workflow_version),
        '_line': line, '_invoice': invoice, '_row': row}


def _physical_rows(identities):
    from .queries import physical_quantities_subquery
    from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name
    ids = sorted({int(value) for value in identities if int(value)>0})
    if not ids:
        return {}
    query = physical_quantities_subquery('correction_physical_net', transfer_line_ids=
        select(DeliveryPhysical.transfer_out_line_id).where(DeliveryPhysical.id.in_(ids)))
    result = {}
    for record in db.session.execute(select(query).where(query.c.physical_id.in_(ids))).mappings():
        physical = db.session.get(DeliveryPhysical, record['physical_id'])
        line = physical.transfer_line
        shipment = physical.shipment
        transfer = shipment.transfer
        note = db.session.get(DeliveryNote, physical.delivery_note_id) if physical.delivery_note_id else None
        original = db.session.get(DeliveryCoverage, physical.original_coverage_id) if physical.original_coverage_id else None
        anchor = None
        anchor_independent = bool(line.operations_booking_id or shipment.operations_booking_id or shipment.delivery_request_id)
        if line.operations_booking_id or shipment.operations_booking_id:
            booking = db.session.get(OperationsBooking, line.operations_booking_id or shipment.operations_booking_id)
            anchor = booking.operations_entry_id if booking else None
        elif original is not None:
            source = (db.session.get(InvoiceLine, original.invoice_line_id) if original.invoice_line_id else
                db.session.get(DeliveryNoteLine, original.delivery_note_line_id))
            if shipment.delivery_request_id or (note and note.operations_order_id):
                anchor = source.operations_order_line_id
        if anchor is None and note and original is not None and original.delivery_note_line_id:
            from SIERRA_HEALTHCARE.app.modules.delivery_notes.models import DeliveryNotePOLink,DeliveryNotePOLinkPhysical,DeliveryNotePOLinkCoverage
            from SIERRA_HEALTHCARE.app.modules.delivery_notes.po_links import active_predicate as active_po_link
            issued=db.session.get(DeliveryNoteLine,original.delivery_note_line_id)
            planned=list(db.session.execute(select(DeliveryNotePOLinkPhysical.planned_qty,DeliveryNotePOLinkCoverage.operations_order_line_id)
                .join(DeliveryNotePOLink,DeliveryNotePOLink.id==DeliveryNotePOLinkPhysical.link_id)
                .join(DeliveryNotePOLinkCoverage,DeliveryNotePOLinkCoverage.link_id==DeliveryNotePOLink.id)
                .join(OperationsOrderLine,OperationsOrderLine.id==DeliveryNotePOLinkCoverage.operations_order_line_id)
                .where(DeliveryNotePOLinkPhysical.delivery_note_line_id==issued.id,DeliveryNotePOLink.planned.is_(True),
                    DeliveryNotePOLink.method=='ORIGINAL',OperationsOrderLine.item_id==line.item_id,active_po_link())))
            identities={int(row.operations_order_line_id) for row in planned}
            if len(identities)==1 and sum(int(row.planned_qty) for row in planned)>=issued.effective_qty:
                anchor=next(iter(identities))
        anchors=[]
        if anchor is None and not note:
            anchors=list(db.session.execute(select(OperationsBooking.operations_entry_id,OperationsBooking.booked_qty).where(
                OperationsBooking.transfer_out_id==transfer.id,OperationsBooking.fulfillment_mode=='NORMAL',OperationsBooking.item_id==line.item_id)))
            if len(anchors)==1:anchor=int(anchors[0][0])
        result[physical.id] = {'delivery_physical_id': str(physical.id), 'physical_ref': physical.physical_ref,
            'shipment_id': str(shipment.id), 'arrangement_id': str(shipment.arrangement_id),
            'transfer_id': str(transfer.id), 'transfer_ref': transfer.transfer_ref,
            'transfer_date': transfer.transfer_date.isoformat(), 'delivery_note_id': str(note.id) if note else None,
            'delivery_note_ref': note.note_ref if note else None, 'item_id': str(line.item_id),
            'item_name': line.item.item_name, 'item_code': line.item.item_code,
            'batch': line.batch, 'mfg_date': line.mfg_date.isoformat() if line.mfg_date else None,
            'exp_date': line.exp_date.isoformat() if line.exp_date else None,
            'location': location_display_name(line.location), 'physical_qty': str(physical.physical_qty),
            'net_qty': str(record['net_qty']), 'assigned_qty': '0', 'available_qty': '0',
            'method': shipment.arrangement.method, 'customer_key': shipment.arrangement.customer_key,
            'destination': transfer.destination_name, 'anchor_operations_line_id': str(anchor) if anchor else None,
            '_physical': physical, '_anchor': anchor, '_anchor_independent': anchor_independent, '_anchor_options':[(int(lid),int(qty)) for lid,qty in anchors] if len(anchors)>1 else [],
            '_original': original,'_legacy_exempt':transfer.source_type not in ('Customer Delivery','Delivery Note')}
    if len(result) != len(ids):
        raise InvoiceValidationError('A selected physical source is no longer a confirmed Transfer Out line.')
    return result


def _legacy_groups(scope,identity,document):
    """Read legacy source IDs without mutating historical Transfer Out rows.

    A legacy source uses its permanent TransferOutLine ID until the explicit
    correction creates normalized association rows. The virtual prefix is a UI
    key, never a persisted primary key or an invented physical movement.
    """
    from SIERRA_HEALTHCARE.app.modules.inventory.balances import confirmed_return_qty_by_transfer_line_subquery
    from SIERRA_HEALTHCARE.app.modules.locations.display import location_display_name
    from .services import _source_delivery_details
    statement=select(TransferOut).where(~select(DeliveryShipment.id).where(DeliveryShipment.transfer_out_id==TransferOut.id).exists(),
        TransferOut.status=='Confirmed',TransferOut.destination_type.in_(('Customer','Hospital')))
    if scope=='TRANSFER_OUT':statement=statement.where(TransferOut.id==identity)
    elif scope=='INVOICE':statement=statement.where(TransferOut.source_type=='Invoice',TransferOut.source_record_id==identity)
    else:return [],{}
    returned=confirmed_return_qty_by_transfer_line_subquery('legacy_correction_returns')
    groups=[];physical={}
    for transfer in db.session.scalars(statement.order_by(TransferOut.id)):
        invoices=[]
        if transfer.source_type=='Invoice' and transfer.source_record_id:
            invoice=db.session.get(Invoice,int(transfer.source_record_id))
            if invoice is not None:invoices=list(db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id==invoice.id).order_by(InvoiceLine.id)))
        else:invoice=None
        bookings=list(db.session.scalars(select(OperationsBooking).where(OperationsBooking.transfer_out_id==transfer.id)))
        method='REPLACEMENT' if transfer.replacement_mode or any(row.fulfillment_mode=='REPLACEMENT' for row in bookings) else 'ORIGINAL'
        customer=(_source_delivery_details('INVOICE',invoice,invoices[0])['customer_key'] if invoice and invoices else _norm(transfer.destination_name))
        group={'connection_key':'L:'+str(transfer.id),'reference':transfer.transfer_ref,'method':method,
            'method_editable':False,'fixed_method':True,'sources':[],'targets':[], '_kind':'LEGACY','_transfer':transfer,'_rows':[],
            'legacy_source_invoice_id':str(invoice.id) if invoice else None,'legacy_source_invoice_number':invoice.invoice_number if invoice else None}
        by_item=defaultdict(int)
        for line,returned_qty in db.session.execute(select(TransferOutLine,func.coalesce(returned.c.returned_qty,0)).outerjoin(
            returned,returned.c.transfer_out_line_id==TransferOutLine.id).where(TransferOutLine.transfer_out_id==transfer.id).order_by(TransferOutLine.id)):
            key=-int(line.id);net=max(0,int(line.quantity)-int(returned_qty));anchors=[row for row in bookings if row.fulfillment_mode=='NORMAL' and row.item_id==line.item_id]
            if line.operations_booking_id:
                recorded=db.session.get(OperationsBooking,line.operations_booking_id)
                if recorded is not None:anchors=[recorded]
            anchor=anchors[0].operations_entry_id if len(anchors)==1 else None
            source={'delivery_physical_id':'legacy:'+str(line.id),'transfer_out_line_id':str(line.id),'source_kind':'LEGACY_TRANSFER_LINE',
                'physical_ref':transfer.transfer_ref+'/'+str(line.id),'shipment_id':None,'arrangement_id':None,
                'transfer_id':str(transfer.id),'transfer_ref':transfer.transfer_ref,'transfer_date':transfer.transfer_date.isoformat(),
                'delivery_note_id':None,'delivery_note_ref':None,'item_id':str(line.item_id),'item_name':line.item.item_name,'item_code':line.item.item_code,
                'batch':line.batch,'mfg_date':line.mfg_date.isoformat() if line.mfg_date else None,'exp_date':line.exp_date.isoformat() if line.exp_date else None,
                'location':location_display_name(line.location),'physical_qty':str(line.quantity),'net_qty':str(net),'assigned_qty':str(net),'available_qty':str(net),
                'method':method,'customer_key':customer,'destination':transfer.destination_name,'anchor_operations_line_id':str(anchor) if anchor else None,
                '_physical':SimpleNamespace(original_coverage_id=None),'_anchor':anchor,'_anchor_options':[(int(row.operations_entry_id),int(row.booked_qty)) for row in anchors] if len(anchors)>1 else [],
                '_original':None,'_legacy_transfer_line':line,'_legacy_exempt':True}
            physical[key]=source;group['sources'].append({**source,'_qty':int(line.quantity),'_rank':0});by_item[line.item_id]+=net
        for line in invoices:
            if line.effective_qty<=0:continue
            quantity=min(by_item[line.item_id],int(line.effective_qty)) if method=='ORIGINAL' else 0
            if method=='ORIGINAL':by_item[line.item_id]-=quantity
            group['targets'].append({**_target(SimpleNamespace(invoice_line_id=line.id,covered_qty=quantity,id=None),effective=quantity),
                'legacy_recorded_invoice':True,'requires_explicit_coverage':method=='REPLACEMENT'})
        groups.append(group)
    return groups,physical


def _group_ids(scope, identity):
    direct = select(DeliveryCoverage.shipment_id).where(DeliveryCoverage.invoice_line_id.is_not(None), DeliveryCoverage.revoked_correction_id.is_(None))
    recon = select(DeliveryReconciliationCoverage.reconciliation_id).where(DeliveryReconciliationCoverage.reconciliation_id.in_(_active_reconciliations()))
    if scope == 'INVOICE':
        lines = select(InvoiceLine.id).where(InvoiceLine.invoice_id == identity)
        direct = direct.where(DeliveryCoverage.invoice_line_id.in_(lines))
        recon = recon.where(DeliveryReconciliationCoverage.invoice_line_id.in_(lines))
    else:
        sources = select(DeliveryPhysical.id)
        if scope == 'TRANSFER_OUT':
            shipments = select(DeliveryShipment.id).where(DeliveryShipment.transfer_out_id == identity)
            direct = direct.where(DeliveryCoverage.shipment_id.in_(shipments))
            sources = sources.where(DeliveryPhysical.shipment_id.in_(shipments))
        else:
            direct = direct.where(False)
            sources = sources.where(DeliveryPhysical.delivery_note_id == identity)
        recon = recon.where(DeliveryReconciliationCoverage.reconciliation_id.in_(
            select(DeliveryReconciliationPhysical.reconciliation_id).where(DeliveryReconciliationPhysical.delivery_physical_id.in_(sources))))
    return set(db.session.scalars(direct)), set(db.session.scalars(recon))


def _groups(direct_ids, recon_ids):
    groups = []
    direct_adjustments = dict(db.session.execute(select(DeliveryCoverageAdjustment.coverage_id,
        func.sum(DeliveryCoverageAdjustment.released_qty)).where(DeliveryCoverageAdjustment.coverage_id.in_(
            select(DeliveryCoverage.id).where(DeliveryCoverage.shipment_id.in_(direct_ids)))).group_by(DeliveryCoverageAdjustment.coverage_id)).all()) if direct_ids else {}
    recon_adjustments = dict(db.session.execute(select(DeliveryCoverageAdjustment.reconciliation_coverage_id,
        func.sum(DeliveryCoverageAdjustment.released_qty)).where(DeliveryCoverageAdjustment.reconciliation_coverage_id.in_(
            select(DeliveryReconciliationCoverage.id).where(DeliveryReconciliationCoverage.reconciliation_id.in_(recon_ids)))).group_by(DeliveryCoverageAdjustment.reconciliation_coverage_id)).all()) if recon_ids else {}
    for identity in sorted(direct_ids):
        shipment = db.session.get(DeliveryShipment, identity)
        coverage = list(db.session.scalars(select(DeliveryCoverage).where(DeliveryCoverage.shipment_id == identity,
            DeliveryCoverage.invoice_line_id.is_not(None), DeliveryCoverage.revoked_correction_id.is_(None)).order_by(DeliveryCoverage.id)))
        if not coverage:
            continue
        physical = select(DeliveryPhysical).where(DeliveryPhysical.shipment_id == identity)
        if shipment.arrangement.method == 'ORIGINAL':
            physical = physical.where(DeliveryPhysical.original_coverage_id.in_([row.id for row in coverage]))
        source_rows = list(db.session.scalars(physical.order_by(DeliveryPhysical.id)))
        group = {'connection_key': 'D:' + str(identity), 'reference': shipment.shipment_ref,
            'method': shipment.arrangement.method, 'method_editable': False, 'fixed_method': True,
            'sources': [{'delivery_physical_id': str(row.id), '_qty': int(row.physical_qty), '_rank': 0} for row in source_rows],
            'targets': [_target(row, effective=max(0, int(row.covered_qty) - int(direct_adjustments.get(row.id, 0)))) for row in coverage],
            '_kind': 'DIRECT', '_shipment': shipment, '_rows': coverage}
        groups.append(group)
    for identity in sorted(recon_ids):
        reconciliation = db.session.get(DeliveryReconciliation, identity)
        if reconciliation is None or reconciliation.revoked_correction_id is not None:
            continue
        source_rows = list(db.session.scalars(select(DeliveryReconciliationPhysical).where(
            DeliveryReconciliationPhysical.reconciliation_id == identity).order_by(DeliveryReconciliationPhysical.id)))
        targets = list(db.session.scalars(select(DeliveryReconciliationCoverage).where(
            DeliveryReconciliationCoverage.reconciliation_id == identity).order_by(DeliveryReconciliationCoverage.id)))
        groups.append({'connection_key': 'R:' + str(identity), 'reference': reconciliation.reconciliation_ref,
            'method': reconciliation.method, 'method_editable': False, 'fixed_method': True,
            'sources': [{'delivery_physical_id': str(row.delivery_physical_id), '_qty': int(row.physical_qty), '_rank': int(row.id)} for row in source_rows],
            'targets': [_target(row, effective=max(0, int(row.covered_qty) - int(recon_adjustments.get(row.id, 0)))) for row in targets],
            '_kind': 'RECONCILED', '_reconciliation': reconciliation, '_rows': targets})
    return groups


def _expand_groups(groups):
    """Include only pools overlapping these exact physical IDs, never a global scan."""
    seen = {group['connection_key'] for group in groups}
    for unused in range(MAX_ROWS):
        physical_ids = {_physical_id(row['delivery_physical_id']) for group in groups for row in group['sources']}
        if not physical_ids:
            break
        recon_ids = set(db.session.scalars(select(DeliveryReconciliationPhysical.reconciliation_id).where(
            DeliveryReconciliationPhysical.delivery_physical_id.in_(physical_ids), DeliveryReconciliationPhysical.reconciliation_id.in_(_active_reconciliations()))))
        direct_ids = set(db.session.scalars(select(DeliveryPhysical.shipment_id).where(DeliveryPhysical.id.in_(physical_ids))))
        candidates = _groups({value for value in direct_ids if 'D:' + str(value) not in seen},
            {value for value in recon_ids if 'R:' + str(value) not in seen})
        if not candidates:
            break
        groups.extend(candidates)
        seen.update(group['connection_key'] for group in candidates)
        if len(groups) > MAX_ROWS:
            raise InvoiceValidationError('This correction touches too many connected groups. Correct a smaller source document.')
    return groups


def _quantities(groups, physical):
    """Exact source allocation order, including valid returns and inactive revisions."""
    left = {identity: int(row['net_qty']) for identity, row in physical.items()}
    result = {}
    for group in groups:
        if group['_kind'] not in ('DIRECT','LEGACY'):
            continue
        used = {}
        for source in group['sources']:
            identity = _physical_id(source['delivery_physical_id'])
            used[identity] = min(source['_qty'], left.get(identity, 0))
            left[identity] = max(0, left.get(identity, 0) - used[identity])
        result[group['connection_key']] = used
    allocations = sorted(((source['_rank'], group['connection_key'], source) for group in groups if group['_kind'] not in ('DIRECT','LEGACY')
        for source in group['sources']), key=lambda value: value[0])
    for rank, key, source in allocations:
        identity = _physical_id(source['delivery_physical_id'])
        amount = min(source['_qty'], left.get(identity, 0))
        left[identity] = max(0, left.get(identity, 0) - amount)
        result.setdefault(key, {})[identity] = result.setdefault(key, {}).get(identity, 0) + amount
    coverages = {}
    for group in groups:
        items = defaultdict(int)
        anchored = defaultdict(int)
        originals = defaultdict(int)
        for identity, qty in result.get(group['connection_key'], {}).items():
            source = physical[identity]
            if source.get('_anchor'):
                anchored[(int(source['item_id']),int(source['_anchor']))]+=qty
            else:items[int(source['item_id'])] += qty
            originals[source['_physical'].original_coverage_id] += qty
        amounts = []
        requirements=[]
        for target in group['targets']:
            amount = int(target['effective_covered_qty'])
            if group['method'] == 'ORIGINAL':
                if group['_kind'] == 'DIRECT':
                    amount = min(amount, originals.get(target['_row'].id, 0))
                else:
                    item = int(target['item_id'])
                    line_id=target.get('operations_order_line_id') or target.get('operations_line_id')
                    exact_key=(item,int(line_id) if line_id else None)
                    exact=min(amount,anchored[exact_key]);anchored[exact_key]-=exact
                    requirements.append((len(amounts),item,amount-exact));amount=exact
            amounts.append(amount)
        for index,item,required in requirements:
            free=min(required,items[item]);items[item]-=free;amounts[index]+=free
        coverages[group['connection_key']] = amounts
    return result, coverages, left


def _public(value):
    if isinstance(value, dict):
        return {key: _public(item) for key, item in value.items() if not str(key).startswith('_')}
    if isinstance(value, (list, tuple)):
        return [_public(item) for item in value]
    return value


def _load_state(user, scope, identity):
    document = _authorize_scope(user, scope, identity)
    direct, reconciled = _group_ids(scope, identity)
    selected = _groups(direct, reconciled)
    legacy,legacy_physical=_legacy_groups(scope,identity,document)
    selected.extend(legacy)
    selected_keys = {group['connection_key'] for group in selected}
    groups = _expand_groups(selected)
    physical_ids = {_physical_id(row['delivery_physical_id']) for group in groups for row in group['sources']}
    if scope == 'DELIVERY_NOTE':
        physical_ids.update(db.session.scalars(select(DeliveryPhysical.id).where(DeliveryPhysical.delivery_note_id == identity)))
    elif scope == 'TRANSFER_OUT':
        physical_ids.update(db.session.scalars(select(DeliveryPhysical.id).join(DeliveryShipment, DeliveryShipment.id == DeliveryPhysical.shipment_id).where(DeliveryShipment.transfer_out_id == identity)))
    physical = {**_physical_rows(physical_ids),**legacy_physical}
    # Newly available source rows may share an active assignment not represented
    # in the selected invoice group; include it for capacity, without displaying it.
    extra_recon = set(db.session.scalars(select(DeliveryReconciliationPhysical.reconciliation_id).where(
        DeliveryReconciliationPhysical.delivery_physical_id.in_(physical_ids), DeliveryReconciliationPhysical.reconciliation_id.in_(_active_reconciliations()))))
    current = {group['connection_key'] for group in groups}
    extra = _groups(set(), {value for value in extra_recon if 'R:' + str(value) not in current})
    if extra:
        groups = _expand_groups(groups + extra)
        physical = {**_physical_rows({_physical_id(row['delivery_physical_id']) for group in groups for row in group['sources']} | physical_ids),**legacy_physical}
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import load_note
    from .queries import authorized_transfer
    invoices = {int(row['invoice_id']) for group in groups for row in group['targets']}
    notes = {int(row['delivery_note_id']) for row in physical.values() if row['delivery_note_id']}
    transfers = {int(row['transfer_id']) for row in physical.values()}
    for value in sorted(invoices):
        _load_invoice(user, value)
    for value in sorted(notes):
        load_note(user, value)
    for value in sorted(transfers):
        authorized_transfer(user, value)
    quantities, coverages, free = _quantities(groups, physical)
    all_raw = defaultdict(int)
    for group in groups:
        for source in group['sources']:
            all_raw[_physical_id(source['delivery_physical_id'])] += source['_qty']
    for group in groups:
        if group['_kind']=='RECONCILED' and group['method']=='ORIGINAL':
            own_sources=[physical[_physical_id(source['delivery_physical_id'])] for source in group['sources']]
            editable=bool(own_sources) and all(source['delivery_note_id'] and not source.get('_anchor_independent') and not source.get('_anchor_options') for source in own_sources)
            group['method_editable']=editable
            group['fixed_method']=not editable
        for index, row in enumerate(group['targets']):
            row['effective_covered_qty'] = str(coverages[group['connection_key']][index])
        for source in group['sources']:
            value = physical[_physical_id(source['delivery_physical_id'])]
            amount = quantities.get(group['connection_key'], {}).get(_physical_id(source['delivery_physical_id']), 0)
            own = source['_qty']
            source.update(value, assigned_qty=str(amount), available_qty=str(max(0, int(value['net_qty']) - all_raw[_physical_id(value['delivery_physical_id'])] + own)))
    for identity_, row in physical.items():
        row['available_qty'] = str(max(0, int(row['net_qty']) - all_raw[identity_]))
    from .po_authority import constraints
    note_physical_ids = {identity for identity, row in physical.items() if identity > 0 and row['delivery_note_id']}
    for identity_, budget in constraints(note_physical_ids).items():
        physical[identity_]['original_po_constraints'] = budget
    for group in groups:
        if group['connection_key'] not in selected_keys:
            continue
        own_ids = {_physical_id(row['delivery_physical_id']) for row in group['sources']} & note_physical_ids
        own_budgets = constraints(own_ids, excluded_connections=(group['connection_key'],))
        for source in group['sources']:
            identity_ = _physical_id(source['delivery_physical_id'])
            if identity_ in own_budgets:
                source['original_po_constraints'] = own_budgets[identity_]
    return {'scope': scope, 'scope_id': identity, 'document': document, 'groups': groups,
        'selected_keys': selected_keys, 'physical': physical, 'invoices': invoices, 'notes': notes, 'transfers': transfers,
        'quantities': quantities, 'coverages': coverages}


def _state_public(state):
    document = state['document']
    scope = state['scope']
    reference = document.invoice_number if scope == 'INVOICE' else document.transfer_ref if scope == 'TRANSFER_OUT' else document.note_ref
    groups = [_public(group) for group in state['groups'] if group['connection_key'] in state['selected_keys']]
    source_ids = {_physical_id(row['delivery_physical_id']) for group in groups for row in group['sources']}
    if scope == 'DELIVERY_NOTE':
        source_ids.update(identity for identity, row in state['physical'].items() if row['delivery_note_id'] == str(state['scope_id']))
    elif scope == 'TRANSFER_OUT':
        source_ids.update(identity for identity, row in state['physical'].items() if row['transfer_id'] == str(state['scope_id']))
    source_rows = [_public(state['physical'][identity]) for identity in sorted(source_ids)]
    customer = getattr(document, 'customer_name', None) or getattr(document, 'destination_name', None)
    if not customer and state['groups'] and state['groups'][0]['targets']:
        from .services import _source_delivery_details
        source = state['groups'][0]['targets'][0]
        customer = _source_delivery_details('INVOICE',source['_invoice'],source['_line'])['customer_name']
    result = {'scope': scope, 'scope_id': str(state['scope_id']), 'reference': reference, 'customer_name': customer or '',
        'groups': groups, 'physical_sources': source_rows, 'available_sources': source_rows, 'permissions': {'can_correct': True}}
    serialized = json.dumps(result, sort_keys=True, separators=(',', ':'), default=str)
    result['version'] = hashlib.sha256(serialized.encode()).hexdigest()
    return result


def context(user, scope, scope_id):
    scope, identity = _scope(scope, scope_id)
    state = _load_state(user, scope, identity)
    result = _state_public(state)
    column = {'INVOICE': DeliveryConnectionCorrection.invoice_id, 'TRANSFER_OUT': DeliveryConnectionCorrection.transfer_out_id,
        'DELIVERY_NOTE': DeliveryConnectionCorrection.delivery_note_id}[scope]
    result['history'] = [{'id': str(row.id), 'reference': row.correction_ref, 'reason': row.reason,
        'actor_id': str(row.actor_id) if row.actor_id else None, 'actor': row.actor_name,
        'created_at': row.created_at.isoformat(), 'before': row.previous_values, 'after': row.new_values}
        for row in db.session.scalars(select(DeliveryConnectionCorrection).where(column == identity).order_by(DeliveryConnectionCorrection.id.desc()).limit(100))]
    return result


def amendment_context(user, invoice_id):
    return context(user, 'INVOICE', invoice_id)


def _payload_targets(correction_payload):
    targets = []
    if isinstance(correction_payload, dict):
        for group in correction_payload.get('groups') or []:
            if isinstance(group, dict):
                targets.extend(row for row in group.get('targets') or [] if isinstance(row, dict))
    return targets


def _lock_scope(user, scope, identity, proposed_operations_line_ids=(), correction_payload=None):
    state = _load_state(user, scope, identity)
    transfer_ids = set(state['transfers'])
    if scope == 'TRANSFER_OUT':
        transfer_ids.add(identity)
    lock_transfer_reconciliation(transfer_ids)
    # Re-read after waiting for another correction to complete.
    state = _load_state(user, scope, identity)
    if state['transfers'] - transfer_ids:
        raise InvoiceValidationError('The delivery connections changed while this correction was opening. Review the current connections and retry.')
    invoice_ids = set(state['invoices'])
    if scope == 'INVOICE':
        invoice_ids.add(identity)
    selected_lines = [integer(row['invoice_line_id'], 'Invoice line ID') for row in _payload_targets(correction_payload) if row.get('invoice_line_id')]
    invoice_ids.update(db.session.scalars(select(InvoiceLine.invoice_id).where(InvoiceLine.id.in_(selected_lines))))
    from SIERRA_HEALTHCARE.app.modules.invoices.booking_locks import (
        lock_invoice_booking_sources, assert_invoice_booking_sources,
        lock_private_booking_source_rows)
    locked_booking_sources = lock_invoice_booking_sources(invoice_ids)
    from .services import _lock_po_lines
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    from SIERRA_HEALTHCARE.app.modules.delivery_notes.services import load_note
    ops = {integer(value,'Sales PO line ID') for value in proposed_operations_line_ids if value is not None}
    ops.update(db.session.scalars(select(InvoiceLine.operations_order_line_id).where(InvoiceLine.invoice_id.in_(invoice_ids), InvoiceLine.operations_order_line_id.is_not(None))))
    ops.update(db.session.scalars(select(DeliveryNoteLine.operations_order_line_id).where(DeliveryNoteLine.delivery_note_id.in_(state['notes']), DeliveryNoteLine.operations_order_line_id.is_not(None))))
    ops.update(source['_anchor'] for source in state['physical'].values() if source['_anchor'])
    ops.update(line_id for source in state['physical'].values() for line_id,unused in source.get('_anchor_options',[]))
    _lock_po_lines(ops)
    # Lock the discovered invoice set without discovering new PO locks midway.
    # A direct invoice may acquire its first PO while this transaction waits;
    # retry that changed scope instead of taking a lower PO lock out of order.
    if invoice_ids:
        list(db.session.scalars(select(Invoice).where(Invoice.id.in_(sorted(invoice_ids)))
            .order_by(Invoice.id).with_for_update().execution_options(populate_existing=True)))
        locked_lines=list(db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id.in_(sorted(invoice_ids)))
            .order_by(InvoiceLine.id).with_for_update().execution_options(populate_existing=True)))
        if {line.operations_order_line_id for line in locked_lines if line.operations_order_line_id is not None}-ops:
            raise InvoiceValidationError('An invoice acquired a different Sales PO while this correction was opening. Review the current records and retry.')
    for value in sorted(invoice_ids):
        _load_invoice(user, value)
    lock_private_booking_source_rows(locked_booking_sources)
    for value in sorted(state['notes']):
        load_note(user, value, lock=True)
    if scope == 'DELIVERY_NOTE' and identity not in state['notes']:
        load_note(user, identity, lock=True)
    if transfer_ids:
        list(db.session.scalars(select(TransferOut).where(TransferOut.id.in_(sorted(transfer_ids))).order_by(TransferOut.id).with_for_update().execution_options(populate_existing=True)))
    if state['physical']:
        list(db.session.scalars(select(DeliveryPhysical).where(DeliveryPhysical.id.in_(state['physical'])).order_by(DeliveryPhysical.id).with_for_update().execution_options(populate_existing=True)))
    final_state=_load_state(user, scope, identity)
    assert_invoice_booking_sources(invoice_ids, locked_booking_sources)
    locked_notes=state['notes']|({identity} if scope=='DELIVERY_NOTE' else set())
    if final_state['transfers']-transfer_ids or final_state['invoices']-invoice_ids or final_state['notes']-locked_notes:
        raise InvoiceValidationError('New delivery connections appeared while this correction was waiting. Review the current connections and retry.')
    return final_state


def lock_amendment_scope(user, invoice_id, proposed_operations_line_ids, correction_payload=None):
    return _lock_scope(user, 'INVOICE', int(invoice_id), proposed_operations_line_ids, correction_payload)


def validate_booking_amendment(invoice, prepared):
    """A quantity restoration cannot take another invoice's booked coverage.

    Recorded allocations remain historical. Their live projection can shrink
    with an amendment, but any later increase must respect coverage explicitly
    assigned to other invoices in the meantime. Final callers hold the same
    booking-source locks as booking creation and physical confirmation.
    """
    from collections import defaultdict
    from .models import BookingInvoiceAllocation
    from .queries import booking_invoice_allocation_subquery, booking_allocation_source_validity
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking
    from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
        DeliveryRequest, DeliveryRequestLine, DeliveryRequestOffer, DeliveryRequestOfferLine)
    own = list(db.session.execute(select(BookingInvoiceAllocation, InvoiceLine,
            OperationsBooking.operations_entry_id, OperationsBooking.item_id, OperationsBooking.booked_qty,
            DeliveryRequestLine.item_id, DeliveryRequestOfferLine.original_qty_consumed,
            OperationsBooking.status, DeliveryRequestOffer.requires_delivery_confirmation, DeliveryRequest.status)
        .join(InvoiceLine, InvoiceLine.id == BookingInvoiceAllocation.invoice_line_id)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .outerjoin(OperationsBooking, OperationsBooking.id == BookingInvoiceAllocation.booking_id)
        .outerjoin(DeliveryRequestOfferLine, DeliveryRequestOfferLine.id == BookingInvoiceAllocation.delivery_request_offer_line_id)
        .outerjoin(DeliveryRequestLine, DeliveryRequestLine.id == DeliveryRequestOfferLine.delivery_request_line_id)
        .outerjoin(DeliveryRequestOffer, DeliveryRequestOffer.id == DeliveryRequestOfferLine.offer_id)
        .outerjoin(DeliveryRequest, DeliveryRequest.id == DeliveryRequestOffer.delivery_request_id)
        .where(InvoiceLine.invoice_id == invoice.id, booking_allocation_source_validity())
        .order_by(BookingInvoiceAllocation.id)))
    if not own:
        return {'extensions': [], 'changes': []}
    revised, targets = {}, {}
    for entry in prepared:
        old = entry['existing'] or entry['replaces']
        if old is None or entry.get('replaced'):
            continue
        same_source = (not entry['direct'] and old.operations_order_line_id == entry['source'].id
            and old.item_id == entry['source'].item_id) or (
            entry['direct'] and old.operations_order_line_id is None and old.item_id == entry['source'].id)
        revised[old.id] = int(entry['qty']) if same_source else 0
        targets[old.id] = entry['key']
    bookings = {row[0].booking_id for row in own if row[0].booking_id is not None}
    offers = {row[0].delivery_request_offer_line_id for row in own if row[0].delivery_request_offer_line_id is not None}
    projected = booking_invoice_allocation_subquery('amend_other_booking_coverage', booking_ids=bookings, offer_line_ids=offers)
    other, current = defaultdict(int), {}
    for connection_id, bid, oid, qty, invoice_id in db.session.execute(select(projected.c.id, projected.c.booking_id,
            projected.c.delivery_request_offer_line_id, projected.c.effective_qty, InvoiceLine.invoice_id)
            .join(InvoiceLine, InvoiceLine.id == projected.c.invoice_line_id)):
        if invoice_id == invoice.id:
            current[int(connection_id)] = int(qty)
        else:
            other[('booking', bid) if bid is not None else ('offer', oid)] += int(qty)
    previous, desired, capacity = defaultdict(int), defaultdict(int), {}
    planned, keys, line_used, pending = {}, {}, defaultdict(int), {}
    for allocation, line, po_line_id, item_id, booked_qty, private_item_id, private_qty, status, confirmation, request_status in own:
        if allocation.booking_id is not None:
            if line.operations_order_line_id != po_line_id or line.item_id != item_id:
                continue
            key = ('booking', allocation.booking_id); capacity[key] = int(booked_qty)
        else:
            if line.operations_order_line_id is not None or line.item_id != private_item_id:
                continue
            key = ('offer', allocation.delivery_request_offer_line_id); capacity[key] = int(private_qty)
        quantity = min(int(allocation.quantity), max(0, revised.get(line.id, 0) - previous[line.id]))
        planned[allocation.id] = quantity; keys[allocation.id] = key
        pending[allocation.id] = status == 'AWAITING_DELIVERY' if allocation.booking_id is not None else bool(confirmation and request_status == 'ACCEPTED')
        desired[key] += quantity; line_used[line.id] += quantity
        previous[line.id] += int(allocation.quantity)
    for key, quantity in desired.items():
        if quantity > max(0, capacity[key] - other[key]):
            raise InvoiceValidationError('This amendment would reuse booked quantity already connected to another invoice. Correct the applicable invoice connection before restoring that booking coverage.')
    # Extend only an already explicit source. Extra financial quantity beyond
    # those booked requirements stays independent; unrelated bookings and
    # their physical reservations are never selected or changed here.
    extensions = []
    for allocation, line, *_ in own:
        if not pending.get(allocation.id) or not revised.get(line.id):
            continue
        key = keys[allocation.id]
        extra = min(max(0, revised[line.id] - line_used[line.id]), max(0, capacity[key] - other[key] - desired[key]))
        if not extra:
            continue
        planned[allocation.id] += extra; desired[key] += extra; line_used[line.id] += extra
        extensions.append({'target_key': targets[line.id], 'booking_id': str(allocation.booking_id) if allocation.booking_id else None,
            'delivery_request_offer_line_id': str(allocation.delivery_request_offer_line_id) if allocation.delivery_request_offer_line_id else None,
            'previous_connection_id': str(allocation.id), 'previous_quantity': str(allocation.quantity),
            'quantity': str(int(allocation.quantity) + extra)})
    changes = [{'connection_id': str(allocation.id), 'invoice_line_id': str(line.id),
        'target_key': targets.get(line.id), 'previous_qty': str(current.get(allocation.id, 0)),
        'revised_qty': str(planned.get(allocation.id, 0))} for allocation, line, *_ in own]
    return {'extensions': extensions, 'changes': changes}


def apply_booking_amendment(user, invoice, plan, line_id_map, reason):
    """Revise explicit booked coverage with the same audited correction ledger."""
    from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
    from .models import BookingInvoiceAllocation, DeliveryConnectionCorrection
    extensions = (plan or {}).get('extensions') or []
    if not extensions:
        return None
    correction = DeliveryConnectionCorrection(correction_ref=next_serial_reference('DCC'), scope_kind='INVOICE',
        invoice_id=invoice.id, reason=reason, actor_id=user.id, actor_name=user.username,
        previous_values={'booking_connections': []}, new_values={'booking_connections': []})
    db.session.add(correction); db.session.flush()
    before, after = [], []
    for change in extensions:
        line_id = line_id_map.get(change['target_key'])
        if not line_id:
            raise InvoiceValidationError('The revised booked invoice line could not be resolved.')
        booking_id = int(change['booking_id']) if change['booking_id'] else None
        offer_id = int(change['delivery_request_offer_line_id']) if change['delivery_request_offer_line_id'] else None
        source = BookingInvoiceAllocation.booking_id == booking_id if booking_id else BookingInvoiceAllocation.delivery_request_offer_line_id == offer_id
        old = db.session.scalar(select(BookingInvoiceAllocation).where(source,
            BookingInvoiceAllocation.invoice_line_id == line_id, BookingInvoiceAllocation.revoked_correction_id.is_(None)).with_for_update())
        if old is None or int(old.quantity) != int(change['previous_quantity']):
            raise InvoiceValidationError('The booked invoice connection changed. Review the amendment again.')
        before.append({'connection_id': str(old.id), 'connection_ref': old.allocation_ref, 'invoice_line_id': str(line_id), 'quantity': str(old.quantity)})
        old.revoked_correction_id = correction.id; db.session.flush()
        row = BookingInvoiceAllocation(allocation_ref=next_serial_reference('BIA'), booking_id=booking_id,
            delivery_request_offer_line_id=offer_id, invoice_line_id=line_id, quantity=int(change['quantity']), created_by=user.id)
        db.session.add(row); db.session.flush()
        after.append({'connection_id': str(row.id), 'connection_ref': row.allocation_ref, 'invoice_line_id': str(line_id),
            'booking_id': str(booking_id) if booking_id else None, 'delivery_request_offer_line_id': str(offer_id) if offer_id else None,
            'quantity': str(row.quantity)})
    correction.previous_values = {'booking_connections': before}
    correction.new_values = {'booking_connections': after}
    return {'correction_id': str(correction.id), 'correction_ref': correction.correction_ref, 'connections': after}


def _invoice_target(user, raw, proposed=None, *, validate_delivery=True):
    from .services import _source_delivery_details, _validate_source_destination
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    if raw.get('target_key'):
        key = str(raw['target_key'])
        if proposed is None or key not in proposed:
            raise InvoiceValidationError('Choose a proposed invoice line from this amendment.')
        line = proposed[key]
        from SIERRA_HEALTHCARE.app.modules.items.models import Item
        item=db.session.get(Item,int(line['item_id']))
        invoice=db.session.get(Invoice,int(line['invoice_id']))
        ops=db.session.get(OperationsOrderLine,int(line['operations_order_line_id'])) if line.get('operations_order_line_id') else None
        destination=line.get('destination') or (ops.delivery_location if ops else None)
        return {'key': key, 'target_key': key, 'invoice_line_id': line.get('invoice_line_id'),
            'invoice_id': line['invoice_id'], 'item_id': int(line['item_id']),
            'invoice_number':invoice.invoice_number,'item_name':item.item_name,'item_code':item.item_code,
            'line_ref':ops.line_number if ops else key,'po_number':ops.order.external_po_number if ops else None,
            'operations_order_id': line.get('operations_order_id'), 'operations_order_line_id': line.get('operations_order_line_id'),
            'qty': int(line['qty']), 'customer_key': _norm(line.get('customer_name')), 'customer_name': line.get('customer_name'),
            'city': line.get('city') or '', 'destination': destination or line.get('customer_name') or '',
            'destination_explicit': bool(destination), '_proposed': True}
    identity = integer(raw.get('invoice_line_id'), 'Invoice line ID')
    line = db.session.get(InvoiceLine, identity)
    if line is None:
        raise InvoiceValidationError('The selected invoice line does not exist.')
    invoice, unused = _load_invoice(user, line.invoice_id, active=True)
    if line.effective_qty <= 0:
        raise InvoiceValidationError('A cancelled or removed invoice line cannot receive a new delivery connection.')
    if proposed is not None and any(int(row['invoice_id']) == invoice.id for row in proposed.values()):
        selected = next((row for row in proposed.values() if row.get('invoice_line_id') == line.id), None)
        if selected is None:
            raise InvoiceValidationError('This invoice line is removed by the amendment. Select its proposed replacement line.')
        return _invoice_target(user, {'target_key': selected['key']}, proposed, validate_delivery=validate_delivery)
    details = _source_delivery_details('INVOICE', invoice, line)
    if validate_delivery:
        _validate_source_destination('INVOICE', invoice, details)
    return {'key': 'I:' + str(identity), 'invoice_line_id': identity, 'invoice_id': invoice.id, 'item_id': int(line.item_id),
        'invoice_number':invoice.invoice_number,'item_name':line.item.item_name,'item_code':line.item.item_code,
        'line_ref':line.line_ref,'po_number':line.operations_line.order.external_po_number if line.operations_line else None,
        'operations_order_id': line.operations_order_id, 'operations_order_line_id': line.operations_order_line_id,
        'qty': int(line.effective_qty), **details, '_line': line, '_invoice': invoice, '_proposed': False}


def validate_targets(method, sources, targets, *, customer_key=None,
        enforce_po_authority=None, po_excluded_connections=(), po_additional_groups=()):
    """Shared business matching for new DN connections and every correction.

    Each source carries a selected physical assignment, actual Item ID and any
    independently established PO-line anchor. Replacement never compares physical
    and financial quantities or product IDs.
    """
    if method not in ('ORIGINAL', 'REPLACEMENT'):
        raise InvoiceValidationError('Choose Original or Replacement reconciliation.')
    for source in sources:
        recorded_method=source.get('method')
        if recorded_method=='REPLACEMENT' and method!='REPLACEMENT':
            raise InvoiceValidationError('A recorded Replacement delivery retains Replacement reconciliation, even when its products match invoice items.')
        if recorded_method=='ORIGINAL' and method=='REPLACEMENT' and (
            not source.get('delivery_note_id') or source.get('_anchor_independent') or source.get('_anchor_options')):
            raise InvoiceValidationError('A recorded Original delivery with an invoice or independently established PO source must retain its Original item and quantity requirements.')
    # A real DN source carries descriptive destination information only. This
    # predicate is derived from persisted physical ownership, never client flags.
    note_reconciliation = bool(sources) and all(source.get('delivery_note_id') for source in sources)
    if not note_reconciliation:
        customers = {_norm(source.get('customer_key')) for source in sources if _norm(source.get('customer_key'))}
        if customer_key:
            customers.add(_norm(customer_key))
        if len(customers) != 1:
            raise InvoiceValidationError('Select deliveries belonging to the same actual customer / facility.')
        expected = next(iter(customers))
        for target in targets:
            if not target.get('customer_key') or _norm(target['customer_key']) != expected:
                raise InvoiceValidationError('The invoice customer / facility does not match the actual source document.')
            if target.get('destination_explicit') and any(_norm(source.get('destination')) != _norm(target.get('destination')) for source in sources):
                raise InvoiceValidationError('The invoice destination differs from the actual recorded delivery destination.')
    if method == 'REPLACEMENT':
        return
    by_pair = defaultdict(int)
    by_item = defaultdict(int)
    anchor_budgets={}
    for source in sources:
        for line_id,budget in source.get('_anchor_options',[]):
            anchor_key=(str(source.get('transfer_id')),int(line_id))
            anchor_budgets[anchor_key]=max(anchor_budgets.get(anchor_key,0),int(budget))
    for target in targets:
        by_pair[(int(target['item_id']), target.get('operations_order_line_id'))] += int(target['covered_qty'])
    for source in sources:
        item = int(source['item_id'])
        quantity = int(source['assigned_qty'])
        anchor = source.get('_anchor') or (int(source['anchor_operations_line_id']) if source.get('anchor_operations_line_id') else None)
        if anchor:
            key = (item, anchor)
            if by_pair[key] < quantity:
                raise InvoiceValidationError('Original delivery must retain its actual Item ID and authoritative booking / Delivery Note PO Line, with sufficient invoice quantity.')
            by_pair[key] -= quantity
        elif source.get('_anchor_options'):
            remaining=quantity
            for line_id,budget in source['_anchor_options']:
                key=(item,int(line_id));anchor_key=(str(source.get('transfer_id')),int(line_id))
                use=min(remaining,anchor_budgets[anchor_key],by_pair[key])
                by_pair[key]-=use;remaining-=use;anchor_budgets[anchor_key]-=use
            if remaining:
                raise InvoiceValidationError('Original delivery must retain its actual independently recorded booking PO Lines; unrelated lines cannot replace that source relationship.')
        else:
            by_item[item] += quantity
    remaining = defaultdict(int)
    for (item, line_id), quantity in by_pair.items():
        remaining[item] += quantity
    if {key: value for key, value in by_item.items() if value} != {key: value for key, value in remaining.items() if value}:
        raise InvoiceValidationError('Original delivery requires matching actual Item IDs and exact net original coverage; a partial invoice may remain pending above that delivered quantity.')
    if enforce_po_authority is None:
        enforce_po_authority = any(row.get('invoice_line_id') or row.get('target_key') for row in targets)
    if enforce_po_authority and note_reconciliation:
        from .po_authority import validate
        validate(sources, targets, excluded_connections=po_excluded_connections,
            additional_groups=po_additional_groups)


def _prepare(user, scope, identity, payload, *, proposed=None, lock=False, amendment=False):
    state = (_lock_scope(user, scope, identity,
        [row.get('operations_order_line_id') for row in (proposed or {}).values()], payload) if lock else _load_state(user, scope, identity))
    before = _state_public(state)
    if payload.get('expected_version') and str(payload['expected_version'])!=before['version']:
        raise InvoiceValidationError('These delivery connections changed in another session. Review their current values before confirming.')
    changes = _rows(payload.get('groups', []), 'Connection changes', empty=amendment)
    known = {group['connection_key']: group for group in state['groups']}
    changed_keys = set()
    # Every replaced group is released together, including groups occurring
    # later in this request. New groups then share one simulated PO budget.
    replacing_keys = {row.get('connection_key') for row in changes if isinstance(row.get('connection_key'), str)}
    prepared = []
    targets_seen = {}
    for index, raw in enumerate(changes):
        key = raw.get('connection_key')
        if key is not None and (not isinstance(key, str) or key not in state['selected_keys'] or key in changed_keys):
            raise InvoiceValidationError('A connection must belong to this source document and appear once in the correction.')
        old = known.get(key)
        if key:
            changed_keys.add(key)
        method = str(raw.get('method') or (old['method'] if old else '')).upper()
        if old and old['fixed_method'] and method != old['method']:
            raise InvoiceValidationError('Keep the stored Original or Replacement fulfillment method for this connection.')
        source_input = _rows(raw.get('sources', []), 'Reconciliation physical assignments', empty=True)
        target_input = _rows(raw.get('targets', []), 'Invoice coverage assignments', empty=True)
        if bool(source_input) != bool(target_input):
            raise InvoiceValidationError('Assign both physical sources and invoice coverage, or disconnect the complete connection.')
        if not old and not source_input:
            raise InvoiceValidationError('A new connection requires actual delivered sources and an invoice.')
        sources = []
        source_ids = set()
        for entry in source_input:
            source_id = _physical_id(entry.get('delivery_physical_id'))
            quantity = integer(entry.get('physical_qty'), 'Assigned physical quantity', allow_zero=True)
            if not quantity:
                continue
            if source_id in source_ids or source_id not in state['physical']:
                raise InvoiceValidationError('A physical source must belong to the displayed document and appear once per group.')
            source_ids.add(source_id)
            source = state['physical'][source_id]
            eligible = ((scope == 'TRANSFER_OUT' and source['transfer_id'] == str(identity)) or
                (scope == 'DELIVERY_NOTE' and source['delivery_note_id'] == str(identity)) or
                (old and source_id in {_physical_id(row['delivery_physical_id']) for row in old['sources']}))
            if not eligible:
                raise InvoiceValidationError('This physical pool is not part of the selected source document or existing connection.')
            if old and old['_kind'] in ('DIRECT','LEGACY') and source_id not in {_physical_id(row['delivery_physical_id']) for row in old['sources']}:
                raise InvoiceValidationError('A direct delivery correction must retain its actual physical source pool.')
            sources.append({**source, 'assigned_qty': str(quantity), '_qty': quantity, '_rank': 10**30 + index})
        target_rows = []
        target_keys = set()
        for entry in target_input:
            target = _invoice_target(user, entry, proposed, validate_delivery=not (sources and all(row.get('delivery_note_id') for row in sources)))
            quantity = integer(entry.get('covered_qty'), 'Invoice coverage quantity', allow_zero=method == 'REPLACEMENT')
            if target['key'] in target_keys:
                raise InvoiceValidationError('Combine duplicate invoice lines in a connection group.')
            target_keys.add(target['key'])
            target['covered_qty'] = quantity
            target_rows.append(target)
            targets_seen[target['key']] = target
        if source_input and (not sources or not target_rows):
            raise InvoiceValidationError('A connected group requires actual positive physical assignments and eligible invoice lines.')
        if sources:
            validate_targets(method, sources, target_rows,
                po_excluded_connections=replacing_keys, po_additional_groups=prepared)
        prepared.append({'connection_key': key, 'method': method, 'sources': sources, 'targets': target_rows,
            '_old': old, '_new_key': 'N:' + str(index), '_kind': 'RECONCILED'})
    # Actual physical pools may be assigned once. An existing group's own
    # reservation is released in this calculation, without posting a stock return.
    untouched = [group for group in state['groups'] if group['connection_key'] not in changed_keys]
    other = defaultdict(int)
    for group in untouched:
        for source in group['sources']:
            other[_physical_id(source['delivery_physical_id'])] += source['_qty']
    requested = defaultdict(int)
    for group in prepared:
        for source in group['sources']:
            identity_ = _physical_id(source['delivery_physical_id'])
            requested[identity_] += source['_qty']
    for physical_id, amount in requested.items():
        available = max(0, int(state['physical'][physical_id]['net_qty']) - other[physical_id])
        if amount > available:
            raise InvoiceValidationError('The physical source no longer has enough unassigned net quantity after existing connections and Transfer Returns.')
    # Direct sources retain their net original coverage, or a valid DN source.
    for old in (group for group in state['groups'] if group['connection_key'] in changed_keys and group['_kind'] == 'DIRECT'):
        for source in old['sources']:
            physical_id = _physical_id(source['delivery_physical_id'])
            physical = state['physical'][physical_id]
            if physical['delivery_note_id']:
                continue
            net = int(physical['net_qty'])
            if net and requested[physical_id] < net:
                raise InvoiceValidationError('This customer delivery has no Delivery Note source. Replace its invoice connection for every net delivered physical quantity in the same correction.')
    # Every active direct-origin pool remains documented after later revisions.
    for physical_id, source in state['physical'].items():
        if source['delivery_note_id'] or int(source['net_qty']) == 0 or source.get('_legacy_exempt'):
            continue
        was_documented = any(any(_physical_id(row['delivery_physical_id']) == physical_id for row in group['sources']) for group in state['groups'])
        if was_documented and other[physical_id] + requested[physical_id] < int(source['net_qty']):
            raise InvoiceValidationError('A customer Transfer Out must retain a valid Invoice or Delivery Note source; replace its only invoice in this transaction.')
    # Recompute original coverage in its actual allocation order after removals.
    simulation = list(untouched)
    for group in prepared:
        if not group['sources']:
            continue
        simulation.append({**group, 'connection_key': group['_new_key'],
            'targets': [{**target, 'item_id': str(target['item_id']), 'effective_covered_qty': str(target['covered_qty'])} for target in group['targets']]})
    unused_quantities, final_coverage, unused_free = _quantities(simulation, state['physical'])
    from .queries import invoice_coverage_by_line_ids
    existing_line_ids = {int(row['invoice_line_id']) for group in state['groups'] for row in group['targets']}
    existing_line_ids.update(int(target['invoice_line_id']) for target in targets_seen.values() if target.get('invoice_line_id'))
    if proposed is not None:
        existing_line_ids.update(int(row['invoice_line_id']) for row in proposed.values() if row.get('invoice_line_id'))
    global_current = invoice_coverage_by_line_ids(existing_line_ids)
    local_current = defaultdict(int)
    for group in state['groups']:
        for index, target in enumerate(group['targets']):
            local_current[int(target['invoice_line_id'])] += state['coverages'][group['connection_key']][index]
    final = defaultdict(int)
    for line_id in existing_line_ids:
        final['I:' + str(line_id)] = max(0, global_current.get(line_id, 0) - local_current[line_id])
    proposed_by_id = {int(row['invoice_line_id']): row for row in (proposed or {}).values() if row.get('invoice_line_id')}
    for group in simulation:
        for index, target in enumerate(group['targets']):
            coverage = final_coverage[group['connection_key']][index]
            key = target.get('key') or 'I:' + str(target['invoice_line_id'])
            if target.get('invoice_line_id') and int(target['invoice_line_id']) in proposed_by_id:
                key = proposed_by_id[int(target['invoice_line_id'])]['key']
            final[key] += coverage
    if proposed is not None:
        for line_id, row in proposed_by_id.items():
            final[row['key']] += final.pop('I:' + str(line_id), 0)
        for group in untouched:
            if group['method'] != 'ORIGINAL':
                continue
            changed_targets = []
            for index, target in enumerate(group['targets']):
                line_id = int(target['invoice_line_id'])
                if int(target['invoice_id']) != identity:
                    changed_targets.append({**_invoice_target(user, {'invoice_line_id': line_id}, validate_delivery=not all(row.get('delivery_note_id') for row in group['sources'])), 'covered_qty': final_coverage[group['connection_key']][index]})
                elif line_id in proposed_by_id:
                    changed_targets.append({**_invoice_target(user, {'target_key': proposed_by_id[line_id]['key']}, proposed), 'covered_qty': final_coverage[group['connection_key']][index]})
                elif final_coverage[group['connection_key']][index]:
                    raise InvoiceValidationError('An Original delivery would become unmatched. Keep the original item and net quantity, or include its explicit eligible connection correction.')
            if changed_targets:
                effective_sources = [{**source, 'assigned_qty': str(state['quantities'].get(group['connection_key'], {}).get(_physical_id(source['delivery_physical_id']), 0))} for source in group['sources']]
                validate_targets(group['method'], effective_sources, changed_targets,
                    po_excluded_connections=changed_keys | {group['connection_key']},
                    po_additional_groups=prepared)
        current_lines = list(db.session.scalars(select(InvoiceLine).where(InvoiceLine.invoice_id == identity)))
        for line in current_lines:
            if line.id not in proposed_by_id and final.get('I:' + str(line.id), 0):
                raise InvoiceValidationError('This amendment changes a connected invoice line. Include an explicit reconciliation correction assigning its coverage to the revised invoice lines.')
            if line.id not in proposed_by_id and any(
                any(int(target['invoice_line_id'])==line.id for target in group['targets']) and
                any(state['quantities'].get(group['connection_key'],{}).get(_physical_id(source['delivery_physical_id']),0)>0 for source in group['sources'])
                for group in untouched if group['method']=='REPLACEMENT'):
                raise InvoiceValidationError('This removed invoice line still documents a physical delivery, including an additional Replacement shipment with zero financial coverage. Explicitly reassign its connection to an eligible revised invoice line.')
        for row in proposed.values():
            if final.get(row['key'], 0) > int(row['qty']):
                raise InvoiceValidationError('The revised invoice quantity is below its actual net Original delivery or explicitly recorded Replacement coverage. Correct the applicable connection before confirming.')
    for key, quantity in final.items():
        if not key.startswith('I:'):
            continue
        line = db.session.get(InvoiceLine, int(key[2:]))
        if quantity > int(line.effective_qty):
            raise InvoiceValidationError('The proposed connection coverage exceeds the selected invoice line’s outstanding financial quantity.')
    after_groups = [{'connection_key': group['connection_key'], 'method': group['method'],
        'sources': [{'delivery_physical_id': row['delivery_physical_id'], 'physical_qty': row['assigned_qty'], 'transfer_ref': row['transfer_ref'],
            'item_id': row['item_id'], 'item_name': row['item_name'], 'delivery_note_id': row['delivery_note_id'],
            'remaining_unassigned_qty': str(max(0, int(state['physical'][_physical_id(row['delivery_physical_id'])]['net_qty']) - other[_physical_id(row['delivery_physical_id'])] - requested[_physical_id(row['delivery_physical_id'])]))} for row in group['sources']],
        'targets': [{**{key: (str(value) if key.endswith('_id') and value is not None else value) for key, value in row.items()
            if key in ('key', 'target_key', 'invoice_line_id', 'invoice_id', 'invoice_number','item_id','item_name','item_code','line_ref','po_number', 'operations_order_id', 'operations_order_line_id', 'covered_qty', 'qty', 'customer_name')},
            'remaining_coverage_qty': str(max(0, int(row['qty']) - final.get(row['key'], 0)))} for row in group['targets']]} for group in prepared]
    review = {'scope': scope, 'scope_id': str(identity), 'source_version': before['version'],
        'before': [group for group in before['groups'] if group['connection_key'] in changed_keys], 'after': after_groups,
        'reason': payload.get('reason') or '', 'physical_movements_unchanged': True}
    return {'state': state, 'groups': prepared, 'changed_keys': changed_keys, 'review': review, 'proposed': proposed,
        'affected_invoice_ids': sorted(state['invoices'] | {int(row['invoice_id']) for row in targets_seen.values()}),
        'affected_note_ids': sorted(state['notes']), 'affected_transfer_ids': sorted(state['transfers'])}


def validate_invoice_amendment(user, invoice, current_lines, proposed_lines, correction_payload=None, lock=False):
    proposed = {}
    for row in proposed_lines:
        key = str(row['key'])
        if key in proposed:
            raise InvoiceValidationError('Proposed invoice line identities must be unique.')
        proposed[key] = {**row, 'key': key, 'invoice_id': invoice.id}
    payload = correction_payload if isinstance(correction_payload, dict) else {'groups': []}
    return _prepare(user, 'INVOICE', invoice.id, payload, proposed=proposed, lock=lock, amendment=True)


def amendment_plan_review(plan):
    return plan['review']


def preview(user, payload):
    from SIERRA_HEALTHCARE.app.modules.invoices.manual import review_token
    scope, identity = _scope(payload.get('scope'), payload.get('scope_id'))
    value = {**payload, 'reason': _reason(payload.get('reason'))}
    plan = _prepare(user, scope, identity, value)
    return {'review': plan['review'], 'review_token': review_token(user, 'delivery-connection-correction', plan['review'])}


def _apply(user, plan, line_id_map, reason, *, amendment_invoice_id=None):
    from SIERRA_HEALTHCARE.app.core.references import next_serial_reference
    from .services import _touch_notes, _record_financial_commitment_releases
    if not plan['groups']:
        return {'correction_id': None, 'affected_invoice_ids': [], 'affected_note_ids': [], 'affected_transfer_ids': []}
    state = plan['state']
    correction = DeliveryConnectionCorrection(correction_ref=next_serial_reference('DCC'), scope_kind=state['scope'],
        invoice_id=state['scope_id'] if state['scope'] == 'INVOICE' else None,
        transfer_out_id=state['scope_id'] if state['scope'] == 'TRANSFER_OUT' else None,
        delivery_note_id=state['scope_id'] if state['scope'] == 'DELIVERY_NOTE' else None,
        reason=reason, actor_id=user.id, actor_name=user.username, previous_values=plan['review']['before'], new_values=plan['review']['after'])
    db.session.add(correction)
    db.session.flush()
    created = []
    legacy_map={}
    for group in plan['groups']:
        old = group['_old']
        if old:
            if old['_kind'] == 'DIRECT':
                for row in old['_rows']:
                    row.revoked_correction_id = correction.id
            elif old['_kind']=='RECONCILED':
                old['_reconciliation'].revoked_correction_id = correction.id
            elif old['_kind']=='LEGACY':
                transfer=old['_transfer']
                if db.session.scalar(select(DeliveryShipment.id).where(DeliveryShipment.transfer_out_id==transfer.id).limit(1)) is not None:
                    raise InvoiceValidationError('The legacy Transfer Out connection changed. Review its current connection before confirming.')
                arrangement=DeliveryArrangement(arrangement_ref=next_serial_reference('DRA'),method=old['method'],
                    customer_key=old['sources'][0]['customer_key'],reason=reason,authorized_by=user.id)
                db.session.add(arrangement);db.session.flush()
                bookings=list(db.session.scalars(select(OperationsBooking).where(OperationsBooking.transfer_out_id==transfer.id)))
                shipment=DeliveryShipment(shipment_ref=next_serial_reference('DLS'),transfer_out_id=transfer.id,arrangement_id=arrangement.id,
                    operations_booking_id=bookings[0].id if len(bookings)==1 else None,delivery_request_id=transfer.delivery_request_id,
                    remarks=reason,created_by=user.id)
                db.session.add(shipment);db.session.flush()
                for source in old['sources']:
                    line=source['_legacy_transfer_line']
                    physical=DeliveryPhysical(physical_ref=next_serial_reference('DPH'),shipment_id=shipment.id,
                        transfer_out_line_id=line.id,physical_qty=int(line.quantity))
                    db.session.add(physical);db.session.flush();legacy_map[_physical_id(source['delivery_physical_id'])]=physical.id
    # Retire and normalize all touched associations before adding replacements,
    # so an explicit disconnect/reassign is independent of form row order.
    for group in plan['groups']:
        if not group['sources']:
            continue
        reconciliation = DeliveryReconciliation(reconciliation_ref=next_serial_reference('DNR'), method=group['method'],
            reason=reason, created_by=user.id, created_correction_id=correction.id)
        db.session.add(reconciliation)
        db.session.flush()
        for source in group['sources']:
            db.session.add(DeliveryReconciliationPhysical(physical_ref=next_serial_reference('DRP'), reconciliation_id=reconciliation.id,
                delivery_physical_id=legacy_map.get(_physical_id(source['delivery_physical_id']),_physical_id(source['delivery_physical_id'])), physical_qty=int(source['assigned_qty'])))
        financial_targets = []
        for target in group['targets']:
            identity = line_id_map.get(target.get('target_key') or target['key']) if target.get('_proposed') else target['invoice_line_id']
            if not identity:
                raise InvoiceValidationError('The revised invoice line identity could not be resolved. No connection was changed.')
            line = db.session.get(InvoiceLine, int(identity))
            db.session.add(DeliveryReconciliationCoverage(coverage_ref=next_serial_reference('DRI'), reconciliation_id=reconciliation.id,
                invoice_line_id=line.id, covered_qty=int(target['covered_qty'])))
            financial_targets.append({'invoice_line_id': line.id, 'operations_line_id': line.operations_order_line_id,
                'qty': int(target['covered_qty']), 'note_id': None})
        db.session.flush()
        note_ids = {int(row['delivery_note_id']) for row in group['sources'] if row['delivery_note_id']}
        if note_ids:
            _record_financial_commitment_releases(reconciliation, {'notes': note_ids, 'targets': financial_targets})
        created.append({'id': str(reconciliation.id), 'reference': reconciliation.reconciliation_ref})
    db.session.flush()
    result = {'correction_id': str(correction.id), 'reference': correction.correction_ref, 'connections': created,
        'affected_invoice_ids': [str(value) for value in plan['affected_invoice_ids']],
        'affected_note_ids': [str(value) for value in plan['affected_note_ids']],
        'affected_transfer_ids': [str(value) for value in plan['affected_transfer_ids']],
        'message': 'Invoice connections updated. Physical inventory movements are unchanged.'}
    for identity in plan['affected_invoice_ids']:
        invoice = db.session.get(Invoice, identity)
        from .queries import invoice_reconciliation_evidence
        record_history(invoice, user, 'DELIVERY_CONNECTION_CORRECTED',
            {'connections': invoice_reconciliation_evidence(correction.previous_values,identity)},
            {'correction_id': str(correction.id), 'connections': invoice_reconciliation_evidence(correction.new_values,identity)}, reason)
        if identity != amendment_invoice_id:
            invoice.workflow_version += 1
            invoice.updated_by_user_id = user.id
            invoice.updated_at = utcnow()
    _touch_notes(user, plan['affected_note_ids'], 'INVOICE_CONNECTION_CORRECTED', before=correction.previous_values,
        after={'correction_id': str(correction.id), 'connections': correction.new_values}, reason=reason)
    add_audit_event(module='customer_delivery', action='invoice_connection_corrected',
        summary=f'{correction.correction_ref}: invoice reconciliation corrected.', entity_type='delivery_connection_correction',
        entity_id=correction.id, reference=correction.correction_ref, actor_id=user.id,
        metadata={'scope': state['scope'], 'source_id': state['scope_id'], 'reason': reason,
            'before': correction.previous_values, 'after': correction.new_values})
    db.session.flush()
    return result


def apply_invoice_amendment_reconciliation(user, plan, line_id_map, reason):
    return _apply(user, plan, line_id_map, _reason(reason), amendment_invoice_id=plan['state']['scope_id'])


def confirm(user, payload, *, capture_before=None):
    from SIERRA_HEALTHCARE.app.modules.invoices.manual import validate_review_token
    scope, identity = _scope(payload.get('scope'), payload.get('scope_id'))
    _authorize_scope(user, scope, identity)
    action, replay = begin_action(user, 'delivery_connection_correction', payload)
    if replay:
        return {**dict(action.result), 'replayed': True}
    reason = _reason(payload.get('reason'))
    plan = _prepare(user, scope, identity, {**payload, 'reason': reason}, lock=True)
    validate_review_token(user, 'delivery-connection-correction', plan['review'], payload.get('review_token'))
    if capture_before is not None:
        capture_before(plan)
    result = _apply(user, plan, {}, reason)
    action.result = result
    db.session.flush()
    return result


def invoice_candidates(user, query='', page=1, per_page=10, *, source_item_ids=None, include_invoice_ids=()):
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _base_register
    authorize(user, 'invoices')
    page = max(1, integer(page, 'Page'))
    per_page = min(100, max(1, integer(per_page, 'Page size')))
    register = _base_register(user)
    statement = select(register).where(register.c.status == 'ACTIVE', register.c.total_qty > 0)
    query = str(query or '').strip()[:300]
    if query:
        from SIERRA_HEALTHCARE.app.modules.items.models import Item
        pattern = '%' + query + '%'
        item_invoices = select(InvoiceLine.invoice_id).join(Item, Item.id == InvoiceLine.item_id).where(
            InvoiceLine.effective_qty > 0, or_(Item.item_name.ilike(pattern), Item.item_code.ilike(pattern), Item.nupco_code.ilike(pattern)))
        statement = statement.where(or_(register.c.invoice_number.ilike(pattern), register.c.facility.ilike(pattern), register.c.po_number.ilike(pattern), register.c.id.in_(item_invoices)))
    if source_item_ids is not None:
        from .queries import invoice_coverage_subquery
        matching = select(InvoiceLine.id).where(InvoiceLine.item_id.in_(list(source_item_ids)), InvoiceLine.effective_qty > 0)
        delivered = invoice_coverage_subquery('dn_picker_coverage', line_ids=matching)
        eligible = select(InvoiceLine.invoice_id).outerjoin(delivered, delivered.c.invoice_line_id == InvoiceLine.id).where(
            InvoiceLine.item_id.in_(list(source_item_ids)), InvoiceLine.effective_qty > func.coalesce(delivered.c.covered_qty, 0))
        statement = statement.where(or_(register.c.id.in_(eligible), register.c.id.in_(list(include_invoice_ids))))
    total = int(db.session.scalar(select(func.count()).select_from(statement.subquery())) or 0)
    results = []
    for row in db.session.execute(statement.order_by(register.c.id.desc()).offset((page - 1) * per_page).limit(per_page)).mappings():
        count = int(row.get('transfer_count') or 0)
        reference = row.get('transfer_first_reference') or row.get('first_reference')
        refs = row.get('transfer_references') or []
        if not reference and refs:
            reference = refs[0]
        result = {'id': str(row['id']), 'invoice_number': row['invoice_number'], 'gr_status': row['gr_status'],
            'transfer_reference': (str(reference) + (f' (+{count-1})' if count > 1 else '')) if reference else 'Pending Transfer Out'}
        results.append(result)
    return {'results': results, 'pagination': {'page': page, 'per_page': per_page, 'total': total, 'pages': max(1, (total + per_page - 1) // per_page)}}


def invoice_lines(user, invoice_id, scope=None, scope_id=None, connection_key=None):
    from .queries import invoice_coverage_by_line_ids
    from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _load_invoice
    authorize(user, 'invoices')
    invoice, rows = _load_invoice(user, int(invoice_id), active=True)
    covered = invoice_coverage_by_line_ids(row.id for row in rows)
    credits=defaultdict(int)
    if scope and scope_id and connection_key:
        kind,identity=_scope(scope,scope_id)
        state=_load_state(user,kind,identity)
        group=next((group for group in state['groups'] if group['connection_key']==connection_key and connection_key in state['selected_keys']),None)
        if group is None:raise InvoiceValidationError('This connection is no longer active. Review its current assignments.')
        for target in group['targets']:
            if int(target['invoice_id'])==int(invoice_id):credits[int(target['invoice_line_id'])]+=int(target['effective_covered_qty'])
    result = []
    for row in rows:
        if row.effective_qty <= 0:
            continue
        order = db.session.get(OperationsOrder, row.operations_order_id) if row.operations_order_id else None
        result.append({'invoice_line_id': str(row.id), 'invoice_id': str(invoice.id), 'invoice_number': invoice.invoice_number,
            'operations_order_id': str(row.operations_order_id) if row.operations_order_id else None,
            'operations_line_id': str(row.operations_order_line_id) if row.operations_order_line_id else None,
            'po_number': order.external_po_number if order else None, 'line_ref': row.line_ref,
            'line_number':row.operations_line.line_number if row.operations_order_line_id else None, 'nupco_code':row.item.nupco_code,
            'item_id': str(row.item_id), 'item_name': row.item.item_name, 'item_code': row.item.item_code,
            'invoice_qty': str(row.effective_qty), 'covered_qty': str(covered.get(row.id, 0)),
            'connected_here_qty':str(credits[row.id]),
            'available_qty': str(max(0, row.effective_qty - covered.get(row.id, 0)+credits[row.id])), 'version': int(invoice.workflow_version)})
    return result
