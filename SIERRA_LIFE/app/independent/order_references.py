"""Signed display references attached to the existing canonical order envelope.

These fields supplement the ID mappings; they are never used to find or merge
an order. Older queued schema-1 events remain valid without this extension.
"""
from sqlalchemy import select

from .database import target


def build_order_references(conn, graph, origins, instance, order_origin):
    po_id, po = next(iter(graph["purchase_orders"].items()))
    customer_reference = po["po_ref"]
    result = {"customer_workspace": "healthcare", "customer_instance": order_origin[0],
        "customer_purchase_order_id": str(order_origin[1]), "customer_po_reference": customer_reference}
    if target() != "life":
        return result
    from .models import LifeCustomerOrder
    from SIERRA_LIFE.app.modules.factory.department_models import FactoryLineDepartment
    link = conn.execute(select(LifeCustomerOrder.__table__).where(LifeCustomerOrder.purchase_order_id == po_id)).mappings().one()
    if link.source_instance != order_origin[0]:
        raise ValueError("The Factory order does not match its canonical customer identity.")
    result.update(customer_po_reference=link.customer_order_reference,
        life_instance=instance, life_purchase_order_id=str(po_id), life_po_number=po["po_ref"])
    requests = graph.get("factory_order_requests", {})
    result["life_factory_order_request_id"] = str(next(iter(requests))) if requests else None
    line_ids = tuple(graph.get("purchase_order_lines", {}))
    assigned = {int(r.purchase_order_line_id): r for r in conn.execute(select(FactoryLineDepartment.__table__).where(
        FactoryLineDepartment.purchase_order_line_id.in_(line_ids))).mappings()} if line_ids else {}
    result["lines"] = []
    for identifier in sorted(line_ids):
        origin, external_id = origins.get(("purchase_order_lines", identifier), (instance, identifier))
        department = assigned.get(identifier)
        result["lines"].append({"customer_instance": origin, "customer_purchase_order_line_id": str(external_id),
            "life_purchase_order_line_id": str(identifier),
            "department_code": department.department_code if department else None,
            "department_assignment_version": int(department.version) if department else 0})
    return result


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
    if target() == "life" and refs.get("life_instance") is not None:
        if (refs["life_instance"] != envelope["destination_instance"]
                or refs.get("life_purchase_order_id") != str(po.id)
                or refs.get("life_po_number") != po.po_ref):
            raise ValueError("The customer decision refers to a different Sierra Life Factory order.")
        if refs.get("life_factory_order_request_id") is not None:
            from SIERRA_LIFE.app.extensions import db
            from SIERRA_LIFE.app.modules.factory.lifecycle_models import FactoryOrderRequest
            request_id = db.session.scalar(select(FactoryOrderRequest.id).where(FactoryOrderRequest.purchase_order_id == po.id))
            if refs["life_factory_order_request_id"] != str(request_id):
                raise ValueError("The customer decision refers to a different Sierra Life Factory request.")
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
