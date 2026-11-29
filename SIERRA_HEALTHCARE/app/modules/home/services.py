from __future__ import annotations
from SIERRA_HEALTHCARE.app.modules.inventory.queries import _active_stock_predicate

from dataclasses import dataclass
from datetime import timedelta

from flask import url_for
from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_aggregates import effective_doe_qty_subquery
from sqlalchemy import case, distinct, func, select

from SIERRA_HEALTHCARE.app.core.models import AuditEvent, User
from SIERRA_HEALTHCARE.app.core.navigation import authorized_navigation
from SIERRA_HEALTHCARE.app.core.workflow_actionability import action_required_predicate
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.timezone import business_now, business_today
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DELIVERY_REQUEST_AWAITING_RESPONSE,
    DELIVERY_REQUEST_PENDING,
    DELIVERY_REQUEST_PENDING_WAREHOUSE,
    DeliveryRequest,
    DeliveryRequestLine,
)
from SIERRA_HEALTHCARE.app.modules.email_connections.models import EMAIL_CONNECTION_CONNECTED, UserEmailConnection
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, STOCK_ISSUE_ACTIVE
from SIERRA_HEALTHCARE.app.modules.inventory.sfda import SFDA_PENDING
from SIERRA_HEALTHCARE.app.modules.notifications.models import Notification
from SIERRA_HEALTHCARE.app.modules.notifications.workspace_scope import notification_workspace_predicate
from SIERRA_HEALTHCARE.app.modules.notifications.presentation import notification_presentation
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsBooking, OperationsOrderLine
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import active_booked_qty_subquery, active_on_hold_qty_subquery
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate, sales_profile_for_user
from SIERRA_HEALTHCARE.app.modules.procurement.models import (
    PO_STATUS_CANCELLED,
    PO_STATUS_CANCELLATION_REQUESTED,
    PO_STATUS_DRAFT,
    PO_STATUS_FULL_DISPATCH,
    PO_STATUS_IN_TRANSIT,
    PO_STATUS_OPEN,
    PO_STATUS_PARTIAL_ARRIVED,
    PO_STATUS_PARTIAL_DISPATCH,
    PO_STATUS_PARTIALLY_CANCELLED,
    PO_STATUS_RECEIVED_WAREHOUSE,
    PO_STATUS_SUPPLIER_CONFIRMED,
    PO_STATUS_SUPPLIER_PARTIALLY_CONFIRMED,
    PO_STATUS_WAITING_SUPPLIER_REVIEW,
    PurchaseOrder,
    PurchaseOrderCancellationRequest,
)
from SIERRA_HEALTHCARE.app.modules.shipments.models import (
    SHIPMENT_ARRIVED_WAREHOUSE,
    SHIPMENT_CLEARED_PORT,
    SHIPMENT_IN_TRANSIT,
    SHIPMENT_RECEIVED_WAREHOUSE,
    Shipment,
    WarehouseReceipt,
)
from SIERRA_HEALTHCARE.app.modules.tasks.models import TASK_ACTION_REQUIRED_STATUSES, Task
from SIERRA_HEALTHCARE.app.modules.tasks.assignments import assigned_task_predicate


OPEN_TASK_STATUSES = TASK_ACTION_REQUIRED_STATUSES
_METRIC_ICON_BY_KEY = {
    "open_tasks":"tasks", "unread_notifications":"bell", "overdue_tasks":"warning", "action_notifications":"warning",
    "active_users":"users", "active_orders":"purchase-order", "admin_in_transit":"shipment", "admin_cleared":"receiving",
    "pending_allocation":"allocation", "delivery_review":"delivery", "admin_sfda_pending":"clock-file", "flagged_batches":"warning",
    "draft_po":"file-plus", "supplier_review":"clock-file", "open_orders":"open-file", "cancel_reviews":"warning",
    "upcoming_shipments":"shipment", "in_transit":"shipment", "my_orders":"order-request", "warehouse_in_transit":"shipment",
    "cleared_port":"receiving", "ready_receipt":"receiving", "warehouse_pending_allocation":"allocation",
    "warehouse_delivery_requests":"delivery", "sfda_pending":"clock-file", "stock_issues":"warning",
    "open_ops_lines":"tracking", "scheduled_week":"booked", "booked_pending":"booked", "ops_delivery_pending":"delivery",
}
ACTIVE_PO_STATUSES = (
    PO_STATUS_OPEN,
    PO_STATUS_SUPPLIER_CONFIRMED,
    PO_STATUS_SUPPLIER_PARTIALLY_CONFIRMED,
    PO_STATUS_PARTIAL_DISPATCH,
    PO_STATUS_FULL_DISPATCH,
    PO_STATUS_IN_TRANSIT,
    PO_STATUS_PARTIAL_ARRIVED,
    PO_STATUS_CANCELLATION_REQUESTED,
    PO_STATUS_PARTIALLY_CANCELLED,
)


@dataclass(frozen=True)
class DashboardIdentity:
    display_name: str
    role_label: str
    access_type: str
    intro: str
    initials: str
    email_connected: bool


def _scalar_count(stmt) -> int:
    return int(db.session.execute(stmt).scalar_one() or 0)


def _metric(key: str, label: str, value: int, *, icon: str, tone: str, endpoint: str, params: dict | None = None, caption: str = "") -> dict:
    return {
        "key": key,
        "label": label,
        "value": int(value or 0),
        "icon": _METRIC_ICON_BY_KEY.get(key, icon),
        "tone": tone,
        "endpoint": endpoint,
        "params": params or {},
        "caption": caption,
    }


def _permissions(user) -> dict[str, bool]:
    keys = (
        "admin_audit", "admin_stock_activity", "inventory", "pending_allocation", "warehouse_receipt", "warehouse_delivery_requests",
        "transfer_out", "transfer_return", "warehouse_3d",
        "procurement_my_orders", "procurement_create_po", "procurement_pending_orders", "procurement_open_orders",
        "procurement_shortfall_orders", "procurement_upcoming_shipments", "procurement_purchase_orders",
        "operations_order_tracking", "operations_booked_qty", "operations_delivery_request",
    )
    return {key: bool(module_permissions(user, key).view) for key in keys}


def dashboard_identity(user, perms: dict[str, bool]) -> DashboardIdentity:
    from SIERRA_HEALTHCARE.app.core.identity_presentation import display_name as readable_name
    profile = sales_profile_for_user(user)
    if getattr(user, "is_admin", False):
        display_name = readable_name(user)
        role = "Administrator"
        access_type = "Full ERP access"
        intro = "Operational overview across procurement, warehouse, inventory and team activity."
    elif profile is not None:
        display_name = readable_name(user, preferred=profile.display_name)
        role = profile.role_label
        access_type = "Sales workspace"
        intro = (
            "Your team’s pending orders, delivery requests and scheduled work."
            if profile.sales_role == "SUPERVISOR"
            else "Your pending orders, delivery requests and scheduled work."
        )
    else:
        display_name = readable_name(user)
        if any(perms.get(key) for key in ("warehouse_receipt", "pending_allocation", "warehouse_delivery_requests", "transfer_out", "warehouse_3d")):
            role = "Warehouse"
            access_type = "Warehouse operations"
            intro = "Review incoming shipments, allocations and stock actions requiring attention."
        elif any(perms.get(key) for key in ("procurement_create_po", "procurement_pending_orders", "procurement_open_orders", "procurement_purchase_orders")):
            role = "Procurement"
            access_type = "Procurement operations"
            intro = "Track purchase orders, supplier progress and shipments."
        elif any(perms.get(key) for key in ("operations_order_tracking", "operations_booked_qty", "operations_delivery_request")):
            role = "Operations"
            access_type = "Operations workspace"
            intro = "Track open order lines, bookings and delivery-request activity."
        else:
            role = "ERP User"
            access_type = "Staff workspace"
            intro = "Your open work, notifications and authorized ERP shortcuts."

    words = [word for word in display_name.replace("-", " ").split() if word]
    initials = "".join(word[0] for word in words[:2]).upper() or str(user.username[:1]).upper()
    connected = _scalar_count(
        select(func.count(UserEmailConnection.id)).where(
            UserEmailConnection.user_id == int(user.id),
            UserEmailConnection.connection_status == EMAIL_CONNECTION_CONNECTED,
        )
    ) > 0
    return DashboardIdentity(display_name, role, access_type, intro, initials, connected)


def task_summary(user) -> tuple[dict, ...]:
    uid = int(user.id)
    rows = list(db.session.execute(
        select(Task)
        .where(assigned_task_predicate(uid), action_required_predicate("tasks", Task.status))
        .order_by(Task.created_at.desc(), Task.id.desc())
        .limit(6)
    ).scalars())
    return tuple({
        "id": int(row.id),
        "ref": row.task_ref,
        "title": row.title,
        "priority": row.priority,
        "status": row.status,
        "created_at": row.created_at,
        "due_date": row.due_date,
        "created_by": row.created_by.username if row.created_by else "System",
    } for row in rows)


def notification_summary(user) -> tuple[dict, ...]:
    uid = int(user.id)
    rows = list(db.session.execute(
        select(Notification)
        .where(Notification.recipient_user_id == uid, notification_workspace_predicate(user),
               Notification.target_action.is_distinct_from('SALES_PO_NEW'))
        .order_by(Notification.is_read.asc(), Notification.created_at.desc(), Notification.id.desc())
        .limit(6)
    ).scalars())
    result = []
    for row in rows:
        presentation = notification_presentation(row.notification_type, row.presentation_type)
        result.append({
            "id": int(row.id),
            "title": row.display_title,
            "message": row.display_message,
            "reference": row.display_reference,
            "category": str(row.category or "System").replace("_", " ").title(),
            "presentation": presentation,
            "is_read": bool(row.is_read),
            "created_at": row.created_at,
        })
    return tuple(result)


def recent_admin_activity(user, perms: dict[str, bool]) -> tuple[dict, ...]:
    if not getattr(user, "is_admin", False) and not perms.get("admin_audit"):
        return tuple()
    rows = list(db.session.execute(
        select(AuditEvent).order_by(AuditEvent.created_at.desc(), AuditEvent.id.desc()).limit(5)
    ).scalars())
    return tuple({
        "id": int(row.id),
        "summary": row.display_summary,
        "module": str(row.module or "System").replace("_", " ").title(),
        "reference": row.display_reference,
        "created_at": row.created_at,
    } for row in rows)


def quick_access(user, identity: DashboardIdentity) -> tuple[dict, ...]:
    modules = authorized_navigation(user)
    flattened: list[dict] = []
    for module in modules:
        for link in module["links"]:
            flattened.append({
                "label": link["label"],
                "icon": link["icon"],
                "endpoint": link["endpoint"],
                "fragment": link.get("fragment") or "",
                "module": module["name"],
                "description": module["description"],
            })

    if identity.role_label in {"Supervisor", "Salesman"}:
        desired = ("Sales Orders", "Request Details", "Delivery Schedule", "Tasks", "Notifications", "Order Request")
    elif identity.role_label == "Warehouse":
        desired = ("Warehouse Receipt", "Pending Allocation", "Delivery Requests", "Transfer Out", "3D Warehouse Map", "Inventory", "Tasks", "Notifications")
    elif identity.role_label == "Procurement":
        desired = ("Create PO", "Pending Orders", "Open Orders", "Purchase Orders", "Shipments", "Order Request", "Tasks", "Notifications")
    elif identity.role_label == "Administrator":
        desired = ("Inventory", "Purchase Orders", "Warehouse Receipt", "Pending Allocation", "Sales Orders", "Tasks", "Notifications", "Dashboard / Audit")
    else:
        desired = ("Tasks", "Notifications", "Inventory", "Sales Orders", "Order Request")

    by_label = {row["label"]: row for row in flattened}
    result: list[dict] = []
    seen: set[str] = set()
    for label in desired:
        row = by_label.get(label)
        if row and row["endpoint"] not in seen:
            result.append(row)
            seen.add(row["endpoint"])
    for row in flattened:
        if len(result) >= 8:
            break
        if row["endpoint"] not in seen:
            result.append(row)
            seen.add(row["endpoint"])
    return tuple(result[:8])


def _task_notification_metrics(user) -> list[dict]:
    uid = int(user.id)
    today = business_today()
    task_counts = db.session.execute(
        select(
            func.count(Task.id).filter(action_required_predicate("tasks", Task.status)).label("open_count"),
            func.count(Task.id).filter(
                action_required_predicate("tasks", Task.status), Task.due_date.is_not(None), Task.due_date < today
            ).label("overdue_count"),
        ).where(assigned_task_predicate(uid))
    ).one()
    open_tasks = int(task_counts.open_count or 0)
    overdue = int(task_counts.overdue_count or 0)
    notification_counts = db.session.execute(
        select(
            func.count(Notification.id).filter(Notification.is_read.is_(False)).label("unread_count"),
            func.count(Notification.id).filter(
                Notification.is_read.is_(False),
                Notification.presentation_type.in_(("ACTION_REQUIRED", "WARNING")),
            ).label("action_count"),
        ).where(Notification.recipient_user_id == uid, notification_workspace_predicate(user))
    ).one()
    unread = int(notification_counts.unread_count or 0)
    action_needed = int(notification_counts.action_count or 0)
    rows = [
        _metric("open_tasks", "Open Tasks", open_tasks, icon="✓", tone="indigo", endpoint="tasks.list_tasks", params={"tab": "mine"}, caption="Assigned to you"),
        _metric("unread_notifications", "Unread Notifications", unread, icon="◉", tone="blue", endpoint="notifications.list_notifications", params={"state": "UNREAD"}, caption="Recent ERP activity"),
    ]
    if overdue:
        rows.append(_metric("overdue_tasks", "Overdue Tasks", overdue, icon="!", tone="danger", endpoint="tasks.list_tasks", params={"tab": "mine"}, caption="Needs attention"))
    if action_needed:
        rows.append(_metric("action_notifications", "Action Needed", action_needed, icon="!", tone="warning", endpoint="notifications.list_notifications", params={"state": "UNREAD", "type": "ACTION_REQUIRED"}, caption="Unread actions"))
    return rows


def _admin_metrics(user, perms: dict[str, bool]) -> list[dict]:
    if not getattr(user, "is_admin", False):
        return []

    # Admin gets a broad but still lightweight command-center snapshot. Each
    # logical table is aggregated once; no business rows are loaded into Python.
    active_users = _scalar_count(
        select(func.count(User.id)).where(User.is_active.is_(True), User.access_status == "ACTIVE")
    )
    pending_orders = _scalar_count(
        select(func.count(PurchaseOrder.id)).where(PurchaseOrder.status.in_(ACTIVE_PO_STATUSES))
    )
    shipment_counts = db.session.execute(
        select(
            func.count(Shipment.id).filter(
                Shipment.is_active.is_(True), Shipment.status == SHIPMENT_IN_TRANSIT
            ).label("transit_count"),
            func.count(Shipment.id).filter(
                Shipment.is_active.is_(True), Shipment.status == SHIPMENT_CLEARED_PORT
            ).label("cleared_count"),
            func.count(Shipment.id).filter(
                Shipment.is_active.is_(True), Shipment.status == SHIPMENT_ARRIVED_WAREHOUSE
            ).label("warehouse_count"),
        )
    ).one()
    pending_alloc = _count_actual_pending_placement()
    pending_dr = _scalar_count(
        select(func.count(DeliveryRequest.id)).where(
            DeliveryRequest.status.in_((DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE))
        )
    )
    inventory_counts = db.session.execute(
        select(
            func.count(InventoryReceipt.id).filter(
                (InventoryReceipt.stock_issue_status == STOCK_ISSUE_ACTIVE) & _active_stock_predicate()
            ).label("flagged_count"),
            func.count(InventoryReceipt.id).filter(
                (InventoryReceipt.sfda_status == SFDA_PENDING) & _active_stock_predicate()
            ).label("sfda_count"),
        )
    ).one()

    return [
        _metric("active_users", "Active Users", active_users, icon="♙", tone="slate", endpoint="admin.users", caption="Current enabled accounts"),
        _metric("active_orders", "Active Purchase Orders", pending_orders, icon="▧", tone="blue", endpoint="procurement.purchase_orders", caption="Open procurement pipeline"),
        _metric("admin_in_transit", "Shipments In Transit", int(shipment_counts.transit_count or 0), icon="→", tone="blue", endpoint="shipments.upcoming_shipments", caption="Currently moving"),
        _metric("admin_cleared", "Cleared from Port", int(shipment_counts.cleared_count or 0), icon="✓", tone="indigo", endpoint="shipments.upcoming_shipments", caption="Inbound follow-up"),
        _metric("pending_allocation", "Pending Allocation", pending_alloc, icon="⌛", tone="warning", endpoint="inventory.pending_allocation", caption="Received stock to place"),
        _metric("delivery_review", "Delivery Requests", pending_dr, icon="⇢", tone="indigo", endpoint="delivery_requests.list_requests", caption="Awaiting warehouse review"),
        _metric("admin_sfda_pending", "SFDA Pending", int(inventory_counts.sfda_count or 0), icon="◷", tone="warning", endpoint="inventory.list_inventory", caption="Inventory pending clearance"),
        _metric("flagged_batches", "Flagged Batches", int(inventory_counts.flagged_count or 0), icon="!", tone="danger", endpoint="inventory.list_inventory", caption="Inventory issues"),
    ]


def _procurement_metrics(user, perms: dict[str, bool]) -> list[dict]:
    relevant = any(perms.get(key) for key in (
        "procurement_my_orders", "procurement_create_po", "procurement_pending_orders", "procurement_open_orders",
        "procurement_shortfall_orders", "procurement_upcoming_shipments", "procurement_purchase_orders",
    ))
    if not relevant:
        return []
    rows: list[dict] = []
    po_counts = db.session.execute(select(
        func.count(PurchaseOrder.id).filter(PurchaseOrder.status == PO_STATUS_DRAFT).label("draft_count"),
        func.count(PurchaseOrder.id).filter(PurchaseOrder.status == PO_STATUS_WAITING_SUPPLIER_REVIEW).label("waiting_count"),
        func.count(PurchaseOrder.id).filter(PurchaseOrder.status.in_(ACTIVE_PO_STATUSES)).label("open_count"),
        func.count(PurchaseOrder.id).filter(
            PurchaseOrder.requester_id == int(user.id),
            PurchaseOrder.status.not_in((PO_STATUS_CANCELLED, PO_STATUS_RECEIVED_WAREHOUSE)),
        ).label("my_open_count"),
    )).one()
    if perms.get("procurement_create_po"):
        rows.append(_metric("draft_po", "Draft POs", int(po_counts.draft_count or 0), icon="＋", tone="slate", endpoint="procurement.new_order_request", caption="Not yet progressed"))
    if perms.get("procurement_pending_orders"):
        rows.append(_metric("supplier_review", "Supplier Review", int(po_counts.waiting_count or 0), icon="◷", tone="warning", endpoint="procurement.pending_orders", caption="Waiting supplier response"))
    if perms.get("procurement_open_orders"):
        rows.append(_metric("open_orders", "Open Orders", int(po_counts.open_count or 0), icon="▣", tone="blue", endpoint="procurement.open_orders", caption="Orders still in progress"))
        cancel_pending = _scalar_count(select(func.count(PurchaseOrderCancellationRequest.id)).where(PurchaseOrderCancellationRequest.status == "PENDING"))
        if cancel_pending:
            rows.append(_metric("cancel_reviews", "Cancellation Reviews", cancel_pending, icon="!", tone="warning", endpoint="procurement.open_orders", caption="Awaiting procurement action"))
    if perms.get("procurement_upcoming_shipments"):
        shipment_counts = db.session.execute(select(
            func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status != SHIPMENT_RECEIVED_WAREHOUSE).label("upcoming_count"),
            func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status == SHIPMENT_IN_TRANSIT).label("transit_count"),
        )).one()
        rows.append(_metric("upcoming_shipments", "Shipments", int(shipment_counts.upcoming_count or 0), icon="⇢", tone="indigo", endpoint="shipments.upcoming_shipments", caption="Active shipment pipeline"))
        rows.append(_metric("in_transit", "In Transit", int(shipment_counts.transit_count or 0), icon="→", tone="blue", endpoint="shipments.upcoming_shipments", caption="Currently moving"))
    if perms.get("procurement_my_orders"):
        rows.append(_metric("my_orders", "My Open Orders", int(po_counts.my_open_count or 0), icon="◎", tone="slate", endpoint="procurement.my_orders", caption="Orders requested by you"))
    return rows


def _warehouse_metrics(perms: dict[str, bool]) -> list[dict]:
    relevant = any(perms.get(key) for key in ("warehouse_receipt", "pending_allocation", "warehouse_delivery_requests", "inventory", "transfer_out", "transfer_return", "warehouse_3d"))
    if not relevant:
        return []
    rows: list[dict] = []
    if perms.get("warehouse_receipt"):
        shipment_counts = db.session.execute(select(
            func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status == SHIPMENT_IN_TRANSIT).label("transit_count"),
            func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status == SHIPMENT_CLEARED_PORT).label("cleared_count"),
            func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status == SHIPMENT_ARRIVED_WAREHOUSE).label("ready_count"),
        )).one()
        rows.extend((
            _metric("warehouse_in_transit", "Shipments In Transit", int(shipment_counts.transit_count or 0), icon="→", tone="blue", endpoint="warehouse_receipts.list_receipts", caption="Incoming stock"),
            _metric("cleared_port", "Cleared from Port", int(shipment_counts.cleared_count or 0), icon="✓", tone="indigo", endpoint="warehouse_receipts.list_receipts", caption="Inbound follow-up"),
            _metric("ready_receipt", "Ready for Receipt", int(shipment_counts.ready_count or 0), icon="▣", tone="warning", endpoint="warehouse_receipts.list_receipts", caption="Arrived at warehouse"),
        ))
    if perms.get("pending_allocation"):
        pending = _count_actual_pending_placement()
        rows.append(_metric("warehouse_pending_allocation", "Pending Allocation", pending, icon="⌛", tone="warning", endpoint="inventory.pending_allocation", caption="Good stock awaiting location"))
    if perms.get("warehouse_delivery_requests"):
        pending_dr = _scalar_count(select(func.count(DeliveryRequest.id)).where(DeliveryRequest.status.in_((DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE))))
        rows.append(_metric("warehouse_delivery_requests", "Delivery Requests", pending_dr, icon="⇢", tone="indigo", endpoint="delivery_requests.list_requests", caption="Awaiting warehouse review"))
    if perms.get("inventory"):
        inventory_counts = db.session.execute(select(
            func.count(InventoryReceipt.id).filter((InventoryReceipt.sfda_status == SFDA_PENDING) & _active_stock_predicate()).label("sfda_count"),
            func.count(InventoryReceipt.id).filter((InventoryReceipt.stock_issue_status == STOCK_ISSUE_ACTIVE) & _active_stock_predicate()).label("flagged_count"),
        )).one()
        rows.extend((
            _metric("sfda_pending", "SFDA Pending", int(inventory_counts.sfda_count or 0), icon="◷", tone="warning", endpoint="inventory.list_inventory", caption="Inventory pending clearance"),
            _metric("stock_issues", "Flagged Batches", int(inventory_counts.flagged_count or 0), icon="!", tone="danger", endpoint="inventory.list_inventory", caption="Active stock issues"),
        ))
    return rows


def _operations_metrics(user, perms: dict[str, bool]) -> list[dict]:
    relevant = any(perms.get(key) for key in ("operations_order_tracking", "operations_booked_qty", "operations_delivery_request"))
    if not relevant:
        return []
    predicate = operations_line_scope_predicate(user)
    today = business_today()
    next_week = today + timedelta(days=7)
    rows: list[dict] = []
    if perms.get("operations_order_tracking"):
        inv = effective_invoiced_qty_subquery("role_home_ops_invoice")
        bookings = active_booked_qty_subquery("role_home_ops_booked")
        holds = active_on_hold_qty_subquery("role_home_ops_hold")
        doe = effective_doe_qty_subquery("role_home_ops_doe")

        from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import remaining_qty_expression
        from SIERRA_HEALTHCARE.app.modules.operations.closure import open_po_predicate
        remaining = case((open_po_predicate(), remaining_qty_expression(invoiced=inv.c.invoiced_qty, historical_invoiced=inv.c.historical_invoiced_qty, booked=bookings.c.booked_qty, held=holds.c.on_hold_qty, doe=doe.c.doe_qty)), else_=0)
        stmt = (
            select(func.count(OperationsOrderLine.id))
            .select_from(OperationsOrderLine)
            .outerjoin(inv, inv.c.operations_order_line_id == OperationsOrderLine.id)
            .outerjoin(bookings, bookings.c.operations_order_line_id == OperationsOrderLine.id)
            .outerjoin(holds, holds.c.operations_order_line_id == OperationsOrderLine.id).outerjoin(doe, doe.c.operations_order_line_id == OperationsOrderLine.id)
            .where(OperationsOrderLine.is_active.is_(True), remaining > 0)
        )
        if predicate is not None:
            stmt = stmt.where(predicate)
        open_lines = _scalar_count(stmt)
        due_stmt = select(func.count(OperationsOrderLine.id)).where(
            OperationsOrderLine.is_active.is_(True),
            OperationsOrderLine.schedule_date.is_not(None),
            OperationsOrderLine.schedule_date >= today,
            OperationsOrderLine.schedule_date <= next_week,
        )
        if predicate is not None:
            due_stmt = due_stmt.where(predicate)
        due_soon = _scalar_count(due_stmt)
        rows.extend((
            _metric("open_ops_lines", "Open Order Lines", open_lines, icon="▤", tone="blue", endpoint="operations.order_tracking", caption="Remaining operational quantity"),
            _metric("scheduled_week", "Scheduled Next 7 Days", due_soon, icon="◷", tone="indigo", endpoint="operations.order_tracking", caption="Upcoming scheduled work"),
        ))
    if perms.get("operations_booked_qty"):
        from SIERRA_HEALTHCARE.app.modules.operations.schedule_queries import delivery_schedule_statement
        schedules = delivery_schedule_statement(state={'status':'AWAITING_DELIVERY'},user=user).subquery()
        pending_bookings = int(db.session.scalar(select(func.count()).select_from(schedules)) or 0)
        rows.append(_metric("booked_pending", "Delivery Schedule Pending", pending_bookings, icon="▣", tone="warning", endpoint="operations.booked_qty", caption="Awaiting delivery"))
    if perms.get("operations_delivery_request"):
        stmt = (
            select(func.count(distinct(DeliveryRequest.id)))
            .join(DeliveryRequestLine, DeliveryRequestLine.delivery_request_id == DeliveryRequest.id)
            .join(OperationsOrderLine, OperationsOrderLine.id == DeliveryRequestLine.operations_entry_id)
            .where(
                OperationsOrderLine.is_active.is_(True),
                DeliveryRequest.status.in_((DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_AWAITING_RESPONSE)),
            )
        )
        if predicate is not None:
            stmt = stmt.where(predicate)
        delivery_pending = _scalar_count(stmt)
        rows.append(_metric("ops_delivery_pending", "Delivery Requests Pending", delivery_pending, icon="⇢", tone="warning", endpoint="delivery_requests.operations_requests", caption="Open request workflow"))
    return rows


def dashboard_metrics(user, perms: dict[str, bool]) -> tuple[dict, ...]:
    task_rows = _task_notification_metrics(user)
    if getattr(user, "is_admin", False):
        # Keep the Admin command center broad: the first two personal cards are
        # always Open Tasks + Unread Notifications, followed by eight ERP-wide
        # action-oriented summaries. Extra personal warning cards are redundant
        # with the recent-task/notification panels below.
        rows = task_rows[:2]
        rows.extend(_admin_metrics(user, perms))
    elif sales_profile_for_user(user) is not None:
        # Sales privacy is stricter than generic module visibility: a Salesman
        # must never receive company-wide Procurement/Warehouse KPI counts merely
        # because an extra page permission was granted. Supervisor/Salesman KPI
        # data therefore comes only from the canonical Operations sales-scope
        # predicate plus their own Tasks/Notifications.
        rows = task_rows
        rows.extend(_operations_metrics(user, perms))
    else:
        rows = task_rows
        # Non-sales multi-role staff can see the workflow blocks for modules they
        # are actually authorized to use.
        rows.extend(_procurement_metrics(user, perms))
        rows.extend(_warehouse_metrics(perms))
        rows.extend(_operations_metrics(user, perms))
    # Keep the command center compact. Zero values remain meaningful and are shown.
    return tuple(rows[:8])


def build_dashboard_context(user) -> dict:
    perms = _permissions(user)
    identity = dashboard_identity(user, perms)
    now = business_now()
    if now.hour < 12:
        greeting = "Good Morning"
    elif now.hour < 17:
        greeting = "Good Afternoon"
    else:
        greeting = "Good Evening"
    return {
        "identity": identity,
        "greeting": greeting,
        "business_now": now,
        "metrics": dashboard_metrics(user, perms),
        "quick_links": quick_access(user, identity),
        "recent_tasks": task_summary(user),
        "recent_notifications": notification_summary(user),
        "recent_activity": recent_admin_activity(user, perms),
        "today": business_today(),
    }

# ---------------------------------------------------------------------------
# Smart Home v2 — role-aware landing page (2026-10-05)
# ---------------------------------------------------------------------------

def _dashboard_permission_map(user) -> dict[str, bool]:
    keys = (
        "admin_audit", "admin_stock_activity", "inventory", "pending_allocation", "warehouse_receipt", "warehouse_delivery_requests",
        "transfer_out", "transfer_return", "warehouse_3d", "invoices",
        "procurement_my_orders", "procurement_create_po", "procurement_pending_orders", "procurement_open_orders",
        "procurement_shortfall_orders", "procurement_upcoming_shipments", "procurement_purchase_orders",
        "operations_order_tracking", "operations_booked_qty", "operations_delivery_request",
    )
    return {key: bool(module_permissions(user, key).view) for key in keys}


def _home_metric(key: str, label: str, value, *, icon: str, tone: str, endpoint: str, params: dict | None = None,
                 caption: str = "", display: str | None = None) -> dict:
    if display is None:
        try:
            display = f"{int(value or 0):,}"
        except (TypeError, ValueError):
            display = str(value or "0")
    return {
        "key": key,
        "label": label,
        "value": value,
        "display": display,
        "icon": icon,
        "tone": tone,
        "endpoint": endpoint,
        "params": params or {},
        "caption": caption,
    }


def _home_task_counts(user) -> tuple[int, int]:
    today = business_today()
    row = db.session.execute(
        select(
            func.count(Task.id).filter(action_required_predicate("tasks", Task.status)).label("active_count"),
            func.count(Task.id).filter(
                action_required_predicate("tasks", Task.status), Task.due_date.is_not(None), Task.due_date < today
            ).label("overdue_count"),
        ).where(assigned_task_predicate(user.id))
    ).one()
    return int(row.active_count or 0), int(row.overdue_count or 0)


def _invoice_home_metrics(user, *, allow_money: bool) -> list[dict]:
    from SIERRA_HEALTHCARE.app.modules.invoices.models import INVOICE_STATUS_ACTIVE, Invoice, InvoiceLine
    from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine

    stmt = (
        select(
            func.count(distinct(Invoice.id)).label("total_count"),
            func.count(distinct(Invoice.id)).filter(Invoice.paid.is_(True)).label("paid_count"),
            func.count(distinct(Invoice.id)).filter(Invoice.paid.is_(False)).label("unpaid_count"),
            func.coalesce(func.sum(InvoiceLine.invoice_qty), 0).label("total_qty"),
            func.coalesce(func.sum(InvoiceLine.line_value), 0).label("total_value"),
        )
        .select_from(InvoiceLine)
        .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
        .join(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
        .where(Invoice.status == INVOICE_STATUS_ACTIVE)
    )
    predicate = operations_line_scope_predicate(user)
    if predicate is not None:
        stmt = stmt.where(predicate)
    row = db.session.execute(stmt).one()
    cards = [
        _home_metric("invoice_total", "Total Invoices", row.total_count, icon="invoice", tone="blue",
                     endpoint="invoices.list_invoices", caption="Active invoices"),
        _home_metric("invoice_paid", "Paid Invoices", row.paid_count, icon="invoice", tone="success",
                     endpoint="invoices.list_invoices", params={"paid": "yes"}, caption="Payment completed"),
        _home_metric("invoice_unpaid", "Unpaid Invoices", row.unpaid_count, icon="warning", tone="danger",
                     endpoint="invoices.list_invoices", params={"paid": "no"}, caption="Payment outstanding"),
    ]
    if allow_money:
        from decimal import Decimal
        value = Decimal(row.total_value or 0)
        cards.append(_home_metric(
            "invoice_value", "Invoice Value", value, icon="reports", tone="indigo", endpoint="invoices.list_invoices",
            caption="Authorized active value", display=f"SAR {value:,.0f}",
        ))
    else:
        cards.append(_home_metric(
            "invoice_qty", "Invoice Quantity", row.total_qty, icon="bulk", tone="indigo", endpoint="invoices.list_invoices",
            caption="Authorized invoice quantity",
        ))
    return cards


def _operations_home_metrics(user, perms: dict[str, bool]) -> list[dict]:
    predicate = operations_line_scope_predicate(user)
    today = business_today()
    next_week = today + timedelta(days=7)
    base = [OperationsOrderLine.is_active.is_(True)]
    if predicate is not None:
        base.append(predicate)
    inv = effective_invoiced_qty_subquery("smart_home_ops_invoice")
    bookings = active_booked_qty_subquery("smart_home_ops_booked")
    holds = active_on_hold_qty_subquery("smart_home_ops_hold")
    doe = effective_doe_qty_subquery("smart_home_ops_doe")

    from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import remaining_qty_expression
    from SIERRA_HEALTHCARE.app.modules.operations.closure import open_po_predicate
    remaining = case((open_po_predicate(), remaining_qty_expression(invoiced=inv.c.invoiced_qty, historical_invoiced=inv.c.historical_invoiced_qty, booked=bookings.c.booked_qty, held=holds.c.on_hold_qty, doe=doe.c.doe_qty)), else_=0)
    row = db.session.execute(
        select(
            func.count(OperationsOrderLine.id).filter(remaining > 0).label("open_lines"),
            func.coalesce(func.sum(bookings.c.booked_qty), 0).label("booked_qty"),
            func.count(OperationsOrderLine.id).filter(
                OperationsOrderLine.schedule_date.is_not(None),
                OperationsOrderLine.schedule_date >= today,
                OperationsOrderLine.schedule_date <= next_week,
            ).label("due_week"),
        )
        .select_from(OperationsOrderLine)
        .outerjoin(inv, inv.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(bookings, bookings.c.operations_order_line_id == OperationsOrderLine.id)
        .outerjoin(holds, holds.c.operations_order_line_id == OperationsOrderLine.id).outerjoin(doe, doe.c.operations_order_line_id == OperationsOrderLine.id)
        .where(*base)
    ).one()
    cards: list[dict] = []
    if perms.get("operations_order_tracking"):
        cards.extend((
            _home_metric("ops_open", "Open Order Lines", row.open_lines, icon="tracking", tone="blue",
                         endpoint="operations.order_tracking", caption="Remaining operational lines"),
            _home_metric("ops_due", "Deliveries Next 7 Days", row.due_week, icon="booked", tone="indigo",
                         endpoint="operations.order_tracking", caption="Scheduled within one week"),
        ))
    if perms.get("operations_booked_qty"):
        from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import physical_booked_total
        cards.append(_home_metric("ops_booked", "Physical Booked Quantity", physical_booked_total(user), icon="booked", tone="success",
                                  endpoint="operations.booked_qty", caption="Active physical stock reservations"))
    if perms.get("operations_delivery_request"):
        dr_stmt = (
            select(func.count(distinct(DeliveryRequest.id)))
            .join(DeliveryRequestLine, DeliveryRequestLine.delivery_request_id == DeliveryRequest.id)
            .join(OperationsOrderLine, OperationsOrderLine.id == DeliveryRequestLine.operations_entry_id)
            .where(
                OperationsOrderLine.is_active.is_(True),
                DeliveryRequest.status.in_((DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_AWAITING_RESPONSE)),
            )
        )
        if predicate is not None:
            dr_stmt = dr_stmt.where(predicate)
        cards.append(_home_metric("ops_requests", "Pending Requests", _scalar_count(dr_stmt), icon="delivery", tone="warning",
                                  endpoint="delivery_requests.operations_requests", caption="Delivery requests needing action"))
    return cards


def _count_actual_pending_placement() -> int:
    from SIERRA_HEALTHCARE.app.modules.inventory.queries import pending_allocation_line_count
    return pending_allocation_line_count()


def _warehouse_home_metrics(perms: dict[str, bool]) -> list[dict]:
    cards: list[dict] = []
    if perms.get("warehouse_receipt"):
        shipment_row = db.session.execute(
            select(
                func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status == SHIPMENT_ARRIVED_WAREHOUSE).label("ready"),
                func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status == SHIPMENT_IN_TRANSIT).label("transit"),
            )
        ).one()
        cards.append(_home_metric("wh_ready", "Ready for Receiving", shipment_row.ready, icon="receiving", tone="warning",
                                  endpoint="warehouse_receipts.list_receipts", caption="Arrived at warehouse"))
    if perms.get("pending_allocation"):
        pending = _count_actual_pending_placement()
        cards.append(_home_metric("wh_alloc", "Pending Allocation", pending, icon="allocation", tone="warning",
                                  endpoint="inventory.pending_allocation", caption="Good stock awaiting location"))
    if perms.get("warehouse_delivery_requests"):
        pending_dr = _scalar_count(select(func.count(DeliveryRequest.id)).where(
            DeliveryRequest.status.in_((DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE))
        ))
        cards.append(_home_metric("wh_requests", "Delivery Requests", pending_dr, icon="delivery", tone="indigo",
                                  endpoint="delivery_requests.list_requests", caption="Awaiting warehouse action"))
    if perms.get("inventory"):
        inv = db.session.execute(select(
            func.count(InventoryReceipt.id).filter((InventoryReceipt.stock_issue_status == STOCK_ISSUE_ACTIVE) & _active_stock_predicate()).label("flagged"),
            func.count(InventoryReceipt.id).filter((InventoryReceipt.sfda_status == SFDA_PENDING) & _active_stock_predicate()).label("sfda"),
        )).one()
        cards.append(_home_metric("wh_issues", "Stock Issues", int(inv.flagged or 0) + int(inv.sfda or 0), icon="warning", tone="danger",
                                  endpoint="inventory.list_inventory", caption="Flagged or SFDA-pending stock"))
    return cards


def _procurement_home_metrics(perms: dict[str, bool]) -> list[dict]:
    cards: list[dict] = []
    if perms.get("procurement_open_orders") or perms.get("procurement_purchase_orders"):
        po = db.session.execute(select(
            func.count(PurchaseOrder.id).filter(PurchaseOrder.status.in_(ACTIVE_PO_STATUSES)).label("open_count"),
            func.count(PurchaseOrder.id).filter(PurchaseOrder.status == PO_STATUS_WAITING_SUPPLIER_REVIEW).label("pending_count"),
        )).one()
        endpoint = "procurement.open_orders" if perms.get("procurement_open_orders") else "procurement.purchase_orders"
        cards.append(_home_metric("po_open", "Open Purchase Orders", po.open_count, icon="purchase-order", tone="blue",
                                  endpoint=endpoint, caption="Current procurement pipeline"))
        if perms.get("procurement_pending_orders"):
            cards.append(_home_metric("po_pending", "Pending Orders", po.pending_count, icon="clock-file", tone="warning",
                                      endpoint="procurement.pending_orders", caption="Waiting supplier response"))
    if perms.get("procurement_upcoming_shipments"):
        sh = db.session.execute(select(
            func.count(Shipment.id).filter(
                Shipment.is_active.is_(True), Shipment.status.not_in((SHIPMENT_RECEIVED_WAREHOUSE,))
            ).label("active"),
            func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status == SHIPMENT_IN_TRANSIT).label("transit"),
        )).one()
        cards.extend((
            _home_metric("po_shipments", "Active Shipments", sh.active, icon="shipment", tone="indigo",
                         endpoint="shipments.upcoming_shipments", caption="Shipment pipeline"),
            _home_metric("po_transit", "In Transit", sh.transit, icon="shipment", tone="blue",
                         endpoint="shipments.upcoming_shipments", caption="Currently moving"),
        ))
    return cards


def _admin_home_metrics(perms: dict[str, bool]) -> list[dict]:
    cards: list[dict] = []
    if perms.get("procurement_purchase_orders") or perms.get("procurement_open_orders"):
        count = _scalar_count(select(func.count(PurchaseOrder.id)).where(PurchaseOrder.status.in_(ACTIVE_PO_STATUSES)))
        endpoint = "procurement.purchase_orders" if perms.get("procurement_purchase_orders") else "procurement.open_orders"
        cards.append(_home_metric("admin_po", "Open Purchase Orders", count, icon="purchase-order", tone="blue",
                                  endpoint=endpoint, caption="Current procurement pipeline"))
    if perms.get("procurement_upcoming_shipments"):
        count = _scalar_count(select(func.count(Shipment.id)).where(
            Shipment.is_active.is_(True), Shipment.status.not_in((SHIPMENT_RECEIVED_WAREHOUSE,))
        ))
        cards.append(_home_metric("admin_ship", "Active Shipments", count, icon="shipment", tone="indigo",
                                  endpoint="shipments.upcoming_shipments", caption="Across active logistics"))
    if perms.get("pending_allocation"):
        count = _count_actual_pending_placement()
        cards.append(_home_metric("admin_alloc", "Pending Allocation", count, icon="allocation", tone="warning",
                                  endpoint="inventory.pending_allocation", caption="Warehouse stock awaiting placement"))
    if perms.get("invoices"):
        from SIERRA_HEALTHCARE.app.modules.invoices.models import INVOICE_STATUS_ACTIVE, Invoice
        count = _scalar_count(select(func.count(Invoice.id)).where(Invoice.status == INVOICE_STATUS_ACTIVE, Invoice.paid.is_(False)))
        cards.append(_home_metric("admin_invoice", "Unpaid Invoices", count, icon="invoice", tone="danger",
                                  endpoint="invoices.list_invoices", params={"paid": "no"}, caption="Outstanding payment follow-up"))
    return cards


def smart_home_metrics(user, perms: dict[str, bool], identity: DashboardIdentity) -> tuple[dict, ...]:
    profile = sales_profile_for_user(user)
    if getattr(user, "is_admin", False):
        cards = _admin_home_metrics(perms)
    elif profile is not None:
        cards = _operations_home_metrics(user, perms)
        if perms.get("invoices") and len(cards) < 4:
            cards.extend(_invoice_home_metrics(user, allow_money=False))
    elif identity.role_label == "Warehouse":
        cards = _warehouse_home_metrics(perms)
    elif identity.role_label == "Procurement":
        cards = _procurement_home_metrics(perms)
    elif identity.role_label == "Operations":
        cards = _operations_home_metrics(user, perms)
    elif perms.get("invoices"):
        cards = _invoice_home_metrics(user, allow_money=True)
    else:
        cards = []

    active_tasks, overdue_tasks = _home_task_counts(user)
    fallback = [
        _home_metric("home_tasks", "Open Tasks", active_tasks, icon="tasks", tone="indigo", endpoint="tasks.list_tasks", params={"tab": "mine"}, caption="Assigned to you"),
    ]
    if overdue_tasks:
        fallback.append(_home_metric("home_overdue", "Overdue Tasks", overdue_tasks, icon="warning", tone="danger", endpoint="tasks.list_tasks", params={"tab": "mine"}, caption="Past due date"))
    unread = _scalar_count(select(func.count(Notification.id)).where(
        Notification.recipient_user_id == int(user.id), Notification.is_read.is_(False), notification_workspace_predicate(user)
    ))
    fallback.append(_home_metric("home_notifications", "Unread Notifications", unread, icon="bell", tone="blue",
                                 endpoint="notifications.list_notifications", params={"state": "UNREAD"}, caption="Recent ERP activity"))

    seen = {card["key"] for card in cards}
    for card in fallback:
        if len(cards) >= 4:
            break
        if card["key"] not in seen:
            cards.append(card)
            seen.add(card["key"])
    return tuple(cards[:4])


def smart_home_attention(user, perms: dict[str, bool]) -> tuple[dict, ...]:
    """Permission- and scope-safe actionable workflow counts, not literal Pending.

    These are aggregated canonical records; no materialized cross-module work
    ledger, and no loading business rows just to classify them in Python.
    """
    today = business_today()
    rows: list[dict] = []

    # Task actionability follows the same registry as the Tasks workspace.
    count = _scalar_count(select(func.count(Task.id)).where(
        assigned_task_predicate(user.id),
        action_required_predicate("tasks", Task.status),
    ))
    if count:
        rows.append({"label": "Open tasks", "count": count,
                     "detail": "Assigned tasks still require a workflow step.",
                     "tone": "warning", "icon": "tasks", "endpoint": "tasks.list_tasks",
                     "params": {"tab": "mine", "status": "ACTION_REQUIRED"}})

    if perms.get("procurement_purchase_orders") or perms.get("procurement_my_orders"):
        po_stmt = select(func.count(PurchaseOrder.id)).where(
            action_required_predicate("purchase_orders", PurchaseOrder.status)
        )
        if not perms.get("procurement_purchase_orders"):
            from SIERRA_HEALTHCARE.app.modules.delivery_requests.access import order_request_owner_ids
            po_stmt = po_stmt.where(PurchaseOrder.requester_id.in_(order_request_owner_ids(user)))
        count = _scalar_count(po_stmt)
        if count:
            endpoint = ("procurement.purchase_orders" if perms.get("procurement_purchase_orders")
                        else "procurement.my_orders")
            rows.append({"label": "Unfinished purchase orders", "count": count,
                         "detail": "Includes drafts, supplier responses and active order stages.",
                         "tone": "warning", "icon": "purchase-order", "endpoint": endpoint,
                         "params": {"status": "ACTION_REQUIRED"}})

    if perms.get("procurement_upcoming_shipments"):
        count = _scalar_count(select(func.count(Shipment.id)).where(
            Shipment.is_active.is_(True), action_required_predicate("shipments", Shipment.status)
        ))
        if count:
            rows.append({"label": "Unfinished shipments", "count": count,
                         "detail": "Dispatched, in transit, arrival and clearance stages.",
                         "tone": "info", "icon": "shipment", "endpoint": "shipments.upcoming_shipments",
                         "params": {"status": "ACTION_REQUIRED"}})

    if perms.get("warehouse_receipt"):
        # Once a Shipment is fully received, any *placement* work is tracked by
        # the separate Pending Allocation queue below. Counting unfinished
        # physical receiving here avoids aggregating all historical receipts
        # on every Home request and does not double-count pending placement.
        from SIERRA_HEALTHCARE.app.modules.shipments.models import SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE
        count = _scalar_count(select(func.count(Shipment.id)).where(
            Shipment.is_active.is_(True),
            Shipment.status.in_((SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE)),
            action_required_predicate("shipments", Shipment.status),
        ))
        if count:
            rows.append({"label": "Shipments awaiting receiving", "count": count,
                         "detail": "Warehouse arrival or physical receipt remains unfinished.",
                         "tone": "warning", "icon": "receiving", "endpoint": "warehouse_receipts.list_receipts",
                         "params": {"status": "ACTION_REQUIRED"}})

    if perms.get("procurement_upcoming_shipments") or perms.get("warehouse_receipt"):
        overdue_shipments = _scalar_count(select(func.count(Shipment.id)).where(
            Shipment.is_active.is_(True), Shipment.status == SHIPMENT_IN_TRANSIT,
            Shipment.expected_arrival_date < today,
        ))
        if overdue_shipments:
            if perms.get("procurement_upcoming_shipments"):
                endpoint = "shipments.upcoming_shipments"
            else:
                endpoint = "warehouse_receipts.list_receipts"
            rows.append({"label": "Shipments past ETA", "count": overdue_shipments, "detail": "In-transit shipments require follow-up.", "tone": "danger", "icon": "shipment", "endpoint": endpoint, "params": {}})

    if perms.get("invoices"):
        from SIERRA_HEALTHCARE.app.modules.invoices.models import INVOICE_STATUS_ACTIVE, Invoice, InvoiceLine
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
        stmt = (
            select(func.count(distinct(Invoice.id)))
            .select_from(InvoiceLine)
            .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
            .join(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
            .where(
                Invoice.status == INVOICE_STATUS_ACTIVE,
                func.coalesce(func.btrim(Invoice.asn_number), "") == "",
            )
        )
        predicate = operations_line_scope_predicate(user)
        if predicate is not None:
            stmt = stmt.where(predicate)
        count = _scalar_count(stmt)
        if count:
            rows.append({"label": "Invoices missing ASN", "count": count, "detail": "Active invoices need ASN follow-up.", "tone": "warning", "icon": "invoice", "endpoint": "invoices.list_invoices", "params": {"asn": ""}})

    if perms.get("pending_allocation"):
        count = _count_actual_pending_placement()
        if count:
            rows.append({"label": "Pending allocations", "count": count, "detail": "Good stock is awaiting a warehouse location.", "tone": "warning", "icon": "allocation", "endpoint": "inventory.pending_allocation", "params": {}})

    if perms.get("inventory"):
        count = _scalar_count(select(func.count(InventoryReceipt.id)).where(
            (InventoryReceipt.stock_issue_status == STOCK_ISSUE_ACTIVE) & _active_stock_predicate()
        ))
        if count:
            rows.append({"label": "Flagged inventory", "count": count, "detail": "Active stock issues require review.", "tone": "danger", "icon": "warning", "endpoint": "inventory.list_inventory", "params": {}})

    if perms.get("inventory") and perms.get("operations_order_tracking"):
        try:
            from SIERRA_HEALTHCARE.app.modules.home.mnc_analytics import expiry_attention_metrics
            expiry = expiry_attention_metrics(user)
            no_req = int(expiry.get("no_requirement_items") or 0)
            risk_qty = int(expiry.get("risk_qty") or 0)
            if no_req:
                rows.append({"label": "Near-expiry items with no requirement", "count": no_req, "detail": "Stock expires within 30 days with no current open requirement.", "tone": "danger", "icon": "warning", "endpoint": "home.dashboard", "params": {}})
            elif risk_qty:
                rows.append({"label": "Near-expiry risk quantity", "count": risk_qty, "detail": "Available stock expiring within 30 days exceeds current requirement.", "tone": "warning", "icon": "warning", "endpoint": "home.dashboard", "params": {}})
        except Exception:
            # Attention remains best-effort; the Expiry Watch widget itself will
            # surface a controlled widget error without breaking Home.
            db.session.rollback()

    if perms.get("warehouse_delivery_requests"):
        count = _scalar_count(select(func.count(DeliveryRequest.id)).where(
            action_required_predicate("delivery_requests", DeliveryRequest.status)
        ))
        if count:
            rows.append({"label": "Delivery requests awaiting action", "count": count, "detail": "Requests still progressing through warehouse workflow.", "tone": "info", "icon": "delivery", "endpoint": "delivery_requests.list_requests", "params": {"status": "ACTION_REQUIRED"}})
    elif perms.get("operations_delivery_request"):
        predicate = operations_line_scope_predicate(user)
        stmt = (
            select(func.count(distinct(DeliveryRequest.id)))
            .join(DeliveryRequestLine, DeliveryRequestLine.delivery_request_id == DeliveryRequest.id)
            .join(OperationsOrderLine, OperationsOrderLine.id == DeliveryRequestLine.operations_entry_id)
            .where(
                action_required_predicate("delivery_requests", DeliveryRequest.status),
                OperationsOrderLine.is_active.is_(True),
            )
        )
        if predicate is not None:
            stmt = stmt.where(predicate)
        count = _scalar_count(stmt)
        if count:
            rows.append({"label": "Delivery requests awaiting action", "count": count, "detail": "Authorized requests still awaiting workflow completion.", "tone": "info", "icon": "delivery", "endpoint": "delivery_requests.operations_requests", "params": {"status": "ACTION_REQUIRED"}})

    return tuple(rows[:12])


def _month_starts(months: int):
    now = business_now()
    year, month = now.year, now.month
    starts = []
    for offset in range(months - 1, -1, -1):
        y = year
        m = month - offset
        while m <= 0:
            m += 12
            y -= 1
        starts.append(now.replace(year=y, month=m, day=1, hour=0, minute=0, second=0, microsecond=0))
    return starts


def _trend_payload(title: str, primary_label: str, secondary_label: str, rows_by_month: dict, starts, *, money: bool = False) -> dict:
    points = []
    max_primary = 0
    total_primary = 0
    total_secondary = 0
    for start in starts:
        key = (start.year, start.month)
        primary, secondary = rows_by_month.get(key, (0, 0))
        primary = int(primary or 0)
        total_primary += primary
        total_secondary += secondary or 0
        max_primary = max(max_primary, primary)
        points.append({"label": start.strftime("%b"), "primary": primary, "secondary": secondary or 0})
    for point in points:
        point["height"] = 0 if max_primary <= 0 else max(6, round((point["primary"] / max_primary) * 100))
        if money:
            point["secondary_display"] = f"SAR {point['secondary']:,.0f}"
        else:
            point["secondary_display"] = f"{int(point['secondary'] or 0):,}"
    return {
        "title": title,
        "primary_label": primary_label,
        "secondary_label": secondary_label,
        "points": points,
        "has_data": total_primary > 0 or bool(total_secondary),
        "total_primary": total_primary,
        "total_secondary": total_secondary,
        "total_secondary_display": f"SAR {total_secondary:,.0f}" if money else f"{int(total_secondary or 0):,}",
    }


def smart_home_trend(user, perms: dict[str, bool], identity: DashboardIdentity, months: int) -> dict:
    starts = _month_starts(months)
    start_at = starts[0]
    profile = sales_profile_for_user(user)

    if profile is not None and perms.get("operations_order_tracking"):
        month = func.date_trunc("month", OperationsOrderLine.created_at).label("month")
        stmt = select(
            month,
            func.count(OperationsOrderLine.id).label("primary"),
            func.coalesce(func.sum(OperationsOrderLine.booked), 0).label("secondary"),
        ).where(OperationsOrderLine.is_active.is_(True), OperationsOrderLine.created_at >= start_at)
        predicate = operations_line_scope_predicate(user)
        if predicate is not None:
            stmt = stmt.where(predicate)
        stmt = stmt.group_by(month).order_by(month)
        data = {(r.month.year, r.month.month): (r.primary, r.secondary) for r in db.session.execute(stmt)}
        return _trend_payload("Order & Booking Trend", "Order Lines", "Booked Quantity", data, starts)

    if perms.get("invoices"):
        from SIERRA_HEALTHCARE.app.modules.invoices.models import INVOICE_STATUS_ACTIVE, Invoice, InvoiceLine
        from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine
        month = func.date_trunc("month", Invoice.created_at).label("month")
        money_allowed = profile is None
        stmt = (
            select(
                month,
                func.count(distinct(Invoice.id)).label("primary"),
                (func.coalesce(func.sum(InvoiceLine.line_value), 0) if money_allowed else func.coalesce(func.sum(InvoiceLine.invoice_qty), 0)).label("secondary"),
            )
            .select_from(InvoiceLine)
            .join(Invoice, Invoice.id == InvoiceLine.invoice_id)
            .join(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id)
            .where(Invoice.status == INVOICE_STATUS_ACTIVE, Invoice.created_at >= start_at)
        )
        predicate = operations_line_scope_predicate(user)
        if predicate is not None:
            stmt = stmt.where(predicate)
        stmt = stmt.group_by(month).order_by(month)
        data = {(r.month.year, r.month.month): (r.primary, r.secondary) for r in db.session.execute(stmt)}
        return _trend_payload("Invoice Quantity Trend", "Invoices", "Value" if money_allowed else "Invoice Quantity", data, starts, money=money_allowed)

    if identity.role_label == "Warehouse" and perms.get("warehouse_receipt"):
        month = func.date_trunc("month", WarehouseReceipt.created_at).label("month")
        stmt = select(
            month,
            func.count(WarehouseReceipt.id).label("primary"),
            func.coalesce(func.sum(WarehouseReceipt.accepted_qty), 0).label("secondary"),
        ).where(WarehouseReceipt.created_at >= start_at).group_by(month).order_by(month)
        data = {(r.month.year, r.month.month): (r.primary, r.secondary) for r in db.session.execute(stmt)}
        return _trend_payload("Warehouse Receipt Trend", "Receipts", "Good Quantity", data, starts)

    if identity.role_label == "Procurement" and (perms.get("procurement_purchase_orders") or perms.get("procurement_open_orders")):
        from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderLine
        month = func.date_trunc("month", PurchaseOrder.created_at).label("month")
        stmt = (
            select(month, func.count(distinct(PurchaseOrder.id)).label("primary"), func.coalesce(func.sum(PurchaseOrderLine.ordered_qty), 0).label("secondary"))
            .join(PurchaseOrderLine, PurchaseOrderLine.purchase_order_id == PurchaseOrder.id)
            .where(PurchaseOrder.created_at >= start_at)
            .group_by(month).order_by(month)
        )
        data = {(r.month.year, r.month.month): (r.primary, r.secondary) for r in db.session.execute(stmt)}
        return _trend_payload("Purchase Order Trend", "POs", "Ordered Quantity", data, starts)

    if perms.get("operations_order_tracking"):
        month = func.date_trunc("month", OperationsOrderLine.created_at).label("month")
        stmt = select(
            month,
            func.count(OperationsOrderLine.id).label("primary"),
            func.coalesce(func.sum(OperationsOrderLine.booked), 0).label("secondary"),
        ).where(OperationsOrderLine.is_active.is_(True), OperationsOrderLine.created_at >= start_at)
        predicate = operations_line_scope_predicate(user)
        if predicate is not None:
            stmt = stmt.where(predicate)
        stmt = stmt.group_by(month).order_by(month)
        data = {(r.month.year, r.month.month): (r.primary, r.secondary) for r in db.session.execute(stmt)}
        return _trend_payload("Operations Trend", "Order Lines", "Booked Quantity", data, starts)

    return _trend_payload("Business Trend", "Activity", "Quantity", {}, starts)


def build_dashboard_context(user, *, trend_months: int = 6) -> dict:
    months = trend_months if trend_months in (3, 6, 12) else 6
    perms = _dashboard_permission_map(user)
    identity = dashboard_identity(user, perms)
    now = business_now()
    if 5 <= now.hour < 12:
        greeting = "Good Morning"
    elif 12 <= now.hour < 17:
        greeting = "Good Afternoon"
    else:
        greeting = "Good Evening"
    tasks = task_summary(user)
    return {
        "identity": identity,
        "greeting": greeting,
        "business_now": now,
        "metrics": smart_home_metrics(user, perms, identity),
        "trend": smart_home_trend(user, perms, identity, months),
        "trend_months": months,
        "attention_items": smart_home_attention(user, perms),
        "recent_tasks": tasks,
        "active_task_count": _home_task_counts(user)[0],
        "today": business_today(),
    }
