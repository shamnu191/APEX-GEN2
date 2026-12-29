"""UI-only chronological queue order. No stock, line, history or FEFO ordering.

Allowlisted endpoint + primary entity checks prevent this setting leaking into
lookup queries, detail tables, exports or Auto Allocation's due-date priority.
"""
from flask import has_request_context, request, jsonify
from flask_login import current_user, login_required
from sqlalchemy.sql.elements import Case
from . import presentation_preferences

QUEUES = {
    "procurement.purchase_orders": ("purchase_orders",),
    "procurement.pending_orders": ("purchase_orders",),
    "procurement.open_orders": ("purchase_orders",),
    "procurement.my_orders": ("purchase_orders",),
    "shipments.upcoming_shipments": ("shipments",),
    "warehouse_receipts.list_receipts": ("shipments",),
    "inventory.list_inventory": ("inventory_receipts",),
    "inventory.pending_allocation": ("inbound_receipt_lines",),
    "inventory.movement_history": ("stock_activities",),
    "inventory.inventory_summary": ("items",),
    "inventory.item_analysis": ("items",),
    "delivery_requests.operations_requests": ("delivery_requests",),
    "delivery_requests.list_requests": ("delivery_requests",),
    "delivery_requests.approval_list": ("delivery_requests",),
    "transfer_out.list_transfers": ("transfer_outs",),
    "warehouse_stock_holdings.list_holdings": ("warehouse_stock_holdings",),
    "damage_reports.list_reports": ("warehouse_damage_reports",),
    "shortage_reports.list_reports": ("warehouse_shortage_reports",),
    "tasks.list_tasks": ("tasks",),
    "factory.order_requests": ("purchase_orders",),
    "factory.confirmed_orders": ("purchase_orders",),
    "operations.order_tracking": ("operations_orders",),
    "invoices.list_invoices": ("invoices",),
    "delivery_notes.list_notes": ("delivery_notes",),
}

def preference(endpoint=None):
    endpoint = endpoint or request.endpoint
    return presentation_preferences.read(current_user, "queue_order", endpoint)


def current_order():
    if not has_request_context() or request.endpoint not in QUEUES:
        return None
    if request.headers.get("X-APEX-Preview") == "record" or request.args.get("_facets") == "1":
        return None
    if request.endpoint.startswith("delivery_requests."):
        return "newest"
    explicit = request.args.get("queue_order")
    if explicit in {"newest", "oldest"}:
        return explicit
    # Existing explicit column/ETA sorting remains available. A user choosing
    # Newest/Oldest explicitly takes precedence over that legacy control.
    legacy = request.args.get("sort")
    if legacy:
        return legacy if legacy in {"newest", "oldest"} else None
    value = preference().get("order", "newest")
    return value if value in {"newest", "oldest"} else "newest"


def priority_prefix(statement):
    """Keep existing mandatory unfinished/action-first CASE groups intact."""
    result = []
    for clause in statement._order_by_clauses:
        element = clause
        while hasattr(element, "element"):
            element = element.element
        if isinstance(element, Case):
            result.append(clause)
        else:
            break
    return result


def chronological(statement, created, identity, *, retain_priority=True):
    order = current_order()
    if not order:
        return statement
    prefix = priority_prefix(statement) if retain_priority else []
    date_sort = created.asc().nullslast() if order == "oldest" else created.desc().nullslast()
    id_sort = identity.asc() if order == "oldest" else identity.desc()
    return statement.order_by(None).order_by(*prefix, date_sort, id_sort)


def order_entity_queue(statement):
    if not has_request_context() or request.endpoint not in QUEUES:
        return statement
    descriptions = getattr(statement, "column_descriptions", ())
    entity = descriptions[0].get("entity") if descriptions else None
    table = getattr(entity, "__tablename__", None)
    if table not in QUEUES[request.endpoint] or not hasattr(entity, "created_at"):
        return statement
    return chronological(statement, entity.created_at, entity.id)


def install_queue_sort(app):
    @app.context_processor
    def queue_sort_context():
        if not current_user.is_authenticated or request.endpoint not in QUEUES or request.headers.get("X-APEX-Preview"):
            return {"queue_sort_config": None}
        from flask import url_for
        if request.endpoint.startswith("delivery_requests."):
            from ..modules.delivery_requests.stages import selected_stage
            return {"queue_sort_config":{"endpoint":request.endpoint,"stage":selected_stage()}}
        value = preference()
        return {"queue_sort_config": {"endpoint": request.endpoint, "order": current_order() or "custom",
                "version": int(value.get("version", 0)), "save_url": url_for("queue_sort_preference")}}

    @app.post("/interface/queue-order", endpoint="queue_sort_preference")
    @login_required
    def save_queue_sort():
        from SIERRA_HEALTHCARE.app.extensions import db
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or data.get("endpoint") not in QUEUES or data.get("order") not in {"newest", "oldest"}:
            return jsonify(ok=False, message="Invalid queue order preference."), 400
        try:
            result = presentation_preferences.save(current_user, "queue_order", data["endpoint"],
                         {"order": data["order"]}, data.get("version"))
            db.session.commit()
            return jsonify(ok=True, preference=result)
        except presentation_preferences.PreferenceConflict as exc:
            db.session.rollback()
            return jsonify(ok=False, message=str(exc)), 409
        except ValueError as exc:
            db.session.rollback()
            return jsonify(ok=False, message=str(exc)), 400


def item_queue_order(statement):
    """Chronology for aggregate item projections; retain exactly one row/item."""
    if not current_order():
        return statement
    from sqlalchemy import select
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    projection = statement.order_by(None).subquery("queue_item_projection")
    stmt = select(*projection.c).join(Item, Item.id == projection.c.item_id)
    return chronological(stmt, Item.created_at, Item.id, retain_priority=False)
