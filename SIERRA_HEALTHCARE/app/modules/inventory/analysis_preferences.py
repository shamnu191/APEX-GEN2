"""Item Analysis display state, separate from authoritative stock/demand services."""
from flask import abort
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.core.security import module_permissions
from SIERRA_HEALTHCARE.app.core.presentation_preferences import read, save
from SIERRA_HEALTHCARE.app.modules.inventory.procurement_cycle import CYCLE_COLUMNS, COLUMN_BY_KEY

IDENTITY = "inventory.item_analysis"
FILTER_KEYS = ("q","warehouse_id","supplier_id","item_type_id","item_status","stock_status","requirement_status","sort","direction","cycle","overview")
VISIBLE_FILTERS = ("warehouse_id","supplier_id","item_type_id","item_status","stock_status","requirement_status")
BASE_METRICS = (
 ("held_stock","Held Stock","held_stock",False),
 ("on_hand_qty","On Hand Quantity","inventory_qty",False),
 ("available_qty","Available Quantity","available_qty",False),
 ("booked_qty","Booked Quantity","booked_qty",True),
 ("on_hold_qty","Sales PO On Hold","on_hold_qty",True),
 ("remaining_requirement","Remaining Requirement","remaining_requirement",True),
 ("shortfall","Shortfall","shortfall",True),
 ("surplus","Surplus","surplus",True),
 ("coverage","Coverage %","coverage_pct",True),
 ("unallocated_qty","Unallocated Quantity","unallocated_qty",False),
)

def metric_options(user):
    operations = module_permissions(user,"operations_order_tracking").view
    fields = [(key,label,column) for key,label,column,restricted in BASE_METRICS if operations or not restricted]
    if module_permissions(user,"minimum_stock").view:
        fields.append(("minimum_stock","Minimum Stock Level","minimum_stock"))
    return fields

def canonical_filters(user,args):
    from SIERRA_HEALTHCARE.app.modules.inventory.routes import _item_analysis_filter_values
    from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
    from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
    from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
    filters = _item_analysis_filter_values(args)
    if not module_permissions(user,"procurement_purchase_orders").view:
        filters["lifecycle_columns"] = ()
    if not module_permissions(user,"operations_order_tracking").view:
        filters["requirement_status"] = ""
        if filters["sort"] in {"BOOKED_QTY","ON_HOLD_QTY","REMAINING_REQUIREMENT","SHORTFALL","SURPLUS"}:
            filters["sort"] = "ITEM_NAME"
    if filters["sort"] in COLUMN_BY_KEY and filters["sort"] not in filters["lifecycle_columns"]:
        filters["sort"] = "ITEM_NAME"
    for key,model in (("warehouse_id",Warehouse),("supplier_id",Supplier),("item_type_id",ItemType)):
        ident = filters[key]
        obj = db.session.get(model,ident) if ident and 0 < ident <= 9223372036854775807 else None
        if ident and (obj is None or (key=="warehouse_id" and not obj.is_active)):
            filters[key] = None
    return filters

def normalize(user,args):
    filters = canonical_filters(user,args)
    options = metric_options(user)
    allowed = {row[0] for row in options}
    defaults = [row[0] for row in options if row[0] not in ("unallocated_qty","minimum_stock")]
    selected = list(dict.fromkeys(str(args.get("overview", ",".join(defaults))).split(",")))
    selected = [key for key in selected if key in allowed]
    values = {key: str(filters.get(key) or "") for key in FILTER_KEYS if key not in ("q","cycle","overview")}
    values.update(q=filters["search"][:300],cycle=",".join(filters["lifecycle_columns"]),overview=",".join(selected))
    return values

def configuration(user):
    if not module_permissions(user,"inventory").view:
        abort(403)
    stored = read(user,"analysis",IDENTITY)
    raw_values = stored.get("values") or {}
    values = normalize(user,raw_values)
    visible = stored.get("visible_filters", ["warehouse_id","supplier_id"])
    allowed = set(VISIBLE_FILTERS)
    if not module_permissions(user,"operations_order_tracking").view:
        allowed.discard("requirement_status")
    visible = [v for v in visible if v in allowed]
    notice = "Some saved choices are no longer available under your current access or catalog. Those selections were removed." if any(key in values and value != values[key] for key,value in raw_values.items()) else ""
    return dict(values=values,visible_filters=visible,filter_fields=[f for f in VISIBLE_FILTERS if f in allowed],version=int(stored.get("version",0)),schema_version=1,notice=notice)

def save_configuration(user,payload):
    configuration(user)  # Recheck current module entitlement on every write.
    if not isinstance(payload,dict) or set(payload)-{"values","visible_filters","version"}:
        raise ValueError("Invalid Item Analysis preferences.")
    values = payload.get("values")
    if not isinstance(values,dict) or set(values)-set(FILTER_KEYS) or any(not isinstance(v,str) or len(v)>500 for v in values.values()):
        raise ValueError("Invalid Item Analysis filters.")
    visible = payload.get("visible_filters",["warehouse_id","supplier_id"])
    if not isinstance(visible,list) or len(visible)>len(VISIBLE_FILTERS) or any(v not in VISIBLE_FILTERS for v in visible):
        raise ValueError("Invalid visible filter fields.")
    allowed = {row[0] for row in metric_options(user)}
    if any(key not in allowed for key in values.get("overview","").split(",") if key):
        raise ValueError("Choose only authorized Overview fields.")
    normalized = normalize(user,values)
    save(user,"analysis",IDENTITY,dict(values=normalized,visible_filters=list(dict.fromkeys(visible))),payload.get("version"))
    return configuration(user)

def overview(user,record,filters,args):
    options = metric_options(user)
    wanted = set(normalize(user,args)["overview"].split(","))
    metrics = []
    for key,label,column in options:
        if key not in wanted:
            continue
        if key == "minimum_stock":
            from SIERRA_HEALTHCARE.app.modules.minimum_stock.models import MinimumStockLevel
            value = db.session.get(MinimumStockLevel,record.item_id)
            value = value.quantity if value else None
        else:
            value = getattr(record,column)
        metrics.append(dict(key=key,label=label,value=("Not Set" if key=="minimum_stock" else "No Current Requirement") if value is None else f"{float(value):.1f}%" if key=="coverage" else f"{int(value):,}"))
    for key in filters["lifecycle_columns"]:
        label,column = COLUMN_BY_KEY[key]
        metrics.append(dict(key=key,label=label,value=f"{int(getattr(record,column) or 0):,}"))
    return metrics
