"""Review every authorized customer request without converting old commitments.

FactoryFlow and pre-upgrade responses retain their own canonical records. This
module only joins their parent queues; an old request is never manufactured or
confirmed merely because somebody opened the review screen.
"""
from flask import request
from flask_login import current_user
from sqlalchemy import exists, false, func, select
from sqlalchemy.orm import aliased

from ...core.security import module_permissions
from ...extensions import db
from ..procurement.models import PurchaseOrder as PO, PurchaseOrderLine as POL
from .common import scope
from .master_models import FactoryItem


def hidden_legacy_lines(po_id):
    """Whole-parent legacy views must not disclose another assigned line."""
    line=aliased(POL)
    product=aliased(FactoryItem)
    return (select(line.id).outerjoin(product,product.item_id==line.item_id)
        .where(line.purchase_order_id==po_id,line.added_version<=PO.issued_version,
               func.coalesce(scope(product.line_id),False).is_(False)))


def legacy_requests(queue='requests',exclude=None):
    from ..factory.queries import orders_statement
    if queue!='requests' or not module_permissions(current_user,'factory_order_requests').view:
        return select(PO).where(false())
    status=request.args.get('status','') if exclude!='status' else ''
    if status=='SETUP':
        return select(PO).where(false())
    status={'PENDING':'WAITING','PROPOSED':'AWAITING_REQUESTER_CONFIRMATION'}.get(status,status)
    stmt=orders_statement(current_user,queue='requests',search=request.args.get('q','').strip()[:120],
        status=status).order_by(None)
    # Old detail pages contain the complete parent. Keep their established
    # supplier/customer boundary and require all issued lines to be visible.
    stmt=stmt.where(~hidden_legacy_lines(PO.id).correlate(PO).exists())
    if request.args.get('po_id',type=int):stmt=stmt.where(PO.id==request.args.get('po_id',type=int))
    if request.args.get('child_id') or request.args.get('risk'):return stmt.where(false())
    matching=select(POL.id).outerjoin(FactoryItem,FactoryItem.item_id==POL.item_id).where(
        POL.purchase_order_id==PO.id,POL.added_version<=PO.issued_version)
    selected=False
    for key,column in [('line_id',FactoryItem.line_id),('item_id',POL.item_id)]:
        value=request.args.get(key,type=int)
        if key!=exclude and value:
            matching=matching.where(column==value);selected=True
    return stmt.where(matching.correlate(PO).exists()) if selected else stmt


def can_route_unanswered(po_id):
    """Used only inside the verified signed-inbox transaction.

    An already-mapped but unanswered PO is still a new manufacturing request.
    Real historical replies, proposals and dispatches continue on their prior
    workflow and remain visible in the combined review queue.
    """
    from ..procurement.models import SupplierResponseLine, PurchaseOrderDispatch
    from ..procurement.confirmation_models import SupplierConfirmationEvent
    from ..factory.lifecycle_models import FactoryOrderRequest
    from ..factory.proposal_models import FactoryQuantityProposal
    from .models import Work
    return bool(db.session.scalar(select(PO.id).where(PO.id==po_id,PO.issued_version>0,
        PO.status.in_(('OPEN','WAITING_SUPPLIER_REVIEW')),
        ~exists(select(Work.id).where(Work.po_id==PO.id)),
        ~exists(select(POL.id).join(SupplierResponseLine,SupplierResponseLine.purchase_order_line_id==POL.id)
            .where(POL.purchase_order_id==PO.id,SupplierResponseLine.response_recorded.is_(True))),
        ~exists(select(SupplierConfirmationEvent.id).where(SupplierConfirmationEvent.purchase_order_id==PO.id)),
        ~exists(select(PurchaseOrderDispatch.id).where(PurchaseOrderDispatch.purchase_order_id==PO.id)),
        ~exists(select(FactoryQuantityProposal.id).where(FactoryQuantityProposal.purchase_order_id==PO.id)),
        ~exists(select(FactoryOrderRequest.id).where(FactoryOrderRequest.purchase_order_id==PO.id,
            FactoryOrderRequest.review_status.not_in(('NEW',)))))))
