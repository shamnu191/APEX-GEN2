"""Unique, normalized synthetic fixtures for119; never customer data.

Creation helpers call the canonical application service. ``placed=True`` only
seeds an already-placed state for focused response/receipt tests; the separate
email acceptance tests verify the real placing transitions and their audit.
"""
from __future__ import annotations

from datetime import date
from uuid import uuid4

from sqlalchemy.engine import make_url


def assert_disposable(app):
    url = make_url(app.config["SQLALCHEMY_DATABASE_URI"])
    if (url.get_backend_name() != "postgresql" or url.host not in {"localhost", "127.0.0.1", "::1"}
            or not (url.database or "").endswith("_test") or url.query):
        raise RuntimeError("Factory119 verification requires disposable loopback PostgreSQL ending in _test.")


def authenticated_client(app, data, role="procurement"):
    client = app.test_client()
    with client.session_transaction() as session:
        session["_user_id"] = str(data["users"][role]["id"])
        session["_fresh"] = True
        session["auth_version"] = 1
    return client


def seed_fixture(app, prefix=None):
    assert_disposable(app)
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.core.models import User, UserModulePermission
    from SIERRA_HEALTHCARE.app.modules.factory.models import FactorySupplierAccess
    from SIERRA_HEALTHCARE.app.modules.suppliers.models import Supplier
    from SIERRA_HEALTHCARE.app.modules.item_types.models import ItemType
    from SIERRA_HEALTHCARE.app.modules.items.models import Item
    from SIERRA_HEALTHCARE.app.modules.warehouses.models import Warehouse
    from SIERRA_HEALTHCARE.app.modules.locations.models import Location

    prefix = prefix or "FA119" + uuid4().hex[:9].upper()
    result = {"prefix": prefix, "users": {}, "suppliers": {}, "items": {}, "password": "Synthetic-local-factory-QA-119"}
    procurement_keys = ("procurement_create_po", "procurement_pending_orders", "procurement_open_orders",
                        "procurement_purchase_orders", "procurement_shortfall_orders", "procurement_my_orders")
    with app.app_context():
        for role in ("admin", "procurement", "factory", "factory_other", "factory_readonly", "warehouse", "readonly", "outsider", "blocked"):
            user = User(username=prefix + "_" + role, email=None, is_admin=role == "admin", staff_access=True,
                        # Retained Factory workflow fixtures explicitly model
                        # entitled users; 0128 separately tests Admin without it.
                        is_factory_account=role in {"admin", "factory", "factory_other", "factory_readonly", "blocked"},
                        is_active=role != "blocked", access_status="BLOCKED" if role == "blocked" else "ACTIVE",
                        must_change_password=False, auth_version=1)
            user.set_password(result["password"])
            db.session.add(user)
            db.session.flush()
            result["users"][role] = {"id": int(user.id), "username": user.username}
            keys = ()
            if role in {"procurement", "readonly"}:
                keys = procurement_keys
            elif role in {"factory", "factory_other", "factory_readonly", "blocked"}:
                keys = ("factory_order_requests",)
            elif role == "warehouse":
                keys = ("warehouse_receipt", "inventory", "pending_allocation")
            for key in keys:
                db.session.add(UserModulePermission(user_id=user.id, permission_key=key, can_view=True,
                                                    can_edit=role not in {"readonly", "factory_readonly"}))
        for label, name, eligible in (("sierra", "SIERRA LIFE Factory", True),
                                      ("other_sierra", "SIERRA FOOD PRODUCTS Supplier", True),
                                      ("international", "International Supplier", False),
                                      ("unconfigured_sierra", "SIERRA Unconfigured Supplier", False)):
            supplier = Supplier(supplier_ref=prefix + "S" + str(len(result["suppliers"])), identity_key=prefix.lower() + label,
                                name=prefix + " " + name, email=label + "@example.invalid", is_active=True,
                                is_sierra_factory=eligible)
            db.session.add(supplier)
            db.session.flush()
            result["suppliers"][label] = {"id": int(supplier.id), "name": supplier.name, "email": supplier.email}
        kind = ItemType(code=prefix, name=prefix + " Food")
        db.session.add(kind)
        db.session.flush()
        result["item_type_id"] = int(kind.id)
        specifications = (
            ("sierra_a", "sierra", "SIERRA", "Original Item A", True),
            ("sierra_b", "sierra", "Sierra Life", "Original Item B", True),
            ("sierra_c", "sierra", "sIeRrA Food Products", "Amended Item C", True),
            ("sierra_d", "sierra", "SIERRA", "Amended Item D", True),
            ("sierra_e", "sierra", "SIERRA", "Amended Item E", True),
            ("mixed_non_sierra", "sierra", "Unrelated Manufacturer", "Nonlocal Mixed Item", True),
            ("other_sierra", "other_sierra", "SIERRA FOOD PRODUCTS", "Other Factory Item", True),
            ("non_sierra", "international", "International Manufacturer", "International Product", True),
            ("false_name", "international", "International Manufacturer", "SIERRA named product only", True),
            ("manufacturer_unrelated_supplier", "international", "SIERRA", "Manufacturer matches, supplier unrelated", True),
            ("unconfigured", "unconfigured_sierra", "SIERRA", "Supplier lacks explicit authorization", True),
            ("inactive", "sierra", "SIERRA", "Inactive Item", False),
        )
        for index, (label, supplier, manufacturer, name, active) in enumerate(specifications, start=1):
            item = Item(item_ref=prefix + "I" + str(index), item_code=prefix + "-" + str(index),
                        nupco_code="000" + str(int(uuid4().hex[:14], 16)), item_name=prefix + " " + name,
                        item_type=prefix, item_type_id=kind.id, supplier_id=result["suppliers"][supplier]["id"],
                        manufacturer=manufacturer, is_active=active)
            db.session.add(item)
            db.session.flush()
            result["items"][label] = {"id": int(item.id), "code": item.item_code, "name": item.item_name,
                                      "nupco": item.nupco_code, "supplier_id": int(item.supplier_id)}
        for role, supplier in (("factory", "sierra"), ("factory_other", "other_sierra"),
                                ("factory_readonly", "sierra"), ("blocked", "sierra")):
            db.session.add(FactorySupplierAccess(user_id=result["users"][role]["id"],
                supplier_id=result["suppliers"][supplier]["id"], is_active=True,
                created_by=result["users"]["admin"]["id"]))
        warehouse = Warehouse(warehouse_code=prefix, warehouse_name=prefix + " Local Warehouse", is_rack_based=True)
        db.session.add(warehouse)
        db.session.flush()
        location = Location(location_ref=prefix + "LOC", warehouse_id=warehouse.id, main_location=prefix,
                            rack="A1", level="L1", location_kind="PHYSICAL", is_active=True)
        db.session.add(location)
        db.session.flush()
        result["warehouse_id"] = int(warehouse.id)
        result["location_id"] = int(location.id)
        db.session.commit()
    return result


def create_po(app, data, *, lines=None, supplier="sierra", role="procurement", placed=False):
    """Create a unique canonical PO; optional synthetic issued-state fixture."""
    assert_disposable(app)
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.core.timezone import utcnow
    from SIERRA_HEALTHCARE.app.modules.procurement.services import prepare_purchase_order
    payload = lines or [("sierra_a", 1500), ("sierra_b", 500)]
    normalized = [{"item_id": data["items"][label]["id"], "ordered_qty": qty} for label, qty in payload]
    actor = data["users"][role]["id"]
    with app.test_request_context():
        po = prepare_purchase_order(requester_id=actor, actor_id=actor,
                                    supplier_id=data["suppliers"][supplier]["id"], lines=normalized,
                                    planned_etd="2026-11-15")
        if placed:
            po.status = "WAITING_SUPPLIER_REVIEW"
            po.email_status = "SENT"
            po.issued_version = po.document_version
            po.placed_at = utcnow()
            db.session.commit()
        return {"id": int(po.id), "po_ref": po.po_ref, "reference": po.po_ref,
                "line_ids": [int(line.id) for line in po.lines],
                "lines": {label: int(line.id) for (label, _), line in zip(payload, po.lines)},
                "document_version": int(po.document_version), "issued_version": int(po.issued_version)}


def snapshot(app, po_id):
    from sqlalchemy import select
    from SIERRA_HEALTHCARE.app.extensions import db
    from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder, PurchaseOrderLine, SupplierResponse, SupplierResponseLine
    with app.app_context():
        po = db.session.get(PurchaseOrder, int(po_id))
        response = db.session.scalar(select(SupplierResponse).where(SupplierResponse.purchase_order_id == po.id))
        answers = [] if response is None else list(db.session.scalars(select(SupplierResponseLine).where(SupplierResponseLine.supplier_response_id == response.id)))
        return {"id": int(po.id), "po_ref": po.po_ref, "status": po.status, "email_status": po.email_status,
                "document_version": int(po.document_version), "issued_version": int(po.issued_version),
                "lines": [{"id": int(row.id), "item_id": int(row.item_id), "ordered_qty": int(row.ordered_qty),
                           "line_number": row.line_number, "route": row.procurement_route, "added_version": int(row.added_version)}
                          for row in db.session.scalars(select(PurchaseOrderLine).where(PurchaseOrderLine.purchase_order_id == po.id).order_by(PurchaseOrderLine.id))],
                "response": None if response is None else {"id": int(response.id), "status": response.status,
                    "ordered_qty": int(response.ordered_qty), "approved_qty": int(response.approved_qty)},
                "answers": [{"id": int(row.id), "line_id": int(row.purchase_order_line_id), "approved_qty": int(row.approved_qty),
                             "responded": row.response_recorded, "eta": row.eta.isoformat() if row.eta else None,
                             "remarks": row.remarks, "updated_at": row.updated_at.isoformat()} for row in answers]}
