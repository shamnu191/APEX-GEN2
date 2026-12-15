from __future__ import annotations
from SIERRA_HEALTHCARE.app.modules.inventory.queries import _active_stock_predicate

from dataclasses import dataclass, asdict, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from flask import current_app, g, has_request_context, request, url_for
from hashlib import sha256
from werkzeug.routing import BuildError
from SIERRA_HEALTHCARE.app.modules.operations.fulfillment_aggregates import effective_doe_qty_subquery
from sqlalchemy import case, distinct, func, text, literal, or_, select

from SIERRA_HEALTHCARE.app.core.timezone import business_now, business_today
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.modules.home.models import UserDashboardLayout, UserDashboardWidget
from SIERRA_HEALTHCARE.app.modules.home.metric_registry import DOMAINS, DEFAULTS, options as metric_options, validate_selection
from SIERRA_HEALTHCARE.app.modules.home.metric_selection import SERIES_FIELDS, apply_legacy_selection, ChartCompositionError
from SIERRA_HEALTHCARE.app.modules.home.services import (
    ACTIVE_PO_STATUSES, _dashboard_permission_map, _home_task_counts,
    dashboard_identity, smart_home_attention, task_summary,
)
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt, StockActivity, STOCK_ISSUE_ACTIVE
from SIERRA_HEALTHCARE.app.modules.inventory.sfda import SFDA_PENDING
from SIERRA_HEALTHCARE.app.modules.inventory.balances import operational_location_balance_subquery
from SIERRA_HEALTHCARE.app.modules.items.models import Item
from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
from SIERRA_HEALTHCARE.app.modules.locations.models import Location
from SIERRA_HEALTHCARE.app.modules.notifications.models import Notification
from SIERRA_HEALTHCARE.app.modules.notifications.workspace_scope import notification_workspace_predicate
from SIERRA_HEALTHCARE.app.modules.operations.models import OperationsOrderLine, OperationsBooking
from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import active_booked_qty_subquery, active_on_hold_qty_subquery
from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import operations_line_scope_predicate, sales_profile_for_user
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine, PurchaseOrderShortfall, SHORTFALL_OPEN
from SIERRA_HEALTHCARE.app.modules.shipments.models import (
    Shipment, ShipmentLine, WarehouseReceipt, SHIPMENT_DISPATCHED, SHIPMENT_IN_TRANSIT, SHIPMENT_ARRIVED,
    SHIPMENT_CLEARED_PORT, SHIPMENT_ARRIVED_WAREHOUSE, SHIPMENT_RECEIVED_WAREHOUSE, SHIPMENT_STATUS_LABELS,
)
from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
from SIERRA_HEALTHCARE.app.modules.delivery_requests.models import (
    DeliveryRequest, DeliveryRequestLine, DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE,
    DELIVERY_REQUEST_AWAITING_RESPONSE,
)

MAX_ACTIVE_WIDGETS = 12
MAX_TOTAL_WIDGETS = MAX_ACTIVE_WIDGETS + 1  # Quick Links is navigation, not a live data widget.
SIZE_KEYS = ("SMALL", "MEDIUM", "LARGE", "FULL")  # legacy compatibility only
GRID_COLUMNS = 12
MIN_HEIGHT_SPAN = 2
MAX_HEIGHT_SPAN = 24
DATE_RANGE_KEYS = ("TODAY", "LAST_7_DAYS", "LAST_30_DAYS", "THIS_MONTH", "PREVIOUS_MONTH", "LAST_3_MONTHS", "LAST_6_MONTHS", "LAST_12_MONTHS", "YEAR_TO_DATE", "CUSTOM")
TOP_N_VALUES = (5, 10, 15, 20)
CHART_TYPES = ("LINE", "BAR", "GROUPED_BAR", "STACKED_BAR", "PERCENT_STACKED_BAR", "DONUT", "PIE", "HORIZONTAL_BAR", "RANKING", "COMPARISON", "MULTI_LINE")


def dashboard_storage_ready() -> bool:
    """Return whether the additive per-user dashboard preference schema exists.

    Home must remain usable when a code update is started before Alembic has
    been upgraded.  The dashboard can render its permission-aware default
    layout without these preference tables; only Save/Reset require them.
    """
    # The request's workspace-specific schema lease already verified the
    # required head. Only offline migration tooling needs a metadata probe.
    if has_request_context() and getattr(g, 'apex_verified_identity', None):
        return True
    try:
        # One metadata query, scoped to the current Healthcare database and search
        # path. Reflecting all PostgreSQL column/domain types on each deferred
        # widget added several round trips before its own aggregate could run.
        if has_request_context() and hasattr(g, "_hc_home_schema_ready"):
            return g._hc_home_schema_ready
        ready = bool(db.session.scalar(text("""
            SELECT to_regclass('user_dashboard_layouts') IS NOT NULL AND count(*) = 2
              FROM pg_catalog.pg_attribute
             WHERE attrelid = to_regclass('user_dashboard_widgets')
               AND attname IN ('width_span','height_span') AND NOT attisdropped
        """)))
        if has_request_context():
            g._hc_home_schema_ready = ready
        return ready
    except Exception:
        # Do not convert a missed preference migration into a post-login 500.
        # Other canonical Home queries will still surface a genuine database
        # outage rather than being silently hidden here.
        db.session.rollback()
        return False


@dataclass(frozen=True)
class WidgetDefinition:
    key: str
    title: str
    widget_type: str
    category: str
    icon: str
    required_any: tuple[str, ...] = ()
    required_all: tuple[str, ...] = ()
    sizes: tuple[str, ...] = ("MEDIUM", "LARGE")
    default_size: str = "MEDIUM"
    chart_types: tuple[str, ...] = ()
    default_chart: str | None = None
    date_ranges: tuple[str, ...] = ()
    default_date_range: str | None = None
    filters: tuple[str, ...] = ()
    target_endpoint: str | None = None
    financial: bool = False
    default_top_n: int | None = None
    allow_multiple: bool = False
    description: str = ""
    navigation_key: str | None = None
    module_id: str | None = None
    submodule_id: str | None = None
    workspace: str | None = None
    target_kwargs: tuple[tuple[str, str], ...] = ()
    target_fragment: str = ""


def _w(key, title, widget_type, category, icon, **kwargs):
    return WidgetDefinition(key, title, widget_type, category, icon, **kwargs)


def _legacy_width_from_size(size_key: str | None) -> int:
    return {"SMALL": 3, "MEDIUM": 4, "LARGE": 8, "FULL": 12}.get(str(size_key or "").upper(), 4)


def _legacy_size_from_width(width_span: int) -> str:
    if width_span <= 3:
        return "SMALL"
    if width_span <= 6:
        return "MEDIUM"
    if width_span <= 10:
        return "LARGE"
    return "FULL"


def _layout_metrics(definition: WidgetDefinition) -> dict[str, int]:
    """Responsive grid rules for direct edge/corner resizing.

    Width/height are presentation preferences only. The 12-column/row-span
    values are stable across desktop resolutions and never trigger analytics
    queries while the user drags a resize handle.
    """
    widget_type = str(definition.widget_type or "").upper()
    default_width = _legacy_width_from_size(definition.default_size)
    if widget_type in {"KPI", "SHORTCUT"}:
        return {"min_width_span": 2, "min_height_span": 3, "default_width_span": max(3, default_width), "default_height_span": 3}
    if widget_type == "QUICK_LINK":
        return {"min_width_span": 3, "min_height_span": 5, "default_width_span": max(4, default_width), "default_height_span": 6}
    if widget_type in {"LIST", "TASK"}:
        return {"min_width_span": 4, "min_height_span": 6, "default_width_span": max(4, default_width), "default_height_span": 8}
    return {"min_width_span": 4, "min_height_span": 7, "default_width_span": 12 if definition.default_size == "FULL" else 6, "default_height_span": 11}


WIDGET_REGISTRY: dict[str, WidgetDefinition] = {row.key: row for row in (
    # Canonical, independently selectable metric sets.
    _w("inventory_analytics", "Inventory Analytics", "COMPARISON", "INVENTORY", "inventory", required_any=("inventory",), chart_types=("BAR", "GROUPED_BAR", "DONUT", "STACKED_BAR"), default_chart="BAR", filters=("warehouse", "supplier", "item_type", "item", "sfda_status", "flag_status", "expiry_range"), default_size="LARGE", allow_multiple=True),
    _w("procurement_analytics", "Procurement Analytics", "COMPARISON", "ORDERS / PO", "reports", required_any=("procurement_open_orders", "procurement_purchase_orders"), chart_types=("BAR", "GROUPED_BAR", "DONUT", "STACKED_BAR"), default_chart="BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_12_MONTHS", filters=("supplier", "item_type", "item", "grouping"), default_size="LARGE", allow_multiple=True),
    _w("shipment_analytics", "Shipment Analytics", "DISTRIBUTION", "SHIPMENTS", "shipment", required_any=("procurement_upcoming_shipments", "warehouse_receipt"), chart_types=("BAR", "DONUT", "STACKED_BAR"), default_chart="DONUT", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_12_MONTHS", filters=("supplier", "item_type", "item", "grouping"), default_size="LARGE", allow_multiple=True),
    _w("warehouse_analytics", "Warehouse Analytics", "COMPARISON", "WAREHOUSE", "warehouse", required_any=("inventory", "warehouse_receipt", "transfer_out", "transfer_return"), chart_types=("BAR", "GROUPED_BAR", "DONUT", "STACKED_BAR", "LINE", "MULTI_LINE"), default_chart="BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("warehouse", "supplier", "item_type", "item", "grouping"), default_size="LARGE", allow_multiple=True),
    _w("operations_analytics", "Operations Analytics", "COMPARISON", "OPERATIONS", "tracking", required_any=("operations_order_tracking",), chart_types=("BAR", "GROUPED_BAR", "DONUT", "STACKED_BAR", "LINE", "MULTI_LINE"), default_chart="BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("supplier", "item_type", "item", "sales_rep", "grouping"), default_size="LARGE", allow_multiple=True),
    _w("invoice_analytics", "Invoice Analytics", "COMPARISON", "OPERATIONS / INVOICING", "invoice", required_any=("invoices",), chart_types=("BAR", "GROUPED_BAR", "DONUT", "STACKED_BAR", "LINE", "MULTI_LINE"), default_chart="DONUT", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("supplier", "item_type", "item", "sales_rep", "grouping"), default_size="LARGE", allow_multiple=True),

    # GENERAL / WORKSPACE
    _w("open_tasks", "My Open Tasks", "KPI", "GENERAL", "tasks", sizes=("SMALL",), default_size="SMALL", target_endpoint="tasks.list_tasks"),
    _w("unread_notifications", "Unread Notifications", "KPI", "GENERAL", "bell", sizes=("SMALL",), default_size="SMALL", target_endpoint="notifications.list_notifications"),
    _w("attention_required", "Attention Required", "LIST", "GENERAL", "warning", sizes=("MEDIUM", "LARGE"), default_size="MEDIUM"),
    _w("my_tasks", "My Tasks", "TASK", "GENERAL", "tasks", sizes=("MEDIUM", "LARGE"), default_size="MEDIUM", target_endpoint="tasks.list_tasks"),
    _w("quick_links", "Quick Links", "QUICK_LINK", "GENERAL", "apps", sizes=("MEDIUM", "LARGE"), default_size="MEDIUM"),

    # KPI CARDS
    _w("po_open", "Open Orders", "KPI", "PROCUREMENT", "open-file", required_any=("procurement_open_orders", "procurement_purchase_orders"), sizes=("SMALL",), default_size="SMALL", target_endpoint="procurement.open_orders"),
    _w("po_pending", "Pending Orders", "KPI", "PROCUREMENT", "clock-file", required_any=("procurement_pending_orders",), sizes=("SMALL",), default_size="SMALL", target_endpoint="procurement.pending_orders"),
    _w("po_shortfall", "Shortfall Orders", "KPI", "PROCUREMENT", "warning", required_any=("procurement_shortfall_orders",), sizes=("SMALL",), default_size="SMALL", target_endpoint="procurement.shortfall_orders"),
    _w("shipment_active", "Active Shipments", "KPI", "SHIPMENTS", "shipment", required_any=("procurement_upcoming_shipments", "warehouse_receipt"), sizes=("SMALL",), default_size="SMALL", target_endpoint="shipments.upcoming_shipments"),
    _w("shipment_in_transit", "Shipments In Transit", "KPI", "SHIPMENTS", "shipment", required_any=("procurement_upcoming_shipments", "warehouse_receipt"), sizes=("SMALL",), default_size="SMALL", target_endpoint="shipments.upcoming_shipments"),
    _w("shipment_arrived_port", "Arrived at Port", "KPI", "SHIPMENTS", "shipment", required_any=("procurement_upcoming_shipments", "warehouse_receipt"), sizes=("SMALL",), default_size="SMALL", target_endpoint="shipments.upcoming_shipments"),
    _w("shipment_cleared_port", "Cleared From Port", "KPI", "SHIPMENTS", "receiving", required_any=("procurement_upcoming_shipments", "warehouse_receipt"), sizes=("SMALL",), default_size="SMALL", target_endpoint="shipments.upcoming_shipments"),
    _w("ready_receiving", "Ready for Receiving", "KPI", "WAREHOUSE", "receiving", required_any=("warehouse_receipt",), sizes=("SMALL",), default_size="SMALL", target_endpoint="warehouse_receipts.list_receipts"),
    _w("pending_allocation", "Pending Allocation", "KPI", "WAREHOUSE", "allocation", required_any=("pending_allocation",), sizes=("SMALL",), default_size="SMALL", target_endpoint="inventory.pending_allocation"),
    _w("warehouse_delivery_requests", "Delivery Requests", "KPI", "WAREHOUSE", "delivery", required_any=("warehouse_delivery_requests",), sizes=("SMALL",), default_size="SMALL", target_endpoint="delivery_requests.list_requests"),
    _w("inventory_flagged", "Flagged Stock", "KPI", "INVENTORY", "warning", required_any=("inventory",), sizes=("SMALL",), default_size="SMALL", target_endpoint="inventory.list_inventory"),
    _w("inventory_sfda_pending", "SFDA Pending", "KPI", "INVENTORY", "clock-file", required_any=("inventory",), sizes=("SMALL",), default_size="SMALL", target_endpoint="inventory.list_inventory"),
    _w("invoice_total", "Total Invoices", "KPI", "OPERATIONS / INVOICING", "invoice", required_any=("invoices",), sizes=("SMALL",), default_size="SMALL", target_endpoint="invoices.list_invoices"),
    _w("invoice_paid", "Paid Invoices", "KPI", "OPERATIONS / INVOICING", "invoice", required_any=("invoices",), sizes=("SMALL",), default_size="SMALL", target_endpoint="invoices.list_invoices"),
    _w("invoice_unpaid", "Unpaid Invoices", "KPI", "OPERATIONS / INVOICING", "warning", required_any=("invoices",), sizes=("SMALL",), default_size="SMALL", target_endpoint="invoices.list_invoices"),
    _w("invoice_value", "Invoice Value", "KPI", "OPERATIONS / INVOICING", "reports", required_any=("invoices",), sizes=("SMALL",), default_size="SMALL", target_endpoint="invoices.list_invoices", financial=True),
    _w("invoice_missing_asn", "Missing ASN", "KPI", "OPERATIONS / INVOICING", "warning", required_any=("invoices",), sizes=("SMALL",), default_size="SMALL", target_endpoint="invoices.list_invoices"),
    _w("invoice_missing_gr", "Missing GR", "KPI", "OPERATIONS / INVOICING", "warning", required_any=("invoices",), sizes=("SMALL",), default_size="SMALL", target_endpoint="invoices.list_invoices"),
    _w("invoice_missing_sus", "Missing Invoice Submission", "KPI", "OPERATIONS / INVOICING", "warning", required_any=("invoices",), sizes=("SMALL",), default_size="SMALL", target_endpoint="invoices.list_invoices"),
    _w("invoice_receipt_pending", "Receipt Pending", "KPI", "OPERATIONS / INVOICING", "clock-file", required_any=("invoices",), sizes=("SMALL",), default_size="SMALL", target_endpoint="invoices.list_invoices"),
    _w("ops_open", "Open Order Lines", "KPI", "OPERATIONS", "tracking", required_any=("operations_order_tracking",), sizes=("SMALL",), default_size="SMALL", target_endpoint="operations.order_tracking"),
    _w("ops_booked", "Booked Quantity", "KPI", "OPERATIONS", "booked", required_any=("operations_booked_qty",), sizes=("SMALL",), default_size="SMALL", target_endpoint="operations.booked_qty"),
    _w("ops_requests", "Pending Delivery Requests", "KPI", "OPERATIONS", "delivery", required_any=("operations_delivery_request",), sizes=("SMALL",), default_size="SMALL", target_endpoint="delivery_requests.operations_requests"),
    _w("ops_due", "Deliveries Next 7 Days", "KPI", "OPERATIONS", "booked", required_any=("operations_order_tracking",), sizes=("SMALL",), default_size="SMALL", target_endpoint="operations.order_tracking"),

    # APEX ANALYTICS WORKSPACE — every definition is controlled and permission-aware.
    _w("top_moving_items", "Top Moving Items", "RANKING", "INVENTORY", "reports", required_any=("inventory", "admin_stock_activity"), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_30_DAYS", filters=("warehouse", "supplier", "item_type", "item", "movement_basis"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("lowest_available_stock", "Lowest Available Stock", "RANKING", "INVENTORY", "inventory", required_any=("inventory",), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", filters=("warehouse", "supplier", "item_type"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("highest_available_stock", "Highest Available Stock", "RANKING", "INVENTORY", "inventory", required_any=("inventory",), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", filters=("warehouse", "supplier", "item_type"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("stock_by_warehouse", "Available Stock by Warehouse", "DISTRIBUTION", "INVENTORY", "warehouse", required_any=("inventory",), chart_types=("BAR", "DONUT", "RANKING"), default_chart="BAR", filters=("supplier", "item_type", "item"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("stock_by_item_type", "Available Stock by Item Type", "DISTRIBUTION", "INVENTORY", "inventory", required_any=("inventory",), chart_types=("BAR", "DONUT", "RANKING"), default_chart="BAR", filters=("warehouse", "supplier"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("movement_trend", "Stock Movement Trend", "TREND", "INVENTORY", "reports", required_any=("inventory", "admin_stock_activity"), chart_types=("MULTI_LINE", "STACKED_BAR", "BAR"), default_chart="MULTI_LINE", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("warehouse", "supplier", "item_type", "item", "grouping"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("transfer_activity_trend", "Transfer Activity", "TREND", "INVENTORY", "transfer", required_any=("transfer_out", "transfer_return", "admin_stock_activity"), chart_types=("MULTI_LINE", "STACKED_BAR", "BAR"), default_chart="STACKED_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("warehouse", "supplier", "item_type", "item", "grouping"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),

    _w("po_trend", "PO Ordered Quantity Trend", "TREND", "ORDERS / PO", "reports", required_any=("procurement_open_orders", "procurement_purchase_orders"), chart_types=("LINE", "BAR"), default_chart="BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("supplier", "item_type", "item", "grouping"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("po_status_distribution", "Purchase Orders by Status", "DISTRIBUTION", "ORDERS / PO", "reports", required_any=("procurement_open_orders", "procurement_purchase_orders"), chart_types=("DONUT", "BAR", "RANKING"), default_chart="DONUT", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("supplier",), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("top_ordered_items", "Top Ordered Items", "RANKING", "ORDERS / PO", "reports", required_any=("procurement_open_orders", "procurement_purchase_orders"), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_3_MONTHS", filters=("supplier", "item_type", "item"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),

    _w("shipment_status_distribution", "Shipment Status Distribution", "DISTRIBUTION", "SHIPMENTS", "shipment", required_any=("procurement_upcoming_shipments", "warehouse_receipt"), chart_types=("DONUT", "BAR", "RANKING"), default_chart="DONUT", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("supplier",), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("shipment_qty_trend", "Shipment Quantity Trend", "TREND", "SHIPMENTS", "shipment", required_any=("procurement_upcoming_shipments", "warehouse_receipt"), chart_types=("LINE", "BAR"), default_chart="LINE", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("supplier", "item_type", "item", "grouping"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("shipment_qty_by_item", "Shipment Quantity by Item", "RANKING", "SHIPMENTS", "shipment", required_any=("procurement_upcoming_shipments", "warehouse_receipt"), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_3_MONTHS", filters=("supplier", "item_type", "item"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),

    _w("receipt_qty_trend", "Warehouse Receipt Quantity Trend", "TREND", "WAREHOUSE", "receiving", required_any=("warehouse_receipt",), chart_types=("LINE", "BAR"), default_chart="BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("supplier", "item_type", "item", "grouping"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("receipt_quality_distribution", "Good vs Damage vs Missing", "COMPARISON", "WAREHOUSE", "receiving", required_any=("warehouse_receipt",), chart_types=("DONUT", "BAR", "COMPARISON"), default_chart="DONUT", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("supplier", "item_type", "item"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("received_qty_by_item", "Received Quantity by Item", "RANKING", "WAREHOUSE", "receiving", required_any=("warehouse_receipt",), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_3_MONTHS", filters=("supplier", "item_type", "item"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),

    _w("ops_ordered_trend", "Ordered Quantity Trend", "TREND", "SALES / OPERATIONS", "reports", required_any=("operations_order_tracking",), chart_types=("LINE", "BAR"), default_chart="LINE", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("item_type", "item", "sales_rep", "grouping"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("ops_booked_trend", "Booked Quantity Trend", "TREND", "SALES / OPERATIONS", "reports", required_any=("operations_booked_qty", "operations_order_tracking"), chart_types=("LINE", "BAR"), default_chart="LINE", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("item_type", "item", "sales_rep", "grouping"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("ops_delivered_trend", "Delivered Quantity Trend", "TREND", "SALES / OPERATIONS", "reports", required_any=("operations_order_tracking",), chart_types=("LINE", "BAR"), default_chart="LINE", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("item_type", "item", "sales_rep", "grouping"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("item_demand", "Item Demand", "RANKING", "SALES / OPERATIONS", "reports", required_any=("operations_order_tracking", "invoices", "operations_booked_qty", "operations_delivery_request", "warehouse_delivery_requests", "transfer_out"), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_30_DAYS", filters=("supplier", "item_type", "item", "sales_rep", "demand_basis"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("operations_multi_series", "Ordered vs Invoiced vs Booked Quantity", "MULTI", "SALES / OPERATIONS", "reports", required_all=("operations_order_tracking", "invoices", "operations_booked_qty"), chart_types=("MULTI_LINE", "BAR", "STACKED_BAR"), default_chart="MULTI_LINE", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("item_type", "item", "sales_rep", "grouping"), sizes=("LARGE", "FULL"), default_size="LARGE", allow_multiple=True),

    # Keep the historic key so existing customized Homes migrate logically instead of breaking.
    _w("invoice_trend", "Invoice Quantity Trend", "TREND", "OPERATIONS / INVOICING", "invoice", required_any=("invoices",), chart_types=("LINE", "BAR"), default_chart="LINE", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("item_type", "item", "sales_rep", "grouping"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("invoice_value_trend", "Invoice Value Trend", "TREND", "OPERATIONS / INVOICING", "reports", required_any=("invoices",), chart_types=("LINE", "BAR"), default_chart="LINE", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("item_type", "item", "sales_rep", "grouping"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", financial=True, allow_multiple=True),
    _w("invoice_paid_distribution", "Paid vs Unpaid", "DISTRIBUTION", "OPERATIONS / INVOICING", "invoice", required_any=("invoices",), chart_types=("DONUT", "BAR", "COMPARISON"), default_chart="DONUT", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("item_type", "item", "sales_rep"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("top_invoiced_items", "Top Invoiced Items", "RANKING", "OPERATIONS / INVOICING", "invoice", required_any=("invoices",), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_3_MONTHS", filters=("item_type", "item", "sales_rep"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),

    # MNC BUSINESS-FIRST MANAGEMENT ANALYTICS
    _w("po_quantity_status", "PO / Order Quantity Status", "SUMMARY_CHART", "MANAGEMENT", "reports", required_any=("operations_order_tracking",), chart_types=("STACKED_BAR", "GROUPED_BAR", "DONUT", "BAR"), default_chart="STACKED_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_12_MONTHS", filters=("supplier", "item_type", "item", "sales_rep"), sizes=("LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("top_due_pos", "Top POs by Due Quantity", "RANKING", "ORDERS / PO", "reports", required_any=("operations_order_tracking",), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_12_MONTHS", filters=("supplier", "item_type", "item", "sales_rep"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("due_by_supplier", "Due Quantity by Supplier", "RANKING", "ORDERS / PO", "reports", required_any=("operations_order_tracking",), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_12_MONTHS", filters=("supplier", "item_type", "item", "sales_rep"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("due_by_item", "Due Quantity by Item", "RANKING", "ITEM & DEMAND", "reports", required_any=("operations_order_tracking",), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_12_MONTHS", filters=("supplier", "item_type", "item", "sales_rep"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("invoice_business_summary", "Invoice Business Summary", "SUMMARY_CHART", "OPERATIONS / INVOICING", "invoice", required_any=("invoices",), chart_types=("BAR", "DONUT", "GROUPED_BAR"), default_chart="BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_12_MONTHS", filters=("supplier", "item_type", "item", "sales_rep"), sizes=("LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("item_requirement_vs_available", "Item Requirement vs Available", "COMPARISON", "ITEM & DEMAND", "reports", required_all=("operations_order_tracking", "inventory"), chart_types=("GROUPED_BAR", "BAR", "HORIZONTAL_BAR", "COMPARISON"), default_chart="GROUPED_BAR", filters=("warehouse", "supplier", "item_type", "item", "sales_rep", "schedule_range"), sizes=("LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("high_requirement_low_stock", "High Requirement / Low Available", "RANKING", "ITEM & DEMAND", "warning", required_all=("operations_order_tracking", "inventory"), chart_types=("GROUPED_BAR", "HORIZONTAL_BAR", "RANKING"), default_chart="GROUPED_BAR", filters=("warehouse", "supplier", "item_type", "item", "sales_rep"), sizes=("LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("high_stock_low_requirement", "High Stock / Low Requirement", "RANKING", "ITEM & DEMAND", "inventory", required_all=("operations_order_tracking", "inventory"), chart_types=("GROUPED_BAR", "HORIZONTAL_BAR", "RANKING"), default_chart="GROUPED_BAR", filters=("warehouse", "supplier", "item_type", "item", "sales_rep"), sizes=("LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("top_delivered_items", "Top Delivered Items", "RANKING", "ITEM & DEMAND", "delivery", required_any=("operations_order_tracking", "operations_booked_qty"), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_3_MONTHS", filters=("supplier", "item_type", "item", "sales_rep"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("slow_moving_items", "Slow Moving Items", "RANKING", "INVENTORY", "reports", required_any=("inventory", "admin_stock_activity"), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("warehouse", "supplier", "item_type", "item"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("no_movement_items", "No Movement Items", "RANKING", "INVENTORY", "warning", required_any=("inventory", "admin_stock_activity"), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", date_ranges=DATE_RANGE_KEYS, default_date_range="LAST_6_MONTHS", filters=("warehouse", "supplier", "item_type", "item"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("shipment_eta_risk", "Shipment ETA Risk", "RANKING", "SHIPMENTS", "warning", required_any=("procurement_upcoming_shipments", "warehouse_receipt"), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),

    # READ-ONLY ALLOCATION + PROCUREMENT PIPELINE — same central Operations and Inventory facts.
    _w("stock_coverage_allocation", "Stock Coverage & Suggested Allocation", "COMPARISON", "MANAGEMENT", "reports", required_all=("operations_order_tracking", "inventory"), chart_types=("GROUPED_BAR", "HORIZONTAL_BAR", "RANKING"), default_chart="GROUPED_BAR", filters=("warehouse", "supplier", "item_type", "item", "sales_rep"), sizes=("LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("expiry_allocation_opportunity", "Expiry Suggested Allocation", "COMPARISON", "EXPIRY WATCH", "warning", required_all=("operations_order_tracking", "inventory"), chart_types=("GROUPED_BAR", "HORIZONTAL_BAR", "RANKING"), default_chart="GROUPED_BAR", filters=("expiry_range", "warehouse", "supplier", "item_type", "item", "sales_rep"), sizes=("LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("procurement_pipeline", "Procurement Pipeline", "COMPARISON", "ORDERS / PO", "reports", required_all=("operations_order_tracking", "inventory", "procurement_purchase_orders"), chart_types=("GROUPED_BAR", "BAR", "HORIZONTAL_BAR"), default_chart="GROUPED_BAR", filters=("warehouse", "supplier", "item_type", "item", "sales_rep"), sizes=("LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("procurement_gap_items", "Top Procurement Gap Items", "RANKING", "ORDERS / PO", "warning", required_all=("operations_order_tracking", "inventory", "procurement_purchase_orders"), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", filters=("warehouse", "supplier", "item_type", "item", "sales_rep"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("ordered_not_dispatched", "Ordered Not Dispatched", "RANKING", "ORDERS / PO", "reports", required_all=("operations_order_tracking", "inventory", "procurement_purchase_orders"), chart_types=("HORIZONTAL_BAR", "BAR", "RANKING"), default_chart="HORIZONTAL_BAR", filters=("supplier", "item_type", "item"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("waiting_arrival", "Waiting for Warehouse Receipt", "RANKING", "SHIPMENTS", "shipment", required_all=("operations_order_tracking", "inventory", "procurement_purchase_orders"), chart_types=("HORIZONTAL_BAR", "BAR", "RANKING"), default_chart="HORIZONTAL_BAR", filters=("supplier", "item_type", "item"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("projected_supply", "Projected Supply", "COMPARISON", "ORDERS / PO", "reports", required_all=("operations_order_tracking", "inventory", "procurement_purchase_orders"), chart_types=("GROUPED_BAR", "BAR", "HORIZONTAL_BAR"), default_chart="GROUPED_BAR", filters=("warehouse", "supplier", "item_type", "item"), sizes=("LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("unallocated_warehouse_stock", "Unallocated Warehouse Stock", "DISTRIBUTION", "WAREHOUSE", "warehouse", required_any=("inventory",), chart_types=("BAR", "DONUT", "RANKING"), default_chart="BAR", filters=("warehouse", "supplier", "item_type", "item"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),

    # EXPIRY WATCH — current physical stock + canonical requirement, never an allocation engine.
    _w("expiry_watch_summary", "Expiry Watch", "SUMMARY_CHART", "EXPIRY WATCH", "warning", required_all=("inventory", "operations_order_tracking"), chart_types=("DONUT", "BAR", "GROUPED_BAR"), default_chart="DONUT", filters=("expiry_range", "warehouse", "supplier", "item_type", "item", "stock_basis", "sfda_status", "flag_status"), sizes=("LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("expiry_exposure_items", "Top Expiry Exposure Items", "RANKING", "EXPIRY WATCH", "warning", required_all=("inventory", "operations_order_tracking"), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", filters=("expiry_range", "warehouse", "supplier", "item_type", "item", "stock_basis", "sfda_status", "flag_status"), sizes=("LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("expiry_earliest_batches", "Earliest Expiring Stock", "RANKING", "EXPIRY WATCH", "clock-file", required_all=("inventory", "operations_order_tracking"), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="RANKING", filters=("expiry_range", "warehouse", "supplier", "item_type", "item", "stock_basis"), sizes=("LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("expiry_by_month", "Expiry Quantity by Month", "TREND", "EXPIRY WATCH", "clock-file", required_any=("inventory",), chart_types=("LINE", "BAR"), default_chart="BAR", filters=("expiry_range", "warehouse", "supplier", "item_type", "item", "stock_basis"), sizes=("LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("expiry_vs_requirement", "Expiry vs Open Requirement", "COMPARISON", "EXPIRY WATCH", "reports", required_all=("inventory", "operations_order_tracking"), chart_types=("GROUPED_BAR", "BAR", "HORIZONTAL_BAR", "COMPARISON"), default_chart="GROUPED_BAR", filters=("expiry_range", "warehouse", "supplier", "item_type", "item", "stock_basis", "sales_rep"), sizes=("LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("expiry_utilization_risk", "Potential Utilization vs Expiry Risk", "DISTRIBUTION", "EXPIRY WATCH", "reports", required_all=("inventory", "operations_order_tracking"), chart_types=("DONUT", "BAR"), default_chart="DONUT", filters=("expiry_range", "warehouse", "supplier", "item_type", "item", "stock_basis", "sales_rep"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", allow_multiple=True),
    _w("expiry_no_requirement", "Expiring Stock With No Requirement", "RANKING", "EXPIRY WATCH", "warning", required_all=("inventory", "operations_order_tracking"), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", filters=("expiry_range", "warehouse", "supplier", "item_type", "item", "stock_basis", "sales_rep"), sizes=("LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("expiry_by_warehouse", "Expiring Stock by Warehouse", "DISTRIBUTION", "EXPIRY WATCH", "warehouse", required_any=("inventory",), chart_types=("BAR", "DONUT", "RANKING"), default_chart="BAR", filters=("expiry_range", "warehouse", "supplier", "item_type", "item", "stock_basis"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("expiry_by_supplier", "Expiring Stock by Supplier", "DISTRIBUTION", "EXPIRY WATCH", "reports", required_any=("inventory",), chart_types=("BAR", "DONUT", "RANKING"), default_chart="BAR", filters=("expiry_range", "warehouse", "supplier", "item_type", "item", "stock_basis"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("expiry_by_item_type", "Expiring Stock by Item Type", "DISTRIBUTION", "EXPIRY WATCH", "inventory", required_any=("inventory",), chart_types=("BAR", "DONUT", "RANKING"), default_chart="BAR", filters=("expiry_range", "warehouse", "supplier", "item_type", "item", "stock_basis"), sizes=("MEDIUM", "LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),
    _w("expired_stock", "Expired Stock", "RANKING", "EXPIRY WATCH", "warning", required_any=("inventory",), chart_types=("HORIZONTAL_BAR", "RANKING", "BAR"), default_chart="HORIZONTAL_BAR", filters=("warehouse", "supplier", "item_type", "item", "stock_basis"), sizes=("LARGE", "FULL"), default_size="LARGE", default_top_n=10, allow_multiple=True),

)}


def _navigation_widget_key(destination_key: str) -> str:
    # The existing VARCHAR(80) accepts normal technical IDs directly. A stable
    # digest also supports arbitrarily long future route registration keys.
    value = "nav:" + destination_key
    return value if len(value) <= 80 else "nav:" + sha256(destination_key.encode("utf-8")).hexdigest()


def _healthcare_home_target(key, endpoint=None, workspace=None):
    """Exclude Life-only destinations, including saved legacy navigation keys.

    Healthcare procurement, customer approval and warehouse receiving use
    their own local endpoints and permissions, including local_factory_receiving.
    """
    if workspace and workspace != "healthcare":
        return False
    for part in (*str(key or "").removeprefix("nav:").split("::"), endpoint or ""):
        if part in ("factory", "flow", "factoryflow") or part.startswith(
                ("factory.", "factoryflow.", "flow.", "factory_dispatch.", "factory_documents.")):
            return False
    return True


def _retired_life_widget(key):
    return key.startswith(("factory_", "flow_")) or not _healthcare_home_target(key)


def widget_registry(user) -> dict[str, WidgetDefinition]:
    """Current data providers plus automatically discovered navigation widgets.

    WIDGET_REGISTRY contains real analytics/KPI providers, not a module list.
    Every eligible module/submodule comes from the same effective registry used
    by the launcher and hubs. Request-scoped caching cannot outlive a deployment,
    workspace switch or permission change and never stores operational values.
    """
    from SIERRA_HEALTHCARE.app.core.navigation import (
        widget_destinations, workspace_module_definitions,
        INVOICING_DESTINATION_KEY, LEGACY_INVOICING_DESTINATIONS,
    )
    from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
    scope = (str(getattr(user, "id", "")), current_workspace())
    cache = getattr(g, "_apex_home_widget_catalog", None) if has_request_context() else None
    if cache is not None and scope in cache:
        return cache[scope]
    destinations = [row for row in widget_destinations(user)
                    if _healthcare_home_target(row["key"], row["endpoint"], row["workspace"])]
    by_target = {}
    for destination in destinations:
        if destination["kind"] == "submodule":
            by_target[destination["key"].split("::", 1)[1]] = destination
            by_target[destination["endpoint"]] = destination
    registered_targets = {}
    for module in workspace_module_definitions():
        for link in module.links:
            available = module.enabled and link.enabled and link.widget_eligible
            if link.workspaces and current_workspace() not in link.workspaces:
                available = False
            for target in (link.key, *(endpoint for _, endpoint in link.candidates)):
                if target:
                    registered_targets[target] = bool(available or registered_targets.get(target, False))
    definitions = {}
    for key, definition in WIDGET_REGISTRY.items():
        if _retired_life_widget(key) or not _healthcare_home_target(
                key, definition.target_endpoint, definition.workspace):
            continue
        if definition.target_endpoint:
            if not registered_targets.get(definition.target_endpoint, False):
                continue
            destination = by_target.get(definition.target_endpoint)
            if destination:
                definition = replace(definition, target_endpoint=destination["endpoint"],
                    target_kwargs=tuple(destination["kwargs"].items()), target_fragment=destination["fragment"])
            else:
                # A valid legacy metric can be permitted through another source
                # (e.g. Warehouse shipment counts). Preserve its value without
                # sending the user to a page outside their navigation grant.
                definition = replace(definition, target_endpoint=None)
        definitions[key] = definition
    for destination in destinations:
        definition = _w(_navigation_widget_key(destination["key"]), destination["name"],
            "SHORTCUT", destination["module_name"] + " · Modules", destination["icon"],
            sizes=("SMALL", "MEDIUM", "LARGE"), default_size="SMALL",
            target_endpoint=destination["endpoint"], target_kwargs=tuple(destination["kwargs"].items()),
            target_fragment=destination["fragment"], description=destination["description"],
            navigation_key=destination["key"], module_id=destination["module_id"],
            submodule_id=destination["submodule_id"], workspace=destination["workspace"])
        try:
            _target_url(definition, definition.key)
        except BuildError:
            # Removed or incomplete route registrations are never broken links.
            continue
        definitions[definition.key] = definition
    # Resolve saved old module shortcuts through the current authorized target.
    # The alias is excluded from discovery; existing widget identities remain intact.
    invoice_shortcut = definitions.get(_navigation_widget_key(INVOICING_DESTINATION_KEY))
    if invoice_shortcut is not None:
        for old_key, old_endpoint in LEGACY_INVOICING_DESTINATIONS.items():
            # Existing widgets retain their persistent IDs and valid deep links.
            # They represent the same submodule and cannot be newly discovered.
            if old_endpoint not in current_app.view_functions:
                continue
            alias = _navigation_widget_key(old_key)
            definitions[alias] = replace(invoice_shortcut, key=alias,
                                         target_endpoint=old_endpoint)
    if has_request_context():
        if cache is None:
            cache = g._apex_home_widget_catalog = {}
        cache[scope] = definitions
    return definitions


def _ordered_widget_rows(layout) -> list:
    order = (layout.ui_preferences or {}).get("_widget_order", [])
    order = order if isinstance(order, list) else []
    positions = {str(value): index for index, value in enumerate(order)}
    return sorted(layout.widgets, key=lambda row: (positions.get(str(row.id), len(order) + int(row.position)), int(row.id)))


def financial_values_allowed(user, perms: dict[str, bool] | None = None) -> bool:
    perms = perms or _dashboard_permission_map(user)
    return bool(perms.get("invoices") and (getattr(user, "is_admin", False) or sales_profile_for_user(user) is None))


def widget_authorized(user, definition: WidgetDefinition, perms: dict[str, bool] | None = None) -> bool:
    from apex_runtime.home_access import widget_source_allowed
    from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace
    if not widget_source_allowed(user, current_workspace(), definition.key):
        return False
    if definition.navigation_key:
        current = widget_registry(user).get(definition.key)
        return bool(current and current.navigation_key == definition.navigation_key
                    and current.workspace == definition.workspace)
    perms = perms or _dashboard_permission_map(user)
    if definition.required_any and not any(perms.get(k) for k in definition.required_any):
        return False
    if definition.required_all and not all(perms.get(k) for k in definition.required_all):
        return False
    if definition.financial and not financial_values_allowed(user, perms):
        return False
    return True



def _allowed_demand_bases(perms: dict[str, bool]) -> tuple[tuple[str, str], ...]:
    rows: list[tuple[str, str]] = []
    if perms.get("operations_order_tracking"):
        rows.extend((("OPERATIONS_ORDERED_QTY", "Operations Ordered Quantity"), ("DELIVERED_QTY", "Delivered Quantity")))
    if perms.get("invoices"):
        rows.append(("INVOICED_QTY", "Invoiced Quantity"))
    if perms.get("operations_booked_qty") or perms.get("operations_order_tracking"):
        rows.append(("BOOKED_QTY", "Physical Booked Quantity"))
    if perms.get("operations_delivery_request") or perms.get("warehouse_delivery_requests"):
        rows.append(("DELIVERY_REQUESTED_QTY", "Delivery Requested Quantity"))
    if perms.get("transfer_out"):
        rows.append(("TRANSFER_OUT_QTY", "Transfer Out Quantity"))
    # Stable order, no duplicates if a future permission mapping overlaps.
    seen: set[str] = set()
    return tuple((key, label) for key, label in rows if not (key in seen or seen.add(key)))

def authorized_catalog(user, perms: dict[str, bool] | None = None) -> list[dict]:
    from SIERRA_HEALTHCARE.app.core.navigation import LEGACY_INVOICING_DESTINATIONS
    legacy_invoice_keys = {_navigation_widget_key(key) for key in LEGACY_INVOICING_DESTINATIONS}
    perms = perms or _dashboard_permission_map(user)
    rows = []
    for definition in widget_registry(user).values():
        if definition.key in legacy_invoice_keys:
            continue
        if not widget_authorized(user, definition, perms):
            continue
        row = asdict(definition)
        row["layout"] = _layout_metrics(definition)
        row["target_url"] = _target_url(definition, definition.key)
        if definition.widget_type == "SHORTCUT":
            # Reuse the actual Aurora icon renderer when live catalog metadata
            # refreshes a saved shortcut's icon; no second icon mapping in JS.
            row["icon_html"] = str(current_app.jinja_env.get_template("components/aurora_icons.html").module.aurora_icon(definition.icon))
        if definition.key == "item_demand":
            row["demand_bases"] = [{"key": key, "label": label} for key, label in _allowed_demand_bases(perms)]
        if definition.key in DOMAINS:
            row["metric_options"] = metric_options(user, definition.key, perms)
            allowed = {m["key"] for m in row["metric_options"]}
            row["default_selected_metrics"] = [m for m in DEFAULTS[definition.key] if m in allowed]
        rows.append(row)
    return rows


def _default_widget_keys(user, perms, identity) -> list[str]:
    """Build a permission-aware default Home without treating any analytics slot as permanent.

    Role labels are used only as a preference hint after permission checks; the
    actual widget availability remains permission/scope driven.
    """
    profile = sales_profile_for_user(user)
    if getattr(user, "is_admin", False):
        candidates = ["po_open", "shipment_active", "pending_allocation", "invoice_unpaid"]
    elif profile is not None:
        candidates = ["ops_open", "ops_booked", "ops_requests", "ops_due"]
    elif identity.role_label == "Warehouse":
        candidates = ["ready_receiving", "pending_allocation", "warehouse_delivery_requests", "inventory_flagged"]
    elif identity.role_label == "Procurement":
        candidates = ["po_open", "po_pending", "shipment_active", "shipment_in_transit"]
    elif identity.role_label == "Operations":
        candidates = ["ops_open", "ops_booked", "ops_requests", "ops_due"]
    elif perms.get("invoices"):
        candidates = ["invoice_total", "invoice_paid", "invoice_unpaid", "invoice_value" if financial_values_allowed(user, perms) else "invoice_missing_asn"]
    elif perms.get("inventory"):
        candidates = ["inventory_flagged", "inventory_sfda_pending"]
    else:
        candidates = ["open_tasks", "unread_notifications"]

    keys = [key for key in candidates if key in widget_registry(user) and widget_authorized(user, widget_registry(user)[key], perms)]

    # Pick two authorized complementary analytics for the default Home only.
    analytics_candidates: list[str] = []
    if profile is not None or perms.get("operations_order_tracking"):
        analytics_candidates.extend(["po_quantity_status", "item_requirement_vs_available", "operations_multi_series", "item_demand"])
    if perms.get("warehouse_receipt"):
        analytics_candidates.extend(["receipt_quality_distribution", "receipt_qty_trend"])
    if perms.get("inventory") or perms.get("admin_stock_activity"):
        analytics_candidates.extend(["expiry_watch_summary", "item_requirement_vs_available", "top_moving_items", "stock_by_warehouse"])
    if perms.get("procurement_open_orders") or perms.get("procurement_purchase_orders"):
        analytics_candidates.extend(["po_trend", "po_status_distribution"])
    if perms.get("procurement_upcoming_shipments"):
        analytics_candidates.append("shipment_status_distribution")
    if perms.get("invoices"):
        analytics_candidates.append("invoice_trend")
    analytics_candidates.extend(["po_quantity_status", "item_requirement_vs_available", "expiry_watch_summary"])

    chart_count = 0
    selected_chart_types: set[str] = set()
    # Prefer a graph plus a distribution where the user's permissions allow it.
    for prefer_distribution in (False, True):
        for key in analytics_candidates:
            definition = widget_registry(user).get(key)
            if not definition or key in keys or not widget_authorized(user, definition, perms):
                continue
            is_distribution = definition.default_chart in {"DONUT", "PIE"}
            if prefer_distribution and selected_chart_types != {"distribution"} and not is_distribution:
                continue
            if prefer_distribution and selected_chart_types == {"distribution"} and is_distribution:
                continue
            keys.append(key)
            selected_chart_types.add("distribution" if is_distribution else "graph")
            chart_count += 1
            break
    if chart_count < 2:
        for key in analytics_candidates:
            definition = widget_registry(user).get(key)
            if definition and key not in keys and widget_authorized(user, definition, perms):
                keys.append(key)
                break

    for key in ("attention_required", "my_tasks"):
        definition = widget_registry(user).get(key)
        if definition and key not in keys and widget_authorized(user, definition, perms):
            keys.append(key)
    if "open_tasks" not in keys and len(keys) < 8 and "open_tasks" in widget_registry(user):
        keys.append("open_tasks")
    return keys[:8]

def _spec_from_definition(definition: WidgetDefinition, *, position: int, perms: dict[str, bool] | None = None) -> dict:
    config: dict = {}
    if definition.key == "item_demand":
        choices = _allowed_demand_bases(perms or {})
        if choices:
            config["demand_basis"] = choices[0][0]
    if "grouping" in definition.filters:
        config["grouping"] = "AUTO"
    if "schedule_range" in definition.filters:
        config["schedule_range_key"] = "ALL"
    if "expiry_range" in definition.filters:
        config["expiry_range_key"] = "NEXT_3_MONTHS"
    if "stock_basis" in definition.filters:
        config["stock_basis"] = "AVAILABLE"
    layout = _layout_metrics(definition)
    return {
        "id": None,
        "instance_key": f"default-{position}-{definition.key}",
        "widget_key": definition.key,
        "position": position,
        "size_key": definition.default_size,
        "width_span": layout["default_width_span"],
        "height_span": layout["default_height_span"],
        "min_width_span": layout["min_width_span"],
        "min_height_span": layout["min_height_span"],
        "chart_type": definition.default_chart,
        "date_range_key": definition.default_date_range,
        "top_n": definition.default_top_n,
        "warehouse_id": None,
        "supplier_id": None,
        "item_type_id": None,
        "item_id": None,
        "sales_rep_user_id": None,
        "status_key": None,
        "config": config,
        "is_active": True,
    }

def dashboard_specs(user, perms=None, identity=None, *, storage_ready: bool | None = None) -> tuple[list[dict], bool]:
    perms = perms or _dashboard_permission_map(user)
    identity = identity or dashboard_identity(user, perms)
    if storage_ready is None:
        storage_ready = dashboard_storage_ready()
    if not storage_ready:
        specs = [_spec_from_definition(widget_registry(user)[key], position=i, perms=perms) for i, key in enumerate(_default_widget_keys(user, perms, identity), 1)]
        return specs, False
    layout = db.session.execute(select(UserDashboardLayout).where(UserDashboardLayout.user_id == int(user.id))).scalar_one_or_none()
    if has_request_context() and request.endpoint == "home.dashboard":
        # Share the already-read UI settings with the launcher context for
        # this render only. Nothing here participates in authorization.
        setattr(g, f"presentation_preferences_{user.id}", (layout.ui_preferences if layout else None) or {})
    if layout is None or not layout.widgets:
        specs = [_spec_from_definition(widget_registry(user)[key], position=i, perms=perms) for i, key in enumerate(_default_widget_keys(user, perms, identity), 1)]
        return specs, False
    specs = []
    for row in _ordered_widget_rows(layout):
        definition = widget_registry(user).get(row.widget_key)
        if not definition or not row.is_active or not widget_authorized(user, definition, perms):
            continue
        layout_metrics = _layout_metrics(definition)
        width_span = int(getattr(row, "width_span", 0) or _legacy_width_from_size(row.size_key))
        height_span = int(getattr(row, "height_span", 0) or layout_metrics["default_height_span"])
        specs.append({
            "id": int(row.id), "instance_key": f"db-{int(row.id)}", "widget_key": row.widget_key, "position": len(specs) + 1, "size_key": row.size_key,
            "width_span": max(layout_metrics["min_width_span"], min(GRID_COLUMNS, width_span)),
            "height_span": max(layout_metrics["min_height_span"], min(MAX_HEIGHT_SPAN, height_span)),
            "min_width_span": layout_metrics["min_width_span"], "min_height_span": layout_metrics["min_height_span"],
            "chart_type": row.chart_type, "date_range_key": row.date_range_key, "top_n": row.top_n,
            "warehouse_id": row.warehouse_id, "supplier_id": row.supplier_id, "item_type_id": row.item_type_id,
            "item_id": row.item_id, "sales_rep_user_id": row.sales_rep_user_id, "status_key": row.status_key,
            "config": dict(row.config or {}), "is_active": bool(row.is_active),
        })
    # A pre-correction layout may contain only obsolete destinations.
    # Do not mutate saved layouts on a read or discard other valid widgets.
    if not specs and all(_retired_life_widget(row.widget_key) for row in layout.widgets):
        return [_spec_from_definition(widget_registry(user)[key], position=i, perms=perms)
                for i, key in enumerate(_default_widget_keys(user, perms, identity), 1)], False
    return specs[:MAX_TOTAL_WIDGETS], True


def _range_bounds(spec: dict) -> tuple[datetime | date | None, datetime | date | None]:
    key = str(spec.get("date_range_key") or "LAST_30_DAYS").upper()
    today = business_today()
    if key == "TODAY": start = today
    elif key == "LAST_7_DAYS": start = today - timedelta(days=6)
    elif key == "LAST_30_DAYS": start = today - timedelta(days=29)
    elif key == "THIS_MONTH": start = today.replace(day=1)
    elif key == "PREVIOUS_MONTH":
        this_month = today.replace(day=1)
        end = this_month - timedelta(days=1)
        return end.replace(day=1), end
    elif key == "LAST_3_MONTHS": start = today - timedelta(days=92)
    elif key == "LAST_6_MONTHS": start = today - timedelta(days=184)
    elif key == "LAST_12_MONTHS": start = today - timedelta(days=366)
    elif key == "YEAR_TO_DATE": start = today.replace(month=1, day=1)
    elif key == "CUSTOM":
        cfg = spec.get("config") or {}
        try:
            start = date.fromisoformat(str(cfg.get("from_date")))
            end = date.fromisoformat(str(cfg.get("to_date")))
            if start > end: return today - timedelta(days=29), today
            return start, end
        except Exception:
            start = today - timedelta(days=29)
    else: start = today - timedelta(days=29)
    return start, today


def _label_item(item: Item) -> str:
    return f"{item.item_code} · {item.item_name}" if item else "Item"


def _business_date_expr(column):
    return func.date(func.timezone("Asia/Riyadh", column))


def _trend_period(spec: dict, column):
    start, end = _range_bounds(spec)
    days = max(0, (end - start).days) if start is not None and end is not None else 184
    auto_unit = "day" if days <= 31 else ("week" if days <= 120 else "month")
    requested = str((spec.get("config") or {}).get("grouping") or "AUTO").upper()
    unit = {"DAY": "day", "WEEK": "week", "MONTH": "month"}.get(requested, auto_unit)
    # Bound chart point counts. User choice can narrow detail, never explode it.
    if unit == "day" and days > 120:
        unit = "week" if days <= 366 else "month"
    elif unit == "week" and days > 730:
        unit = "month"
    return func.date_trunc(unit, func.timezone("Asia/Riyadh", column)).label("period"), unit


def _period_label(spec: dict) -> str:
    labels = {
        "TODAY": "Today", "LAST_7_DAYS": "Last 7 Days", "LAST_30_DAYS": "Last 30 Days",
        "THIS_MONTH": "This Month", "PREVIOUS_MONTH": "Previous Month", "LAST_3_MONTHS": "Last 3 Months", "LAST_6_MONTHS": "Last 6 Months",
        "LAST_12_MONTHS": "Last 12 Months", "YEAR_TO_DATE": "Year to Date", "CUSTOM": "Custom Range",
    }
    return labels.get(str(spec.get("date_range_key") or "").upper(), "Current Scope")

def _period_series(stmt, *, value_col: str, unit: str, second_col: str | None = None, third_col: str | None = None):
    rows = list(db.session.execute(stmt)); points = []; maxv = 0
    for row in rows:
        for col in (value_col, second_col, third_col):
            if col:
                maxv = max(maxv, float(getattr(row, col) or 0))
    for row in rows:
        period = getattr(row, "period"); primary = float(getattr(row, value_col) or 0)
        if unit == "day": label = period.strftime("%d %b")
        elif unit == "week": label = f"Wk {period.strftime('%d %b')}"
        else: label = period.strftime("%b %y")
        point = {"label": label, "primary": primary, "height": 0 if maxv <= 0 else max(5, round(primary / maxv * 100))}
        if second_col:
            secondary = float(getattr(row, second_col) or 0)
            point["secondary"] = secondary
            point["secondary_height"] = 0 if maxv <= 0 else max(5, round(secondary / maxv * 100))
        if third_col:
            tertiary = float(getattr(row, third_col) or 0)
            point["tertiary"] = tertiary
            point["tertiary_height"] = 0 if maxv <= 0 else max(5, round(tertiary / maxv * 100))
        points.append(point)
    return points

class DashboardDataService:
    def __init__(self, user, perms):
        self.user, self.perms, self.cache = user, perms, {}

    def _cached(self, key, loader):
        if key not in self.cache: self.cache[key] = loader()
        return self.cache[key]

    def tasks(self):
        def load():
            active, overdue = _home_task_counts(self.user)
            return {"open_tasks": active, "overdue": overdue}
        return self._cached("tasks", load)

    def notifications(self):
        return self._cached("notifications", lambda: int(db.session.execute(select(func.count(Notification.id)).where(Notification.recipient_user_id == int(self.user.id), Notification.is_read.is_(False), notification_workspace_predicate(self.user))).scalar_one() or 0))

    def procurement(self):
        def load():
            po = db.session.execute(select(
                func.count(PurchaseOrder.id).filter(PurchaseOrder.status.in_(ACTIVE_PO_STATUSES)).label("open"),
                func.count(PurchaseOrder.id).filter(PurchaseOrder.status == "WAITING_SUPPLIER_REVIEW").label("pending"),
            )).one()
            shortfalls = int(db.session.execute(select(func.count(PurchaseOrderShortfall.id)).where(PurchaseOrderShortfall.status == SHORTFALL_OPEN, PurchaseOrderShortfall.shortfall_qty > 0)).scalar_one() or 0)
            return {"po_open": int(po.open or 0), "po_pending": int(po.pending or 0), "po_shortfall": shortfalls}
        return self._cached("procurement", load)

    def shipments(self):
        def load():
            r = db.session.execute(select(
                func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status != SHIPMENT_RECEIVED_WAREHOUSE).label("active"),
                func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status == SHIPMENT_IN_TRANSIT).label("transit"),
                func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status == SHIPMENT_ARRIVED).label("arrived"),
                func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status == SHIPMENT_CLEARED_PORT).label("cleared"),
                func.count(Shipment.id).filter(Shipment.is_active.is_(True), Shipment.status == SHIPMENT_ARRIVED_WAREHOUSE).label("ready"),
            )).one()
            return {"shipment_active":int(r.active or 0), "shipment_in_transit":int(r.transit or 0), "shipment_arrived_port":int(r.arrived or 0), "shipment_cleared_port":int(r.cleared or 0), "ready_receiving":int(r.ready or 0)}
        return self._cached("shipments", load)

    def warehouse(self):
        def load():
            from SIERRA_HEALTHCARE.app.modules.inventory.queries import pending_allocation_line_count
            alloc = pending_allocation_line_count()
            dr = int(db.session.execute(select(func.count(DeliveryRequest.id)).where(DeliveryRequest.status.in_((DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE)))).scalar_one() or 0)
            inv = db.session.execute(select(
                func.count(InventoryReceipt.id).filter((InventoryReceipt.stock_issue_status == STOCK_ISSUE_ACTIVE) & _active_stock_predicate()).label("flagged"),
                func.count(InventoryReceipt.id).filter((InventoryReceipt.sfda_status == SFDA_PENDING) & _active_stock_predicate()).label("sfda"),
            )).one()
            return {"pending_allocation": alloc, "warehouse_delivery_requests": dr, "inventory_flagged":int(inv.flagged or 0), "inventory_sfda_pending":int(inv.sfda or 0)}
        return self._cached("warehouse", load)

    def operations(self):
        def load():
            predicate = operations_line_scope_predicate(self.user)
            today, week = business_today(), business_today() + timedelta(days=7)
            conditions = [OperationsOrderLine.is_active.is_(True)]
            if predicate is not None: conditions.append(predicate)
            inv = effective_invoiced_qty_subquery("home_custom_ops_invoice")
            bookings = active_booked_qty_subquery("home_custom_ops_booked")
            holds = active_on_hold_qty_subquery("home_custom_ops_hold")
            doe = effective_doe_qty_subquery("home_custom_ops_doe")

            from SIERRA_HEALTHCARE.app.modules.operations.tracking_quantities import remaining_qty_expression
            from SIERRA_HEALTHCARE.app.modules.operations.closure import open_po_predicate
            remaining = case((open_po_predicate(), remaining_qty_expression(invoiced=inv.c.invoiced_qty, historical_invoiced=inv.c.historical_invoiced_qty, booked=bookings.c.booked_qty, held=holds.c.on_hold_qty, doe=doe.c.doe_qty)), else_=0)
            row = db.session.execute(
                select(
                    func.count(OperationsOrderLine.id).filter(remaining > 0).label("open"),
                    func.coalesce(func.sum(bookings.c.booked_qty), 0).label("booked"),
                    func.count(OperationsOrderLine.id).filter(OperationsOrderLine.schedule_date.between(today, week)).label("due"),
                )
                .select_from(OperationsOrderLine)
                .outerjoin(inv, inv.c.operations_order_line_id == OperationsOrderLine.id)
                .outerjoin(bookings, bookings.c.operations_order_line_id == OperationsOrderLine.id)
                .outerjoin(holds, holds.c.operations_order_line_id == OperationsOrderLine.id).outerjoin(doe, doe.c.operations_order_line_id == OperationsOrderLine.id)
                .where(*conditions)
            ).one()
            dr_stmt = select(func.count(distinct(DeliveryRequest.id))).join(DeliveryRequestLine, DeliveryRequestLine.delivery_request_id == DeliveryRequest.id).join(OperationsOrderLine, OperationsOrderLine.id == DeliveryRequestLine.operations_entry_id).where(DeliveryRequest.status.in_((DELIVERY_REQUEST_PENDING, DELIVERY_REQUEST_PENDING_WAREHOUSE, DELIVERY_REQUEST_AWAITING_RESPONSE)), OperationsOrderLine.is_active.is_(True))
            if predicate is not None: dr_stmt = dr_stmt.where(predicate)
            from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import physical_booked_total
            return {"ops_open":int(row.open or 0), "ops_booked":physical_booked_total(self.user), "ops_due":int(row.due or 0), "ops_requests":int(db.session.execute(dr_stmt).scalar_one() or 0)}
        return self._cached("operations", load)

    def invoices(self):
        def load():
            from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import _base_register,_filters_query
            base=_base_register(self.user)
            active=_filters_query(base,{'status':'ACTIVE'}).subquery('home_invoice_register')
            row=db.session.execute(select(func.count().label('total'),func.count().filter(active.c.paid.is_(True)).label('paid'),
                func.count().filter(active.c.paid.is_(False)).label('unpaid'),
                func.coalesce(func.sum(active.c.invoice_value).filter(active.c.currency=='SAR'),0).label('value'),
                func.count().filter(active.c.gr_status!='GR').label('receipt')).select_from(active)).one()
            missing={}
            for key in ('asn','gr','sus'):
                filtered=_filters_query(base,{'status':'ACTIVE','missing':key}).subquery()
                missing[key]=int(db.session.scalar(select(func.count()).select_from(filtered)) or 0)
            return {'invoice_total':int(row.total),'invoice_paid':int(row.paid),'invoice_unpaid':int(row.unpaid),
                'invoice_value':Decimal(row.value) if financial_values_allowed(self.user,self.perms) else Decimal(0),
                'invoice_missing_asn':missing['asn'],'invoice_missing_gr':missing['gr'],'invoice_missing_sus':missing['sus'],
                'invoice_receipt_pending':int(row.receipt)}
        return self._cached('invoices', load)


def _target_url(definition: WidgetDefinition, key: str) -> str | None:
    if not definition.target_endpoint: return None
    params = dict(definition.target_kwargs)
    if key == "invoice_paid": params["paid"] = "yes"
    elif key == "invoice_unpaid": params["paid"] = "no"
    elif key == "invoice_missing_asn": params["asn"] = ""
    target = url_for(definition.target_endpoint, **params)
    return target + ("#" + definition.target_fragment if definition.target_fragment else "")


def _kpi_payload(service: DashboardDataService, definition: WidgetDefinition) -> dict:
    from .kpi_queries import kpi_payload
    return kpi_payload(service.user, definition.key, destination=definition)



def _quick_links_payload(user) -> dict:
    """Home Quick Links honor stable, user-pinned shortcuts across rename/move."""
    from SIERRA_HEALTHCARE.app.core.navigation import quick_launcher_modules
    links = []
    for destination in quick_launcher_modules(user, limit=8):
        endpoint = destination["landing_endpoint"]
        kwargs = destination.get("landing_kwargs", {})
        if not _healthcare_home_target(destination["key"], endpoint, kwargs.get("workspace")):
            continue
        target = url_for(endpoint, **kwargs)
        if destination.get("fragment"):
            target += "#" + destination["fragment"]
        links.append({
            "label": destination["name"],
            "icon": destination["icon"],
            "target_url": target,
            "description": destination.get("description") or "Open module",
        })
    return {"kind": "links", "items": links}


def _apply_item_filters(stmt, spec: dict, *, item_col=Item.id):
    if spec.get("item_id"): stmt = stmt.where(item_col == int(spec["item_id"]))
    if spec.get("supplier_id"): stmt = stmt.where(Item.supplier_id == int(spec["supplier_id"]))
    if spec.get("item_type_id"): stmt = stmt.where(Item.item_type_id == int(spec["item_type_id"]))
    return stmt


def _chart_points(rows, *, label_attr="label", primary_attr="primary", secondary_attr=None) -> list[dict]:
    primary_values = [float(getattr(r, primary_attr) or 0) for r in rows]
    secondary_values = [float(getattr(r, secondary_attr) or 0) for r in rows] if secondary_attr else []
    max_value = max(primary_values + secondary_values, default=0)
    points=[]
    for index, (r, value) in enumerate(zip(rows, primary_values)):
        point={"label":str(getattr(r,label_attr)), "primary":value, "height":0 if max_value <= 0 else max(5, round(value/max_value*100))}
        if secondary_attr:
            secondary=secondary_values[index]
            point["secondary"] = secondary
            point["secondary_height"] = 0 if max_value <= 0 else max(5, round(secondary/max_value*100))
        points.append(point)
    return points


def _pairs_points(rows: list[tuple[str, float]]) -> list[dict]:
    max_value = max((float(value or 0) for _, value in rows), default=0)
    return [
        {"label": str(label), "primary": float(value or 0), "height": 0 if max_value <= 0 else max(5, round(float(value or 0) / max_value * 100))}
        for label, value in rows
    ]


def _apply_date_range(stmt, column, spec: dict):
    start, end = _range_bounds(spec)
    if start:
        stmt = stmt.where(_business_date_expr(column) >= start)
    if end:
        stmt = stmt.where(_business_date_expr(column) <= end)
    return stmt


def _top_moving(spec: dict):
    top_n = int(spec.get("top_n") or 10); cfg = spec.get("config") or {}; basis = str(cfg.get("movement_basis") or "QTY_OUT").upper()
    if basis not in {"QTY_OUT", "QTY_IN", "TOTAL_MOVEMENT"}: basis = "QTY_OUT"
    metric = func.coalesce(func.sum(StockActivity.quantity_out), 0) if basis == "QTY_OUT" else (func.coalesce(func.sum(StockActivity.quantity_in), 0) if basis == "QTY_IN" else func.coalesce(func.sum(func.coalesce(StockActivity.quantity_in, 0) + func.coalesce(StockActivity.quantity_out, 0)), 0))
    stmt = select(Item.item_code.label("label"), metric.label("primary")).select_from(StockActivity).join(Item, Item.id == StockActivity.item_id)
    stmt = _apply_date_range(stmt, StockActivity.created_at, spec)
    if spec.get("warehouse_id"):
        location_ids = select(Location.id).where(Location.warehouse_id == int(spec["warehouse_id"]))
        stmt = stmt.where(or_(StockActivity.from_location_id.in_(location_ids), StockActivity.to_location_id.in_(location_ids)))
    stmt = _apply_item_filters(stmt, spec, item_col=StockActivity.item_id).group_by(Item.id, Item.item_code).order_by(metric.desc()).limit(top_n)
    label = {"QTY_OUT": "Quantity Out", "QTY_IN": "Quantity In", "TOTAL_MOVEMENT": "Total Movement"}[basis]
    return {"kind": "chart", "series_labels": [label], "points": _chart_points(list(db.session.execute(stmt))), "subtitle": f"{label} · {_period_label(spec)} · Top {top_n}", "title_override": f"Top {top_n} Moving Items"}


def _stock_rank(spec: dict, *, descending: bool):
    bal = operational_location_balance_subquery("dashboard_stock_rank"); qty = func.coalesce(func.sum(bal.c.available_qty), 0); top_n = int(spec.get("top_n") or 10)
    stmt = select(Item.item_code.label("label"), qty.label("primary")).select_from(bal).join(InventoryReceipt, InventoryReceipt.id == bal.c.receipt_id).join(Item, Item.id == InventoryReceipt.item_id).join(Location, Location.id == bal.c.location_id)
    if spec.get("warehouse_id"): stmt = stmt.where(Location.warehouse_id == int(spec["warehouse_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=InventoryReceipt.item_id).group_by(Item.id, Item.item_code)
    stmt = stmt.order_by(qty.desc() if descending else qty.asc(), Item.item_code).limit(top_n)
    title = f"Highest {top_n} Available Items" if descending else f"Lowest {top_n} Available Items"
    return {"kind": "chart", "series_labels": ["Available Quantity"], "points": _chart_points(list(db.session.execute(stmt))), "subtitle": "Canonical Available Quantity", "title_override": title}


def _lowest_stock(spec: dict):
    return _stock_rank(spec, descending=False)


def _highest_stock(spec: dict):
    return _stock_rank(spec, descending=True)


def _stock_by_warehouse(spec: dict):
    bal = operational_location_balance_subquery("dashboard_stock_warehouse"); qty = func.coalesce(func.sum(bal.c.available_qty), 0)
    stmt = select(Warehouse.warehouse_code.label("label"), qty.label("primary")).select_from(bal).join(InventoryReceipt, InventoryReceipt.id == bal.c.receipt_id).join(Item, Item.id == InventoryReceipt.item_id).join(Location, Location.id == bal.c.location_id).join(Warehouse, Warehouse.id == Location.warehouse_id)
    stmt = _apply_item_filters(stmt, spec, item_col=InventoryReceipt.item_id).group_by(Warehouse.id, Warehouse.warehouse_code).order_by(qty.desc())
    return {"kind": "chart", "series_labels": ["Available Quantity"], "points": _chart_points(list(db.session.execute(stmt))), "subtitle": "Canonical Available Quantity", "title_override": "Available Stock by Warehouse"}


def _stock_by_item_type(spec: dict):
    bal = operational_location_balance_subquery("dashboard_stock_item_type"); qty = func.coalesce(func.sum(bal.c.available_qty), 0)
    stmt = select(func.coalesce(ItemType.code, "Unassigned").label("label"), qty.label("primary")).select_from(bal).join(InventoryReceipt, InventoryReceipt.id == bal.c.receipt_id).join(Item, Item.id == InventoryReceipt.item_id).outerjoin(ItemType, ItemType.id == Item.item_type_id).join(Location, Location.id == bal.c.location_id)
    if spec.get("warehouse_id"): stmt = stmt.where(Location.warehouse_id == int(spec["warehouse_id"]))
    if spec.get("supplier_id"): stmt = stmt.where(Item.supplier_id == int(spec["supplier_id"]))
    stmt = stmt.group_by(ItemType.id, ItemType.code).order_by(qty.desc())
    return {"kind": "chart", "series_labels": ["Available Quantity"], "points": _chart_points(list(db.session.execute(stmt))), "subtitle": "Canonical Available Quantity", "title_override": "Available Stock by Item Type"}


def _movement_trend(spec: dict):
    period, unit = _trend_period(spec, StockActivity.created_at)
    stmt = select(period, func.coalesce(func.sum(StockActivity.quantity_in), 0).label("qin"), func.coalesce(func.sum(StockActivity.quantity_out), 0).label("qout")).select_from(StockActivity).join(Item, Item.id == StockActivity.item_id)
    stmt = _apply_date_range(stmt, StockActivity.created_at, spec)
    if spec.get("warehouse_id"):
        location_ids = select(Location.id).where(Location.warehouse_id == int(spec["warehouse_id"]))
        stmt = stmt.where(or_(StockActivity.from_location_id.in_(location_ids), StockActivity.to_location_id.in_(location_ids)))
    stmt = _apply_item_filters(stmt, spec, item_col=StockActivity.item_id).group_by(period).order_by(period)
    return {"kind": "chart", "series_labels": ["Quantity In", "Quantity Out"], "points": _period_series(stmt, value_col="qin", second_col="qout", unit=unit), "subtitle": f"{_period_label(spec)} · grouped by {unit}", "title_override": "Stock Movement Trend"}


def _transfer_activity_trend(spec: dict):
    period, unit = _trend_period(spec, StockActivity.created_at)
    transfer_out = func.coalesce(func.sum(StockActivity.quantity_out).filter(StockActivity.transfer_out_id.is_not(None)), 0).label("tout")
    transfer_return = func.coalesce(func.sum(StockActivity.quantity_in).filter(StockActivity.transfer_return_id.is_not(None)), 0).label("tret")
    stmt = select(period, transfer_out, transfer_return).select_from(StockActivity).join(Item, Item.id == StockActivity.item_id)
    stmt = _apply_date_range(stmt, StockActivity.created_at, spec)
    if spec.get("warehouse_id"):
        location_ids = select(Location.id).where(Location.warehouse_id == int(spec["warehouse_id"]))
        stmt = stmt.where(or_(StockActivity.from_location_id.in_(location_ids), StockActivity.to_location_id.in_(location_ids)))
    stmt = _apply_item_filters(stmt, spec, item_col=StockActivity.item_id).where(or_(StockActivity.transfer_out_id.is_not(None), StockActivity.transfer_return_id.is_not(None))).group_by(period).order_by(period)
    return {"kind": "chart", "series_labels": ["Transfer Out Quantity", "Transfer Return Quantity"], "points": _period_series(stmt, value_col="tout", second_col="tret", unit=unit), "subtitle": f"{_period_label(spec)} · grouped by {unit}", "title_override": "Transfer Activity"}


def _po_trend(spec: dict):
    period, unit = _trend_period(spec, PurchaseOrder.created_at); qty = func.coalesce(func.sum(PurchaseOrderLine.ordered_qty), 0).label("qty")
    stmt = select(period, qty).join(PurchaseOrderLine, PurchaseOrderLine.purchase_order_id == PurchaseOrder.id).join(Item, Item.id == PurchaseOrderLine.item_id)
    stmt = _apply_date_range(stmt, PurchaseOrder.created_at, spec)
    if spec.get("supplier_id"): stmt = stmt.where(PurchaseOrder.supplier_id == int(spec["supplier_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=PurchaseOrderLine.item_id).group_by(period).order_by(period)
    return {"kind": "chart", "series_labels": ["Ordered Quantity"], "points": _period_series(stmt, value_col="qty", unit=unit), "subtitle": f"{_period_label(spec)} · grouped by {unit}", "title_override": "PO Ordered Quantity Trend"}


def _po_status_distribution(spec: dict):
    stmt = select(PurchaseOrder.status, func.count(PurchaseOrder.id).label("value"))
    stmt = _apply_date_range(stmt, PurchaseOrder.created_at, spec)
    if spec.get("supplier_id"): stmt = stmt.where(PurchaseOrder.supplier_id == int(spec["supplier_id"]))
    rows = list(db.session.execute(stmt.group_by(PurchaseOrder.status).order_by(func.count(PurchaseOrder.id).desc())))
    pairs = [(str(r.status).replace("_", " ").title(), float(r.value or 0)) for r in rows]
    return {"kind": "chart", "series_labels": ["Purchase Orders"], "points": _pairs_points(pairs), "subtitle": _period_label(spec), "title_override": "Purchase Orders by Status"}


def _top_ordered_items(spec: dict):
    top_n = int(spec.get("top_n") or 10); metric = func.coalesce(func.sum(PurchaseOrderLine.ordered_qty), 0)
    stmt = select(Item.item_code.label("label"), metric.label("primary")).select_from(PurchaseOrderLine).join(PurchaseOrder, PurchaseOrder.id == PurchaseOrderLine.purchase_order_id).join(Item, Item.id == PurchaseOrderLine.item_id)
    stmt = _apply_date_range(stmt, PurchaseOrder.created_at, spec)
    if spec.get("supplier_id"): stmt = stmt.where(PurchaseOrder.supplier_id == int(spec["supplier_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=PurchaseOrderLine.item_id).group_by(Item.id, Item.item_code).order_by(metric.desc()).limit(top_n)
    return {"kind": "chart", "series_labels": ["Ordered Quantity"], "points": _chart_points(list(db.session.execute(stmt))), "subtitle": f"{_period_label(spec)} · Top {top_n}", "title_override": f"Top {top_n} Ordered Items"}


def _shipment_status_distribution(spec: dict):
    stmt = select(Shipment.status, func.count(Shipment.id).label("value")).select_from(Shipment).where(Shipment.is_active.is_(True))
    stmt = _apply_date_range(stmt, Shipment.created_at, spec)
    if spec.get("supplier_id"): stmt = stmt.join(PurchaseOrder, PurchaseOrder.id == Shipment.purchase_order_id).where(PurchaseOrder.supplier_id == int(spec["supplier_id"]))
    rows = list(db.session.execute(stmt.group_by(Shipment.status).order_by(func.count(Shipment.id).desc())))
    pairs = [(SHIPMENT_STATUS_LABELS.get(r.status, str(r.status).replace("_", " ").title()), float(r.value or 0)) for r in rows]
    return {"kind": "chart", "series_labels": ["Shipments"], "points": _pairs_points(pairs), "subtitle": _period_label(spec), "title_override": "Shipment Status Distribution"}


def _shipment_qty_trend(spec: dict):
    period, unit = _trend_period(spec, Shipment.created_at); qty = func.coalesce(func.sum(ShipmentLine.shipped_qty), 0).label("qty")
    stmt = select(period, qty).select_from(ShipmentLine).join(Shipment, Shipment.id == ShipmentLine.shipment_id).join(PurchaseOrder, PurchaseOrder.id == ShipmentLine.purchase_order_id).join(Item, Item.id == ShipmentLine.item_id).where(Shipment.is_active.is_(True))
    stmt = _apply_date_range(stmt, Shipment.created_at, spec)
    if spec.get("supplier_id"): stmt = stmt.where(PurchaseOrder.supplier_id == int(spec["supplier_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=ShipmentLine.item_id).group_by(period).order_by(period)
    return {"kind": "chart", "series_labels": ["Shipment Quantity"], "points": _period_series(stmt, value_col="qty", unit=unit), "subtitle": f"{_period_label(spec)} · grouped by {unit}", "title_override": "Shipment Quantity Trend"}


def _shipment_qty_by_item(spec: dict):
    top_n = int(spec.get("top_n") or 10); metric = func.coalesce(func.sum(ShipmentLine.shipped_qty), 0)
    stmt = select(Item.item_code.label("label"), metric.label("primary")).select_from(ShipmentLine).join(Shipment, Shipment.id == ShipmentLine.shipment_id).join(PurchaseOrder, PurchaseOrder.id == ShipmentLine.purchase_order_id).join(Item, Item.id == ShipmentLine.item_id).where(Shipment.is_active.is_(True))
    stmt = _apply_date_range(stmt, Shipment.created_at, spec)
    if spec.get("supplier_id"): stmt = stmt.where(PurchaseOrder.supplier_id == int(spec["supplier_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=ShipmentLine.item_id).group_by(Item.id, Item.item_code).order_by(metric.desc()).limit(top_n)
    return {"kind": "chart", "series_labels": ["Shipment Quantity"], "points": _chart_points(list(db.session.execute(stmt))), "subtitle": f"{_period_label(spec)} · Top {top_n}", "title_override": "Shipment Quantity by Item"}


def _warehouse_receipt_base(spec: dict):
    item_id_expr = func.coalesce(ShipmentLine.item_id, Shipment.item_id)
    stmt = select(WarehouseReceipt).select_from(WarehouseReceipt).join(Shipment, Shipment.id == WarehouseReceipt.shipment_id).outerjoin(ShipmentLine, ShipmentLine.id == WarehouseReceipt.shipment_line_id).join(PurchaseOrder, PurchaseOrder.id == WarehouseReceipt.purchase_order_id).join(Item, Item.id == item_id_expr)
    stmt = _apply_date_range(stmt, WarehouseReceipt.created_at, spec)
    if spec.get("supplier_id"): stmt = stmt.where(PurchaseOrder.supplier_id == int(spec["supplier_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=item_id_expr)
    return stmt, item_id_expr


def _receipt_qty_trend(spec: dict):
    period, unit = _trend_period(spec, WarehouseReceipt.created_at); item_id_expr = func.coalesce(ShipmentLine.item_id, Shipment.item_id); qty = func.coalesce(func.sum(WarehouseReceipt.accepted_qty), 0).label("qty")
    stmt = select(period, qty).select_from(WarehouseReceipt).join(Shipment, Shipment.id == WarehouseReceipt.shipment_id).outerjoin(ShipmentLine, ShipmentLine.id == WarehouseReceipt.shipment_line_id).join(PurchaseOrder, PurchaseOrder.id == WarehouseReceipt.purchase_order_id).join(Item, Item.id == item_id_expr)
    stmt = _apply_date_range(stmt, WarehouseReceipt.created_at, spec)
    if spec.get("supplier_id"): stmt = stmt.where(PurchaseOrder.supplier_id == int(spec["supplier_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=item_id_expr).group_by(period).order_by(period)
    return {"kind": "chart", "series_labels": ["Good Received Quantity"], "points": _period_series(stmt, value_col="qty", unit=unit), "subtitle": f"{_period_label(spec)} · grouped by {unit}", "title_override": "Warehouse Receipt Quantity Trend"}


def _receipt_quality_distribution(spec: dict):
    item_id_expr = func.coalesce(ShipmentLine.item_id, Shipment.item_id)
    good = func.coalesce(func.sum(WarehouseReceipt.accepted_qty), 0).label("good")
    missing = func.coalesce(func.sum(WarehouseReceipt.missing_qty), 0).label("missing")
    damage = func.coalesce(func.sum(WarehouseReceipt.received_qty - WarehouseReceipt.accepted_qty - WarehouseReceipt.missing_qty), 0).label("damage")
    stmt = select(good, damage, missing).select_from(WarehouseReceipt).join(Shipment, Shipment.id == WarehouseReceipt.shipment_id).outerjoin(ShipmentLine, ShipmentLine.id == WarehouseReceipt.shipment_line_id).join(PurchaseOrder, PurchaseOrder.id == WarehouseReceipt.purchase_order_id).join(Item, Item.id == item_id_expr)
    stmt = _apply_date_range(stmt, WarehouseReceipt.created_at, spec)
    if spec.get("supplier_id"): stmt = stmt.where(PurchaseOrder.supplier_id == int(spec["supplier_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=item_id_expr)
    row = db.session.execute(stmt).one()
    points = _pairs_points([("Good", float(row.good or 0)), ("Damage", float(row.damage or 0)), ("Missing", float(row.missing or 0))])
    return {"kind": "chart", "series_labels": ["Quantity"], "points": points, "subtitle": _period_label(spec), "title_override": "Good vs Damage vs Missing"}


def _received_qty_by_item(spec: dict):
    top_n = int(spec.get("top_n") or 10); item_id_expr = func.coalesce(ShipmentLine.item_id, Shipment.item_id); metric = func.coalesce(func.sum(WarehouseReceipt.accepted_qty), 0)
    stmt = select(Item.item_code.label("label"), metric.label("primary")).select_from(WarehouseReceipt).join(Shipment, Shipment.id == WarehouseReceipt.shipment_id).outerjoin(ShipmentLine, ShipmentLine.id == WarehouseReceipt.shipment_line_id).join(PurchaseOrder, PurchaseOrder.id == WarehouseReceipt.purchase_order_id).join(Item, Item.id == item_id_expr)
    stmt = _apply_date_range(stmt, WarehouseReceipt.created_at, spec)
    if spec.get("supplier_id"): stmt = stmt.where(PurchaseOrder.supplier_id == int(spec["supplier_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=item_id_expr).group_by(Item.id, Item.item_code).order_by(metric.desc()).limit(top_n)
    return {"kind": "chart", "series_labels": ["Good Received Quantity"], "points": _chart_points(list(db.session.execute(stmt))), "subtitle": f"{_period_label(spec)} · Top {top_n}", "title_override": "Received Quantity by Item"}


def _operations_metric_trend(user, spec: dict, metric_key: str):
    pred = operations_line_scope_predicate(user)
    if metric_key == "BOOKED":
        from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import physical_booked_positions
        positions=physical_booked_positions(user,'home_booked_trend')
        period, unit = _trend_period(spec, positions.c.created_at); value = func.coalesce(func.sum(positions.c.quantity), 0).label("qty")
        stmt = select(period, value).select_from(positions).outerjoin(OperationsOrderLine, OperationsOrderLine.id == positions.c.operations_entry_id).join(Item, Item.id == positions.c.item_id)
        date_col = positions.c.created_at; label = "Physical Booked Quantity"
    elif metric_key == "DELIVERED":
        period, unit = _trend_period(spec, OperationsBooking.delivered_at); value = func.coalesce(func.sum(OperationsBooking.actual_fulfillment_qty), 0).label("qty")
        stmt = select(period, value).select_from(OperationsBooking).join(OperationsOrderLine, OperationsOrderLine.id == OperationsBooking.operations_entry_id).join(Item, Item.id == OperationsBooking.item_id).where(OperationsBooking.status.in_(("DELIVERED", "RETURNED")), OperationsBooking.delivered_at.is_not(None))
        date_col = OperationsBooking.delivered_at; label = "Delivered Quantity"
    else:
        period, unit = _trend_period(spec, OperationsOrderLine.created_at); value = func.coalesce(func.sum(OperationsOrderLine.quantity), 0).label("qty")
        stmt = select(period, value).select_from(OperationsOrderLine).join(Item, Item.id == OperationsOrderLine.item_id).where(OperationsOrderLine.is_active.is_(True))
        date_col = OperationsOrderLine.created_at; label = "Ordered Quantity"
    if pred is not None: stmt = stmt.where(pred)
    stmt = _apply_date_range(stmt, date_col, spec)
    if spec.get("sales_rep_user_id"): stmt = stmt.where(OperationsOrderLine.salesman_user_id == int(spec["sales_rep_user_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=Item.id).group_by(period).order_by(period)
    return {"kind": "chart", "series_labels": [label], "points": _period_series(stmt, value_col="qty", unit=unit), "subtitle": f"{_period_label(spec)} · grouped by {unit}", "title_override": f"{label} Trend"}


def _invoice_trend(user, spec):
    from SIERRA_HEALTHCARE.app.modules.invoices.access import invoice_line_scope_predicate
    from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine, INVOICE_STATUS_ACTIVE
    period, unit = _trend_period(spec, Invoice.created_at); qty = func.coalesce(func.sum(InvoiceLine.effective_qty), 0).label("qty")
    stmt = select(period, qty).select_from(InvoiceLine).join(Invoice, Invoice.id == InvoiceLine.invoice_id).outerjoin(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id).join(Item, Item.id == InvoiceLine.item_id).where(Invoice.status == INVOICE_STATUS_ACTIVE)
    stmt = stmt.where(invoice_line_scope_predicate(user))
    stmt = _apply_date_range(stmt, Invoice.created_at, spec)
    if spec.get("sales_rep_user_id"): stmt = stmt.where(InvoiceLine.sales_rep_user_id == int(spec["sales_rep_user_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=InvoiceLine.item_id).group_by(period).order_by(period)
    return {"kind": "chart", "series_labels": ["Invoice Quantity"], "points": _period_series(stmt, value_col="qty", unit=unit), "subtitle": f"{_period_label(spec)} · grouped by {unit} · actual registered invoices only; opening-only quantity has no invoice date", "title_override": "Invoice Quantity Trend"}


def _invoice_value_trend(user, spec):
    from SIERRA_HEALTHCARE.app.modules.invoices.access import invoice_line_scope_predicate
    from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine, INVOICE_STATUS_ACTIVE
    period, unit = _trend_period(spec, Invoice.created_at); value = func.coalesce(func.sum(InvoiceLine.effective_value), 0).label("value")
    stmt = select(period, value).select_from(InvoiceLine).join(Invoice, Invoice.id == InvoiceLine.invoice_id).outerjoin(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id).join(Item, Item.id == InvoiceLine.item_id).where(Invoice.status == INVOICE_STATUS_ACTIVE, Invoice.currency == 'SAR')
    stmt = stmt.where(invoice_line_scope_predicate(user))
    stmt = _apply_date_range(stmt, Invoice.created_at, spec)
    if spec.get("sales_rep_user_id"): stmt = stmt.where(InvoiceLine.sales_rep_user_id == int(spec["sales_rep_user_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=InvoiceLine.item_id).group_by(period).order_by(period)
    return {"kind": "chart", "series_labels": ["Invoice Value (SAR)"], "points": _period_series(stmt, value_col="value", unit=unit), "subtitle": f"{_period_label(spec)} · grouped by {unit} · recorded SAR invoices", "title_override": "Invoice Value Trend"}


def _invoice_paid_distribution(user, spec):
    from SIERRA_HEALTHCARE.app.modules.invoices.access import invoice_line_scope_predicate
    from SIERRA_HEALTHCARE.app.modules.invoices.models import Invoice, InvoiceLine, INVOICE_STATUS_ACTIVE
    stmt = select(Invoice.paid, func.count(distinct(Invoice.id)).label("value")).select_from(InvoiceLine).join(Invoice, Invoice.id == InvoiceLine.invoice_id).outerjoin(OperationsOrderLine, OperationsOrderLine.id == InvoiceLine.operations_order_line_id).join(Item, Item.id == InvoiceLine.item_id).where(Invoice.status == INVOICE_STATUS_ACTIVE)
    stmt = stmt.where(invoice_line_scope_predicate(user))
    stmt = _apply_date_range(stmt, Invoice.created_at, spec)
    if spec.get("sales_rep_user_id"): stmt = stmt.where(InvoiceLine.sales_rep_user_id == int(spec["sales_rep_user_id"]))
    stmt = _apply_item_filters(stmt, spec, item_col=InvoiceLine.item_id)
    rows = list(db.session.execute(stmt.group_by(Invoice.paid)))
    values = {bool(r.paid): float(r.value or 0) for r in rows}
    return {"kind": "chart", "series_labels": ["Invoices"], "points": _pairs_points([("Paid", values.get(True, 0)), ("Unpaid", values.get(False, 0))]), "subtitle": _period_label(spec), "title_override": "Paid vs Unpaid"}


def _effective_invoice_item_query(user, spec):
    """Current effective quantity by PO-line cohort, never a fake invoice date."""
    from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
    inv = effective_invoiced_qty_subquery("legacy_item_effective_invoiced")
    metric = func.coalesce(func.sum(inv.c.invoiced_qty), 0)
    stmt = (select(Item.item_code.label("label"), metric.label("primary"))
            .select_from(OperationsOrderLine)
            .join(Item, Item.id == OperationsOrderLine.item_id)
            .join(inv, inv.c.operations_order_line_id == OperationsOrderLine.id))
    pred = operations_line_scope_predicate(user)
    if pred is not None:
        stmt = stmt.where(pred)
    stmt = _apply_date_range(stmt, OperationsOrderLine.created_at, spec)
    if spec.get("sales_rep_user_id"):
        stmt = stmt.where(OperationsOrderLine.salesman_user_id == int(spec["sales_rep_user_id"]))
    return _apply_item_filters(stmt, spec, item_col=OperationsOrderLine.item_id), metric


def _top_invoiced_items(user, spec):
    top_n = int(spec.get("top_n") or 10)
    stmt, metric = _effective_invoice_item_query(user, spec)
    stmt = stmt.group_by(Item.id, Item.item_code).order_by(metric.desc(), Item.item_code).limit(top_n)
    return {"kind": "chart", "series_labels": ["Invoice Quantity"],
            "points": _chart_points(list(db.session.execute(stmt))),
            "subtitle": f"{_period_label(spec)} · PO-line creation cohort · current effective invoiced · Top {top_n}",
            "title_override": f"Top {top_n} Effectively Invoiced Items"}


def _item_demand(user, spec):
    perms = _dashboard_permission_map(user); allowed = dict(_allowed_demand_bases(perms)); cfg = spec.get("config") or {}
    basis = str(cfg.get("demand_basis") or (next(iter(allowed), ""))).upper()
    if basis not in allowed: raise PermissionError("Selected demand basis is outside your current permissions.")
    top_n = int(spec.get("top_n") or 10); pred = operations_line_scope_predicate(user)
    if basis == "INVOICED_QTY":
        stmt, metric = _effective_invoice_item_query(user, spec)
    elif basis == "DELIVERY_REQUESTED_QTY":
        metric = func.coalesce(func.sum(DeliveryRequestLine.requested_qty), 0); stmt = select(Item.item_code.label("label"), metric.label("primary")).select_from(DeliveryRequestLine).join(OperationsOrderLine, OperationsOrderLine.id == DeliveryRequestLine.operations_entry_id).join(Item, Item.id == DeliveryRequestLine.item_id)
        if pred is not None: stmt = stmt.where(pred)
        stmt = _apply_date_range(stmt, DeliveryRequestLine.created_at, spec)
        if spec.get("sales_rep_user_id"): stmt = stmt.where(OperationsOrderLine.salesman_user_id == int(spec["sales_rep_user_id"]))
        stmt = _apply_item_filters(stmt, spec, item_col=DeliveryRequestLine.item_id)
    elif basis == "TRANSFER_OUT_QTY":
        from SIERRA_HEALTHCARE.app.modules.transfer_out.models import TransferOut, TransferOutLine
        metric = func.coalesce(func.sum(TransferOutLine.quantity), 0); stmt = select(Item.item_code.label("label"), metric.label("primary")).select_from(TransferOutLine).join(TransferOut, TransferOut.id == TransferOutLine.transfer_out_id).join(Item, Item.id == TransferOutLine.item_id).where(TransferOut.status == "Confirmed")
        stmt = _apply_date_range(stmt, TransferOut.created_at, spec)
        stmt = _apply_item_filters(stmt, spec, item_col=TransferOutLine.item_id)
    elif basis == "BOOKED_QTY":
        from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import physical_booked_positions
        positions=physical_booked_positions(user,'home_booked_items')
        metric = func.coalesce(func.sum(positions.c.quantity), 0)
        stmt = select(Item.item_code.label("label"), metric.label("primary")).select_from(positions).outerjoin(OperationsOrderLine, OperationsOrderLine.id == positions.c.operations_entry_id).join(Item, Item.id == positions.c.item_id)
        stmt = _apply_date_range(stmt, positions.c.created_at, spec)
        if spec.get("sales_rep_user_id"): stmt = stmt.where(OperationsOrderLine.salesman_user_id == int(spec["sales_rep_user_id"]))
        stmt = _apply_item_filters(stmt, spec, item_col=positions.c.item_id)
    elif basis == "DELIVERED_QTY":
        metric = func.coalesce(func.sum(OperationsBooking.actual_fulfillment_qty), 0); stmt = select(Item.item_code.label("label"), metric.label("primary")).select_from(OperationsBooking).join(OperationsOrderLine, OperationsOrderLine.id == OperationsBooking.operations_entry_id).join(Item, Item.id == OperationsBooking.item_id).where(OperationsBooking.status.in_(("DELIVERED", "RETURNED")))
        if pred is not None: stmt = stmt.where(pred)
        stmt = _apply_date_range(stmt, OperationsBooking.delivered_at, spec)
        if spec.get("sales_rep_user_id"): stmt = stmt.where(OperationsOrderLine.salesman_user_id == int(spec["sales_rep_user_id"]))
        stmt = _apply_item_filters(stmt, spec, item_col=OperationsBooking.item_id)
    else:
        metric = func.coalesce(func.sum(OperationsOrderLine.quantity), 0); stmt = select(Item.item_code.label("label"), metric.label("primary")).select_from(OperationsOrderLine).join(Item, Item.id == OperationsOrderLine.item_id).where(OperationsOrderLine.is_active.is_(True))
        if pred is not None: stmt = stmt.where(pred)
        stmt = _apply_date_range(stmt, OperationsOrderLine.created_at, spec)
        if spec.get("sales_rep_user_id"): stmt = stmt.where(OperationsOrderLine.salesman_user_id == int(spec["sales_rep_user_id"]))
        stmt = _apply_item_filters(stmt, spec, item_col=OperationsOrderLine.item_id)
    stmt = stmt.group_by(Item.id, Item.item_code).order_by(metric.desc()).limit(top_n); title = allowed[basis]
    note = " · PO-line creation cohort · current effective invoiced" if basis == "INVOICED_QTY" else ""
    return {"kind": "chart", "series_labels": [title], "points": _chart_points(list(db.session.execute(stmt))), "subtitle": f"{_period_label(spec)}{note} · Top {top_n}", "title_override": f"Top Items by {title}"}


def _aggregate_period_map(stmt, value_col: str) -> dict:
    return {row.period: float(getattr(row, value_col) or 0) for row in db.session.execute(stmt)}


def _operations_multi(user, spec):
    from SIERRA_HEALTHCARE.app.modules.invoices.aggregates import effective_invoiced_qty_subquery
    pred = operations_line_scope_predicate(user)
    op_period, unit = _trend_period(spec, OperationsOrderLine.created_at)
    ordered_stmt = select(op_period, func.coalesce(func.sum(OperationsOrderLine.quantity), 0).label("value")).select_from(OperationsOrderLine).join(Item, Item.id == OperationsOrderLine.item_id).where(OperationsOrderLine.is_active.is_(True))
    if pred is not None: ordered_stmt = ordered_stmt.where(pred)
    ordered_stmt = _apply_date_range(ordered_stmt, OperationsOrderLine.created_at, spec)
    if spec.get("sales_rep_user_id"): ordered_stmt = ordered_stmt.where(OperationsOrderLine.salesman_user_id == int(spec["sales_rep_user_id"]))
    ordered_stmt = _apply_item_filters(ordered_stmt, spec, item_col=OperationsOrderLine.item_id).group_by(op_period).order_by(op_period)

    inv = effective_invoiced_qty_subquery("legacy_operations_effective_invoiced")
    invoiced_stmt = (select(op_period, func.coalesce(func.sum(inv.c.invoiced_qty), 0).label("value"))
                    .select_from(OperationsOrderLine)
                    .join(inv, inv.c.operations_order_line_id == OperationsOrderLine.id)
                    .join(Item, Item.id == OperationsOrderLine.item_id))
    if pred is not None: invoiced_stmt = invoiced_stmt.where(pred)
    invoiced_stmt = _apply_date_range(invoiced_stmt, OperationsOrderLine.created_at, spec)
    if spec.get("sales_rep_user_id"): invoiced_stmt = invoiced_stmt.where(OperationsOrderLine.salesman_user_id == int(spec["sales_rep_user_id"]))
    invoiced_stmt = _apply_item_filters(invoiced_stmt, spec, item_col=OperationsOrderLine.item_id).group_by(op_period).order_by(op_period)

    from SIERRA_HEALTHCARE.app.modules.inventory.booked_positions import physical_booked_positions
    positions=physical_booked_positions(user,'home_booked_comparison')
    book_period = func.date_trunc(unit, func.timezone("Asia/Riyadh", positions.c.created_at)).label("period")
    booked_stmt = select(book_period, func.coalesce(func.sum(positions.c.quantity), 0).label("value")).select_from(positions).outerjoin(OperationsOrderLine, OperationsOrderLine.id == positions.c.operations_entry_id).join(Item, Item.id == positions.c.item_id)
    booked_stmt = _apply_date_range(booked_stmt, positions.c.created_at, spec)
    if spec.get("sales_rep_user_id"): booked_stmt = booked_stmt.where(OperationsOrderLine.salesman_user_id == int(spec["sales_rep_user_id"]))
    booked_stmt = _apply_item_filters(booked_stmt, spec, item_col=positions.c.item_id).group_by(book_period).order_by(book_period)

    ordered = _aggregate_period_map(ordered_stmt, "value"); invoiced = _aggregate_period_map(invoiced_stmt, "value"); booked = _aggregate_period_map(booked_stmt, "value")
    periods = sorted(set(ordered) | set(invoiced) | set(booked)); maxv = max([*(ordered.values()), *(invoiced.values()), *(booked.values())], default=0); points = []
    for period in periods:
        label = period.strftime("%d %b") if unit == "day" else (f"Wk {period.strftime('%d %b')}" if unit == "week" else period.strftime("%b %y"))
        a, b, c = ordered.get(period, 0), invoiced.get(period, 0), booked.get(period, 0)
        points.append({"label": label, "primary": a, "secondary": b, "tertiary": c, "height": 0 if maxv <= 0 else max(5, round(a / maxv * 100)), "secondary_height": 0 if maxv <= 0 else max(5, round(b / maxv * 100)), "tertiary_height": 0 if maxv <= 0 else max(5, round(c / maxv * 100))})
    return {"kind": "chart", "series_labels": ["Ordered Quantity", "Invoiced Quantity", "Physical Booked Quantity"], "points": points, "subtitle": f"{_period_label(spec)} · {unit} · Invoiced: current effective quantity by PO-line creation; Physical Booked: active reservations by booking creation", "title_override": "Ordered vs Invoiced vs Booked Quantity"}


def _prepare_chart_style(data: dict, spec: dict) -> dict:
    if data.get("kind") != "chart":
        return data
    chart_type = str(spec.get("chart_type") or "BAR").upper()
    data["chart_type"] = chart_type
    points = data.get("points") or []
    if chart_type in {"STACKED_BAR", "PERCENT_STACKED_BAR"} and points:
        series_keys = SERIES_FIELDS
        totals = [sum(float(point.get(key) or 0) for key in series_keys) for point in points]
        max_total = max(totals, default=0)
        for point, point_total in zip(points, totals):
            denominator = point_total if chart_type == "PERCENT_STACKED_BAR" else max_total
            for value_key in SERIES_FIELDS:
                height_key = f"{value_key}_stack_height"
                value = float(point.get(value_key) or 0)
                point[height_key] = 0 if denominator <= 0 else round(value / denominator * 100, 2)
    elif chart_type in {"DONUT", "PIE"} and points:
        total = sum(max(0.0, float(point.get("primary") or 0)) for point in points)
        offset = 0.0
        for point in points:
            share = 0.0 if total <= 0 else max(0.0, float(point.get("primary") or 0)) / total * 100
            point["donut_share"] = round(share, 3)
            point["donut_offset"] = round(offset, 3)
            offset += share
        data["donut_total"] = total
    return data

def widget_payload(user, spec: dict, *, perms=None, service=None) -> dict:
    perms = perms or _dashboard_permission_map(user)
    definition = widget_registry(user).get(str(spec.get("widget_key") or ""))
    if definition is None or not widget_authorized(user, definition, perms):
        raise ValueError("Widget is not authorized.")
    service = service or DashboardDataService(user, perms)
    key = definition.key
    if definition.widget_type == "SHORTCUT":
        data = {"kind": "shortcut", "target_url": _target_url(definition, key),
                "description": definition.description,
                "module_name": definition.category.removesuffix(" · Modules")}
    elif key in DOMAINS:
        from SIERRA_HEALTHCARE.app.modules.home.advanced_analytics import build_advanced_payload
        data = build_advanced_payload(user, spec, perms)
    elif definition.widget_type == "KPI": data = _kpi_payload(service, definition)
    elif key == "attention_required":
        from SIERRA_HEALTHCARE.app.modules.home.attention import attention_payload
        data = attention_payload(user)
    elif key == "my_tasks": data = {"kind": "tasks", "items": list(task_summary(user)), "count": service.tasks()["open_tasks"], "target_url": url_for("tasks.list_tasks", tab="mine", status="ACTION_REQUIRED")}
    elif key == "quick_links": data = _quick_links_payload(user)
    elif key in __import__("SIERRA_HEALTHCARE.app.modules.home.planning_analytics", fromlist=["PLANNING_KEYS"]).PLANNING_KEYS:
        from SIERRA_HEALTHCARE.app.modules.home.planning_analytics import planning_payload
        data = planning_payload(user, spec)
    elif key in __import__("SIERRA_HEALTHCARE.app.modules.home.mnc_analytics", fromlist=["MNC_ANALYTIC_KEYS"]).MNC_ANALYTIC_KEYS:
        from SIERRA_HEALTHCARE.app.modules.home.mnc_analytics import build_mnc_payload
        data = build_mnc_payload(user, spec, perms)
    elif key == "top_moving_items": data = _top_moving(spec)
    elif key == "lowest_available_stock": data = _lowest_stock(spec)
    elif key == "highest_available_stock": data = _highest_stock(spec)
    elif key == "stock_by_warehouse": data = _stock_by_warehouse(spec)
    elif key == "stock_by_item_type": data = _stock_by_item_type(spec)
    elif key == "movement_trend": data = _movement_trend(spec)
    elif key == "transfer_activity_trend": data = _transfer_activity_trend(spec)
    elif key == "po_trend": data = _po_trend(spec)
    elif key == "po_status_distribution": data = _po_status_distribution(spec)
    elif key == "top_ordered_items": data = _top_ordered_items(spec)
    elif key == "shipment_status_distribution": data = _shipment_status_distribution(spec)
    elif key == "shipment_qty_trend": data = _shipment_qty_trend(spec)
    elif key == "shipment_qty_by_item": data = _shipment_qty_by_item(spec)
    elif key == "receipt_qty_trend": data = _receipt_qty_trend(spec)
    elif key == "receipt_quality_distribution": data = _receipt_quality_distribution(spec)
    elif key == "received_qty_by_item": data = _received_qty_by_item(spec)
    elif key == "ops_ordered_trend": data = _operations_metric_trend(user, spec, "ORDERED")
    elif key == "ops_booked_trend": data = _operations_metric_trend(user, spec, "BOOKED")
    elif key == "ops_delivered_trend": data = _operations_metric_trend(user, spec, "DELIVERED")
    elif key == "item_demand": data = _item_demand(user, spec)
    elif key == "operations_multi_series": data = _operations_multi(user, spec)
    elif key == "invoice_trend": data = _invoice_trend(user, spec)
    elif key == "invoice_value_trend": data = _invoice_value_trend(user, spec)
    elif key == "invoice_paid_distribution": data = _invoice_paid_distribution(user, spec)
    elif key == "top_invoiced_items": data = _top_invoiced_items(user, spec)
    else: data = {"kind": "empty", "message": "No canonical data service is configured for this widget."}
    if key not in DOMAINS:
        try:
            data = apply_legacy_selection(spec, data)
        except ChartCompositionError:
            if "selected_metrics" in (spec.get("config") or {}):
                raise  # Explicit new configurations must pass validation.
            # Old saved defaults may contain overlapping metric totals. Render
            # an honest comparison without rewriting saved layout/configuration.
            spec = {**spec, "chart_type": "BAR"}
            data = apply_legacy_selection(spec, data)
            data["footnote"] = (str(data.get("footnote") or "") + " Comparison view: these metrics are not mutually exclusive parts of a total.").strip()
    data = _prepare_chart_style(data, spec)
    return {"definition": asdict(definition), "spec": spec, "data": data}

def build_custom_dashboard_context(user) -> dict:
    """Render authorized layout metadata; business widgets load independently."""
    perms = _dashboard_permission_map(user)
    identity = dashboard_identity(user, perms)
    storage_ready = dashboard_storage_ready()
    specs, customized = dashboard_specs(user, perms, identity, storage_ready=storage_ready)
    registry = widget_registry(user)
    widgets = []
    for spec in specs:
        definition = registry[spec["widget_key"]]
        # Quick links and configured shortcuts use the same independent,
        # permission-checked fragment endpoint as other optional widgets.
        if definition.key == "attention_required":
            # A valid per-user summary can render immediately. Never start
            # business aggregates, resolve missed events or wait on a rebuild
            # in the shell. A cache failure is isolated to the deferred card.
            from .attention import attention_payload
            try:
                cached = attention_payload(user, cache_only=True)
            except Exception:
                from flask import current_app
                current_app.logger.warning("Home summary cache unavailable. Deferring authorized widget.")
                db.session.rollback()
                cached = None
            if cached is not None:
                widgets.append({"definition": asdict(definition), "spec": spec, "data": cached})
                continue
        widgets.append({"definition": asdict(definition), "spec": spec,
                        "data": {"kind": "loading", "on_demand": bool(
                            definition.chart_types or definition.widget_type not in
                            {"KPI", "TASK", "SHORTCUT", "QUICK_LINK", "LIST"})}})
    now = business_now()
    greeting = "Good Morning" if 5 <= now.hour < 12 else ("Good Afternoon" if 12 <= now.hour < 17 else "Good Evening")
    return {"identity": identity, "greeting": greeting, "business_now": now,
            "widgets": widgets, "widget_specs": specs, "dashboard_customized": customized,
            "widget_catalog": authorized_catalog(user, perms), "dashboard_options": {},
            "dashboard_max_widgets": MAX_ACTIVE_WIDGETS, "dashboard_storage_ready": storage_ready,
            "dashboard_storage_message": None if storage_ready else
                "Dashboard customization storage is not upgraded yet. Home is using the permission-aware default layout until the latest database migration is applied."}


def dashboard_filter_options(user, widget_key, kind, query="", selected_id=None):
    """Bounded searchable metadata, only for an authorized widget's filters."""
    definition = widget_registry(user).get(str(widget_key or ""))
    perms = _dashboard_permission_map(user)
    keys = {"warehouses": "warehouse", "suppliers": "supplier",
            "item_types": "item_type", "sales_reps": "sales_rep"}
    if (definition is None or not widget_authorized(user, definition, perms)
            or kind not in keys or keys[kind] not in definition.filters):
        raise PermissionError("This widget filter is not available in your current scope.")
    if kind == "warehouses":
        identity = Warehouse.id
        label = Warehouse.warehouse_code + literal(" · ") + Warehouse.warehouse_name
        statement = select(identity.label("id"), label.label("label")).where(Warehouse.is_active.is_(True))
    elif kind == "suppliers":
        identity, label = Supplier.id, Supplier.name
        statement = select(identity.label("id"), label.label("label")).where(Supplier.is_active.is_(True))
    elif kind == "item_types":
        identity = ItemType.id
        label = ItemType.code + literal(" · ") + ItemType.name
        statement = select(identity.label("id"), label.label("label")).where(ItemType.is_active.is_(True))
    else:
        from SIERRA_HEALTHCARE.app.core.models import User, SalesProfile
        identity = User.id
        label = func.coalesce(func.nullif(SalesProfile.display_name, ""), User.username)
        statement = select(identity.label("id"), label.label("label")).join(
            SalesProfile, SalesProfile.user_id == User.id).where(User.is_active.is_(True), SalesProfile.active.is_(True))
        if not getattr(user, "is_admin", False):
            profile = sales_profile_for_user(user)
            if profile and profile.sales_role == "SUPERVISOR":
                statement = statement.where(or_(User.id == int(user.id), SalesProfile.supervisor_user_id == int(user.id)))
            else:
                statement = statement.where(User.id == int(user.id))
    matching = statement
    query = str(query or "").strip()[:300]
    if query:
        matching = matching.where(label.ilike("%" + query + "%"))
    rows = list(db.session.execute(matching.order_by(func.lower(label), identity).limit(51)).mappings())
    more = len(rows) > 50
    rows = rows[:50]
    selected = _int_or_none(selected_id)
    if selected and selected not in {int(row["id"]) for row in rows}:
        current = db.session.execute(statement.where(identity == selected)).mappings().one_or_none()
        if current:
            rows.insert(0, current)
    return {"results": [{"id": str(row["id"]), "label": row["label"]} for row in rows], "more": more}


def _int_or_none(value):
    if value in (None, "", 0, "0"): return None
    try: v=int(value); return v if v>0 else None
    except Exception: return None


def _validate_fk(model, value, *, active_attr="is_active"):
    value=_int_or_none(value)
    if value is None: return None
    row=db.session.get(model,value)
    if row is None or (active_attr and hasattr(row,active_attr) and not getattr(row,active_attr)): raise ValueError("A selected filter is no longer available.")
    return value


def validate_widget_spec(user, raw: dict, position: int, perms=None) -> dict:
    perms=perms or _dashboard_permission_map(user); key=str(raw.get("widget_key") or "").strip(); definition=widget_registry(user).get(key)
    if definition is None: raise ValueError("Invalid widget key.")
    if not widget_authorized(user,definition,perms): raise PermissionError("This widget is outside your current permissions.")
    layout_metrics = _layout_metrics(definition)
    try:
        width_span = int(raw.get("width_span") or layout_metrics["default_width_span"])
        height_span = int(raw.get("height_span") or layout_metrics["default_height_span"])
    except (TypeError, ValueError):
        raise ValueError(f"{definition.title}: invalid dashboard dimensions.")
    if width_span < layout_metrics["min_width_span"] or width_span > GRID_COLUMNS:
        raise ValueError(f"{definition.title}: width is outside the allowed responsive grid bounds.")
    if height_span < layout_metrics["min_height_span"] or height_span > MAX_HEIGHT_SPAN:
        raise ValueError(f"{definition.title}: height is outside the allowed responsive grid bounds.")
    size = _legacy_size_from_width(width_span)
    chart=(str(raw.get("chart_type") or definition.default_chart or "").upper() or None)
    if chart and chart not in definition.chart_types: raise ValueError(f"{definition.title}: invalid chart type.")
    dr=(str(raw.get("date_range_key") or definition.default_date_range or "").upper() or None)
    if dr and dr not in definition.date_ranges: raise ValueError(f"{definition.title}: invalid date range.")
    top=_int_or_none(raw.get("top_n"))
    if definition.default_top_n is not None:
        top=top or definition.default_top_n
        if top not in TOP_N_VALUES: raise ValueError(f"{definition.title}: Top N must be 5, 10, 15 or 20.")
    else: top=None
    cfg=dict(raw.get("config") or {}) if isinstance(raw.get("config") or {},dict) else {}
    clean_cfg={}
    if key in DOMAINS:
        clean_cfg["selected_metrics"] = validate_selection(user, key, cfg.get("selected_metrics"), chart, perms)
    elif "selected_metrics" in cfg:
        selected = cfg["selected_metrics"]
        if not isinstance(selected, list) or len(selected) > 32 or any(not isinstance(v, str) or len(v) > 160 for v in selected):
            raise ValueError("Invalid analytics parameter selection.")
        clean_cfg["selected_metrics"] = list(dict.fromkeys(selected))
    if "movement_basis" in definition.filters:
        basis=str(cfg.get("movement_basis") or "QTY_OUT").upper()
        if basis not in {"QTY_OUT","QTY_IN","TOTAL_MOVEMENT"}: raise ValueError("Invalid movement basis.")
        clean_cfg["movement_basis"]=basis
    if "demand_basis" in definition.filters:
        choices=dict(_allowed_demand_bases(perms))
        basis=str(cfg.get("demand_basis") or next(iter(choices), "")).upper()
        if basis not in choices: raise PermissionError("Selected demand basis is outside your current permissions.")
        clean_cfg["demand_basis"]=basis
    if "grouping" in definition.filters:
        grouping = str(cfg.get("grouping") or "AUTO").upper()
        if grouping not in {"AUTO", "DAY", "WEEK", "MONTH"}: raise ValueError("Invalid analytics grouping.")
        clean_cfg["grouping"] = grouping
    if "schedule_range" in definition.filters:
        from SIERRA_HEALTHCARE.app.modules.home.mnc_analytics import SCHEDULE_RANGE_KEYS, schedule_bounds
        schedule_key = str(cfg.get('schedule_range_key') or 'ALL').upper()
        if schedule_key not in SCHEDULE_RANGE_KEYS: raise ValueError('Invalid Requirement Schedule Date range.')
        clean_cfg['schedule_range_key'] = schedule_key
        if schedule_key == 'CUSTOM':
            start, end, _ = schedule_bounds({'config': cfg})
            clean_cfg.update(schedule_from=start.isoformat(), schedule_to=end.isoformat())
        ids = cfg.get('item_ids') or []
        if not isinstance(ids, list) or len(ids) > 100: raise ValueError('Select at most 100 items.')
        try: ids = list(dict.fromkeys(int(v) for v in ids))
        except (TypeError, ValueError): raise ValueError('Invalid selected items.') from None
        if ids and len(list(db.session.scalars(select(Item.id).where(Item.id.in_(ids))))) != len(ids):
            raise ValueError('A selected item no longer exists.')
        clean_cfg['item_ids'] = [str(v) for v in ids]
    if "expiry_range" in definition.filters:
        from SIERRA_HEALTHCARE.app.modules.home.mnc_analytics import EXPIRY_RANGE_KEYS
        expiry_key = str(cfg.get("expiry_range_key") or "NEXT_3_MONTHS").upper()
        if expiry_key not in EXPIRY_RANGE_KEYS: raise ValueError("Invalid expiry range.")
        clean_cfg["expiry_range_key"] = expiry_key
        if expiry_key == "CUSTOM":
            try:
                ef = date.fromisoformat(str(cfg.get("expiry_from") or "")); et = date.fromisoformat(str(cfg.get("expiry_to") or ""))
                if ef > et: raise ValueError
            except Exception: raise ValueError("Custom expiry range requires a valid Expiry From and Expiry To date.")
            clean_cfg.update({"expiry_from": ef.isoformat(), "expiry_to": et.isoformat()})
    if "stock_basis" in definition.filters:
        basis = str(cfg.get("stock_basis") or "AVAILABLE").upper()
        if basis not in {"AVAILABLE", "ON_HAND"}: raise ValueError("Invalid stock basis.")
        clean_cfg["stock_basis"] = basis
    if "sfda_status" in definition.filters:
        sfda = str(cfg.get("sfda_status") or "").upper()
        if sfda not in {"", "CLEARED", "PENDING"}: raise ValueError("Invalid SFDA status filter.")
        clean_cfg["sfda_status"] = sfda
    if "flag_status" in definition.filters:
        flag = str(cfg.get("flag_status") or "").upper()
        if flag not in {"", "CLEAR", "ACTIVE", "RESOLVED"}: raise ValueError("Invalid stock flag filter.")
        clean_cfg["flag_status"] = flag
    if dr=="CUSTOM":
        try:
            f=date.fromisoformat(str(cfg.get("from_date") or "")); t=date.fromisoformat(str(cfg.get("to_date") or ""))
            if f>t: raise ValueError
        except Exception: raise ValueError("Custom date range requires a valid From and To date.")
        clean_cfg.update({"from_date":f.isoformat(),"to_date":t.isoformat()})
    warehouse_id=_validate_fk(Warehouse,raw.get("warehouse_id")) if "warehouse" in definition.filters else None
    supplier_id=_validate_fk(Supplier,raw.get("supplier_id")) if "supplier" in definition.filters else None
    item_type_id=_validate_fk(ItemType,raw.get("item_type_id")) if "item_type" in definition.filters else None
    item_id=_validate_fk(Item,raw.get("item_id")) if "item" in definition.filters else None
    sales_rep_user_id=None
    if "sales_rep" in definition.filters and _int_or_none(raw.get("sales_rep_user_id")):
        candidate=_int_or_none(raw.get("sales_rep_user_id")); profile=sales_profile_for_user(user)
        allowed = candidate == int(user.id)
        if getattr(user,"is_admin",False):
            from SIERRA_HEALTHCARE.app.core.models import User
            allowed = db.session.scalar(select(User.id).where(User.id == candidate, User.is_active.is_(True))) is not None
        elif not allowed and profile and profile.sales_role=="SUPERVISOR":
            from SIERRA_HEALTHCARE.app.core.models import SalesProfile
            allowed = db.session.scalar(select(SalesProfile.user_id).where(SalesProfile.user_id == candidate,
                SalesProfile.supervisor_user_id == int(user.id), SalesProfile.active.is_(True))) is not None
        if not allowed: raise PermissionError("Selected Sales Rep is outside your authorized scope.")
        sales_rep_user_id=candidate
    if definition.key == "item_demand" and clean_cfg.get("demand_basis") == "TRANSFER_OUT_QTY" and sales_rep_user_id:
        raise ValueError("Sales Rep is not applicable to Transfer Out Quantity demand.")
    raw_instance = str(raw.get("instance_key") or f"draft-{position}-{key}").strip()[:120]
    instance_key = "".join(ch for ch in raw_instance if ch.isalnum() or ch in "-_:.") or f"draft-{position}-{key}"
    return {"instance_key":instance_key,"widget_key":key,"position":position,"size_key":size,"width_span":width_span,"height_span":height_span,"min_width_span":layout_metrics["min_width_span"],"min_height_span":layout_metrics["min_height_span"],"chart_type":chart,"date_range_key":dr,"top_n":top,"warehouse_id":warehouse_id,"supplier_id":supplier_id,"item_type_id":item_type_id,"item_id":item_id,"sales_rep_user_id":sales_rep_user_id,"status_key":None,"config":clean_cfg,"is_active":True}


def save_layout(user, widgets: list[dict]) -> list[dict]:
    _lock_dashboard_user(user)
    if not isinstance(widgets,list): raise ValueError("Dashboard widgets must be a list.")
    if not widgets: raise ValueError("Keep at least one Home widget.")
    if len(widgets)>MAX_TOTAL_WIDGETS: raise ValueError("Dashboard layout contains too many widget entries.")
    keys=[str(row.get("widget_key") or "").strip() for row in widgets if isinstance(row,dict)]
    data_widget_count=sum(1 for key in keys if key in widget_registry(user) and widget_registry(user)[key].widget_type != "QUICK_LINK")
    if data_widget_count>MAX_ACTIVE_WIDGETS: raise ValueError(f"Home supports a maximum of {MAX_ACTIVE_WIDGETS} active widgets. Quick Links does not count toward this limit.")
    counts: dict[str, int] = {}
    for key in keys:
        counts[key] = counts.get(key, 0) + 1
    duplicated_singletons = [key for key, count in counts.items() if count > 1 and key in widget_registry(user) and not widget_registry(user)[key].allow_multiple]
    if duplicated_singletons: raise ValueError("This Home widget supports only one instance: " + ", ".join(widget_registry(user)[key].title for key in duplicated_singletons))
    perms=_dashboard_permission_map(user); validated=[validate_widget_spec(user,raw,i,perms) for i,raw in enumerate(widgets,1)]
    previous_specs, _ = dashboard_specs(user, perms=perms)
    previous_by_instance = {spec["instance_key"]: spec for spec in previous_specs}
    for spec in validated:
        previous = previous_by_instance.get(spec["instance_key"])
        unchanged = previous is not None and previous["widget_key"] == spec["widget_key"] and all(
            previous.get(key) == spec.get(key) for key in CONFIG_WIDGET_FIELDS)
        if not unchanged and spec["widget_key"] not in DOMAINS and "selected_metrics" in spec["config"]:
            # New/changed settings retain canonical validation. Moving or resizing
            # an already saved widget must not recompute its business dataset.
            widget_payload(user, spec, perms=perms)
    instance_keys=[spec["instance_key"] for spec in validated]
    if len(instance_keys) != len(set(instance_keys)): raise ValueError("Dashboard widget instance identity is duplicated.")
    layout=db.session.execute(select(UserDashboardLayout).where(UserDashboardLayout.user_id==int(user.id)).with_for_update()).scalar_one_or_none()
    if layout is None:
        layout=UserDashboardLayout(user_id=int(user.id)); db.session.add(layout); db.session.flush()
    # Keep persistent widget identities. Storage slots stay fixed; visual order
    # is an ID list in the existing preference JSON, avoiding renumbering or a
    # migration solely to swap rows covered by the unique position constraint.
    existing = {f"db-{row.id}": row for row in layout.widgets}
    retained = set()
    for spec in validated:
        instance = spec["instance_key"]
        if instance.startswith("db-"):
            row = existing.get(instance)
            if row is None or row.widget_key != spec["widget_key"]:
                raise ValueError("A saved widget has changed. Refresh Home before saving.")
            retained.add(instance)
    for instance, row in existing.items():
        if instance not in retained:
            layout.widgets.remove(row)
    db.session.flush()
    used_slots = {int(row.position) for row in layout.widgets}
    ordered = []
    for spec in validated:
        row = existing.get(spec["instance_key"])
        values = {key: value for key, value in spec.items() if key in PERSISTED_WIDGET_FIELDS and key != "position"}
        if row is None:
            slot = next(number for number in range(1, MAX_TOTAL_WIDGETS + 1) if number not in used_slots)
            used_slots.add(slot)
            row = UserDashboardWidget(position=slot, **values)
            layout.widgets.append(row)
        else:
            for key, value in values.items():
                setattr(row, key, value)
        ordered.append((row, spec))
    db.session.flush()
    preferences = dict(layout.ui_preferences or {})
    preferences["_widget_order"] = [int(row.id) for row, _ in ordered]
    layout.ui_preferences = preferences
    for row, spec in ordered:
        spec.update(id=int(row.id), instance_key=f"db-{row.id}")
    db.session.commit()
    return validated


def reset_layout(user) -> None:
    _lock_dashboard_user(user)
    layout=db.session.execute(select(UserDashboardLayout).where(UserDashboardLayout.user_id==int(user.id)).with_for_update()).scalar_one_or_none()
    if layout is not None:
        preferences = dict(layout.ui_preferences or {})
        preferences.pop("_widget_order", None)
        if preferences:
            layout.widgets.clear()
            layout.ui_preferences = preferences
        else: db.session.delete(layout)
    db.session.commit()


def item_lookup(user, q: str, page: int = 1, widget_key: str | None = None) -> dict:
    definition = widget_registry(user).get(str(widget_key or "").strip())
    if definition is None or "item" not in definition.filters or not widget_authorized(user, definition):
        raise PermissionError("Item search is not authorized for this widget.")
    q=str(q or "").strip(); page=max(1,int(page or 1)); stmt=select(Item).where(Item.is_active.is_(True))
    if q:
        pattern=f"%{q}%"; stmt=stmt.where(or_(Item.item_code.ilike(pattern),Item.item_name.ilike(pattern),Item.nupco_code.ilike(pattern)))
    rows=list(db.session.execute(stmt.order_by(Item.item_code).offset((page-1)*10).limit(11)).scalars()); more=len(rows)>10; rows=rows[:10]
    return {"results":[{"id":str(r.id),"label":_label_item(r),"item_code":r.item_code,"item_name":r.item_name} for r in rows],"page":page,"has_more":more}


PERSISTED_WIDGET_FIELDS = {
    "widget_key", "position", "size_key", "width_span", "height_span", "chart_type", "date_range_key",
    "top_n", "warehouse_id", "supplier_id", "item_type_id", "item_id", "sales_rep_user_id", "status_key",
    "config", "is_active",
}
CONFIG_WIDGET_FIELDS = {
    "chart_type", "date_range_key", "top_n", "warehouse_id", "supplier_id", "item_type_id", "item_id",
    "sales_rep_user_id", "status_key", "config",
}


def _lock_dashboard_user(user):
    # Serializes initial layout creation as well as Apply / Save Layout / Reset.
    # Locking a missing layout row cannot prevent two first-time inserts.
    from SIERRA_HEALTHCARE.app.core.models import User
    db.session.execute(select(User.id).where(User.id == int(user.id)).with_for_update()).scalar_one()


def saved_widget_spec(user, raw, *, perms=None):
    """Resolve only this user's server-owned widget; client filters are not export inputs."""
    perms = perms or _dashboard_permission_map(user)
    specs, _ = dashboard_specs(user, perms=perms)
    instance = str(raw.get("instance_key") or "")
    match = next((spec for spec in specs if spec["instance_key"] == instance), None)
    if match is None or match["widget_key"] != raw.get("widget_key"):
        raise ValueError("This widget has changed or is not saved. Apply its configuration or reload Home first.")
    return validate_widget_spec(user, match, match["position"], perms)


def configure_widget(user, raw):
    """Persist one configuration without writing any other widget or layout geometry."""
    if not isinstance(raw, dict):
        raise ValueError("Invalid widget configuration.")
    _lock_dashboard_user(user)
    perms = _dashboard_permission_map(user)
    existing, _ = dashboard_specs(user, perms=perms)
    instance = str(raw.get("instance_key") or "")
    previous = next((spec for spec in existing if spec["instance_key"] == instance), None)
    layout = db.session.execute(select(UserDashboardLayout).where(UserDashboardLayout.user_id == int(user.id)).with_for_update()).scalar_one_or_none()
    # Only retire obsolete Life shortcuts during an explicit user write.
    # Leave unrelated widgets, including temporarily inaccessible ones, intact.
    if layout is not None:
        obsolete = [row for row in layout.widgets if _retired_life_widget(row.widget_key)]
        for row in obsolete:
            layout.widgets.remove(row)
        if obsolete:
            db.session.flush()
    is_new = previous is None
    if is_new and not instance.startswith("draft-"):
        raise ValueError("This widget has changed. Reload Home before applying its configuration.")
    if previous is not None and previous["widget_key"] != raw.get("widget_key"):
        raise ValueError("Widget identity does not match its saved configuration.")
    if previous is not None:
        # Keep the stored position and size even when a layout edit is in progress.
        candidate = {**raw, **{key: previous[key] for key in ("position", "size_key", "width_span", "height_span")}}
        position = previous["position"]
    else:
        all_rows = list(layout.widgets) if layout is not None and layout.widgets else existing
        row_key = lambda row: row.widget_key if hasattr(row, "widget_key") else row["widget_key"]
        definition = widget_registry(user).get(str(raw.get("widget_key") or ""))
        if definition is None or not widget_authorized(user, definition, perms):
            raise PermissionError("This widget is outside your current permissions.")
        if len(all_rows) >= MAX_TOTAL_WIDGETS or (definition.widget_type != "QUICK_LINK" and sum(widget_registry(user).get(row_key(row), definition).widget_type != "QUICK_LINK" for row in all_rows) >= MAX_ACTIVE_WIDGETS):
            raise ValueError("Save your layout changes before adding another widget; Home has reached its widget limit.")
        if not definition.allow_multiple and any(row_key(row) == definition.key for row in all_rows):
            raise ValueError("This widget already exists in your saved Home.")
        position = len(existing) + 1
        if position > MAX_TOTAL_WIDGETS:
            raise ValueError("Save your layout changes before adding another widget.")
        candidate = {**_spec_from_definition(definition, position=position, perms=perms), **raw}
    spec = validate_widget_spec(user, candidate, position, perms)
    # Includes current permissions, selection compatibility and legacy metric whitelist.
    widget = widget_payload(user, spec, perms=perms)
    identity_map = {}
    if layout is None:
        layout = UserDashboardLayout(user_id=int(user.id))
        db.session.add(layout)
    # A saved display preference can own a layout before any widget rows exist.
    if not layout.widgets:
        for default in existing:
            layout.widgets.append(UserDashboardWidget(**{key: value for key, value in default.items() if key in PERSISTED_WIDGET_FIELDS}))
        db.session.flush()
        for default, row in zip(existing, layout.widgets):
            identity_map[default["instance_key"]] = f"db-{row.id}"
    target_instance = identity_map.get(instance, instance)
    if is_new:
        used_slots = {int(saved.position) for saved in layout.widgets}
        slot = next(number for number in range(1, MAX_TOTAL_WIDGETS + 1) if number not in used_slots)
        row = UserDashboardWidget(**{key: value for key, value in spec.items() if key in PERSISTED_WIDGET_FIELDS and key != "position"}, position=slot)
        layout.widgets.append(row)
    else:
        row = next((row for row in layout.widgets if f"db-{row.id}" == target_instance), None)
        if row is None:
            raise ValueError("This widget has changed. Reload Home before applying its configuration.")
        for key in CONFIG_WIDGET_FIELDS:
            setattr(row, key, spec.get(key))
    db.session.flush()
    if is_new:
        preferences = dict(layout.ui_preferences or {})
        preferences["_widget_order"] = [int(saved.id) for saved in _ordered_widget_rows(layout) if saved.id != row.id] + [int(row.id)]
        layout.ui_preferences = preferences
    identity_map[instance] = f"db-{row.id}"
    spec.update(id=int(row.id), instance_key=f"db-{row.id}")
    widget["spec"] = spec
    db.session.commit()
    return widget, identity_map
