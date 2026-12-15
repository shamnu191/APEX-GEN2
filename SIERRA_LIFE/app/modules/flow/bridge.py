"""Source identities and transactional integration for Sierra Life manufacturing.

No reference here points into another database. The canonical item FK represents
the existing signed procurement mirror, *not* authorization to manufacture. Only
a verified source identity is permitted to bind to a finished product.
"""
from collections import defaultdict
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import event, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import joinedload

from SIERRA_LIFE.app.core.audit import add_audit_event
from SIERRA_LIFE.app.core.timezone import utcnow, to_business_tz
from SIERRA_LIFE.app.extensions import db
from SIERRA_LIFE.app.independent import integration
from SIERRA_LIFE.app.independent.database import IsolatedSession
from SIERRA_LIFE.app.independent.models import IntercompanyMapping, LifeCustomerOrder
from SIERRA_LIFE.app.modules.items.models import Item
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine


class SourceLine(db.Model):
    __tablename__ = 'flow_source_line'
    __table_args__ = (db.UniqueConstraint('source_instance', 'source_line_id'),
        db.Index('ix_flow_source_product', 'source_instance', 'source_item_id', 'verified'))
    id = db.Column(db.BigInteger, db.Identity(), primary_key=True)
    po_id = db.Column(db.BigInteger, db.ForeignKey('purchase_orders.id'), nullable=False, index=True)
    po_line_id = db.Column(db.BigInteger, db.ForeignKey('purchase_order_lines.id'), nullable=False, unique=True)
    item_id = db.Column(db.BigInteger, db.ForeignKey('items.id'), nullable=False, index=True)
    source_instance = db.Column(db.String(36), nullable=False)
    source_item_id = db.Column(db.BigInteger, nullable=False)
    source_line_id = db.Column(db.BigInteger, nullable=False)
    item_code = db.Column(db.String(100), nullable=False)
    item_name = db.Column(db.String(300), nullable=False)
    uom = db.Column(db.String(64), nullable=False)
    verified = db.Column(db.Boolean, nullable=False, default=False)
    conflict = db.Column(db.Boolean, nullable=False, default=False)
    verified_at = db.Column(db.DateTime(timezone=True))


def managed(po_id):
    from .models import Work
    return db.session.scalar(select(Work.id).where(Work.po_id == po_id).limit(1)) is not None


def match_masters(conn, by_key, mappings, peer):
    """Resolve existing local masters in batches, never overwrite an APEX item.

    Missing item identities will use the existing unclassified procurement mirror.
    Supplier and category are matched solely by their canonical unique keys.
    """
    found = {}
    for name, field in [('suppliers', 'identity_key'), ('item_types', 'code'), ('items', 'item_code')]:
        wanted = {key: rec['fields'][field] for key, rec in by_key.items()
                  if key[0] == peer and key[1] == name and key not in mappings}
        if not wanted:
            continue
        table = db.metadata.tables[name]
        rows = dict(conn.execute(select(table.c[field], table.c.id).where(
            table.c[field].in_(set(wanted.values()))).order_by(table.c.id).with_for_update()).all())
        if not rows:
            continue
        for key, value in wanted.items():
            if value in rows:
                found[key] = int(rows[value])
    if found:
        entries = [dict(origin_instance=key[0], table_name=key[1], external_id=key[2], local_id=local)
                   for key, local in found.items() if key[1] != 'items']
        if entries:
            conn.execute(insert(IntercompanyMapping.__table__).on_conflict_do_nothing(), entries)
    return found


def snapshot(po_id, envelope, by_key, resolved):
    """Keep the authenticated original even while a line is blocked for setup."""
    peer = envelope['source_instance']
    origin = envelope['order']
    values = []
    for key, entry in by_key.items():
        if key[1] != 'purchase_order_lines':
            continue
        fields = entry['fields']
        if fields['purchase_order_id']['reference'] != ['purchase_orders', *origin]:
            raise ValueError('An order line belongs to another order.')
        kind, owner, remote = fields['item_id']['reference']
        if key[0] != peer or kind != 'items' or owner != peer:
            raise ValueError('Only a signed customer-owned item can be matched.')
        item_key = (peer, 'items', int(remote))
        info = by_key[item_key]['fields']
        unit = envelope.get('factory_uom', 'PCS')
        if unit == 'PER_ITEM':
            unit = info.get('factory_order_uom')
            if unit not in ('H87', 'XPK', 'XBX', 'XCT'):
                raise ValueError('The signed order is missing a valid item unit.')
        elif 'factory_order_uom' in info and info['factory_order_uom'] != ('H87' if unit == 'PCS' else unit):
            raise ValueError('The signed order and product units disagree.')
        if unit == 'H87':
            unit = 'PCS'
        values.append(dict(po_id=po_id, po_line_id=resolved[key], source_instance=peer,
            item_id=resolved[item_key], source_line_id=key[2], source_item_id=int(remote),
            item_code=info['item_code'], item_name=info['item_name'],
            uom=unit, verified=False, conflict=False))
    if not values:
        return
    # Existing local item IDs can never be silently rebound to a different origin.
    taken = dict(db.session.execute(select(IntercompanyMapping.local_id, IntercompanyMapping.external_id).where(
        IntercompanyMapping.table_name == 'items',
        IntercompanyMapping.local_id.in_({row['item_id'] for row in values}))).all())
    for row in values:
        row['conflict'] = taken.get(row['item_id'], row['source_item_id']) != row['source_item_id']
    table = SourceLine.__table__
    stmt = insert(table)
    fields = ('source_item_id', 'item_id', 'item_code', 'item_name', 'uom', 'conflict')
    unchanged = db.and_(*(table.c[k] == stmt.excluded[k] for k in fields))
    db.session.connection().execute(stmt.on_conflict_do_update(index_elements=['po_line_id'],
        set_={**{k: stmt.excluded[k] for k in fields}, 'verified':False, 'verified_at':None},
        where=~unchanged), values)


def source_lines(po_id):
    rows = {r.po_line_id:r for r in db.session.scalars(select(SourceLine).where(SourceLine.po_id == po_id))}
    if rows:
        return rows
    # Called explicitly by authorized initialization of a reviewed pre-upgrade PO.
    # Do not infer any remote identity from numeric equality or a display name.
    line_map, item_map = (IntercompanyMapping.__table__.alias(label) for label in ('mapped_lines', 'mapped_items'))
    historical = db.session.execute(select(PurchaseOrderLine.id, Item.id, Item.item_code, Item.item_name,
        line_map.c.external_id, item_map.c.external_id, line_map.c.origin_instance)
        .join(Item, Item.id == PurchaseOrderLine.item_id)
        .join(LifeCustomerOrder, LifeCustomerOrder.purchase_order_id == PurchaseOrderLine.purchase_order_id)
        .join(line_map, db.and_(line_map.c.table_name == 'purchase_order_lines',
            line_map.c.local_id == PurchaseOrderLine.id, line_map.c.origin_instance == LifeCustomerOrder.source_instance))
        .join(item_map, db.and_(item_map.c.table_name == 'items', item_map.c.local_id == Item.id,
            item_map.c.origin_instance == LifeCustomerOrder.source_instance))
        .where(PurchaseOrderLine.purchase_order_id == po_id))
    for line, item, code, name, ext_line, ext_item, instance in historical:
        rows[line] = SourceLine(po_id=po_id, po_line_id=line, item_id=item, source_instance=instance,
            source_line_id=ext_line, source_item_id=ext_item, item_code=code, item_name=name, uom='PCS')
        db.session.add(rows[line])
    db.session.flush()
    return rows


def verify(source, item_id):
    """Called only after exact item code/name, UOM and active product validation."""
    if source.item_id != item_id or source.conflict:
        raise ValueError('Item identity mismatch. Review the original customer item.')
    if source.verified:
        return
    source.verified = True
    source.verified_at = utcnow()
    db.session.info.setdefault('flow_verify', set()).add((source.source_instance, source.source_item_id, item_id))
    add_audit_event(module='factory',action='customer_product_verified', entity_type='item', entity_id=item_id,
        summary='Finished product matched to authenticated Healthcare item.', metadata={
            'source_instance': source.source_instance, 'customer_item': str(source.source_item_id),
            'customer_line': str(source.source_line_id), 'item':str(item_id), 'uom':source.uom})


def _save_verified(session):
    entries = session.info.pop('flow_verify', set())
    if not entries:
        return
    rows = [dict(origin_instance=source, table_name='items', external_id=remote, local_id=local)
            for source, remote, local in sorted(entries)]
    session.connection().execute(insert(IntercompanyMapping.__table__).on_conflict_do_nothing(), rows)
    actual = set(session.execute(select(IntercompanyMapping.origin_instance, IntercompanyMapping.external_id,
        IntercompanyMapping.local_id).where(IntercompanyMapping.table_name == 'items',
        IntercompanyMapping.local_id.in_({item for _,_,item in entries}))).all())
    if not entries <= actual:
        raise ValueError('An item identity changed during verification. Reopen the order and review.')


def sync_confirmation(po_id):
    """Write only effective approved deltas to the canonical supplier ledger."""
    from .models import Work, Schedule, Change
    from ..factory.lifecycle import ensure_factory_request, require_current_factory_review
    from ..factory.lifecycle_models import FactoryOrderAction
    from ..factory.accepted_response import (locked_response_state, persist_accepted_factory_response,
                                              validate_factory_candidates)
    from ..factory.synchronization import require_customer_identity
    db.session.flush()
    po = db.session.scalar(select(PurchaseOrder).where(PurchaseOrder.id == po_id).with_for_update())
    require_current_factory_review(po, accepted=False)
    state = locked_response_state(po)
    from .schedule_lines import ScheduleLine
    confirmed = list(db.session.scalars(select(Work).where(Work.po_id == po_id,
        (Work.confirmed > 0) | Work.status.in_(['CANCELLED','REJECTED']) |
        Work.id.in_(select(ScheduleLine.work_id).where(ScheduleLine.role=='REMAINDER')))))
    if not confirmed:
        return
    ids = [row.id for row in confirmed]
    schedules = defaultdict(list)
    for row in db.session.scalars(select(Schedule).where(Schedule.work_id.in_(ids),
            Schedule.status == 'APPROVED').order_by(Schedule.due_date, Schedule.id)):
        schedules[row.work_id].append(row)
    authors = {r.work_id:r.actor_id for r in db.session.scalars(select(Change).where(
        Change.work_id.in_(ids), Change.status == 'APPROVED').order_by(Change.id))}
    authors.update(dict(db.session.execute(select(Schedule.work_id,Change.actor_id).join(Change,
        Change.id==Schedule.change_id).where(Schedule.work_id.in_(ids),Schedule.status=='APPROVED')
        .order_by(Change.id)).all()))
    proposed = {}
    actor_id = None
    for row in confirmed:
        key = row.po_line_id
        if not state['quantities'].get(key):
            continue
        dates = schedules[row.id]
        if row.confirmed and (not dates or sum(x.qty for x in dates) != row.confirmed):
            raise ValueError('The approved production schedule does not reconcile to the confirmed quantity.')
        previous = state['by_line'].get(key)
        eta = dates[-1].due_date if dates else None
        notes = (', '.join(f'{s.qty} × {s.due_date.isoformat()}' for s in dates) or row.status.title())[:2000]
        if (previous and previous.response_recorded and int(previous.approved_qty) == row.confirmed
                and previous.eta == eta and previous.remarks == notes):
            continue
        actor_id = authors.get(row.id) or actor_id
        proposed[key] = dict(quantity=int(row.confirmed), eta=eta, remarks=notes,
            expected_ordered=state['quantities'][key], expected_confirmed=int(previous.approved_qty) if previous else 0,
            expected_responded=bool(previous and previous.response_recorded),
            expected_stamp=previous.updated_at if previous else None)
    if not proposed:
        return
    if not actor_id:
        actor_id = next(iter(authors.values()),None)
    if not actor_id:
        from flask import has_request_context
        from flask_login import current_user
        if has_request_context() and current_user.is_authenticated:
            actor_id = current_user.id
    if not actor_id:
        raise ValueError('An authorized production team actor is required.')
    require_customer_identity(po, proposed)
    validate_factory_candidates(po, state, proposed)
    key = 'flow-' + str(uuid4())
    digest = sha256(integration.canonical({str(k): [v['quantity'], str(v['eta']), v['remarks']]
                                             for k,v in proposed.items()})).hexdigest()
    review = ensure_factory_request(po, actor_id)
    if review.review_status != 'ACCEPTED':
        db.session.add(FactoryOrderAction(factory_order_request_id=review.id, document_version=po.issued_version,
            action='ACCEPT', previous_status=review.review_status, current_status='ACCEPTED', actor_id=actor_id,
            request_key=key, payload_sha256=digest, remarks='Order reviewed for independent line confirmations.'))
        review.review_status = 'ACCEPTED'
    review.updated_at, review.updated_by, review.requires_dispatch = utcnow(), actor_id, True
    persist_accepted_factory_response(po=po, actor_id=actor_id, proposed=proposed,
        request_key=key, payload_sha256=digest, remarks='Approved production schedule', state=state)
    publish(po_id)


SHIP_FIELDS = ('id','status','qty','destination','driver','carrier','vehicle','planned','eta',
    'dispatched','ref','reason','partial','received','good','discrepancy','batches','missing',
    'damage','disputed','rejected','resolution','delivered_at','warehouse_id')


def _snapshot(po_id):
    """Construct the customer projection by *allowlist*, scoped to a single PO."""
    from . import production, shipping
    from .models import Work, Schedule, Change
    works = list(db.session.scalars(select(Work).where(Work.po_id == po_id)
        .options(joinedload(Work.line), joinedload(Work.child), joinedload(Work.po_line))
        .order_by(Work.po_line_id)))
    if not works:
        return None
    customer = db.session.get(PurchaseOrder, po_id)
    source = source_lines(po_id)
    if not source:
        return None
    ids = [w.id for w in works]
    shipping_rows = shipping.progress(ids)
    from .delivery import projection as delivery_projection
    deliveries=delivery_projection(ids)
    from .customer_progress import details
    execution,schedule_details,batch_details,unknown_receipts=details(ids)
    eligible=[wid for wid,r in execution.items() if r['released']>r['ready']+r['dispatched']]
    deliverable=shipping.available_by_work(eligible)
    requested_date=customer.order_planned_etd
    changes={};approved_changes={}
    for c in db.session.scalars(select(Change).where(Change.work_id.in_(ids),
            Change.status.in_(('PENDING','APPROVED'))).order_by(Change.id)):
        (changes if c.status=='PENDING' else approved_changes)[c.work_id]=c
    schedules = defaultdict(list)
    for row in db.session.scalars(select(Schedule).where(Schedule.work_id.in_(ids),
            Schedule.status.in_(['PENDING','APPROVED'])).order_by(Schedule.due_date, Schedule.id)):
        metrics={k:str(v) for k,v in schedule_details[row.id].items()} if row.status=='APPROVED' else {}
        schedules[row.work_id].append(dict(id=str(row.id),qty=str(row.qty),date=row.due_date.isoformat(),status=row.status,
            remaining=str(max(0,row.qty-int(metrics.get('booked',0)))) if row.status=='APPROVED' else str(row.qty),
            received_known=row.work_id not in unknown_receipts,**metrics))
    # A revision retaining an unchanged booked date keeps the original Schedule
    # ID. The proposed row remains immutable history, never a replacement key.
    for rows in schedules.values():
        old={(s['date'],s['qty']):s['id'] for s in rows if s['status']=='APPROVED'}
        for s in rows:
            if s['status']=='PENDING':s['effective_id']=old.get((s['date'],s['qty']),s['id'])
    from .schedule_lines import projection as schedule_projection, acknowledgements
    schedule_state=schedule_projection(works,schedules,approved_changes=approved_changes)
    lines = []
    for row in works:
        src = source.get(row.po_line_id)
        if not src:
            from ..procurement.confirmation_rules import ConfirmationConflictError
            raise ConfirmationConflictError('The linked customer line has not been authenticated.')
        qty = execution[row.id]
        ship = shipping_rows[row.id]
        change = changes.get(row.id)
        offer = None
        if change:
            offer = dict(id=str(change.id), kind=change.kind, qty=str(change.proposed_qty),
                         reason=change.reason, created=to_business_tz(change.created_at).isoformat())
        balance = 0 if row.status in ('CANCELLED','REJECTED') else max((row.confirmed or row.ordered) - ship['received'] - ship['resolved'], 0)
        status = row.status
        if ship['discrepancy']:
            status = 'DISCREPANCY'
        elif not balance and status not in ('CANCELLED','REJECTED'):
            status = 'COMPLETED'
        elif any(l['status']=='PENDING' for l in ship['loads']):
            status = 'SHIPMENT_APPROVAL'
        elif any(l['status']=='IN_TRANSIT' for l in ship['loads']):
            status = 'IN_TRANSIT'
        elif ship['received']:
            status = 'PARTIALLY_RECEIVED'
        elif ship['dispatched']:
            status = 'DISPATCHED' if ship['dispatched'] >= row.ordered else 'PARTIALLY_DISPATCHED'
        elif ship['ready']:
            status = 'READY_TO_DISPATCH'
        elif qty.get('hold'):
            status = 'QUALITY_HOLD'
        elif qty.get('quarantine'):
            status = 'QUARANTINE'
        elif qty.get('released'):
            status = 'QUALITY_RELEASED'
        elif execution[row.id]['under_production']:
            status='UNDER_PRODUCTION'
        elif execution[row.id]['pending_production']:
            status='PENDING_PRODUCTION'
        lines.append(dict(line_id=str(src.source_line_id), item_id=str(src.source_item_id),
            **schedule_state[row.id],
            item_line_reference=row.item_line_reference, effective_ordered=str(row.ordered),
            rejected_qty=str(qty.get('rejected',0)),
            number=row.po_line.line_number, code=src.item_code, name=src.item_name,
            child=row.child.reference if row.child else '', line=row.line.name if row.line else '',
            ordered=str(row.requested_qty), confirmed=str(row.confirmed), unconfirmed=str(max(0,row.requested_qty-row.confirmed)),
            status=status, material=row.material_status, schedules=schedules[row.id], offer=offer,
            unit=src.uom,uom=src.uom,requested_date=str(requested_date) if requested_date else '', available_delivery=str(deliverable.get(row.id,0)),delivery_requests=deliveries[row.id],
            pending_production=str(execution[row.id]['pending_production']),under_production=str(execution[row.id]['under_production']),
            unbooked=str(max(0,row.confirmed-execution[row.id]['booked'])),batches=batch_details[row.id],
            produced=str(qty['produced'] if qty['production_observed'] else row.produced), quarantine=str(qty.get('quarantine',0)),
            released=str(qty.get('released',0)),released_stock=str(int(deliverable.get(row.id,0))+ship['ready']), ready=str(ship['ready']), dispatched=str(ship['dispatched']),
            received=str(ship['received']), outstanding=str(balance), discrepancy=ship['discrepancy'],
            loads=[{k:l.get(k) for k in SHIP_FIELDS} for l in ship['loads']]))
    return dict(parent=customer.po_ref, lines=lines, schedule_amendments=acknowledgements(po_id),
                complete=all(row['status'] in ('CANCELLED','REJECTED','COMPLETED') for row in lines))


def _emit(session, po_id):
    from ..factory.synchronization import require_customer_identity
    from apex_runtime.flow_exchange import queue
    po = session.scalar(select(PurchaseOrder).where(PurchaseOrder.id==po_id).with_for_update())
    if po is None:
        return
    identity = require_customer_identity(po)
    if identity is None:
        return
    link, mapping = identity
    snapshot = _snapshot(po_id)
    if snapshot is None:
        return
    digest = sha256(integration.canonical([str(po.issued_version), snapshot])).hexdigest()
    sent = session.info.setdefault('flow_sent', {})
    if sent.get(po_id) == digest:
        return True
    # The PO row stays locked until commit. Priority re-netting may touch many
    # internal reservations without changing anything the customer can see.
    # Compare only an indexed stream's latest digest, never fetch its full JSON.
    stream = f'{link.source_instance}:flow:{mapping.external_id}'
    outbox = integration.IntercompanyOutbox
    last = session.scalar(select(outbox.payload['view_digest'].astext)
        .where(outbox.stream == stream).order_by(outbox.revision.desc()).limit(1))
    if last == digest:
        sent[po_id] = digest
        return True
    queue(integration, session, customer_instance=link.source_instance, customer_po=mapping.external_id,
          version=po.issued_version, body=snapshot)
    sent[po_id] = digest
    return True


def publish_reference_backfill(limit=10):
    """Re-publish only affected pre-upgrade orders through the local outbox."""
    from .models import Work
    from .common import serialize
    from ...independent.models import IntercompanyPeer, LifeCustomer
    # Never let unrelated purchasing records or incomplete historical mappings
    # consume the entire window. Repaired mappings become eligible automatically.
    ids = list(db.session.scalars(select(Work.po_id)
        .join(PurchaseOrder, PurchaseOrder.id==Work.po_id)
        .join(LifeCustomerOrder, LifeCustomerOrder.purchase_order_id==Work.po_id)
        .join(LifeCustomer, LifeCustomer.id==LifeCustomerOrder.customer_id)
        .join(IntercompanyPeer, IntercompanyPeer.instance_id==LifeCustomerOrder.source_instance)
        .join(IntercompanyMapping, db.and_(IntercompanyMapping.local_id==Work.po_id,
             IntercompanyMapping.origin_instance==LifeCustomerOrder.source_instance,
             IntercompanyMapping.table_name=='purchase_orders'))
        .where(Work.reference_pending,PurchaseOrder.issued_version>0,
               LifeCustomer.intercompany.is_(True), IntercompanyPeer.workspace=='healthcare',
               db.func.btrim(LifeCustomerOrder.customer_order_reference)!='')
        .distinct().order_by(Work.po_id).limit(max(1,min(limit,25)))))
    db.session.rollback()
    count = 0
    for pid in ids:
        # Each PO owns one short transaction. A missing mapping or unavailable
        # projection never clears publication for an unsent order.
        try:
            serialize()
            po = db.session.scalar(select(PurchaseOrder).where(PurchaseOrder.id==pid)
                .with_for_update(skip_locked=True))
            if (not po or not po.issued_version or not db.session.scalar(select(Work.id)
                    .where(Work.po_id==pid,Work.reference_pending).limit(1))
                    or not _emit(db.session(),pid)):
                db.session.rollback()
                continue
            db.session.execute(db.update(Work).where(Work.po_id==pid,Work.reference_pending)
                .values(reference_pending=False,updated_at=Work.updated_at))
            db.session.commit()
            count += 1
        except Exception:
            db.session.rollback()
            from flask import current_app
            current_app.logger.exception('Signed item reference publication deferred for Life PO %s',pid)
    return count


def publish(po_id, immediate=False):
    """Coalesce edits and material reallocations in one atomic outbox update."""
    session = db.session()
    session.info.setdefault('flow_publish', set()).add(int(po_id))
    if immediate:
        session.flush()
        _emit(session, po_id)


@event.listens_for(IsolatedSession, 'before_flush')
def _track_changes(session,*args):
    from .models import Work
    for obj in session.new | session.dirty:
        if isinstance(obj, Work) and obj.po_id and session.is_modified(obj, include_collections=False):
            session.info.setdefault('flow_publish', set()).add(int(obj.po_id))


@event.listens_for(IsolatedSession, 'before_commit')
def _drain(session):
    if session.in_nested_transaction():
        return
    session.flush()
    _save_verified(session)
    for po_id in sorted(session.info.pop('flow_publish', set())):
        _emit(session, po_id)


_PENDING_KEYS = ('flow_publish', 'flow_verify', 'flow_sent', 'flow_delivery_changed')


@event.listens_for(IsolatedSession, 'after_transaction_create')
def _remember_publications(session, transaction):
    if transaction.nested:
        from copy import deepcopy
        transaction._apex_pending = {key:deepcopy(session.info[key]) for key in _PENDING_KEYS
                                     if key in session.info}


@event.listens_for(IsolatedSession, 'after_rollback')
def _restore_publications(session):
    nested = session.get_nested_transaction()
    if nested is not None:
        for key in _PENDING_KEYS:
            session.info.pop(key, None)
        session.info.update(nested._apex_pending)


@event.listens_for(IsolatedSession, 'after_commit')
@event.listens_for(IsolatedSession, 'after_rollback')
def _clear(session):
    if not session.in_nested_transaction():
        for key in _PENDING_KEYS:
            session.info.pop(key, None)


def incoming(customer_po, version, body, peer, event_id,*,request_authority=None):
    """Signed decision from the original requester. No direct cross-DB access."""
    from flask import has_request_context, request
    if has_request_context():
        request._apex_signed_flow = True
    from .common import serialize
    serialize()
    from . import orders, shipping
    from ...independent.models import LifeIdentity
    from apex_runtime.flow_exchange import actions
    po = db.session.scalar(select(PurchaseOrder).join(IntercompanyMapping,
        IntercompanyMapping.local_id == PurchaseOrder.id).join(LifeCustomerOrder,
        LifeCustomerOrder.purchase_order_id == PurchaseOrder.id).where(
        IntercompanyMapping.table_name == 'purchase_orders', IntercompanyMapping.origin_instance == peer,
        IntercompanyMapping.external_id == customer_po, LifeCustomerOrder.source_instance == peer)
        .with_for_update(of=PurchaseOrder))
    if not po or po.issued_version < version:
        raise ValueError('The corresponding customer PO revision has not yet arrived.')
    if body.get('kind')=='schedule_lines':
        from .schedule_lines import apply
        if version<po.issued_version:
            add_audit_event(module='factory',action='superseded_schedule_mapping',entity_type='purchase_order',
                entity_id=po.id,reference=po.po_ref,summary='An older signed schedule mapping was retained as superseded.',
                metadata={'event_id':event_id,'document_version':str(version)})
            return
        apply(po,body['schedule_amendment'],peer,event_id)
        publish(po.id)
        return
    if body.get('kind')=='delivery_request_reconcile':
        from .delivery_repair import receive as reconcile_delivery
        reconcile_delivery(po,body,peer,event_id,customer_po,version)
        publish(po.id)
        return
    if body.get('kind')=='delivery_request':
        # The source request is immutable, and the exact original line/item is
        # checked by incoming. A later PO revision must not permanently block
        # this older reminder or every later message in the same signed stream.
        # Live dispatch still requires the current issued revision and stock.
        from .delivery import incoming as receive_delivery
        receive_delivery(po,body,peer,event_id,customer_po=customer_po,version=version,
            authority=request_authority)
        publish(po.id)
        return
    authorized = db.session.scalar(select(LifeIdentity.healthcare_identity_id).where(
        LifeIdentity.user_id == po.requester_id))
    if (str(authorized) != body['actor'] or authorized is None or type(body['approved']) is not bool):
        raise ValueError('The requester does not match the signed order identity.')
    actor = 'Healthcare #' + body['actor']
    action = actions(_snapshot(po.id)).get(body['key'])
    applied = False
    if action and action['digest'] == body['digest'] and version == po.issued_version == po.document_version:
        if action['type'] == 'change':
            if body.get('schedule_amendment'):
                # Healthcare has already persisted the actual canonical lines.
                # Temporarily authorize its approved higher total on the source
                # before the same transaction consumes the exact split mapping.
                plan=body['schedule_amendment']
                if not body['approved'] or plan['source_line_id']!=action['rows'][0]['line']:
                    raise ValueError('Schedule mapping does not belong to this approved proposal.')
                c=db.session.get(orders.Change,int(action['id']))
                w=db.session.get(orders.Work,c.work_id)
                if int(plan['approved_qty'])!=c.proposed_qty:
                    raise ValueError('Schedule mapping differs from the reviewed quantity.')
                if plan.get('status')=='REVIEW_REQUIRED':
                    # The customer recorded acceptance but exact historical
                    # attribution is unresolved. Preserve every old quantity
                    # and pending proposal until reviewed reconciliation.
                    from .schedule_lines import apply
                    apply(po,plan,peer,event_id)
                    add_audit_event(module='factory',action='customer_schedule_review_required',
                        entity_type='flow_change',entity_id=c.id,reference=po.po_ref,
                        summary='Accepted response requires schedule reconciliation; existing commitments retained.',
                        metadata={'actor':actor,'event_id':event_id,'amendment':plan['id'],'reason':plan.get('reason')})
                    publish(po.id)
                    return
                if c.proposed_qty>int(w.po_line.ordered_qty):
                    w.po_line.ordered_qty=c.proposed_qty;w.ordered=c.proposed_qty;db.session.flush()
            elif body.get('amended_quantity'):
                amendment=body['amended_quantity']
                term=action['rows'][0]
                if not body['approved'] or amendment['line']!=term['line'] or amendment['quantity']!=term['offer']['qty']:
                    raise ValueError('The approved excess differs from the signed proposal.')
                source=db.session.scalar(select(SourceLine).where(SourceLine.po_id==po.id,SourceLine.source_line_id==int(amendment['line']),SourceLine.source_instance==peer))
                line=db.session.get(PurchaseOrderLine,source.po_line_id) if source else None
                if not line or int(line.ordered_qty)!=int(amendment['previous']):
                    raise ValueError('The source order quantity changed before excess approval.')
                line.ordered_qty=int(amendment['quantity'])
                w=db.session.scalar(select(orders.Work).where(orders.Work.po_line_id==line.id).with_for_update())
                w.ordered=int(amendment['quantity'])
                db.session.flush()
            elif body['approved'] and int(action['rows'][0]['offer']['qty'])>int(action['rows'][0]['ordered']):
                c=db.session.get(orders.Change,int(action['id']))
                w=db.session.get(orders.Work,c.work_id)
                if c.proposed_qty>int(w.po_line.ordered_qty):
                    raise ValueError('The customer must explicitly amend the authoritative excess quantity.')
            orders.decide(int(action['id']), body['approved'], body['reason'], actor,
                schedule_plan=body.get('schedule_amendment'),peer=peer,event_id=event_id)
            applied = True
        else:
            applied = shipping.answer(int(action['id']), po.id, body['approved'], body['reason'], actor_ref=actor)
    add_audit_event(module='factory', action='customer_decision' if applied else 'superseded_decision',
        entity_type='purchase_order', entity_id=po.id, reference=po.po_ref,
        summary=f'{po.po_ref} · authenticated customer decision received.', metadata={
            'actor':actor, 'action':body['key'], 'approved':body['approved'], 'reason':body['reason'],
            'applied':bool(applied), 'event_id':event_id})
    publish(po.id)
