"""Canonical physical receipt totals across historical and local PO lineage.

One WarehouseReceipt contributes once. Missing goods are not physical stock.
No business identifier, Item name or NUPCO matching is used to infer a PO line.
"""
from sqlalchemy import and_, case, func, literal, or_, select, union_all
from sqlalchemy.orm import aliased
from sqlalchemy.sql.selectable import SelectBase
from SIERRA_LIFE.app.extensions import db
from .models import PurchaseOrder, PurchaseOrderDispatch, PurchaseOrderDispatchLine, PurchaseOrderLine
from SIERRA_LIFE.app.modules.shipments.models import ShipmentLine, ShipmentLineBatch, WarehouseReceipt


class ReceiptBalanceError(ValueError):
    pass


def receipt_lineage_statement(*, line_ids=None, po_ids=None, trace=False):
    from SIERRA_LIFE.app.independent.database import target

    batch_line=aliased(ShipmentLine,name="receipt_batch_source_line")
    exact_dispatch_line=aliased(PurchaseOrderDispatchLine,name="receipt_exact_dispatch_line")
    # A multi-item Dispatch header stores its first line for legacy compatibility.
    # That header alone cannot identify which line an old receipt belongs to.
    dispatch_lines=(select(PurchaseOrderDispatchLine.dispatch_id,
        func.count(PurchaseOrderDispatchLine.id).label("line_count"),
        func.min(PurchaseOrderDispatchLine.purchase_order_line_id).label("line_id"),
        func.min(PurchaseOrderDispatchLine.purchase_order_id).label("po_id"))
        .group_by(PurchaseOrderDispatchLine.dispatch_id).subquery("receipt_dispatch_lineage"))
    legacy_line=case((and_(dispatch_lines.c.line_count==1,
        dispatch_lines.c.line_id==PurchaseOrderDispatch.purchase_order_line_id,
        dispatch_lines.c.po_id==WarehouseReceipt.purchase_order_id,
        PurchaseOrderDispatch.purchase_order_id==WarehouseReceipt.purchase_order_id),
        PurchaseOrderDispatch.purchase_order_line_id),else_=None)
    line_id=func.coalesce(WarehouseReceipt.purchase_order_line_id,exact_dispatch_line.purchase_order_line_id,
        ShipmentLine.purchase_order_line_id,batch_line.purchase_order_line_id,
        legacy_line)
    physical=func.greatest(WarehouseReceipt.received_qty-func.coalesce(WarehouseReceipt.missing_qty,0),0)
    statement=(select(WarehouseReceipt.id.label("receipt_id"),
        WarehouseReceipt.purchase_order_id.label("po_id"),line_id.label("line_id"),
        WarehouseReceipt.shipment_id.label("shipment_id"),
        WarehouseReceipt.received_qty.label("accounted"),physical.label("received"),
        WarehouseReceipt.accepted_qty.label("good"),
        func.greatest(physical-WarehouseReceipt.accepted_qty,0).label("damage"))
        .select_from(WarehouseReceipt)
        .outerjoin(exact_dispatch_line,exact_dispatch_line.id==WarehouseReceipt.dispatch_line_id)
        .outerjoin(ShipmentLine,ShipmentLine.id==WarehouseReceipt.shipment_line_id)
        .outerjoin(ShipmentLineBatch,ShipmentLineBatch.id==WarehouseReceipt.shipment_line_batch_id)
        .outerjoin(batch_line,batch_line.id==ShipmentLineBatch.shipment_line_id)
        .outerjoin(PurchaseOrderDispatch,PurchaseOrderDispatch.id==WarehouseReceipt.dispatch_id)
        .outerjoin(dispatch_lines,dispatch_lines.c.dispatch_id==WarehouseReceipt.dispatch_id))
    if line_ids is not None:
        statement=statement.where(line_id.in_(line_ids if isinstance(line_ids,SelectBase) else tuple(line_ids)))
    if po_ids is not None:
        statement=statement.where(WarehouseReceipt.purchase_order_id.in_(po_ids if isinstance(po_ids,SelectBase) else tuple(po_ids)))
    if trace:
        statement = statement.add_columns(WarehouseReceipt.dispatch_id.label("dispatch_id"),
            WarehouseReceipt.dispatch_line_id.label("dispatch_line_id"), WarehouseReceipt.created_at.label("occurred_at"))
    if target() == 'life':
        from SIERRA_LIFE.app.independent.receipts import lineage
        from SIERRA_LIFE.app.independent.ownership import customer_order_ids
        statement = statement.where(WarehouseReceipt.purchase_order_id.not_in(customer_order_ids()))
        customer = lineage(line_ids=line_ids, po_ids=po_ids, trace=trace)
        from SIERRA_LIFE.app.modules.shipments.models import ShipmentReceiptAcknowledgement as Ack
        native = (select(Ack.id.label("receipt_id"), Ack.purchase_order_id.label("po_id"),
            Ack.purchase_order_line_id.label("line_id"), Ack.shipment_id.label("shipment_id"),
            Ack.accounted_qty.label("accounted"), (Ack.good_qty + Ack.damage_qty).label("received"),
            Ack.good_qty.label("good"), Ack.damage_qty.label("damage")))
        if line_ids is not None:
            native = native.where(Ack.purchase_order_line_id.in_(line_ids if isinstance(line_ids, SelectBase) else tuple(line_ids)))
        if po_ids is not None:
            native = native.where(Ack.purchase_order_id.in_(po_ids if isinstance(po_ids, SelectBase) else tuple(po_ids)))
        if trace:
            from SIERRA_LIFE.app.modules.shipments.models import Shipment
            native = native.join(ShipmentLine, ShipmentLine.id == Ack.shipment_line_id).join(Shipment, Shipment.id == Ack.shipment_id).add_columns(
                Shipment.dispatch_id.label("dispatch_id"), ShipmentLine.dispatch_line_id.label("dispatch_line_id"), Ack.occurred_at.label("occurred_at"))
        combined = union_all(statement, customer, native).subquery("life_receipt_lineage")
        return select(combined)
    return statement


def receipt_totals_by_po_line(line_ids=None, po_ids=None):
    rows=receipt_lineage_statement(line_ids=line_ids,po_ids=po_ids).subquery("po_receipt_lineage")
    return (select(rows.c.line_id,func.sum(rows.c.received).label("received"),
        func.sum(rows.c.accounted).label("accounted"),func.sum(rows.c.good).label("good"),
        func.sum(rows.c.damage).label("damage"),
        func.sum(case((rows.c.shipment_id.is_(None),rows.c.received),else_=0)).label("local_received"),
        func.sum(case((rows.c.shipment_id.is_not(None),rows.c.received),else_=0)).label("historical_received"))
        .where(rows.c.line_id.is_not(None)).group_by(rows.c.line_id).subquery("po_receipt_totals"))


def commitment_projection_by_po_line(line_ids, po_ids=None, *, cte_prefix=""):
    """Count physical receipts and outstanding Dispatch obligations once.

    An explicit Shipment receipt fulfils only its own canonical Dispatch/line.
    A direct local receipt can fulfil remaining Dispatch capacity that already
    existed when that receipt was recorded. It cannot fulfil a later Dispatch.
    This read projection does not create an inferred receipt/Dispatch relation.

    Remaining Dispatch capacity and local receipts form a chronological queue.
    The greatest positive prefix of local receipts less older capacity is the
    direct quantity that had no prior Dispatch to fulfil. Equal timestamps put
    the receipt first, conservatively avoiding an assumed ordering. A single
    grouped/window query handles every requested PO line without per-line reads.
    SQL-selectable IDs stay on PostgreSQL. The returned totals and per-Dispatch
    remaining capacities share one CTE graph for aggregate report projections.
    A trusted caller can namespace that graph when composing independent
    projections in one statement; the quantity rules remain identical.
    """
    ids=line_ids if isinstance(line_ids,SelectBase) else tuple(int(value) for value in line_ids)
    receipts = receipt_lineage_statement(line_ids=ids, po_ids=po_ids, trace=True).cte(f"{cte_prefix}commitment_receipts")
    normalized=(select(PurchaseOrderDispatchLine.dispatch_id.label("dispatch_id"),
        PurchaseOrderDispatchLine.purchase_order_line_id.label("line_id"),
        PurchaseOrderDispatchLine.dispatched_qty.label("quantity"),
        PurchaseOrderDispatch.created_at.label("occurred_at"))
        .join(PurchaseOrderDispatch,PurchaseOrderDispatch.id==PurchaseOrderDispatchLine.dispatch_id)
        .where(PurchaseOrderDispatch.is_active.is_(True),
               PurchaseOrderDispatchLine.purchase_order_line_id.in_(ids)))
    # Older single-line dispatches may predate the normalized children. The
    # NOT EXISTS fence prevents counting a modern header and its lines twice.
    legacy=(select(PurchaseOrderDispatch.id.label("dispatch_id"),
        PurchaseOrderDispatch.purchase_order_line_id.label("line_id"),
        PurchaseOrderDispatch.dispatched_qty.label("quantity"),
        PurchaseOrderDispatch.created_at.label("occurred_at"))
        .where(PurchaseOrderDispatch.is_active.is_(True),
            PurchaseOrderDispatch.purchase_order_line_id.in_(ids),
            ~select(PurchaseOrderDispatchLine.id).where(
                PurchaseOrderDispatchLine.dispatch_id==PurchaseOrderDispatch.id).exists()))
    dispatches=union_all(normalized,legacy).cte(f"{cte_prefix}commitment_dispatches")
    linked=(select(receipts.c.line_id,receipts.c.dispatch_id,
        func.sum(receipts.c.received).label("received"))
        .where(or_(receipts.c.shipment_id.is_not(None),receipts.c.dispatch_line_id.is_not(None)),
               receipts.c.dispatch_id.is_not(None))
        .group_by(receipts.c.line_id,receipts.c.dispatch_id).cte(f"{cte_prefix}commitment_linked_receipts"))
    capacity=(select(dispatches.c.line_id,dispatches.c.dispatch_id,dispatches.c.occurred_at,
        func.greatest(dispatches.c.quantity-func.coalesce(linked.c.received,0),0).label("quantity"))
        .outerjoin(linked,and_(linked.c.line_id==dispatches.c.line_id,
                              linked.c.dispatch_id==dispatches.c.dispatch_id))
        .cte(f"{cte_prefix}commitment_remaining_dispatch"))
    direct_local=and_(receipts.c.shipment_id.is_(None),receipts.c.dispatch_line_id.is_(None))
    physical=(select(receipts.c.line_id,
        func.sum(receipts.c.received).label("received"),
        func.sum(case((direct_local,receipts.c.received),else_=0)).label("local"))
        .group_by(receipts.c.line_id).cte(f"{cte_prefix}commitment_physical"))
    dispatch_totals=(select(capacity.c.line_id,func.sum(capacity.c.quantity).label("quantity"))
        .group_by(capacity.c.line_id).cte(f"{cte_prefix}commitment_dispatch_totals"))
    events=union_all(
        select(capacity.c.line_id,capacity.c.occurred_at,literal(1).label("event_kind"),
            capacity.c.dispatch_id.label("event_id"),(-capacity.c.quantity).label("delta")),
        select(receipts.c.line_id,receipts.c.occurred_at,literal(0).label("event_kind"),
            receipts.c.receipt_id.label("event_id"),receipts.c.received.label("delta"))
            .where(direct_local),
    ).cte(f"{cte_prefix}commitment_events")
    prefixes=(select(events.c.line_id,
        func.sum(events.c.delta).over(partition_by=events.c.line_id,
            order_by=(events.c.occurred_at,events.c.event_kind,events.c.event_id),
            rows=(None,0)).label("prefix"))
        .cte(f"{cte_prefix}commitment_prefixes"))
    unmatched=(select(prefixes.c.line_id,
        func.greatest(func.max(prefixes.c.prefix),0).label("quantity"))
        .group_by(prefixes.c.line_id).cte(f"{cte_prefix}commitment_unpaired_local"))
    keys=select(receipts.c.line_id).union(select(dispatches.c.line_id)).cte(f"{cte_prefix}commitment_line_ids")
    received=func.coalesce(physical.c.received,0)
    local=func.coalesce(physical.c.local,0)
    pending=func.coalesce(dispatch_totals.c.quantity,0)
    unpaired=func.coalesce(unmatched.c.quantity,0)
    totals=(select(keys.c.line_id,(received+pending-local+unpaired).label("committed"),
        received.label("physical_received"),pending.label("unreceived_dispatch"),
        local.label("direct_local_received"),unpaired.label("unpaired_local"))
        .outerjoin(physical,physical.c.line_id==keys.c.line_id)
        .outerjoin(dispatch_totals,dispatch_totals.c.line_id==keys.c.line_id)
        .outerjoin(unmatched,unmatched.c.line_id==keys.c.line_id)
        .subquery("po_commitment_totals"))
    return totals,capacity


def commitment_totals_by_po_line(line_ids, po_ids=None, *, cte_prefix=""):
    """Compatibility entry point for authoritative per-line quantity gates."""
    return commitment_projection_by_po_line(line_ids,po_ids,cte_prefix=cte_prefix)[0]


def require_resolved_receipt_lineage(po_ids):
    ids=tuple(po_ids)
    if not ids:return
    rows=receipt_lineage_statement(po_ids=ids).subquery("receipt_lineage_check")
    invalid=db.session.execute(select(rows.c.receipt_id).outerjoin(PurchaseOrderLine,PurchaseOrderLine.id==rows.c.line_id)
        .where(or_(rows.c.line_id.is_(None),PurchaseOrderLine.id.is_(None),
            PurchaseOrderLine.purchase_order_id!=rows.c.po_id)).limit(1)).scalar_one_or_none()
    mismatch=db.session.execute(select(WarehouseReceipt.id).join(ShipmentLine,ShipmentLine.id==WarehouseReceipt.shipment_line_id)
        .where(WarehouseReceipt.purchase_order_id.in_(ids),
            or_(WarehouseReceipt.purchase_order_id!=ShipmentLine.purchase_order_id,
                and_(WarehouseReceipt.purchase_order_line_id.is_not(None),
                     WarehouseReceipt.purchase_order_line_id!=ShipmentLine.purchase_order_line_id)))
        .limit(1)).scalar_one_or_none()
    batch_mismatch=db.session.execute(select(WarehouseReceipt.id).join(ShipmentLineBatch,ShipmentLineBatch.id==WarehouseReceipt.shipment_line_batch_id)
        .join(ShipmentLine,ShipmentLine.id==ShipmentLineBatch.shipment_line_id)
        .where(WarehouseReceipt.purchase_order_id.in_(ids),
            or_(WarehouseReceipt.purchase_order_id!=ShipmentLine.purchase_order_id,
                and_(WarehouseReceipt.shipment_line_id.is_not(None),WarehouseReceipt.shipment_line_id!=ShipmentLine.id),
                and_(WarehouseReceipt.purchase_order_line_id.is_not(None),WarehouseReceipt.purchase_order_line_id!=ShipmentLine.purchase_order_line_id)))
        .limit(1)).scalar_one_or_none()
    dispatch_mismatch=db.session.execute(select(WarehouseReceipt.id)
        .join(PurchaseOrderDispatchLine,PurchaseOrderDispatchLine.id==WarehouseReceipt.dispatch_line_id)
        .join(PurchaseOrderDispatch,PurchaseOrderDispatch.id==PurchaseOrderDispatchLine.dispatch_id)
        .join(PurchaseOrderLine,PurchaseOrderLine.id==PurchaseOrderDispatchLine.purchase_order_line_id)
        .where(WarehouseReceipt.purchase_order_id.in_(ids),or_(
            WarehouseReceipt.purchase_order_id!=PurchaseOrderDispatchLine.purchase_order_id,
            WarehouseReceipt.purchase_order_line_id!=PurchaseOrderDispatchLine.purchase_order_line_id,
            WarehouseReceipt.dispatch_id!=PurchaseOrderDispatchLine.dispatch_id,
            PurchaseOrderDispatchLine.item_id!=PurchaseOrderLine.item_id,
            and_(WarehouseReceipt.shipment_id.is_(None),PurchaseOrderDispatch.transport_mode!="LOCAL")))
        .limit(1)).scalar_one_or_none()
    if invalid is not None or mismatch is not None or batch_mismatch is not None or dispatch_mismatch is not None:
        raise ReceiptBalanceError("An existing receipt has unresolved or conflicting canonical PO-line lineage. Review that receipt before receiving additional local goods.")


def validate_combined_receipt_capacity(*, locked_pos, requested_by_line):
    """Protect old Shipment entry points after a PO adopts the local workflow.

    Call only after the canonical PO locks have been acquired. Unrelated
    international orders retain their established receipt rules unchanged.
    """
    from .local_routing import sierra_supplier_condition
    from SIERRA_LIFE.app.modules.suppliers.models import Supplier
    from .confirmation_queries import confirmation_lines_statement
    if not requested_by_line:return
    po_ids=tuple(int(po.id) for po in locked_pos)
    relevant=set(db.session.execute(select(PurchaseOrder.id).join(Supplier, Supplier.id==PurchaseOrder.supplier_id)
        .where(PurchaseOrder.id.in_(po_ids),sierra_supplier_condition())).scalars())
    relevant.update(db.session.execute(select(WarehouseReceipt.purchase_order_id).where(
        WarehouseReceipt.purchase_order_id.in_(po_ids),WarehouseReceipt.shipment_id.is_(None),
        WarehouseReceipt.purchase_order_line_id.is_not(None)).distinct()).scalars())
    if not relevant:return
    require_resolved_receipt_lineage(relevant)
    ids=tuple(int(value) for value in requested_by_line)
    values=list(db.session.execute(confirmation_lines_statement(relevant).where(PurchaseOrderLine.id.in_(ids))))
    totals=receipt_totals_by_po_line(ids,relevant)
    received={int(row.line_id):int(row.received or 0) for row in db.session.execute(select(totals))}
    for row in values:
        allowed=min(int(row.ordered),int(row.confirmed)) if row.responded else int(row.ordered)
        outstanding=max(allowed-received.get(int(row.line_id),0),0)
        if int(requested_by_line[int(row.line_id)])>outstanding:
            raise ReceiptBalanceError(f"PO line {row.line_id} has only {outstanding:,} units available for physical receiving after its existing local and Shipment receipts. No additional stock was saved.")
