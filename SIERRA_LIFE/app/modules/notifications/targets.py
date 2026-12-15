from __future__ import annotations

from flask import url_for
from sqlalchemy import select

from SIERRA_LIFE.app.extensions import db


def notification_target_url(*, target_action: str, source_id: int | None, task_id: int | None = None, task_message_id: int | None = None, external: bool = False, workspace: str | None = None) -> str:
    """Resolve a canonical authenticated APEX deep-link from controlled event metadata."""
    action = str(target_action or "").upper()
    source_id = int(source_id) if source_id is not None else None
    task_id = int(task_id) if task_id is not None else None
    kwargs = {"_external": external}
    if action.startswith("DELIVERY_") or action == "TASK_DETAIL":
        from SIERRA_LIFE.app.federation import WORKSPACE
        kwargs["origin_workspace"] = workspace if workspace in {"healthcare", "life"} else WORKSPACE
    shared_kwargs = dict(kwargs)
    if workspace in {"healthcare", "life"}:
        shared_kwargs["workspace"] = workspace
    if action == "TASK_DETAIL" and task_id:
        return url_for("tasks.task_details", task_id=task_id, _anchor=f"task-message-{int(task_message_id)}" if task_message_id else "conversation", **shared_kwargs)
    if action == "SALES_LINE_CHANGE" and source_id:
        return url_for("operations.order_tracking", open_line=source_id, **kwargs)
    if action == "SALES_ORDER_APPROVAL" and source_id:
        return url_for('operations.approval_details', request_id=source_id, **kwargs)
    if action == "DELIVERY_WAREHOUSE_REVISION" and source_id:
        return url_for('delivery_requests.prepare_offer', request_id=source_id, **kwargs)
    if action == "DELIVERY_WAREHOUSE_REVIEW" and source_id:
        return url_for("delivery_requests.request_details", request_id=source_id, **kwargs)
    if action == "DELIVERY_FIRST_APPROVAL" and source_id:
        return url_for("delivery_requests.approval_details", request_id=source_id, **kwargs)
    if action == "DELIVERY_REQUESTER_EDIT" and source_id:
        return url_for("delivery_requests.requester_edit", request_id=source_id, **kwargs)
    if action == "DELIVERY_REQUESTER_REVIEW" and source_id:
        return url_for("delivery_requests.operations_request_details", request_id=source_id, _anchor="warehouse-response", **kwargs)
    if action == "WAREHOUSE_RECEIPT" and source_id:
        return url_for("warehouse_receipts.list_receipts", open_shipment=source_id, **kwargs)
    if action == "LOCAL_FACTORY_RECEIPT" and source_id:
        return url_for("local_factory_receiving.local_order_details", po_id=source_id, **kwargs)
    if action == "PENDING_ALLOCATION" and source_id:
        return url_for("inventory.allocate_pending_line", line_id=source_id, **kwargs)
    if action == "INVENTORY_DETAIL" and source_id:
        return url_for("inventory.list_inventory", open_inventory=source_id, **kwargs)
    if action == "SHIPMENT_STATUS" and source_id:
        return url_for("shipments.upcoming_shipments", open=source_id, **kwargs)
    if action == "BOOKING_DETAIL" and source_id:
        return url_for("operations.booked_qty", open_booking=source_id, **kwargs)
    if action == "TRANSFER_OUT" and source_id:
        return url_for("transfer_out.list_transfers", open_transfer=source_id, **kwargs)
    if action == "TRANSFER_RETURN" and source_id:
        from SIERRA_LIFE.app.modules.transfer_out.models import TransferOutReturn
        transfer_out_id = db.session.execute(
            select(TransferOutReturn.transfer_out_id).where(TransferOutReturn.id == source_id)
        ).scalar_one_or_none()
        if transfer_out_id:
            return url_for("transfer_out.list_transfers", open_transfer=int(transfer_out_id), **kwargs)
    if action == "FACTORY_DELIVERY" and source_id:
        return url_for("flow.shipping",po_id=source_id,_external=external)
    if action == "FACTORY_DISPATCH_REQUEST" and source_id:
        return url_for("flow.dispatch_requests",selected=source_id,_external=external)
    if action == "FACTORY_ORDER" and source_id:
        return url_for("factory.order_details", po_id=source_id, **kwargs)
    if action == "FACTORY_QUANTITY_PROPOSAL" and source_id:
        return url_for("factory_proposals.proposal_details", proposal_id=source_id, **shared_kwargs)
    if action == "PROCUREMENT_ORDER" and source_id:
        return url_for("procurement.purchase_orders", open=source_id, **kwargs)
    if action == "PROCUREMENT_OPEN_ORDER" and source_id:
        return url_for("procurement.open_orders", open=source_id, **kwargs)
    if action == "PROCUREMENT_SHORTFALL" and source_id:
        return url_for("procurement.shortfall_orders", open_shortfall=source_id, **kwargs)
    if action == "PROCUREMENT_MY_ORDER" and source_id:
        return url_for("procurement.my_orders", open=source_id, **kwargs)
    if action == "PROCUREMENT_RETURNED_ORDER" and source_id:
        return url_for("procurement_returned.editor", po_id=source_id, **kwargs)
    if action == "PROCUREMENT_CANCELLATION_REVIEW" and source_id:
        return url_for("procurement.review_cancellation_page", request_id=source_id, **kwargs)
    return url_for("notifications.list_notifications", **shared_kwargs)
