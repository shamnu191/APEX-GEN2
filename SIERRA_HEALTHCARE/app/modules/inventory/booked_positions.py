"""Physical Booked Qty from canonical source reservations, never PO commitments.

One row per committed source position. Bookings retain their independent Sales
PO commitment even when this stream has no stock for them. No ledger is added.
"""

from apex_runtime.sql_cte import materialized_cte
from sqlalchemy import BigInteger, String, case, cast, false, func, literal, select, union_all
from sqlalchemy.orm import aliased
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt as I, InventoryStockRemoval
from SIERRA_HEALTHCARE.app.modules.operations.models import (
    OperationsBooking as B, OperationsBatchAllocation as A, OperationsBatchAllocationLine as P,
    OperationsOrderLine as L, OperationsOrder as O)
from SIERRA_HEALTHCARE.app.modules.asn_booking.models import ASNBooking
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate, scope_for_user


def booking_positions_statement(user=None, *, booking_ids=None, allocation_ids=None,item_ids=None):
    from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut, TransferOutLine
    position=P
    if allocation_ids is not None or item_ids is not None or booking_ids is not None:
        selected=select(P)
        if allocation_ids is not None:selected=selected.where(P.inventory_allocation_id.in_(allocation_ids))
        if item_ids is not None:selected=selected.where(P.inventory_receipt_id.in_(select(I.id).where(I.item_id.in_(item_ids))))
        if booking_ids is not None:selected=selected.where(P.allocation_id.in_(select(A.id).where(A.operations_booking_id.in_(booking_ids))))
        # The correlated legacy-issued test is expensive. Fence the exact raw
        # positions first so PostgreSQL cannot evaluate it for unrelated owners.
        position=aliased(P,materialized_cte(selected.cte()))
    issued=(select(TransferOutLine.transfer_out_id, TransferOutLine.inventory_receipt_location_id.label('source_id'),
        func.sum(TransferOutLine.quantity).label('quantity')).join(TransferOut,TransferOut.id==TransferOutLine.transfer_out_id)
        .where(TransferOut.status=='Confirmed',
            TransferOutLine.inventory_receipt_location_id.in_(allocation_ids) if allocation_ids is not None else True,
            TransferOutLine.inventory_receipt_location_id.in_(select(position.inventory_allocation_id).join(I,I.id==position.inventory_receipt_id).where(I.item_id.in_(item_ids))) if item_ids is not None else True,
            TransferOutLine.transfer_out_id.in_(select(B.transfer_out_id).where(B.id.in_(booking_ids))) if booking_ids is not None else True)
        .group_by(TransferOutLine.transfer_out_id,TransferOutLine.inventory_receipt_location_id).subquery())
    # New partial issues are recorded per exact child position. The historical
    # transfer fallback remains for legacy ACTIVE rows awaiting reconciliation.
    progress_parent=aliased(A,name='booked_progress_parent')
    progress_child=aliased(P,name='booked_progress_child')
    has_progress=(select(progress_child.id).join(progress_parent,progress_parent.id==progress_child.allocation_id)
        .where(progress_parent.operations_booking_id==B.id,progress_child.issued_qty>0).correlate(B).exists())
    # Once an owner has exact issued evidence, that evidence also governs a
    # later allocation at a previously used source. An old header Transfer Out
    # must never be deducted from the new child's still-unissued reservation.
    used=case((has_progress,position.issued_qty),else_=func.coalesce(issued.c.quantity,0))
    quantity=func.greatest(0,position.allocated_qty-used)
    stmt=(select(literal('booking').label('kind'),position.id.label('position_id'),B.booking_header_id.label('parent_id'),
        B.id.label('booking_id'),B.operations_entry_id,L.line_number,O.external_po_number.label('po_number'),
        ASNBooking.asn_number,func.coalesce(ASNBooking.asn_number,B.booking_ref).label('reference'),B.booking_ref,
        B.booked_qty.label('committed_qty'),B.created_by,B.created_at,B.delivery_date,
        func.coalesce(ASNBooking.status,'Awaiting Delivery').label('display_status'),
        position.inventory_allocation_id.label('allocation_id'),position.inventory_receipt_id.label('receipt_id'),position.location_id,
        I.item_id,quantity.label('quantity'),A.id.label('group_id'))
        .select_from(position).join(A,A.id==position.allocation_id).join(B,B.id==A.operations_booking_id)
        .join(L,L.id==B.operations_entry_id).join(O,O.id==L.operations_order_id)
        .join(I,I.id==position.inventory_receipt_id).outerjoin(ASNBooking,ASNBooking.id==B.booking_header_id)
        .outerjoin(InventoryStockRemoval,InventoryStockRemoval.inventory_receipt_id==I.id)
        .outerjoin(issued,(issued.c.transfer_out_id==B.transfer_out_id)&(issued.c.source_id==position.inventory_allocation_id))
        .where(A.status=='ACTIVE',quantity>0,InventoryStockRemoval.id.is_(None),I.inventory_reset_run_id.is_(None)))
    allowed = getattr(user, 'warehouse_ids', None)
    if allowed is not None:
        stmt = stmt.where(position.location_id.in_(select(Location.id).where(Location.warehouse_id.in_(allowed))))
    if booking_ids is not None:stmt=stmt.where(B.id.in_(booking_ids))
    if allocation_ids is not None:stmt=stmt.where(position.inventory_allocation_id.in_(allocation_ids))
    if item_ids is not None:stmt=stmt.where(I.item_id.in_(item_ids))
    scope=operations_line_scope_predicate(user) if user is not None else None
    return stmt.where(scope) if scope is not None else stmt


def direct_positions_statement(user=None, *, allocation_ids=None,item_ids=None):
    from SIERRA_HEALTHCARE.app.modules.auto_allocation.direct_models import (
        DirectAllocation as H,DirectAllocationLine as D,DirectAllocationPosition as Q)
    nil=lambda:cast(literal(None),BigInteger)
    stmt=(select(literal('direct').label('kind'),Q.id.label('position_id'),H.id.label('parent_id'),
        D.id.label('booking_id'),nil().label('operations_entry_id'),D.line_number,D.po_number,
        cast(literal(None),String).label('asn_number'),H.reference,H.reference.label('booking_ref'),
        D.requested_qty.label('committed_qty'),H.created_by,H.created_at,cast(literal(None),B.delivery_date.type).label('delivery_date'),
        literal('ACTIVE').label('display_status'),Q.inventory_allocation_id.label('allocation_id'),
        Q.inventory_receipt_id.label('receipt_id'),Q.location_id,I.item_id,Q.allocated_qty.label('quantity'),
        H.id.label('group_id')).select_from(Q).join(D,D.id==Q.line_id).join(H,H.id==D.allocation_id)
        .join(I,I.id==Q.inventory_receipt_id).outerjoin(InventoryStockRemoval,InventoryStockRemoval.inventory_receipt_id==I.id)
        .where(H.status=='ACTIVE',Q.allocated_qty>0,InventoryStockRemoval.id.is_(None),I.inventory_reset_run_id.is_(None)))
    allowed = getattr(user, 'warehouse_ids', None)
    if allowed is not None:
        stmt = stmt.where(Q.location_id.in_(select(Location.id).where(Location.warehouse_id.in_(allowed))))
    # Direct entries have no authorized Sales Area assignment.
    if user is not None and scope_for_user(user).restricted:stmt=stmt.where(false())
    if allocation_ids is not None:stmt=stmt.where(Q.inventory_allocation_id.in_(allocation_ids))
    if item_ids is not None:stmt=stmt.where(I.item_id.in_(item_ids))
    return stmt


def physical_booked_positions(user=None,name='physical_booked_positions',*,item_ids=None,allocation_ids=None):
    return union_all(booking_positions_statement(user,item_ids=item_ids,allocation_ids=allocation_ids),
                     direct_positions_statement(user,item_ids=item_ids,allocation_ids=allocation_ids)).subquery(name)


def booked_by_item(user=None,*,name='physical_booked_by_item',warehouse_id=None,item_ids=None):
    positions=physical_booked_positions(user,name+'_sources',item_ids=item_ids)
    stmt=select(positions.c.item_id,func.sum(positions.c.quantity).label('booked_qty'))
    if warehouse_id:stmt=stmt.join(Location,Location.id==positions.c.location_id).where(Location.warehouse_id==int(warehouse_id))
    return stmt.group_by(positions.c.item_id).subquery(name)


def booked_by_source(user=None,*,item_id=None,item_ids=None,allocation_ids=None,name='physical_booked_by_source'):
    if item_id is not None:item_ids=[item_id]
    positions=physical_booked_positions(user,name+'_sources',item_ids=item_ids,allocation_ids=allocation_ids)
    stmt=select(positions.c.allocation_id,func.sum(positions.c.quantity).label('booked_qty'))
    if item_id is not None:stmt=stmt.where(positions.c.item_id==item_id)
    return stmt.group_by(positions.c.allocation_id).subquery(name)


def physical_booked_total(user):
    from SIERRA_HEALTHCARE.app.extensions import db
    positions=physical_booked_positions(user)
    return int(db.session.scalar(select(func.coalesce(func.sum(positions.c.quantity),0))) or 0)
