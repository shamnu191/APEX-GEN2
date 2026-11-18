"""Code-owned catalog of actual main-page split layouts; never record forms."""
from flask import abort
from SIERRA_LIFE.app.core.navigation import launcher_modules
from SIERRA_LIFE.app.core.security import module_permissions
from SIERRA_LIFE.app.core.workspaces import current_workspace, workspace_entitled, workspace_url_for
from SIERRA_LIFE.app.core.presentation_preferences import read, save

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
 "inventory.list_inventory": ("inventory_id", ["inventory_id","item","available"], "po_number batch exp on_hand booked on_hold holded_by_warehouse locations"),
 "inventory.pending_allocation": ("receipt", ["receipt","item","good_qty"], "source po_shipment batch_progress"),
 "inventory.movement_history": ("reference", ["reference","item","movement_amount"], "date po batch from to movement_type done_by"),
 "shipments.upcoming_shipments": ("shipment_id", ["shipment_id","supplier","products"], "bl_no po_id transport eta"),
 "factory.order_requests": ("po_number", ["po_number","customer_po_reference","item_count"], "supplier po_date eta"),
 "factory.confirmed_orders": ("po_number", ["po_number","customer_po_reference","item_count"], "supplier ordered_qty confirmed_qty eta"),
 "operations.order_tracking": ("reference", ["reference","hospital","item_count"], "po_date delivery_type location"),
 "invoices.list_invoices": ("reference", ["reference","po","item_count"], "created_date hospital gr_number asn_number sus_number"),
}
LABELS = {"customer_po_reference":"Customer PO Reference", "reference":"Reference", "po_id":"PO Number", "po_number":"PO Number", "drq_number":"DRQ Number", "request_ref":"DRQ Number", "shipment":"Shipment", "shipment_id":"Shipment", "po_s":"PO(s)", "po_po_count":"PO(s)", "po":"PO Number", "products":"Products", "nupco":"NUPCO", "inventory_id":"Inventory Reference", "po_dispatch":"PO / Dispatch", "exp":"Expiry", "eta":"ETA", "hospital":"Destination / Hospital", "movement_amount":"Movement Quantity", "item_count":"Item Count"}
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
                default_fields=defaults, required_fields=[ref,"customer_po_reference"] if key.startswith("factory.") else [ref], fields=[dict(id=f,label=LABELS.get(f,f.replace("_"," ").title())) for f in fields],
                url=workspace_url_for(key), workspace=current_workspace())
    return result

def definition(user, key):
    value = authorized_catalog(user).get(key)
    if value is None:
        abort(403)
    return value

def configuration(user, spec):
    stored = read(user,"side_cards",spec["key"])
    allowed = {f["id"] for f in spec["fields"]}
    fields = stored.get("fields", spec["default_fields"])
    if not isinstance(fields,list) or not 1 <= len(fields) <= 3 or len(set(fields)) != len(fields) or not set(spec.get("required_fields", [spec["reference"]])).issubset(fields) or any(f not in allowed for f in fields):
        fields = spec["default_fields"]
    size = stored.get("left_percent")
    if type(size) is not int or size not in (30,35,40):
        size = None
    return dict(spec, fields_available=spec["fields"], fields=fields, left_percent=size, version=int(stored.get("version",0)), schema_version=1)

def save_configuration(user, key, payload):
    spec = definition(user,key)
    if not isinstance(payload,dict) or set(payload)-{"fields","left_percent","version","reset"}:
        raise ValueError("Invalid layout settings.")
    if payload.get("reset") is True:
        value = dict(fields=spec["default_fields"],left_percent=None)
    else:
        fields = payload.get("fields")
        allowed = {f["id"] for f in spec["fields"]}
        if not isinstance(fields,list) or not 1 <= len(fields) <= 3 or any(not isinstance(f,str) or f not in allowed for f in fields) or len(set(fields)) != len(fields) or not set(spec.get("required_fields", [spec["reference"]])).issubset(fields):
            raise ValueError("Choose at most three permitted fields, including all required order references.")
        size = payload.get("left_percent")
        if size is not None and (type(size) is not int or size not in (30,35,40)):
            raise ValueError("Choose Default, 30%, 35% or 40% for the left panel.")
        value = dict(fields=fields,left_percent=size)
    save(user,"side_cards",key,value,payload.get("version"))
    return configuration(user,spec)
