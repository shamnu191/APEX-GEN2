"""Code-owned catalog of actual main-page split layouts; never record forms."""
from flask import abort
from SIERRA_HEALTHCARE.app.core.navigation import launcher_modules
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace, workspace_entitled, workspace_url_for
from SIERRA_HEALTHCARE.app.core.presentation_preferences import read, save

# Stable endpoint -> reference, default fields, permitted existing summary fields.
CATALOG = {
 "asn_booking.index": ("asn_number", ["delivery_date","item_count","asn_qty"], "po_references booked allocated unallocated schedule_date po_number line_number item_name item_code nupco area facility_name facility_type allocation_status booking_ref created_date created_by"),
 "operations_stock_holdings.list_holdings": ("holding_ref", ["holding_ref","held_for","remaining_held_qty"], "date warehouse total_items original_hold_qty created_by"),
 "operations.booked_qty": ("reference", ["summary","count_label","kind"], ""),
 "item_commitments.index": ("item", ["item","booked","held_stock"], "nupco expired_held"),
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
 "inventory.item_analysis": ("item_code", ["item_code","item_name","shortfall"], "nupco supplier item_type on_hand_qty available_qty booked_qty on_hold_qty held_stock remaining_requirement surplus coverage"),
 "inventory.inventory_summary": ("item_code", ["item_code","item_name","available_qty"], "nupco supplier item_type on_hand_qty booked_qty on_hold_qty held_stock"),
 "inventory.list_inventory": ("inventory_id", ["inventory_id","item","available"], "po_number batch exp on_hand booked held_stock locations"),
 "inventory.pending_allocation": ("receipt", ["receipt","item","good_qty"], "source po_shipment batch_progress"),
 "inventory.movement_history": ("reference", ["reference","item","movement_amount"], "date po batch from to movement_type done_by"),
 "shipments.upcoming_shipments": ("shipment_id", ["shipment_id","supplier","products"], "bl_no po_id transport eta"),
 "factory.order_requests": ("po_number", ["po_number","supplier","item_count"], "po_date eta"),
 "factory.confirmed_orders": ("po_number", ["po_number","supplier","confirmed_qty"], "ordered_qty eta"),
 "operations.order_tracking": ("reference", ["reference","hospital","item_count"], "po_type delivery_mode facility_name facility_type area schedule_date tender ordered_qty invoiced_qty remaining_qty po_date po_value created_date stock_availability"),
 "invoices.list_invoices": ("reference", ["reference","po","item_count"], "created_date hospital gr_number asn_number sus_number"),
}
LABELS = {"reference":"Reference", "po_id":"PO Number", "po_number":"PO Number", "drq_number":"DRQ Number", "request_ref":"DRQ Number", "shipment":"Shipment", "shipment_id":"Shipment", "po_s":"PO(s)", "po_po_count":"PO(s)", "po":"PO Number", "products":"Products", "nupco":"NUPCO", "inventory_id":"Inventory Reference", "po_dispatch":"PO / Dispatch", "exp":"Expiry", "eta":"ETA", "hospital":"Destination / Hospital", "movement_amount":"Movement Quantity", "item_count":"Item Count", "po_type":"PO Type", "delivery_mode":"Delivery Mode", "facility_name":"Facility Name", "schedule_date":"Schedule Date"}
LABELS.update({"asn_qty":"ASN Qty", "booked":"Booked Qty", "allocated":"Allocated Qty", "unallocated":"Unallocated", "delivery_date":"Delivery Date", "po_references":"PO References", "held_stock":"Held Stock", "expired_held":"Expired Held Stock", "summary":"Schedule Summary", "count_label":"Item / Quantity Summary"})
ASN_KEY = "asn_booking.index"
SALES_KEY = "operations.order_tracking"
SALES_FIELD_ALIASES = {"location": "facility_name", "delivery_type": "delivery_mode", "line_count": "item_count", "po_number": "reference"}
LABELS.update({"item_count":"Line Count", "invoiced_qty":"Effective Invoiced Qty", "po_value":"PO Value", "stock_availability":"Stock Availability", "facility_type":"Facility Type", "hospital":"Customer / Destination"})
MIN_COLUMN_WIDTH = 60
MAX_COLUMN_WIDTH = 360
DEFAULT_WIDTHS = [140, 100, 100]
OPS_FIELDS = {"booked_qty","on_hold_qty","remaining_requirement","shortfall","surplus","coverage"}

FIELD_FORMATS = {key: "number" for key in ("asn_qty", "booked", "allocated", "unallocated", "held_stock", "expired_held", "remaining_held_qty", "original_hold_qty", "total_items", "ordered_qty", "invoiced_qty", "remaining_qty", "dispatched_qty", "total_qty", "available_qty", "on_hand_qty", "booked_qty", "on_hold_qty", "remaining_requirement", "shortfall", "surplus")}
FIELD_FORMATS.update({key: "date" for key in ("delivery_date", "po_date", "created_date", "requested_date", "schedule_date", "planned_etd", "transfer_date")})
FIELD_FORMATS["po_value"] = "money"

def _reference_label(key, ref):
    if key == "asn_booking.index": return "Show ASN Reference"
    if key.startswith("delivery_requests."): return "Show Delivery Request Reference"
    if key.startswith("invoices."): return "Show Invoice Reference"
    if key.startswith("shipments.") or key.startswith("warehouse_receipts."): return "Show Shipment Reference"
    if key == "operations.booked_qty": return "Show Booking Reference"
    if "holding" in key: return "Show Holding Reference"
    if key.startswith("procurement.") or key == "operations.order_tracking": return "Show PO Reference"
    if key.startswith("factory."): return "Show Order Reference"
    if ref == "item_code": return "Show Item Code"
    return "Show " + LABELS.get(ref, ref.replace("_", " ").title())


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
            if key == "operations.order_tracking":
                from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
                if scope_for_user(user).restricted:
                    fields = [f for f in fields if f != "po_value"]
            if key == "inventory.item_analysis" and not module_permissions(user,"operations_order_tracking").view:
                fields = [f for f in fields if f not in OPS_FIELDS]
                defaults = [ref,"item_name","available_qty"]
            if key == "inventory.inventory_summary" and not module_permissions(user,"operations_order_tracking").view:
                fields = [f for f in fields if f not in {"booked_qty", "on_hold_qty"}]
            fields = list(fields)
            defaults = list(dict.fromkeys([f for f in defaults if f in fields and f != ref] + [f for f in fields if f != ref]))[:3]
            result[key] = dict(key=key, module=group["name"], label=link["label"], reference=ref,
                default_fields=defaults, reference_label=_reference_label(key, ref), fields=[dict(id=f,label=LABELS.get(f,f.replace("_"," ").title()),format=FIELD_FORMATS.get(f,"text")) for f in fields],
                url=workspace_url_for(key), workspace=current_workspace())
    for key, labels in {
        "item_commitments.index": {"booked":"Booked", "held_stock":"Held", "expired_held":"Expired held"},
        "operations_stock_holdings.list_holdings": {"remaining_held_qty":"Held", "original_hold_qty":"Original", "total_items":"Items"},
    }.items():
        if key in result:
            result[key]["value_labels"] = labels
    if ASN_KEY in result:
        for field in result[ASN_KEY]["fields"]:
            if field["id"] == "item_count": field["label"] = "Item Count"
    if SALES_KEY in result:
        result[SALES_KEY]["preview_fields"] = [
            dict(id=key, label=label) for key, label in (
                ("po_type", "PO Type"), ("delivery_mode", "Delivery Mode"),
                ("area", "Area"), ("facility_name", "Facility Name"),
                ("schedule_date", "Schedule Date"), ("item_count", "Matching Item Lines"),
            )
        ]
    for key, spec in result.items():
        labels = {}
        if key.startswith("procurement."):
            labels = {"total_qty": "Supplier Confirmed Qty" if key in {"procurement.open_orders", "procurement.purchase_orders"} else "Ordered Qty", "products": "Item Count", "created_date": "Requested Date"}
        if key.startswith("delivery_requests."):
            labels = {"requested_date": "Requested Delivery Date", "request_date": "Created Date", "po_po_count": "PO References", "po_s": "PO References", "products": "Item Count"}
        if key.startswith("factory."):
            labels = {"supplier": "Customer" if current_workspace() == "life" else "Supplier", "item_count": "Item Count"}
        for field in spec["fields"]:
            field["label"] = labels.get(field["id"], field["label"])
    return result

def definition(user, key):
    value = authorized_catalog(user).get(key)
    if value is None:
        abort(403)
    return value

def valid_widths(widths, count=3):
    return (isinstance(widths, list) and len(widths) == count == 3
            and all(type(width) is int and MIN_COLUMN_WIDTH <= width <= MAX_COLUMN_WIDTH for width in widths))


def _saved_fields(spec, stored):
    allowed = [f["id"] for f in spec["fields"]]
    old = stored.get("fields", [])
    if not isinstance(old, list): old = []
    aliases = globals().get("SALES_FIELD_ALIASES", {}) if spec["key"] == "operations.order_tracking" else {}
    result = [None, None, None]
    reserved = set()
    for index in range(3):
        value = old[index] if index < len(old) and isinstance(old[index], str) else None
        value = aliases.get(value, value)
        if value in allowed and value not in reserved:
            result[index] = value
            reserved.add(value)
    for index, value in enumerate(result):
        if value is None:
            value = next(f for f in [spec["default_fields"][index], *spec["default_fields"], *allowed] if f in allowed and f not in reserved)
            result[index] = value
            reserved.add(value)
    return result


def _saved_widths(stored):
    widths = stored.get("column_widths")
    old_pixels = stored.get("widths")
    if stored.get("width_unit") != "px" and isinstance(old_pixels, list):
        widths = old_pixels
    elif (stored.get("width_unit") != "px" and isinstance(widths, list) and widths
          and all(type(w) is int and 0 < w <= 100 for w in widths) and sum(widths) == 100):
        widths = [round(w * sum(DEFAULT_WIDTHS) / 100) for w in widths]
    if not isinstance(widths, list): widths = []
    return [widths[i] if i < len(widths) and type(widths[i]) is int and MIN_COLUMN_WIDTH <= widths[i] <= MAX_COLUMN_WIDTH else DEFAULT_WIDTHS[i] for i in range(3)]


def configuration(user, spec):
    is_asn = spec["key"] == "asn_booking.index"
    stored = read(user, "cards" if is_asn else "side_cards", "operations.asn_booking" if is_asn else spec["key"])
    version = stored.get("version", 0)
    return dict(spec, fields_available=spec["fields"], fields=_saved_fields(spec, stored),
        column_widths=_saved_widths(stored), width_unit="px",
        min_column_width=MIN_COLUMN_WIDTH, max_column_width=MAX_COLUMN_WIDTH,
        left_percent=stored.get("left_percent") if stored.get("left_percent") in (30, 35, 40) else None,
        reference_visible=stored.get("reference", stored.get("reference_visible", True)) is not False,
        layout="asn" if is_asn else "record", schema_version=3,
        version=version if type(version) is int and version >= 0 else 0,
        save_url=workspace_url_for("auth.save_side_card_customization", key=spec["key"]))


def save_configuration(user, key, payload):
    spec = definition(user, key)
    if not isinstance(payload, dict) or set(payload) - {"fields", "column_widths", "reference_visible", "version"}:
        raise ValueError("Invalid card preferences.")
    fields = payload.get("fields")
    allowed = {f["id"] for f in spec["fields"]}
    if not isinstance(fields, list) or len(fields) != 3 or any(not isinstance(f, str) or f not in allowed for f in fields) or len(set(fields)) != 3:
        raise ValueError("Choose three distinct permitted information fields.")
    widths = payload.get("column_widths")
    if not valid_widths(widths):
        raise ValueError(f"Each field width must be a whole number between {MIN_COLUMN_WIDTH} and {MAX_COLUMN_WIDTH} pixels.")
    if type(payload.get("reference_visible")) is not bool:
        raise ValueError("Choose whether to show the record reference.")
    current = configuration(user, spec)
    is_asn = key == "asn_booking.index"
    save(user, "cards" if is_asn else "side_cards", "operations.asn_booking" if is_asn else key,
        {"fields": fields, "column_widths": widths, "width_unit": "px", "reference": payload["reference_visible"],
         "left_percent": current["left_percent"]}, payload.get("version"))
    return configuration(user, spec)
