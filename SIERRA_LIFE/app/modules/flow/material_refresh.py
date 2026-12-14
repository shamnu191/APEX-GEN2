"""Durable, material-scoped refresh of derived factory demand.

The owning PostgreSQL transaction appends changed material IDs. Source writers
never contend on the reconciliation checkpoint while holding business rows.
A view checks only its authorized scope; unchanged views do no netting. The
existing worker handles bounded backlog, receipt expiry and timed stock holds.
"""
from __future__ import annotations

from flask import has_request_context
from sqlalchemy import delete, exists, func, or_, select, update, union

from ...core.timezone import business_today, utcnow
from ...extensions import db


class MaterialRefresh(db.Model):
    __tablename__ = 'flow_material_refresh'
    id = db.Column(db.BigInteger, db.Identity(), primary_key=True)
    material_id = db.Column(db.BigInteger, db.ForeignKey('items.id', ondelete='RESTRICT'),
                            nullable=False, unique=True)
    revision = db.Column(db.BigInteger, nullable=False, default=1, server_default='1')
    applied_revision = db.Column(db.BigInteger, nullable=False, default=0, server_default='0')
    next_expiry = db.Column(db.Date)
    next_hold_expiry = db.Column(db.DateTime(timezone=True))
    refreshed_at = db.Column(db.DateTime(timezone=True))
    __table_args__ = (
        db.CheckConstraint('revision > 0 AND applied_revision >= 0 AND applied_revision <= revision',
                           name='ck_flow_material_refresh_revision'),
        db.Index('ix_flow_material_refresh_pending', 'id',
                 postgresql_where=db.text('revision > applied_revision')),
        db.Index('ix_flow_material_refresh_expiry', 'next_expiry', 'material_id',
                 postgresql_where=db.text('next_expiry IS NOT NULL')),
        db.Index('ix_flow_material_refresh_hold_expiry', 'next_hold_expiry', 'material_id',
                 postgresql_where=db.text('next_hold_expiry IS NOT NULL')),
    )


class MaterialChangeSignal(db.Model):
    """Transactional invalidation evidence, consumed only after reconciliation.

    The parent FK takes KEY SHARE, compatible with checkpoint non-key updates.
    No new Item-row lock is introduced into an existing stock transaction.
    """
    __tablename__ = 'flow_material_change_signal'
    id = db.Column(db.BigInteger, db.Identity(), primary_key=True)
    material_id = db.Column(db.BigInteger,
        db.ForeignKey('flow_material_refresh.material_id', ondelete='RESTRICT'), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False,
                           default=utcnow, server_default=db.func.current_timestamp())
    __table_args__ = (db.Index('ix_flow_material_change_signal_material', 'material_id', 'id'),)


def _ids(values, limit=2000):
    result = {int(value) for value in (values or ())}
    if len(result) > limit or any(value <= 0 or value >= 2**63 for value in result):
        raise ValueError('Select a bounded set of valid material or work identities.')
    return result


def material_scope(*, work_ids=None, work_query=None):
    """SQL-only material IDs from current, approved and historical requirements."""
    from .master_models import Bom, BomEntry
    from .material_models import Requirement
    from .models import Work
    if work_query is None:
        ids = _ids(work_ids)
        work_query = select(Work.id).where(Work.id.in_(ids))
    works = work_query.order_by(None).subquery('material_refresh_work_scope')
    chosen = select(works.c.id)
    current = (select(BomEntry.material_id).join(Work, Work.bom_id == BomEntry.bom_id)
               .where(Work.id.in_(chosen)))
    approved = (select(BomEntry.material_id).join(Bom, Bom.id == BomEntry.bom_id)
                .join(Work, Work.item_id == Bom.item_id)
                .where(Work.id.in_(chosen), Bom.status == 'APPROVED'))
    historical = select(Requirement.material_id).where(Requirement.work_id.in_(chosen))
    return union(current, approved, historical)


def _due():
    return or_(MaterialRefresh.revision > MaterialRefresh.applied_revision,
               MaterialRefresh.next_expiry < business_today(),
               MaterialRefresh.next_hold_expiry <= func.current_timestamp(),
               exists(select(MaterialChangeSignal.id).where(
                   MaterialChangeSignal.material_id == MaterialRefresh.material_id)))


def capture_revisions(material_ids):
    """Read checkpoint generations and exact visible signals before stock reads.

    Never upsert or lock a checkpoint here. Existing RAW parents are installed
    by migration; source registration owns parents for newly classified Items.
    """
    ids = _ids(material_ids, limit=10000)
    if not ids:
        return
    db.session.flush()
    versions = dict(db.session.execute(select(MaterialRefresh.material_id, MaterialRefresh.revision)
                                      .where(MaterialRefresh.material_id.in_(ids))).all())
    missing = ids - versions.keys()
    if missing:
        from .master_models import FactoryItem
        if db.session.scalar(select(FactoryItem.item_id).where(
                FactoryItem.item_id.in_(missing), FactoryItem.kind == 'RAW').limit(1)):
            raise ValueError('Material refresh registration is incomplete. Apply the reviewed Sierra Life migrations before changing stock.')
    captured = db.session.info.setdefault('material_refresh_versions', {})
    for mid, revision in versions.items():
        captured[mid] = {'revision': revision, 'signals': []}
    if versions:
        # Bounded maintenance: a very large backlog needs additional passes.
        # Capture IDs, not MAX(id). An earlier sequence ID can commit later.
        for signal_id, mid in db.session.execute(select(MaterialChangeSignal.id, MaterialChangeSignal.material_id)
                .where(MaterialChangeSignal.material_id.in_(versions)).order_by(MaterialChangeSignal.id).limit(20000)):
            captured[mid]['signals'].append(signal_id)


def mark_reconciled(material_ids):
    """Acknowledge only committed signals captured before this pass's reads.

    Concurrent source writers append independent rows. Exact ID deletion keeps
    their signals pending even when their sequence IDs are lower than ours.
    """
    from ..inventory.models import InventoryReceipt, InventoryReceiptLocation
    ids = _ids(material_ids, limit=10000)
    if not ids:
        return
    db.session.flush()
    observed = db.session.info.setdefault('material_refresh_versions', {})
    versions = {mid: observed.pop(mid) for mid in ids if mid in observed}
    if not versions:
        return
    # The next possible date change is cheap to find on the selected materials.
    # A nonusable receipt can cause one extra refresh on expiry, never missed
    # eligible stock or a daily whole-register recalculation.
    expires = dict(db.session.execute(select(InventoryReceipt.item_id, func.min(InventoryReceipt.exp_date))
        .join(InventoryReceiptLocation, InventoryReceiptLocation.receipt_id == InventoryReceipt.id)
        .where(InventoryReceipt.item_id.in_(ids), InventoryReceipt.exp_date >= business_today())
        .group_by(InventoryReceipt.item_id)).all())
    from ..delivery_requests.models import (DeliveryRequestOffer as Offer,
        DeliveryRequestOfferLine as OfferLine, DeliveryRequestOfferAllocationLine as OfferAllocation,
        active_offer_header_predicate)
    holds = dict(db.session.execute(select(InventoryReceipt.item_id, func.min(Offer.expires_at))
        .select_from(InventoryReceipt).join(InventoryReceiptLocation,
            InventoryReceiptLocation.receipt_id == InventoryReceipt.id)
        .join(OfferAllocation, OfferAllocation.inventory_allocation_id == InventoryReceiptLocation.id)
        .join(OfferLine, OfferLine.id == OfferAllocation.offer_line_id)
        .join(Offer, Offer.id == OfferLine.offer_id)
        .where(InventoryReceipt.item_id.in_(ids), OfferAllocation.allocated_qty > 0,
               Offer.expires_at.is_not(None), active_offer_header_predicate())
        .group_by(InventoryReceipt.item_id)).all())
    # Checkpoint updates do not change their referenced material key. They are
    # compatible with source-signal FK checks while source rows remain locked.
    from sqlalchemy import BigInteger, Date, DateTime, cast, column, values
    captured = values(column('material_id', BigInteger), column('revision', BigInteger),
                      column('expires', Date), column('hold_expires', DateTime(timezone=True)),
                      name='material_refresh_versions').data([
        (mid, version['revision'], expires.get(mid), holds.get(mid)) for mid, version in versions.items()
    ])
    if versions:
        acknowledged = set(db.session.scalars(update(MaterialRefresh).where(
            MaterialRefresh.material_id == captured.c.material_id,
            MaterialRefresh.revision == captured.c.revision).values(
                revision=captured.c.revision + 1, applied_revision=captured.c.revision + 1,
                # PostgreSQL infers text for an all-NULL VALUES column even
                # when SQLAlchemy has a Python-side date type for that column.
                next_expiry=cast(captured.c.expires, Date),
                next_hold_expiry=cast(captured.c.hold_expires, DateTime(timezone=True)),
                refreshed_at=utcnow()).returning(MaterialRefresh.material_id)
                .execution_options(synchronize_session=False)))
        consumed = [signal for mid in acknowledged for signal in versions[mid]['signals']]
        for offset in range(0, len(consumed), 5000):
            db.session.execute(delete(MaterialChangeSignal).where(
                MaterialChangeSignal.id.in_(consumed[offset:offset+5000]))
                .execution_options(synchronize_session=False))


def ensure_current(work_ids=None, *, material_ids=None, work_query=None, commit=False, limit=500):
    """Refresh dirty or newly expired pools, never all stock on an unchanged read.

    Call only after the owning view's authorization check. A work_query must be
    the already-authorized SQL Work-ID scope, not client-provided SQL or names.
    Derived GET updates may commit only when the caller has no pending edits.
    """
    from ...independent.ownership import controlled_material_projection
    from . import materials
    ids = _ids(material_ids, limit=10000)
    query = select(MaterialRefresh.material_id).where(_due())
    if work_ids is not None or work_query is not None:
        scope = material_scope(work_ids=work_ids, work_query=work_query)
        query = query.where(or_(MaterialRefresh.material_id.in_(ids),
                               MaterialRefresh.material_id.in_(scope)))
    elif ids:
        query = query.where(MaterialRefresh.material_id.in_(ids))
    else:
        return []
    selected = list(db.session.scalars(query.order_by(MaterialRefresh.id)
                                      .limit(max(1, min(500, int(limit))))))
    if not selected:
        return []
    session = db.session()
    if commit and (session.new or session.deleted or any(
            session.is_modified(row, include_collections=True) for row in session.dirty)):
        raise ValueError('Finish the current changes before refreshing material availability.')
    with controlled_material_projection(read_refresh=True):
        materials.reconcile(material_ids=set(selected))
        # Keeping this call here supports older/custom service callers too.
        # Normal reconcile acknowledges its entire affected material pool once.
        if commit:
            session.commit()
    return selected


def refresh_view(work_query):
    """Refresh a bounded changed portion of an authorized list's material pools."""
    return ensure_current(work_query=work_query, commit=True, limit=100)


def drain_pending(*, limit=10):
    """Run from the existing Life maintenance context; caller commits its cycle."""
    if has_request_context():
        raise RuntimeError('Material backlog processing is a maintenance operation.')
    rows = list(db.session.scalars(select(MaterialRefresh.material_id).where(_due())
                                  .order_by(MaterialRefresh.id).limit(max(1, min(100, int(limit))))))
    if not rows:
        return []
    # Another stock/production operation owns the pool: retry on the next cycle.
    if not db.session.scalar(select(func.pg_try_advisory_xact_lock(309110))):
        return []
    from . import materials
    materials.reconcile(material_ids=set(rows))
    return rows
