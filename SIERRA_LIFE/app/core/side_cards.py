"""Code-owned catalog of actual main-page split layouts; never record forms."""
from flask import abort
from SIERRA_LIFE.app.core.navigation import launcher_modules
from SIERRA_LIFE.app.core.security import module_permissions
from SIERRA_LIFE.app.core.workspaces import current_workspace, workspace_entitled, workspace_url_for
from SIERRA_LIFE.app.core.presentation_preferences import read, save

# Stable endpoint -> reference, default fields, permitted existing summary fields.
CATALOG = {
 "procurement.my_orders": ("po_id", ["po_id","supplier","products"], "requested_by requested_date planned_etd total_qty"),
 "procurement.purchase_orders": ("po_id", ["po_id","supplier","products"], "created_date planned_etd total_qty confirmed_qty under_production_qty ready_qty in_transit_qty received_qty remaining_qty"),
 "procurement.pending_orders": ("po_id", ["po_id","supplier","products"], "created_date planned_etd total_qty confirmed_qty under_production_qty ready_qty in_transit_qty received_qty remaining_qty"),
 "procurement.open_orders": ("po_id", ["po_id","supplier","products"], "created_date planned_etd total_qty dispatched_qty remaining_qty under_production_qty ready_qty received_qty confirmed_qty in_transit_qty"),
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
MIN_COLUMN_WIDTH = 30
MAX_COLUMN_WIDTH = 360
DEFAULT_WIDTHS = [140, 100, 100]
OPS_FIELDS = {"booked_qty","on_hold_qty","remaining_requirement","shortfall","surplus","coverage"}

FIELD_FORMATS = {key: "number" for key in ("asn_qty", "booked", "allocated", "unallocated", "held_stock", "expired_held", "remaining_held_qty", "original_hold_qty", "total_items", "ordered_qty", "invoiced_qty", "remaining_qty", "confirmed_qty", "in_transit_qty", "dispatched_qty", "under_production_qty", "ready_qty", "received_qty", "total_qty", "available_qty", "on_hand_qty", "booked_qty", "on_hold_qty", "remaining_requirement", "shortfall", "surplus")}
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
            fields = list(dict.fromkeys([ref, *defaults, *extra.split()]))
            if key == "inventory.item_analysis" and not module_permissions(user,"operations_order_tracking").view:
                fields = [f for f in fields if f not in OPS_FIELDS]
                defaults = [ref,"item_name","available_qty"]
            if key == "inventory.inventory_summary" and not module_permissions(user,"operations_order_tracking").view:
                fields = [f for f in fields if f not in {"booked_qty", "on_hold_qty"}]
            fields = list(fields)
            defaults = list(dict.fromkeys([f for f in defaults if f in fields] + fields))[:3]
            result[key] = dict(key=key, module=group["name"], label=link["label"], reference=ref,
                default_fields=defaults, reference_label=_reference_label(key, ref), fields=[dict(id=f,label=LABELS.get(f,f.replace("_"," ").title()),format=FIELD_FORMATS.get(f,"text")) for f in fields],
                url=workspace_url_for(key), workspace=current_workspace())
    for key, spec in result.items():
        labels = {}
        if key.startswith("procurement."):
            labels = {"total_qty": "Supplier Confirmed Qty" if key in {"procurement.open_orders", "procurement.purchase_orders"} else "Ordered Qty", "products": "Item Count", "planned_etd":"ETD", "created_date": "Requested Date", "under_production_qty":"Under Production Qty", "ready_qty":"Ready to Dispatch Qty", "confirmed_qty":"Confirmed Qty", "in_transit_qty":"In Transit Qty", "remaining_qty":"Remaining to Dispatch", "dispatched_qty":"Outstanding Dispatched Qty", "received_qty":"Received Qty"}
        if key.startswith("delivery_requests."):
            labels = {"requested_date": "Created Date", "request_date": "Created Date", "po_po_count": "PO References", "po_s": "PO References", "products": "Item Count"}
        if key == "operations.order_tracking":
            labels = {"item_count": "Line Count"}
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

def valid_widths(widths, count=None):
    count = len(widths) if count is None and isinstance(widths, list) else count
    return (isinstance(widths, list) and len(widths) == count and type(count) is int and 1 <= count <= 10
            and all(type(width) is int and MIN_COLUMN_WIDTH <= width <= MAX_COLUMN_WIDTH for width in widths))


def _saved_fields(spec, stored):
    allowed = [f["id"] for f in spec["fields"]]
    old = stored.get("fields", [])
    if not isinstance(old, list): old = []
    aliases = globals().get("SALES_FIELD_ALIASES", {}) if spec["key"] == "operations.order_tracking" else {}
    result = [None] * min(3, len(allowed))
    reserved = set()
    for index in range(len(result)):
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


def _display_positions(spec, stored):
    """Adapt existing presentation records in memory; never rewrite on a read.

    Schema 4 stored four positions, including optional empty positions. Schema 5
    stores only visible fields. Older three-metadata preferences had a separate
    reference toggle. Retain their visible order and paired widths as displayed.
    """
    allowed = [field['id'] for field in spec['fields']]
    aliases = globals().get('SALES_FIELD_ALIASES', {}) if spec['key'] == 'operations.order_tracking' else {}
    saved = stored.get('fields')
    saved = saved if isinstance(saved, list) else []
    valid = [aliases.get(v, v) for v in saved if isinstance(v, str)]
    if not any(v in allowed for v in valid):
        fields = spec['default_fields'][:3]
        return fields, DEFAULT_WIDTHS[:len(fields)]
    fields, widths = [], []
    def add(field, width):
        if field in allowed and field not in fields and len(fields) < 10:
            fields.append(field)
            widths.append(width if type(width) is int and MIN_COLUMN_WIDTH <= width <= MAX_COLUMN_WIDTH else 140 if len(fields) == 1 else 100)
    if stored.get('card_schema') in (4, 5):
        saved_widths = stored.get('column_widths', [])
        if not isinstance(saved_widths, list): saved_widths = []
        for index, field in enumerate(saved[:10]):
            if isinstance(field, str):
                add(aliases.get(field, field), saved_widths[index] if index < len(saved_widths) else None)
    else:
        show = stored.get('reference', stored.get('reference_visible', True)) is not False
        if show: add(spec['reference'], 140)
        for field, width in zip(_saved_fields(spec, stored), _saved_widths(stored)):
            if show or field != spec['reference']: add(field, width)
        # Existing reference + metadata layouts displayed four positions.
        if show:
            for field in [*spec['default_fields'], *allowed]:
                if len(fields) >= 4: break
                add(field, 100)
    if not fields:
        fields = spec['default_fields'][:3]
        widths = DEFAULT_WIDTHS[:len(fields)]
    return fields, widths


def configuration(user, spec):
    is_asn = spec['key'] == 'asn_booking.index'
    stored = read(user, 'cards' if is_asn else 'side_cards', 'operations.asn_booking' if is_asn else spec['key'])
    fields, widths = _display_positions(spec, stored)
    version = stored.get('version', 0)
    return dict(spec, fields_available=spec['fields'], fields=fields, field_count=len(fields), max_fields=min(10, len(spec['fields'])),
        column_widths=widths, width_unit='px', min_column_width=MIN_COLUMN_WIDTH,
        max_column_width=MAX_COLUMN_WIDTH,
        left_percent=stored.get('left_percent') if stored.get('left_percent') in (30,35,40) else None,
        layout='asn' if is_asn else 'record', schema_version=5,
        version=version if type(version) is int and version >= 0 else 0,
        save_url=workspace_url_for('auth.save_side_card_customization', key=spec['key']))


def save_configuration(user, key, payload):
    spec = definition(user, key)
    if not isinstance(payload, dict) or set(payload) - {'fields','column_widths','version'}:
        raise ValueError('Invalid card preferences.')
    fields = payload.get('fields')
    allowed = {field['id'] for field in spec['fields']}
    if (not isinstance(fields, list) or not 1 <= len(fields) <= min(10, len(allowed))
        or any(not isinstance(f, str) or f not in allowed for f in fields)
        or len(fields) != len(set(fields))):
        raise ValueError('Choose between 1 and 10 permitted fields, without repeating a field.')
    widths = payload.get('column_widths')
    if not valid_widths(widths, len(fields)):
        raise ValueError(f'Each field width must be a whole number between {MIN_COLUMN_WIDTH} and {MAX_COLUMN_WIDTH} pixels.')
    current = configuration(user,spec)
    is_asn = key == 'asn_booking.index'
    save(user, 'cards' if is_asn else 'side_cards', 'operations.asn_booking' if is_asn else key,
        {'fields':fields,'column_widths':widths,'width_unit':'px','card_schema':5,'left_percent':current['left_percent']},payload.get('version'))
    return configuration(user,spec)
