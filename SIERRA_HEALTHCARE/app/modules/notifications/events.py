from __future__ import annotations

from dataclasses import dataclass


CATEGORY_TASK = "TASK"
CATEGORY_PROCUREMENT = "PROCUREMENT"
CATEGORY_SHIPMENT = "SHIPMENT"
CATEGORY_WAREHOUSE = "WAREHOUSE"
CATEGORY_INVENTORY = "INVENTORY"
CATEGORY_DELIVERY_REQUEST = "DELIVERY_REQUEST"
CATEGORY_OPERATIONS = "OPERATIONS"
CATEGORY_BOOKING = "BOOKING"
CATEGORY_TRANSFER = "TRANSFER"
CATEGORY_SYSTEM = "SYSTEM"

NOTIFICATION_CATEGORIES = (
    CATEGORY_TASK,
    CATEGORY_PROCUREMENT,
    CATEGORY_SHIPMENT,
    CATEGORY_WAREHOUSE,
    CATEGORY_INVENTORY,
    CATEGORY_DELIVERY_REQUEST,
    CATEGORY_OPERATIONS,
    CATEGORY_BOOKING,
    CATEGORY_TRANSFER,
    CATEGORY_SYSTEM,
)

PRESENTATION_ACTIVITY = "ACTIVITY"
PRESENTATION_ACTION_REQUIRED = "ACTION_REQUIRED"
PRESENTATION_WARNING = "WARNING"
PRESENTATION_COMPLETED = "COMPLETED"
NOTIFICATION_PRESENTATION_TYPES = (
    PRESENTATION_ACTIVITY,
    PRESENTATION_ACTION_REQUIRED,
    PRESENTATION_WARNING,
    PRESENTATION_COMPLETED,
)


@dataclass(frozen=True)
class NotificationEventDefinition:
    notification_type: str
    category: str
    presentation_type: str
    title: str
    email_enabled: bool = True
    action_label: str = "View in APEX"


# Centralized business-event catalogue.  Business modules emit these event codes
# after a genuine state change; templates/pages never manufacture notifications.
EVENT_CATALOG: dict[str, NotificationEventDefinition] = {
    "SALES_PO_CREATED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_OPERATIONS, PRESENTATION_ACTION_REQUIRED, "New Purchase Order Added", False, "View PO Summary"),
    "SALES_ORDER_SUBMITTED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_OPERATIONS, PRESENTATION_ACTION_REQUIRED, "Sales Order Pending Approval"),
    "SALES_ORDER_APPROVED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_OPERATIONS, PRESENTATION_COMPLETED, "Sales Order Approved"),
    "SALES_ORDER_REJECTED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_OPERATIONS, PRESENTATION_WARNING, "Sales Order Rejected"),
    "DELIVERY_REQUEST_CHANGES": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_ACTION_REQUIRED, "Warehouse Revision Requested"),
    "DELIVERY_REQUEST_REVISED": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_ACTION_REQUIRED, "Revised Warehouse Reply"),
    # Task collaboration
    "TASK_CREATED": NotificationEventDefinition("TASK_ASSIGNMENT", CATEGORY_TASK, PRESENTATION_ACTION_REQUIRED, "New Task Assigned", True, "Open Task"),
    "TASK_REASSIGNED": NotificationEventDefinition("TASK_ASSIGNMENT", CATEGORY_TASK, PRESENTATION_ACTION_REQUIRED, "Task Reassigned", True, "Open Task"),
    "TASK_REPLY": NotificationEventDefinition("TASK_REPLY", CATEGORY_TASK, PRESENTATION_ACTIVITY, "Task Reply", True, "View Conversation"),
    "TASK_COMPLETED": NotificationEventDefinition("TASK_STATUS", CATEGORY_TASK, PRESENTATION_COMPLETED, "Task Completed", True, "Open Task"),
    "TASK_CANCELLED": NotificationEventDefinition("TASK_STATUS", CATEGORY_TASK, PRESENTATION_WARNING, "Task Cancelled", True, "Open Task"),
    # Procurement / supplier lifecycle
    "FACTORY_PROGRESS_UPDATED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_ACTIVITY, "Factory progress updated", False, "View Order"),
    "FACTORY_ORDER_PLACED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_ACTION_REQUIRED, "Factory Order Request", False, "View Order"),
    "FACTORY_ORDER_AMENDED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_ACTION_REQUIRED, "Factory PO Amended", False, "View Order"),
    "FACTORY_ORDER_ACCEPTED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_ACTIVITY, "Factory PO Accepted", False, "View Order"),
    "FACTORY_ORDER_REJECTED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_WARNING, "Factory PO Rejected", False, "View Order"),
    "FACTORY_ORDER_EDIT_REQUESTED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_ACTION_REQUIRED, "Factory Requested PO Corrections", False, "View Order"),
    "FACTORY_ORDER_RESUBMITTED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_ACTION_REQUIRED, "Corrected PO Returned to Factory", False, "View Order"),
    "FACTORY_ORDER_CANCELLED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_COMPLETED, "Factory Cancellation Approved", False, "View Order"),
    "FACTORY_QUANTITY_APPROVAL_REQUIRED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_ACTION_REQUIRED, "Awaiting Requester Confirmation", False, "Review Factory Proposal"),
    "FACTORY_QUANTITY_REQUESTER_DECISION": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_ACTION_REQUIRED, "Requester Decision on Factory Response", False, "View Order"),
    "FACTORY_RESPONSE_ACCEPTED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_COMPLETED, "Factory Response Accepted", False, "View Order"),
    "FACTORY_LOCAL_DISPATCHED": NotificationEventDefinition("WAREHOUSE_RECEIVING", CATEGORY_WAREHOUSE, PRESENTATION_ACTION_REQUIRED, "Local Factory Dispatch", False, "Receive Goods"),
    "PO_CREATED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_ACTIVITY, "PO Created"),
    "PO_SENT": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_ACTIVITY, "PO Sent to Supplier"),
    "SUPPLIER_CONFIRMED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_COMPLETED, "Supplier Confirmed"),
    "SHORTFALL_IDENTIFIED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_ACTION_REQUIRED, "Supplier Shortfall Identified"),
    "CANCELLATION_REQUESTED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_ACTION_REQUIRED, "Cancellation Requested"),
    "CANCELLATION_APPROVED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_COMPLETED, "Cancellation Approved"),
    "CANCELLATION_REJECTED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_PROCUREMENT, PRESENTATION_WARNING, "Cancellation Rejected"),
    "DISPATCH_CREATED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_SHIPMENT, PRESENTATION_ACTIVITY, "Shipment Created"),
    "SHIPMENT_DISPATCHED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_SHIPMENT, PRESENTATION_ACTIVITY, "Shipment Dispatched"),
    "SHIPMENT_ETA_UPDATED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_SHIPMENT, PRESENTATION_ACTIVITY, "Shipment ETA Updated", True, "View Shipment"),
    "SHIPMENT_DATES_UPDATED": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_SHIPMENT, PRESENTATION_ACTIVITY, "Shipment Dates Updated", True, "View Shipment"),
    "SHIPMENT_IN_TRANSIT": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_SHIPMENT, PRESENTATION_ACTIVITY, "Shipment In Transit"),
    "SHIPMENT_ARRIVED_PORT": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_SHIPMENT, PRESENTATION_ACTIVITY, "Shipment Arrived at Port"),
    "SHIPMENT_CLEARED_PORT": NotificationEventDefinition("PROCUREMENT_ACTION", CATEGORY_SHIPMENT, PRESENTATION_COMPLETED, "Shipment Cleared From Port"),
    "SHIPMENT_ON_WAY_WAREHOUSE": NotificationEventDefinition("WAREHOUSE_RECEIVING", CATEGORY_WAREHOUSE, PRESENTATION_ACTIVITY, "Shipment On The Way To Warehouse"),
    "SHIPMENT_READY_RECEIVING": NotificationEventDefinition("WAREHOUSE_RECEIVING", CATEGORY_WAREHOUSE, PRESENTATION_ACTION_REQUIRED, "Shipment Ready for Receiving"),
    "SHIPMENT_RECEIVED": NotificationEventDefinition("WAREHOUSE_RECEIVING", CATEGORY_WAREHOUSE, PRESENTATION_COMPLETED, "Shipment Received"),
    "STOCK_PENDING_ALLOCATION": NotificationEventDefinition("WAREHOUSE_RECEIVING", CATEGORY_WAREHOUSE, PRESENTATION_ACTION_REQUIRED, "Stock Pending Allocation"),
    "WAREHOUSE_ALLOCATION_COMPLETED": NotificationEventDefinition("WAREHOUSE_RECEIVING", CATEGORY_WAREHOUSE, PRESENTATION_COMPLETED, "Warehouse Allocation Completed"),
    # Delivery request lifecycle
    "DELIVERY_REQUEST_CREATED": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_ACTION_REQUIRED, "New Delivery Request"),
    "DELIVERY_REQUEST_FIRST_APPROVAL": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_ACTION_REQUIRED, "Original Delivery Request Awaiting Approval"),
    "DELIVERY_REQUEST_FIRST_APPROVED": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_ACTION_REQUIRED, "Approved Delivery Request for Warehouse"),
    "DELIVERY_REQUEST_FIRST_REJECTED": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_WARNING, "Original Delivery Request Rejected"),
    "DELIVERY_REQUEST_FIRST_RETURNED": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_ACTION_REQUIRED, "Delivery Request Returned for Edit"),
    "DELIVERY_REQUEST_FIRST_EDITED": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_ACTIVITY, "Original Delivery Request Edited"),
    "DELIVERY_REQUEST_RESPONSE": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_ACTIVITY, "Delivery Request Response"),
    "DELIVERY_REQUEST_AWAITING_APPROVAL": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_ACTION_REQUIRED, "Delivery Request Awaiting Your Approval"),
    "DELIVERY_REQUEST_AUTO_APPROVED": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_COMPLETED, "Delivery Request Auto Approved"),
    "DELIVERY_REQUEST_ACCEPTED": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_COMPLETED, "Delivery Request Accepted"),
    "DELIVERY_REQUEST_REJECTED": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_WARNING, "Delivery Request Rejected"),
    "DELIVERY_REQUEST_WAREHOUSE_REJECTED": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_WARNING, "Rejected by Warehouse"),
    "DELIVERY_REQUEST_UNABLE": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_WARNING, "Unable to Supply"),
    "DELIVERY_REQUEST_EXPIRED": NotificationEventDefinition("DELIVERY_REQUEST", CATEGORY_DELIVERY_REQUEST, PRESENTATION_WARNING, "Delivery Request Expired"),
    # Operations / booking lifecycle
    "BOOKING_CREATED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_BOOKING, PRESENTATION_ACTIVITY, "Booking Created"),
    "BATCH_ALLOCATED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_BOOKING, PRESENTATION_COMPLETED, "Batch Allocated"),
    "BOOKING_DELIVERED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_BOOKING, PRESENTATION_COMPLETED, "Booking Delivered"),
    "BOOKING_CANCELLED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_BOOKING, PRESENTATION_WARNING, "Booking Cancelled"),
    # Transfer lifecycle
    "TRANSFER_OUT_CONFIRMED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_TRANSFER, PRESENTATION_COMPLETED, "Transfer Out Confirmed"),
    "TRANSFER_RETURN_CONFIRMED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_TRANSFER, PRESENTATION_COMPLETED, "Transfer Return Confirmed"),
    # Important inventory state changes only
    "SFDA_CLEARED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_INVENTORY, PRESENTATION_COMPLETED, "Stock SFDA Cleared"),
    "STOCK_ISSUE_FLAGGED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_INVENTORY, PRESENTATION_WARNING, "Stock Issue Flagged"),
    "STOCK_ISSUE_RESOLVED": NotificationEventDefinition("OPERATIONS_ACTION", CATEGORY_INVENTORY, PRESENTATION_COMPLETED, "Stock Issue Resolved"),
}


def event_definition(event_code: str) -> NotificationEventDefinition:
    key = str(event_code or "").strip().upper()
    try:
        return EVENT_CATALOG[key]
    except KeyError as exc:
        raise ValueError(f"Unsupported notification business event: {key or 'EMPTY'}") from exc
