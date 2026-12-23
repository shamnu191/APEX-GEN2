"""Code-owned catalog of actual main-page split layouts; never record forms."""
from flask import abort
from SIERRA_HEALTHCARE.app.core.navigation import launcher_modules
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.workspaces import current_workspace, workspace_entitled, workspace_url_for
from SIERRA_HEALTHCARE.app.core.presentation_preferences import read, save

# Stable endpoint -> reference, default fields, permitted existing summary fields.
CATALOG = {
 "delivery_notes.list_notes": ("note_ref", ["note_date", "customer_name", "delivery_status"], "note_ref note_date customer_name area destination item_count total_qty delivered_qty pending_qty delivery_status po_status invoice_status"),
 "asn_booking.index": ("asn_number", ["asn_number","delivery_date","asn_qty"], "proforma_number invoice_number po_references booked allocated unallocated schedule_date po_number line_number item_name item_code nupco area facility_name facility_type allocation_status booking_ref created_date created_by"),
 "operations_stock_holdings.list_holdings": ("holding_ref", ["holding_ref","held_for","remaining_held_qty"], "date warehouse total_items original_hold_qty created_by"),
 "operations.booked_qty": ("reference", ["reference","summary","count_label"], "invoice_number"),
 "item_commitments.index": ("item", ["item","booked","held_stock"], "nupco expired_held"),
 "procurement.my_orders": ("po_id", ["po_id","supplier","products"], "requested_by requested_date planned_etd total_qty"),
 "procurement.purchase_orders": ("po_id", ["po_id","supplier","products"], "created_date planned_etd total_qty confirmed_qty under_production_qty ready_qty in_transit_qty received_qty remaining_qty"),
 "procurement.pending_orders": ("po_id", ["po_id","supplier","products"], "created_date planned_etd total_qty confirmed_qty under_production_qty ready_qty in_transit_qty received_qty remaining_qty"),
 "procurement.open_orders": ("po_id", ["po_id","supplier","products"], "created_date planned_etd total_qty dispatched_qty remaining_qty under_production_qty ready_qty received_qty confirmed_qty in_transit_qty"),
 "delivery_requests.operations_requests": ("request_ref", ["request_ref","po_po_count","requested_by"], "type products mode salesman supervisor total_requested_qty requested_date"),
 "delivery_requests.list_requests": ("request_ref", ["request_ref","po_s","total_requested_qty"], "type requester mode salesman_team supervisor products requested_date"),
 "delivery_requests.approval_list": ("drq_number", ["drq_number","po_number","requester"], "request_type request_date"),
 "warehouse_receipts.list_receipts": ("shipment", ["shipment","po_dispatch","products"], "bl_no shipment_qty warehouse_arrival"),
 "transfer_out.list_transfers": ("transfer_id", ["transfer_id","destination","total_qty"], "type items transfer_date"),
 "warehouse_stock_holdings.list_holdings": ("holding_ref", ["holding_ref","held_for","remaining_held_qty"], "date warehouse total_items original_hold_qty used_qty pending_qty available_qty released_qty cancelled_qty created_by asn_number request_reference booking_reference invoice_number holding_area transferred_qty returned_qty booking_status"),
 "shortage_reports.list_reports": ("shortage_id", ["shortage_id","item","missing_qty"], "source po_receipt expected_qty good_qty damage_qty date"),
 "damage_reports.list_reports": ("damage_id", ["damage_id","item","damage_qty"], "po_direct_receipt reported_date"),
 "inventory.item_analysis": ("item_code", ["item_code","item_name","shortfall"], "nupco supplier item_type on_hand_qty available_qty booked_qty on_hold_qty held_stock remaining_requirement surplus coverage"),
 "inventory.inventory_summary": ("item_code", ["item_code","item_name","available_qty"], "nupco supplier item_type on_hand_qty booked_qty on_hold_qty held_stock"),
 "inventory_entry_list.index": ("entry_reference", ["entry_reference", "entry_date", "entered_qty"], "entered_by warehouse item_count item_name batch_number"),
 "inventory.list_inventory": ("inventory_id", ["inventory_id","item","available"], "po_number batch exp on_hand booked held_stock locations"),
 "inventory.pending_allocation": ("receipt", ["receipt","item","good_qty"], "source po_shipment batch_progress"),
 "inventory.movement_history": ("reference", ["reference","item","movement_amount"], "date po batch from to movement_type done_by"),
 "shipments.upcoming_shipments": ("shipment_id", ["shipment_id","po_id","supplier_reference"], "bl_no supplier products transport eta"),
 "factory.order_requests": ("po_number", ["po_number","supplier","item_count"], "po_date eta"),
 "factory.confirmed_orders": ("po_number", ["po_number","supplier","confirmed_qty"], "ordered_qty eta"),
 "operations.order_tracking": ("reference", ["reference","item_count","po_type"], "po_type marketplace_asn_po delivery_mode facility_name facility_type area schedule_date tender ordered_qty invoiced_qty remaining_qty po_date po_value created_date stock_availability"),
}
INVOICE_KEYS = frozenset('invoices.' + key for key in (
    'list_invoices', 'bags_tender', 'direct_purchase', 'formula_tender',
    'celiac_tender', 'low_protein_tender', 'gluten_free_tender', 'marketplace', 'hospital_po', 'direct_customers', 'cancelled'))
INVOICE_FIELDS = ('invoice_number e_inv_number operation_type invoice_date gr_status po_number facility_name area item_count '
                  'total_quantity invoice_value asn_proforma_number asn_delivery_date rgr_number '
                  'marketplace_reference gr_number nupco_invoice_number payment_status next_action pending_days transfer_out_reference physical_delivery_status '
                  'customer_name city customer_reference')
for _invoice_key in INVOICE_KEYS:
    CATALOG[_invoice_key] = ('invoice_number', ['operation_type', 'invoice_date', 'next_action'], INVOICE_FIELDS)
DIRECT_INVOICE_FIELDS = ('invoice_number e_inv_number operation_type invoice_date customer_name city customer_reference po_number '
    'item_count total_quantity invoice_value gr_status payment_status next_action pending_days transfer_out_reference physical_delivery_status')
CATALOG['invoices.direct_customers'] = ('invoice_number', ['customer_name', 'city', 'next_action'], DIRECT_INVOICE_FIELDS)
CANCELLED_INVOICE_FIELDS = ('invoice_number e_inv_number operation_type invoice_date customer_name city customer_reference po_number '
    'pre_cancellation_qty pre_cancellation_value record_status cancelled_at cancelled_by cancel_reason deleted_at deleted_by deletion_reason transfer_out_reference next_action')
CATALOG['invoices.cancelled'] = ('invoice_number', ['operation_type', 'cancelled_at', 'next_action'], CANCELLED_INVOICE_FIELDS)
INVOICE_FIELD_ALIASES = {'reference': 'invoice_number', 'po': 'po_number', 'created_date': 'invoice_date',
                         'hospital': 'facility_name', 'asn_number': 'asn_proforma_number', 'sus_number': 'nupco_invoice_number'}
LABELS = {"reference":"Reference", "po_id":"PO Number", "po_number":"PO Number", "drq_number":"DRQ Number", "request_ref":"DRQ Number", "shipment":"Shipment", "shipment_id":"Shipment", "po_s":"PO(s)", "po_po_count":"PO(s)", "po":"PO Number", "products":"Products", "nupco":"NUPCO", "inventory_id":"Inventory Reference", "po_dispatch":"PO / Dispatch", "exp":"Expiry", "eta":"ETA", "hospital":"Destination / Hospital", "movement_amount":"Movement Quantity", "item_count":"Item Count", "po_type":"PO Type", "delivery_mode":"Delivery Mode", "facility_name":"Facility Name", "schedule_date":"Schedule Date"}
LABELS.update({"asn_number":"ASN Number", "proforma_number":"Proforma Number", "asn_qty":"ASN Qty", "booked":"Booked Qty", "allocated":"Allocated Qty", "unallocated":"Unallocated", "delivery_date":"Delivery Date", "po_references":"PO References", "held_stock":"Held Stock", "expired_held":"Expired Held Stock", "summary":"Schedule Summary", "count_label":"Item / Quantity Summary"})
ASN_KEY = "asn_booking.index"
SALES_KEY = "operations.order_tracking"
SALES_FIELD_ALIASES = {"location": "facility_name", "delivery_type": "delivery_mode", "line_count": "item_count", "po_number": "reference"}
LABELS.update({"item_count":"Line Count", "invoiced_qty":"Effective Invoiced Qty", "po_value":"PO Value", "stock_availability":"Stock Availability", "facility_type":"Facility Type", "hospital":"Customer / Destination"})
LABELS["marketplace_asn_po"] = "Marketplace Workflow"
LABELS.update({'invoice_number': 'Invoice Number', 'e_inv_number': 'E-Inv Number', 'operation_type': 'Operation Type', 'invoice_date': 'Invoice Date',
               'gr_status': 'GR Status', 'total_quantity': 'Total Quantity', 'invoice_value': 'Invoice Value',
               'asn_proforma_number': 'ASN / Proforma Number', 'asn_delivery_date': 'ASN Delivery Date',
               'rgr_number': 'RGR Number', 'marketplace_reference': 'Marketplace Reference',
               'gr_number': 'GR Number', 'nupco_invoice_number': 'NUPCO Invoice Number',
               'payment_status': 'Payment Status', 'next_action': 'Next Action', 'pending_days': 'Pending Days'})
LABELS.update({"entry_reference": "Entry Reference", "entry_date": "Entry Date", "entered_qty": "Total Entered Qty", "entered_by": "Entered By"})
LABELS.update({"note_ref":"Delivery Note", "note_date":"Note Date", "customer_name":"Customer / Facility", "delivered_qty":"Delivered Qty", "pending_qty":"Outstanding Qty", "delivery_status":"Delivery Status", "po_status":"PO Status", "invoice_status":"Invoicing Status", "transfer_out_reference":"Transfer Out Reference", "physical_delivery_status":"Physical Delivery Status"})
LABELS.update({'city': 'City', 'customer_reference': 'Customer Reference'})
LABELS.update({'pre_cancellation_qty':'Invoice Quantity Including Cancellations','pre_cancellation_value':'Invoice Value Including Cancellations',
    'cancelled_at':'Cancellation Date','cancelled_by':'Cancelled By','cancel_reason':'Cancellation Reason',
    'record_status':'Status','deleted_at':'Deletion Date','deleted_by':'Deleted By','deletion_reason':'Deletion Reason'})
MIN_COLUMN_WIDTH = 30
MAX_COLUMN_WIDTH = 360
DEFAULT_WIDTHS = [140, 100, 100]
OPS_FIELDS = {"booked_qty","on_hold_qty","remaining_requirement","shortfall","surplus","coverage"}

FIELD_FORMATS = {key: "number" for key in ("asn_qty", "booked", "allocated", "unallocated", "held_stock", "expired_held", "remaining_held_qty", "original_hold_qty", "total_items", "ordered_qty", "invoiced_qty", "remaining_qty", "confirmed_qty", "in_transit_qty", "dispatched_qty", "under_production_qty", "ready_qty", "received_qty", "total_qty", "available_qty", "on_hand_qty", "booked_qty", "on_hold_qty", "remaining_requirement", "shortfall", "surplus")}
FIELD_FORMATS.update({key: "date" for key in ("delivery_date", "po_date", "created_date", "requested_date", "schedule_date", "planned_etd", "transfer_date")})
FIELD_FORMATS.update({"entry_date": "date", "entered_qty": "number"})
FIELD_FORMATS.update({key: "number" for key in ("used_qty", "released_qty", "cancelled_qty")})
FIELD_FORMATS.update({"note_date":"date", "delivered_qty":"number", "pending_qty":"number"})
FIELD_FORMATS["po_value"] = "money"
FIELD_FORMATS.update({'invoice_value': 'money', 'total_quantity': 'number', 'pending_days': 'number',
                      'invoice_date': 'date', 'asn_delivery_date': 'date'})
FIELD_FORMATS.update({'pre_cancellation_qty':'number','pre_cancellation_value':'money','cancelled_at':'date','deleted_at':'date'})

def _reference_label(key, ref):
    if key == "asn_booking.index": return "Show ASN Reference"
    if key.startswith("delivery_requests."): return "Show Delivery Request Reference"
    if key.startswith("invoices."): return "Show Invoice Reference"
    if key.startswith("delivery_notes."): return "Show Delivery Note Reference"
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
            if key == "operations.order_tracking":
                from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
                if scope_for_user(user).restricted:
                    fields = [f for f in fields if f != "po_value"]
            if key in INVOICE_KEYS:
                from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
                if scope_for_user(user).restricted:
                    fields = [f for f in fields if f not in ('invoice_value','pre_cancellation_value')]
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
    # Operation types are internal views of one Invoicing navigation entry.
    # Their existing card preference keys remain independent and authorized by
    # that same entry; removing launcher cards must not reset their settings.
    invoice_base = result.get('invoices.list_invoices')
    if invoice_base is not None:
        from SIERRA_HEALTHCARE.app.modules.invoices.operations_services import OPERATIONS
        for operation_key, operation_label, _family in (*OPERATIONS,('cancelled','Cancelled Invoices','cancelled')):
            key = 'invoices.' + operation_key
            fields=[dict(field) for field in invoice_base['fields'] if field['id'] in CATALOG[key][2].split()]
            if operation_key=='cancelled':
                from SIERRA_HEALTHCARE.app.modules.operations.sales_scope import scope_for_user
                restricted=scope_for_user(user).restricted
                fields=[dict(id=f,label=LABELS.get(f,f.replace('_',' ').title()),format=FIELD_FORMATS.get(f,'text'))
                    for f in CATALOG[key][2].split() if not (restricted and f=='pre_cancellation_value')]
            if operation_key=='direct_customers':
                for field in fields:
                    field['label']={'customer_name':'Customer Name','gr_status':'Document Status','payment_status':'Paid'}.get(field['id'],field['label'])
            result.setdefault(key, dict(invoice_base, key=key, label='Invoicing · ' + operation_label,
                fields=fields,
                default_fields=list(CATALOG[key][1]), url=workspace_url_for(key)))
    for key, labels in {
        "item_commitments.index": {"booked":"Booked", "held_stock":"Held", "expired_held":"Expired held"},
        "operations_stock_holdings.list_holdings": {"remaining_held_qty":"Held", "original_hold_qty":"Original", "total_items":"Items"},
    }.items():
        if key in result:
            result[key]["value_labels"] = labels
    if "warehouse_stock_holdings.list_holdings" in result:
        holding_labels = {"original_hold_qty": "Held Qty", "used_qty": "Qty Used", "remaining_held_qty": "Qty Remaining", "pending_qty": "Pending Qty", "available_qty": "Available for Allocation", "released_qty": "Released Qty", "cancelled_qty": "Cancelled Qty"}
        for field in result["warehouse_stock_holdings.list_holdings"]["fields"]:
            field["label"] = holding_labels.get(field["id"], field["label"])
        result["warehouse_stock_holdings.list_holdings"]["value_labels"] = holding_labels
    if "inventory_entry_list.index" in result:
        for field in result["inventory_entry_list.index"]["fields"]:
            if field["id"] == "item_count": field["label"] = "Number of Items"
            if field["id"] == "item_name": field["label"] = "Item Name"
            if field["id"] == "batch_number": field["label"] = "Batch Number"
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
            labels = {"total_qty": "Supplier Confirmed Qty" if key in {"procurement.open_orders", "procurement.purchase_orders"} else "Ordered Qty", "products": "Item Count", "planned_etd":"ETD", "created_date": "Requested Date", "under_production_qty":"Under Production Qty", "ready_qty":"Ready to Dispatch Qty", "confirmed_qty":"Confirmed Qty", "in_transit_qty":"In Transit Qty", "remaining_qty":"Remaining to Dispatch", "dispatched_qty":"Outstanding Dispatched Qty", "received_qty":"Received Qty"}
        if key.startswith("delivery_requests."):
            labels = {"requested_date": "Requested Delivery Date", "request_date": "Created Date", "po_po_count": "PO References", "po_s": "PO References", "products": "Item Count"}
        if key == "warehouse_stock_holdings.list_holdings":
            labels = {"remaining_held_qty": "Qty Remaining", "original_hold_qty": "Held Qty", "total_items": "Item Count", "request_reference": "Delivery Request Reference", "returned_qty": "Returned to Storage Qty", "transferred_qty": "Transferred Qty", "holding_area": "Holding Area", "booking_reference": "Booking Reference", "booking_status": "Booking Status"}
        if key.startswith("factory."):
            labels = {"supplier": "Customer" if current_workspace() == "life" else "Supplier", "item_count": "Item Count"}
        if key in INVOICE_KEYS:
            labels = {'item_count': 'Item Count', 'facility_name': 'Facility'}
            spec['max_fields'] = 10
            spec['invoice_specific'] = True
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
    if spec['key'] in INVOICE_KEYS:
        fields, widths = [], []
        saved = stored.get('fields')
        pixels = stored.get('column_widths', stored.get('widths', []))
        pixels = pixels if isinstance(pixels, list) else []
        for index, old in enumerate(saved if isinstance(saved, list) else []):
            field = INVOICE_FIELD_ALIASES.get(old, old) if isinstance(old, str) else None
            if field not in allowed or field in fields or len(fields) >= 10:
                continue
            fields.append(field)
            width = pixels[index] if index < len(pixels) else None
            widths.append(width if type(width) is int and MIN_COLUMN_WIDTH <= width <= MAX_COLUMN_WIDTH else 140 if len(fields) == 1 else 100)
        return (fields, widths) if fields else (spec['default_fields'][:3], DEFAULT_WIDTHS[:3])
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
    return dict(spec, fields_available=spec['fields'], fields=fields, field_count=len(fields), max_fields=min(spec.get('max_fields', 10), len(spec['fields'])),
        column_widths=widths, width_unit='px', min_column_width=MIN_COLUMN_WIDTH,
        max_column_width=MAX_COLUMN_WIDTH,
        left_percent=stored.get('left_percent') if stored.get('left_percent') in (30,35,40) else None,
        layout='asn' if is_asn else 'record', schema_version=5,
        show_reference=stored.get('show_reference', stored.get('reference_visible', stored.get('reference', True))) is not False,
        version=version if type(version) is int and version >= 0 else 0,
        save_url=workspace_url_for('auth.save_side_card_customization', key=spec['key']))


def save_configuration(user, key, payload):
    spec = definition(user, key)
    is_invoice = key in INVOICE_KEYS
    accepted = {'fields','column_widths','version'} | ({'show_reference'} if is_invoice else set())
    if not isinstance(payload, dict) or set(payload) - accepted:
        raise ValueError('Invalid card preferences.')
    if is_invoice and 'show_reference' in payload and type(payload['show_reference']) is not bool:
        raise ValueError('Show Invoice Reference must be true or false.')
    fields = payload.get('fields')
    allowed = {field['id'] for field in spec['fields']}
    maximum = min(spec.get('max_fields', 10), len(allowed))
    if (not isinstance(fields, list) or not 1 <= len(fields) <= maximum
        or any(not isinstance(f, str) or f not in allowed for f in fields)
        or len(fields) != len(set(fields))):
        raise ValueError(f'Choose between 1 and {maximum} permitted fields, without repeating a field.')
    widths = payload.get('column_widths')
    if not valid_widths(widths, len(fields)):
        raise ValueError(f'Each field width must be a whole number between {MIN_COLUMN_WIDTH} and {MAX_COLUMN_WIDTH} pixels.')
    current = configuration(user,spec)
    is_asn = key == 'asn_booking.index'
    value = {'fields':fields,'column_widths':widths,'width_unit':'px','card_schema':5,'left_percent':current['left_percent']}
    if is_invoice:
        value['show_reference'] = payload.get('show_reference', current['show_reference'])
    save(user, 'cards' if is_asn else 'side_cards', 'operations.asn_booking' if is_asn else key, value, payload.get('version'))
    return configuration(user,spec)
