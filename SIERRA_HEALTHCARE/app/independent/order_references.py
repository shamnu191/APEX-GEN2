"""Signed display references attached to the existing canonical order envelope.

These fields supplement the ID mappings; they are never used to find or merge
an order. Older queued schema-1 events remain valid without this extension.
"""
from sqlalchemy import select

from .database import target


def build_order_references(conn, graph, origins, instance, order_origin):
    po_id, po = next(iter(graph["purchase_orders"].items()))
    result = {"customer_workspace": "healthcare", "customer_instance": order_origin[0],
        "customer_purchase_order_id": str(order_origin[1]), "customer_po_reference": po["po_ref"]}
    # A verified Life event records its independent references in local audit
    # history. Forward only that acknowledged identity on customer decisions;
    # fresh customer lines continue to use the canonical envelope references.
    from SIERRA_HEALTHCARE.app.core.models import AuditEvent
    previous = conn.scalar(select(AuditEvent.event_metadata).where(
        AuditEvent.module == "intercompany", AuditEvent.action == "event_received",
        AuditEvent.entity_type == "purchase_order", AuditEvent.entity_id == po_id
    ).order_by(AuditEvent.id.desc()).limit(1))
    known = (previous or {}).get("order_references") or {}
    if (known.get("customer_instance") == order_origin[0]
            and known.get("customer_purchase_order_id") == str(order_origin[1])
            and known.get("customer_po_reference") == po["po_ref"]):
        for key in ("life_instance", "life_purchase_order_id", "life_po_number", "life_factory_order_request_id"):
            if key in known:
                result[key] = known[key]
    return result


def outgoing_synchronization_state(po_id):
    """Truthful status of the durable customer decision event, without delivery."""
    from sqlalchemy import func
    from SIERRA_HEALTHCARE.app.extensions import db
    from .database import database_identity
    from .models import IntercompanyOutbox
    instance = database_identity(db.session.connection(), "healthcare")
    stream = f"{instance}:po:{int(po_id)}"
    latest = db.session.scalar(select(IntercompanyOutbox).where(IntercompanyOutbox.stream == stream)
        .order_by(IntercompanyOutbox.revision.desc()).limit(1))
    pending = bool(db.session.scalar(select(func.count()).select_from(IntercompanyOutbox).where(
        IntercompanyOutbox.stream == stream, IntercompanyOutbox.acknowledged_at.is_(None))))
    return {"state": "pending" if pending else "acknowledged" if latest else "not_queued",
        "pending": pending, "event_id": latest.event_id if latest else None,
        "revision": int(latest.revision) if latest else None,
        "acknowledged_at": latest.acknowledged_at.isoformat() if latest and latest.acknowledged_at else None}


def validate_order_references(envelope, by_key, po):
    """Reject mismatches against signed canonical IDs and the original PO."""
    refs = envelope.get("order_references")
    if refs is None:
        return None  # Previously queued events retain their original schema/signature.
    if not isinstance(refs, dict) or refs.get("customer_workspace") != "healthcare":
        raise ValueError("Invalid intercompany order reference metadata.")
    origin, identifier = envelope["order"]
    if refs.get("customer_instance") != origin or refs.get("customer_purchase_order_id") != str(identifier):
        raise ValueError("The Customer PO identity does not match the canonical integration order.")
    row = by_key[(origin, "purchase_orders", int(identifier))]
    expected_customer = row["fields"]["po_ref"] if target() == "life" else po.po_ref
    if refs.get("customer_po_reference") != expected_customer:
        raise ValueError("The original Healthcare Customer PO Reference does not match the canonical order.")
    if envelope["source"] == "life":
        if (refs.get("life_instance") != envelope["source_instance"]
                or refs.get("life_purchase_order_id") != str(row["source_local_id"])
                or refs.get("life_po_number") != row["fields"]["po_ref"]):
            raise ValueError("The Sierra Life PO identity does not match the signed Factory order.")
        # Foreign-key envelopes carry the table name as well as source identity.
        request_rows = [value for key, value in by_key.items() if key[1] == "factory_order_requests"
            and value["fields"].get("purchase_order_id") == {"reference": ["purchase_orders", origin, int(identifier)]}]
        if len(request_rows) > 1:
            raise ValueError("The canonical customer PO has more than one Factory parent request.")
        expected_request_id = str(request_rows[0]["source_local_id"]) if request_rows else None
        if refs.get("life_factory_order_request_id") != expected_request_id:
            raise ValueError("The Sierra Life Factory request identity does not match the signed canonical request.")
        line_refs = refs.get("lines")
        expected = {key: value for key, value in by_key.items() if key[1] == "purchase_order_lines"}
        if not isinstance(line_refs, list) or len(line_refs) != len(expected):
            raise ValueError("The Factory line reference metadata is incomplete.")
        seen = set()
        for item in line_refs:
            if not isinstance(item, dict):
                raise ValueError("Invalid Factory line reference metadata.")
            key = (item.get("customer_instance"), "purchase_order_lines", int(item.get("customer_purchase_order_line_id", 0)))
            line = expected.get(key)
            if line is None or key in seen or str(line["source_local_id"]) != item.get("life_purchase_order_line_id"):
                raise ValueError("The Factory and customer PO line identities do not match.")
            if item.get("department_code") not in (None, "BAKERY", "LIQUID_FORMULA", "POWDER"):
                raise ValueError("Invalid signed Factory department identity.")
            version = item.get("department_assignment_version")
            if type(version) is not int or version < 0 or (item.get("department_code") is not None and version < 1):
                raise ValueError("Invalid signed Factory department assignment version.")
            if item.get("department_code") is None and version != 0:
                raise ValueError("An unassigned Factory line cannot claim a department assignment version.")
            seen.add(key)
    return refs
