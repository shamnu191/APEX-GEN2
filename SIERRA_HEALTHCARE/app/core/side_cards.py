"""Code-owned catalog of actual main-page split layouts; never record forms."""
from flask import abort
from SIERRA_HEALTHCARE.app.core.navigation import launcher_modules
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace, workspace_entitled, workspace_url_for
from SIERRA_HEALTHCARE.app.core.presentation_preferences import read, save

# Stable endpoint -> reference, default fields, permitted existing summary fields.
CATALOG = {
 "procurement.my_orders": ("po_id", ["po_id","supplier","products"], "requested_by requested_date planned_etd total_qty"),
 "procurement.purchase_orders": ("po_id", ["po_id","supplier","products"], "created_date planned_etd total_qty"),
 "procurement.pending_orders": ("po_id", ["po_id","supplier","products"], "created_date planned_etd total_qty"),
 "procurement.open_orders": ("po_id", ["po_id","supplier","products"], "created_date planned_etd total_qty dispatched_qty remaining_qty"),
 "delivery_requests.operations_requests": ("request_ref", ["request_ref","po_po_count","requested_by"], "type products mode salesman supervisor total_requested_qty requested_date"),
 "delivery_requests.list_requests": ("request_ref", ["request_ref","po_s","total_requested_qty"], "type requester mode salesman_team supervisor products requested_date"),
 "delivery_requests.approval_list": ("drq_number", ["drq_number","po_number","requester"], "request_type request_date"),
 "warehouse_receipts.list_receipts": ("shipment", ["shipment","po_dispatch","products"], "bl_no shipment_qty warehouse_arrival"),
 "transfer_out.list_transfers": ("transfer_id", ["transfer_id","destination","total_qty"], "type items transfer_date"),
 "warehouse_stock_holdings.list_holdings": ("holding_ref", ["holding_ref","held_for","remaining_held_qty"], "date warehouse total_items original_hold_qty created_by"),
 "shortage_reports.list_reports": ("shortage_id", ["shortage_id","item","missing_qty"], "source po_receipt expected_qty good_qty damage_qty date"),
 "damage_reports.list_reports": ("damage_id", ["damage_id","item","damage_qty"], "po_direct_receipt reported_date"),
 "inventory.item_analysis": ("item_code", ["item_code","item_name","shortfall"], "nupco supplier item_type on_hand_qty available_qty booked_qty on_hold_qty remaining_requirement surplus coverage"),
 "inventory.inventory_summary": ("item_code", ["item_code","item_name","available_qty"], "nupco supplier item_type on_hand_qty booked_qty on_hold_qty"),
 "inventory.list_inventory": ("inventory_id", ["inventory_id","item","available"], "po_number batch exp on_hand booked held_stock locations"),
 "inventory.pending_allocation": ("receipt", ["receipt","item","good_qty"], "source po_shipment batch_progress"),
 "inventory.movement_history": ("reference", ["reference","item","movement_amount"], "date po batch from to movement_type done_by"),
 "shipments.upcoming_shipments": ("shipment_id", ["shipment_id","supplier","products"], "bl_no po_id transport eta"),
 "factory.order_requests": ("po_number", ["po_number","supplier","item_count"], "po_date eta"),
 "factory.confirmed_orders": ("po_number", ["po_number","supplier","confirmed_qty"], "ordered_qty eta"),
 "operations.order_tracking": ("reference", ["reference","hospital","item_count"], "po_type delivery_mode facility_name area schedule_date tender"),
 "invoices.list_invoices": ("reference", ["reference","po","item_count"], "created_date hospital gr_number asn_number sus_number"),
}
LABELS = {"reference":"Reference", "po_id":"PO Number", "po_number":"PO Number", "drq_number":"DRQ Number", "request_ref":"DRQ Number", "shipment":"Shipment", "shipment_id":"Shipment", "po_s":"PO(s)", "po_po_count":"PO(s)", "po":"PO Number", "products":"Products", "nupco":"NUPCO", "inventory_id":"Inventory Reference", "po_dispatch":"PO / Dispatch", "exp":"Expiry", "eta":"ETA", "hospital":"Destination / Hospital", "movement_amount":"Movement Quantity", "item_count":"Item Count", "po_type":"PO Type", "delivery_mode":"Delivery Mode", "facility_name":"Facility Name", "schedule_date":"Schedule Date"}
SALES_KEY = "operations.order_tracking"
SALES_FIELD_ALIASES = {"location": "facility_name", "delivery_type": "delivery_mode", "po_date": "schedule_date"}
MIN_COLUMN_WIDTH = 15
OPS_FIELDS = {"booked_qty","on_hold_qty","remaining_requirement","shortfall","surplus","coverage"}

def authorized_catalog(user, modules=None):
    if not user.is_authenticated or not workspace_entitled(user, current_workspace()):
        return {}
    result = {}
    for group in (launcher_modules(user) if modules is None else modules):
        for link in group.get("links", ()):
            key = link["endpoint"]
            if key not in CATALOG:
                continue
            ref, defaults, extra = CATALOG[key]
            fields = list(dict.fromkeys(defaults + extra.split()))
            if key == "inventory.item_analysis" and not module_permissions(user,"operations_order_tracking").view:
                fields = [f for f in fields if f not in OPS_FIELDS]
                defaults = [ref,"item_name","available_qty"]
            result[key] = dict(key=key, module=group["name"], label=link["label"], reference=ref,
                default_fields=defaults, fields=[dict(id=f,label=LABELS.get(f,f.replace("_"," ").title())) for f in fields],
                url=workspace_url_for(key), workspace=current_workspace())
    if SALES_KEY in result:
        result[SALES_KEY]["preview_fields"] = [
            dict(id=key, label=label) for key, label in (
                ("po_type", "PO Type"), ("delivery_mode", "Delivery Mode"),
                ("area", "Area"), ("facility_name", "Facility Name"),
                ("schedule_date", "Schedule Date"), ("item_count", "Matching Item Lines"),
            )
        ]
    return result

def definition(user, key):
    value = authorized_catalog(user).get(key)
    if value is None:
        abort(403)
    return value

def balanced_widths(count):
    """Percentages apply only to information columns, never the status badge."""
    if count not in (1, 2, 3):
        raise ValueError("Choose one to three information fields.")
    widths = [100 // count] * count
    widths[-1] += 100 - sum(widths)
    return widths


def valid_widths(widths, count):
    return (isinstance(widths, list) and len(widths) == count
            and all(type(width) is int and MIN_COLUMN_WIDTH <= width <= 100 for width in widths)
            and sum(widths) == 100)


def _saved_fields(spec, stored):
    fields = stored.get("fields", spec["default_fields"])
    allowed = {field["id"] for field in spec["fields"]}
    if not isinstance(fields, list) or not fields or any(not isinstance(field, str) for field in fields):
        return list(spec["default_fields"])
    aliases = SALES_FIELD_ALIASES if spec["key"] == SALES_KEY else {}
    # Keep the user's ordering and optional reference. Only former Sales labels
    # are upgraded; similarly named fields in other modules retain their meaning.
    fields = list(dict.fromkeys(aliases.get(field, field) for field in fields))
    fields = [field for field in fields if field in allowed][:3]
    return fields or list(spec["default_fields"])


def configuration(user, spec):
    stored = read(user, "side_cards", spec["key"])
    fields = _saved_fields(spec, stored)
    widths = stored.get("column_widths")
    if not valid_widths(widths, len(fields)):
        widths = balanced_widths(len(fields))
    size = stored.get("left_percent")
    if type(size) is not int or size not in (30, 35, 40):
        size = None
    version = stored.get("version", 0)
    return dict(spec, fields_available=spec["fields"], fields=fields,
                column_widths=list(widths), min_column_width=MIN_COLUMN_WIDTH,
                left_percent=size, version=version if type(version) is int and version >= 0 else 0,
                schema_version=1)


def save_configuration(user, key, payload):
    spec = definition(user, key)
    if not isinstance(payload, dict) or set(payload) - {"fields", "column_widths", "left_percent", "version", "reset"}:
        raise ValueError("Invalid layout settings.")
    if payload.get("reset") is True:
        value = dict(fields=list(spec["default_fields"]),
                     column_widths=balanced_widths(len(spec["default_fields"])), left_percent=None)
    else:
        fields = payload.get("fields")
        allowed = {field["id"] for field in spec["fields"]}
        if (not isinstance(fields, list) or not 1 <= len(fields) <= 3
                or any(not isinstance(field, str) or field not in allowed for field in fields)
                or len(set(fields)) != len(fields)):
            raise ValueError("Choose one to three distinct permitted information fields. Reference is optional.")
        size = payload.get("left_percent")
        if size is not None and (type(size) is not int or size not in (30, 35, 40)):
            raise ValueError("Choose Default, 30%, 35% or 40% for the left panel.")
        widths = payload.get("column_widths")
        if "column_widths" not in payload:
            # An older client must not erase existing widths on a compatible save.
            previous = configuration(user, spec)["column_widths"]
            widths = previous if len(previous) == len(fields) else balanced_widths(len(fields))
        if not valid_widths(widths, len(fields)):
            raise ValueError("Each selected column must be at least 15%, and column widths must total 100%.")
        value = dict(fields=list(fields), column_widths=list(widths), left_percent=size)
    save(user, "side_cards", key, value, payload.get("version"))
    return configuration(user, spec)
